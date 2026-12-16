"""Exercise the MCP look-ahead loop against an actual development game, not a mock clock."""

import argparse
import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

from integration.mcp_managed import call, connect
from integration.seat import require
from playrelay.client import Client


@asynccontextmanager
async def game(options):
    async with connect(*(["--compose"] if options.compose else [])) as player:
        start = await call(player, "start")
        ticket = Path(start["adapter_ticket"])
        human = Client(ticket.with_name("human.json"))
        command = [options.binary, ticket]
        if options.godot:
            command = [
                options.binary,
                "--headless",
                "--path",
                options.godot,
                "--",
                "--playrelay",
                ticket,
                "--playrelay-exit",
            ]
        if options.unreal:
            command = [
                options.binary,
                options.unreal,
                "-game",
                "-unattended",
                "-nullrhi",
                "-nosound",
                "-NoSteam",
                "-NoLiveCoding",
                "-NoSaveConfig",
                "-NoSplash",
                "-NoP4",
                "-ExecCmds=t.MaxFPS 60",
                f"-PlayRelay={ticket}",
                "-PlayRelayExitOnDisconnect",
                "-ini:EditorPerProjectUserSettings:[/Script/ModelContextProtocol.ModelContextProtocolSettings]:bAutoStartServer=False",
            ]
            if not options.garden:
                command.append("-PlayRelayAuto")
            if getattr(options, "rooms", False):
                command.extend(
                    [
                        "-LatchRooms",
                        "-DisablePlugins=UdpMessaging,TcpMessaging",
                        "-ini:Engine:[/Script/NavigationSystem.RecastNavMesh]:RuntimeGeneration=Dynamic",
                    ]
                )
        process = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.DEVNULL)
        try:
            for _ in range(1200):
                require(process.returncode is None, "early game exit")
                if (await call(player, "status"))["attached"]:
                    break
                await asyncio.sleep(0.1)
            else:
                raise TimeoutError("game attachment")
            yield player, human
            await call(player, "stop")
            require(await asyncio.wait_for(process.wait(), 15) == 0, "unclean game exit")
            require(not ticket.exists(), "ticket leak")
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()


def route(targets):
    return [{"action": verb, "target": target} for target in targets for verb in ("approach", "interact")]


async def check(options):
    async with game(options) as (player, human):
        description = await call(player, "describe")
        initial = await call(player, "observe")
        lease = initial["lease"]
        survey = await call(player, "discover")
        require(survey["visible"] == initial["entities"], "visibility drift")
        targets = ["gate", "panel", "lift", "exit"] if options.rooms else options.targets or ["gate"]
        if options.rooms:
            require({e["id"] for e in survey["visible"]} == {"call", "gate"}, "hidden IDs visible")
            blocked = await call(player, "plan", lease=lease, steps=route(["call"]))
            failure = await call(player, "progress", id=blocked["id"], timeout_ms=6000)
            require(
                failure["state"] == "failed"
                and failure["reason"] == "route_blocked"
                and failure["stop"] == "confirmed",
                failure,
            )
        steps = route(targets)
        if options.objective:
            steps[1]["until"] = "opened"
        hidden = await call(player, "plan", steps=[{"action": "approach", "target": "hidden"}], lease=lease)
        rejected = await call(player, "progress", id=hidden["id"], timeout_ms=2000)
        require(rejected["state"] == "failed" and rejected["reason"] == "not_visible", "hidden target")
        require((await call(player, "observe"))["self"] == initial["self"], "hidden movement")
        # An action queued before a human turn must not run after handback.
        first = await call(player, "plan", steps=steps, lease=lease)
        await asyncio.sleep(0.28)
        moving = await call(player, "observe")
        require(moving["self"] != initial["self"] and moving["goal"] == targets[0], "not steering")
        held = await asyncio.to_thread(human.call, "takeover")
        handoff = await call(player, "progress", id=first["id"], timeout_ms=1500)
        require(handoff["state"] == "cancelled" and not handoff["completed"], "queue survived takeover")
        await asyncio.to_thread(human.call, "release", lease=held["lease"])
        await call(player, "plan", lease=lease, steps=steps, error="stale_lease")
        now = await call(player, "observe")
        require(not now["goal"] and now.get("lease") != lease, "old goal revived")
        lease = now["lease"]
        await call(player, "plan", lease=lease, steps=steps[:1])
        await asyncio.sleep(0.12)
        await call(player, "cancel", lease=lease)
        require((await call(player, "progress"))["state"] == "cancelled", "cancel failed")
        if options.explore:
            receipt = await call(
                player, "explore", lease=lease, limit=len(targets), interact=targets, targets=targets
            )
        else:
            receipt = await call(player, "plan", lease=lease, steps=steps[:1])
            await asyncio.sleep(0.18)
            require((await call(player, "observe"))["goal"] == targets[0], "no overlap")
            await call(player, "plan", lease=lease, steps=steps[1:], append=receipt["id"], offset=1)
            await call(
                player,
                "plan",
                lease=lease,
                steps=steps[1:],
                append=receipt["id"],
                offset=1,
                error="stale_plan",
            )
        # This is the last client request until the entire route is complete.
        result = await call(player, "progress", id=receipt["id"], timeout_ms=30000)
        require(result["state"] == "done" and result["completed"] == len(steps), result)
        end = await call(player, "observe")
        memory = await call(player, "discover")
        gaps = [step["gap_ticks"] for step in result["steps"][1:]]
        require(all(0 <= gap <= options.max_gap for gap in gaps), result)
        require(
            any(end.get(k) != initial.get(k) for k in ("objective", "score", "entities")), "no game effect"
        )
        if options.objective:
            require(end["objective"] == options.objective, "objective not met")
        if options.garden:
            require(end["open"] and end["score"] == 600, "courtyard not completed")
        if options.explore:
            require(result["visited"] == targets, "wrong exploration path")
        if options.objective == "Harbor safe":
            require(
                not memory["visible"] and {x["id"] for x in memory["remembered"]} == set(targets),
                "bad memory",
            )
        if options.rooms:
            require(
                end["self"]["z"] >= initial["self"]["z"] + 490 and not end["entities"],
                "failed lift or exit",
            )
            require(
                {e["id"] for e in memory["remembered"]} == {"call", *targets}, "missing traversal memory"
            )
        print(
            json.dumps(
                {
                    "engine": description["engine"],
                    "game": description["game"],
                    "rate": description["rate"],
                    "mode": result["mode"],
                    "steps": result["steps"],
                    "gap_ticks": gaps,
                    "objective": end["objective"],
                    "score": end.get("score"),
                    "remembered": memory["remembered"],
                    "takeover": handoff["state"],
                }
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--godot", type=Path)
    group.add_argument("--unreal", type=Path)
    parser.add_argument("--compose", action="store_true")
    parser.add_argument("--explore", action="store_true")
    parser.add_argument("--garden", action="store_true")
    parser.add_argument("--rooms", action="store_true", help="exercise Latch through a dynamic lift route")
    parser.add_argument("--targets", nargs="+")
    parser.add_argument("--objective")
    parser.add_argument("--max-gap", type=int, default=10)
    asyncio.run(check(parser.parse_args()))
