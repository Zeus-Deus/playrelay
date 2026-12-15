"""A wall-clock player via real stdio MCP. Lab work uses a separate, optional developer seat."""

import asyncio
import json
import shutil
import time
from collections import Counter

from playwright.async_api import async_playwright

from integration.control import call, connect, page_for, station
from integration.host import Game, arguments
from integration.lab import patch_rules
from integration.policy import decide
from integration.seat import require


async def experiment(game, player, dev):
    """Search an isolated rule range, minimize a failed reach check and verify a correction."""
    view = await call(player, "observe")
    lease = view["lease"]
    target = decide(view)["target"]
    plan = [
        {"action": "approach", "target": target, "ticks": 400},
        {"action": "interact", "target": target, "ticks": 1},
    ]
    await call(dev, "pace", lease=lease, speed=0)
    checkpoint = await call(dev, "checkpoint", name="spawn")
    info = await call(dev, "inspect")
    trials = []
    for distance in range(48, 141, 4):
        branch = await call(dev, "branch", name="spawn", steps=plan, changes=patch_rules(arrival=distance))
        outcome = branch["outcomes"][-1]
        trials.append({"arrival": distance, "outcome": outcome["reason"] or outcome["kind"]})
        if outcome["reason"] == "out_of_range":
            break
    require(trials[-1]["outcome"] == "out_of_range", "no failure within the test domain")
    require((await call(dev, "inspect"))["digest"] == checkpoint["digest"], "branch changed main")
    await call(dev, "tune", revision=info["revision"], lease=lease, changes=patch_rules(arrival=distance))
    await call(dev, "record", name="repro")
    await call(player, "act", action="approach", target=target, lease=lease)
    await call(dev, "step", lease=lease, ticks=400)
    stopped = await call(player, "observe")
    require(not stopped["goal"], "goal should have completed")
    await call(player, "act", action="interact", target=target, lease=lease, refusal="out_of_range")
    await call(dev, "step", lease=lease, ticks=1)
    seal = await call(dev, "finish")
    before = await call(dev, "replay", name="repro")
    require(before["matches"] and before["digest"] == seal["digest"], "failure did not replay")
    settings = await call(dev, "inspect")
    require(settings["arrival"] > settings["reach"], "unexpected failure mechanism")
    candidate = patch_rules(arrival=settings["reach"])
    after = await call(dev, "replay", name="repro", changes=candidate)
    require(after["state"]["score"] > before["state"]["score"], "candidate failed to repair interaction")
    await call(dev, "restore", lease=lease, name="spawn")
    lease = (await call(player, "observe"))["lease"]
    version = (await call(dev, "inspect"))["revision"]
    await call(dev, "tune", revision=version, lease=lease, changes=candidate)
    await call(player, "act", action="approach", target=target, lease=lease)
    await call(dev, "step", lease=lease, ticks=400)
    await call(player, "act", action="interact", target=target, lease=lease)
    await call(dev, "step", lease=lease, ticks=1)
    require((await call(dev, "inspect"))["digest"] == after["digest"], "live game differs from trial")
    await call(player, "act", action="restart", lease=lease)
    await call(dev, "pace", lease=lease, speed=1)
    report = {
        "target": target,
        "trials": trials,
        "steps": plan,
        "before": before["outcomes"],
        "after": after["outcomes"],
        "exact_replay": before["matches"],
        "first_changed_outcome": after["first_changed_outcome"],
        "correction": candidate,
    }
    (game.out / "experiment.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


async def take_over(game, location):
    async with station(game, "human") as invitation, async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=shutil.which("chromium"), headless=True)
        try:
            page = await page_for(browser, invitation)
            await page.get_by_role("button", name="Take control", exact=True).click()
            await page.get_by_role("button", name="Hand back", exact=True).wait_for()
            await page.keyboard.down("a")
            await asyncio.sleep(0.35)
            await page.keyboard.up("a")
            await page.screenshot(path=game.out / f"handoff-{location}.png")
            await page.get_by_role("button", name="Hand back", exact=True).click()
            await page.get_by_role("button", name="Take control", exact=True).wait_for()
        finally:
            await browser.close()


async def play(game, player, dev, duration, speed, takeover):
    first = await call(player, "observe")
    await call(dev, "pace", speed=speed, lease=first["lease"])
    await call(dev, "record", name="campaign")
    counts = Counter()
    start = time.monotonic()
    next_report = start
    next_handoff = [1, duration / 2] if takeover and duration > 45 else [1] if takeover else []
    cursor = first["seq"]
    last_tick = first["tick"]
    last_progress = start
    with (game.out / "timeline.jsonl").open("x", buffering=1) as journal:
        while time.monotonic() - start < duration:
            now = time.monotonic()
            view = await call(player, "observe")
            require(view["tick"] >= last_tick, "clock reversed")
            last_tick = view["tick"]
            if now >= next_report:
                sample = {
                    "seconds": now - start,
                    "tick": last_tick,
                    "score": view["score"],
                    "round": view["round"],
                    "counts": dict(counts),
                    "profile": await call(dev, "profile"),
                }
                journal.write(json.dumps(sample) + "\n")
                next_report = now + 30
            if next_handoff and now - start >= next_handoff[0] and view["driver"] == "agent":
                await take_over(game, int(next_handoff.pop(0)))
                counts["browser_turns"] += 1
                continue
            if view["driver"] == "human":
                last_progress = now
            require(now - last_progress < 30, "no successful gameplay events for 30 seconds")
            decision = decide(view, counts["gate_opened"])
            if decision:
                response = await player.call_tool("relay_act", {**decision, "lease": view["lease"]})
                if response.isError:
                    require(
                        response.structuredContent["code"] == "stale_lease", "unexpected action refusal"
                    )
                    counts["interrupted"] += 1
            events = await call(player, "wait", after=cursor, timeout_ms=1000)
            require(not events["lost"], "event history overflow")
            for event in events["events"]:
                require(event["seq"] == cursor + 1, "event sequence gap")
                cursor = event["seq"]
                counts[event["kind"]] += 1
                if event["kind"] in ("arrived", "activated", "gate_opened"):
                    last_progress = time.monotonic()
                journal.write(json.dumps(event) + "\n")
        elapsed = time.monotonic() - start
    seal = await call(dev, "finish")
    verified = await call(dev, "replay", name="campaign")
    require(verified["matches"] and verified["digest"] == seal["digest"], "campaign failed to replay")
    if duration >= 60:
        require(counts["gate_opened"] >= 1, "no completed round")
    if takeover:
        require(counts["handoff"] >= 2 and counts["browser_turns"], "no observed takeover")
    return {
        "seconds": elapsed,
        "ticks": seal["ticks"],
        "writes": seal["writes"],
        "counts": dict(counts),
        "digest": seal["digest"],
        "exact_replay": verified["matches"],
        "speed": speed,
    }


async def campaign(game, options):
    async with connect(game) as (player, protocol), connect(game, "developer") as (dev, _):
        report = {"engine": game.info["engine"], "protocol": protocol, "game": game.info["game"]}
        if options.experiment:
            report["experiment"] = await experiment(game, player, dev)
        report["play"] = await play(game, player, dev, options.seconds, options.speed, options.takeover)
        return report


if __name__ == "__main__":
    parser = arguments(__doc__)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--speed", type=int, default=1)
    parser.add_argument(
        "--experiment", action="store_true", help="exercise mismatched reach settings on copies"
    )
    parser.add_argument(
        "--takeover", action="store_true", help="include automated Chromium control handoffs"
    )
    args = parser.parse_args()
    if not (1 <= args.speed <= 32 and 1 <= args.seconds and args.seconds * args.speed <= 3500):
        parser.error("use speed 1..32 and 1..3500 simulated seconds")
    if args.takeover and (args.speed != 1 or not (args.render or args.window)):
        parser.error("--takeover requires a rendered, real-time game")
    with Game(args) as active:
        summary = asyncio.run(campaign(active, args))
        (active.out / "campaign.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary["play"]))
