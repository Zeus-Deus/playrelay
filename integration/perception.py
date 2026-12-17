"""Explore unseen territory with one MCP call, interrupt, then start with a fresh lease."""

import argparse
import asyncio
import json
from pathlib import Path

from integration.mcp_managed import call, connect
from integration.seat import require
from playrelay.client import Client


async def explore(agent, human):
    info = await call(agent, "describe")
    initial = await call(agent, "observe")
    before = await call(agent, "discover", detail="spatial")
    require(not before["visible"] and before["routes"], "expected only a local route")
    first = before["spatial"]["targets"][0]
    require(first["target_kind"] == "route" and first["actions"] == ["sail"], "wrong affordance")
    options = dict(limit=1, route_action="sail", route_limit=6, interact=["gate"], timeout_ms=8000)
    plan = await call(agent, "explore", lease=initial["lease"], **options)
    await asyncio.sleep(0.13)
    moving = await call(agent, "discover", detail="spatial")
    delta = moving["spatial"]["self_delta"]
    require(delta and delta["x"] > 0 and moving["tick"] > before["tick"] + 2, "no movement")
    route = moving["spatial"]["targets"][0]
    require(route["distance_delta"] < 0 and not any(route["delta"].values()), "unexpected route motion")
    active = await call(agent, "observe")
    require(active["goal"] == first["id"], "no active route")
    waiting = asyncio.create_task(call(agent, "progress", id=plan["id"], timeout_ms=3000))
    await asyncio.sleep(0.03)
    held = await asyncio.to_thread(human.call, "takeover")
    cancelled = await asyncio.wait_for(waiting, 2)
    require(cancelled["state"] == "cancelled" and not cancelled["completed"], "surviving plan")
    stopped = await call(agent, "observe")
    require(not stopped["goal"] and stopped["driver"] == "human", "steering survived takeover")
    await asyncio.to_thread(human.call, "release", lease=held["lease"])
    await call(agent, "explore", error="stale_lease", lease=initial["lease"], **options)
    fresh = await call(agent, "observe")
    require(fresh["lease"] != initial["lease"] and not fresh["goal"], "old lease or goal survived")
    require(
        fresh["tick"] > stopped["tick"] and stopped["self"] == fresh["self"] and fresh["score"] == 0,
        "residual movement or interaction",
    )
    start = await call(agent, "discover", detail="spatial")
    require(start["spatial"]["since"] is None and not start["visible"], "memory crossed leases")
    # No waypoint IDs, follow-up actions or model turns until the entire trip ends.
    plan = await call(agent, "explore", lease=fresh["lease"], **options)
    report = await call(agent, "progress", id=plan["id"], timeout_ms=16000)
    require(report["state"] == "done" and report["reason"] == "limit", report)
    require(report["visited"] == ["gate"] and report["completed"] == 5, report)
    steps = report["steps"]
    require([s["action"] for s in steps] == ["sail"] * 3 + ["approach", "interact"], report)
    require(len({s["target"] for s in steps[:3]}) == 3, "replayed route")
    require(all(b["observed"] >= a["finished"] for a, b in zip(steps, steps[1:], strict=False)), report)
    journal = await call(agent, "events", after=fresh["seq"])
    outcomes = {"sail": "landfall", "approach": "moored", "interact": "opened"}
    actual = [
        (e["kind"], e["data"]["target"], e["tick"])
        for e in journal["events"]
        if e["kind"] in outcomes.values()
    ]
    expected = [(outcomes[s["action"]], s["target"], s["finished"]) for s in steps]
    require(not journal["lost"] and actual == expected, "missing or uncorrelated game event")
    end = await call(agent, "observe")
    require(end["objective"] == "Open" and end["score"] == 175 and not end["goal"], "no delivery")
    after = (await call(agent, "discover", detail="spatial"))["spatial"]
    (gate,) = after["targets"]
    require(gate["id"] == "gate" and gate["visibility"] == "new", "no newly visible gate")
    require(after["lost"][0]["id"] == first["id"] and end["entities"][0]["in_range"], "bad arrival")
    return dict(
        engine=info["engine"],
        interrupted=cancelled["state"],
        motion=delta,
        ticks=end["tick"] - fresh["tick"],
        score=end["score"],
        objective=end["objective"],
        steps=steps,
    )


async def run(binary):
    async with connect() as agent:
        tools = {t.name: t.inputSchema["properties"] for t in (await agent.list_tools()).tools}
        require(
            "detail" in tools["relay_discover"] and "route_limit" in tools["relay_explore"],
            "missing schema",
        )
        start = await call(agent, "start", backend="native")
        ticket = Path(start["adapter_ticket"])
        human = Client(ticket.with_name("human.json"))
        game = await asyncio.create_subprocess_exec(
            binary,
            "--headless",
            "--path",
            Path(__file__).resolve().parents[1] / "adapters/godot",
            "--",
            "--playrelay",
            ticket,
            "--playrelay-exit",
            "--pilotage",
            stdout=asyncio.subprocess.DEVNULL,
        )
        try:
            for _ in range(120):
                require(game.returncode is None, "game exited")
                if (await call(agent, "status"))["attached"]:
                    break
                await asyncio.sleep(0.075)
            else:
                raise TimeoutError("attach")
            result = await explore(agent, human)
            stopped = await call(agent, "stop")
            require(not stopped["running"] and not ticket.exists(), "broker survived stop")
            require(await asyncio.wait_for(game.wait(), 10) == 0, "game failed to exit cleanly")
            print(json.dumps(result))
        finally:
            if game.returncode is None:
                game.kill()
                await game.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    asyncio.run(run(parser.parse_args().binary))
