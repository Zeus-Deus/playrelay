"""Run init and play a trusted development fixture through the public CLI and managed MCP."""

import argparse
import asyncio
import json
import sys
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from integration.mcp_managed import call, connect
from integration.seat import require
from protocol.operations import tools_for

CLI = [sys.executable, "-B", "-m", "playrelay"]


async def play(session, target):
    info = await call(session, "describe")
    require({"approach", "interact"} <= {a["name"] for a in info["actions"]}, "missing gameplay actions")
    before = await call(session, "observe")
    require(before["driver"] == "agent", "missing agent seat")
    require(any(e["id"] == target and not e["in_range"] for e in before["entities"]), "bad start")
    goal = {"lease": before["lease"], "target": target}
    started = await call(session, "act", action="approach", **goal)
    await asyncio.sleep(0.18)
    moving = await call(session, "observe")
    require(moving["self"] != before["self"] and moving["tick"] > started["tick"], "not moving")
    cursor = started["seq"]

    async def arrived():
        nonlocal cursor
        while True:
            batch = await call(session, "wait", after=cursor, timeout_ms=12000)
            require(not batch["lost"] and batch["events"], "missing events")
            for event in batch["events"]:
                cursor = event["seq"]
                if event["kind"] == "arrived":
                    return

    await asyncio.wait_for(arrived(), 15)
    arrival = await call(session, "observe")
    require(any(e["id"] == target and e["in_range"] for e in arrival["entities"]), "out of reach")
    await call(session, "act", action="interact", **goal)
    after = await call(session, "observe")
    require(any(arrival.get(k) != after.get(k) for k in ("objective", "score", "entities")), "no effect")
    return {
        "engine": info["engine"],
        "game": info["game"],
        "from": before["self"],
        "to": after["self"],
        "target": target,
        "objective": after.get("objective"),
        "score": after.get("score"),
    }


async def exercise(options):
    args = ["--custom"] if options.custom else []
    if options.example:
        args += ["--example", options.example]
    init = await asyncio.create_subprocess_exec(
        *CLI, "init", options.project, *args, stdout=asyncio.subprocess.PIPE
    )
    raw, _ = await init.communicate()
    require(init.returncode == 0, "initialization failed")
    setup = json.loads(raw)
    command = [*CLI, "run", options.project]
    if options.runtime:
        command += ["--runtime", options.runtime]
    if options.no_build:
        command.append("--no-build")
    if options.log:
        command += ["--log", options.log]
    if options.stdio:
        args = [str(x) for x in command[1:]] + ["--mcp"]
        if options.compose:
            args.append("--compose")
        params = StdioServerParameters(command=sys.executable, args=args)
        async with stdio_client(params) as streams:
            async with ClientSession(*streams, read_timeout_seconds=timedelta(seconds=180)) as session:
                await session.initialize()
                names = {t.name for t in (await session.list_tools()).tools}
                require(names == {"relay_" + op for op in tools_for("player")}, "unexpected player tools")
                print(json.dumps(await play(session, options.target)))
        return
    async with connect(*(["--compose"] if options.compose else [])) as session:
        status = await call(session, "start")
        ticket = Path(status["adapter_ticket"])
        runner = await asyncio.create_subprocess_exec(
            *command, "--ticket", ticket, stdout=asyncio.subprocess.PIPE
        )
        try:
            line = await asyncio.wait_for(runner.stdout.readline(), 600)
            require(line and json.loads(line).get("ready"), "launcher failed")
            require((await call(session, "status"))["attached"], "wrong broker")
            duplicate = await asyncio.create_subprocess_exec(
                *command, "--ticket", ticket, stderr=asyncio.subprocess.PIPE
            )
            _, failure = await duplicate.communicate()
            require(
                duplicate.returncode == 1 and json.loads(failure)["error"]["code"] == "busy",
                "duplicate launch",
            )
            result = await play(session, options.target)
            await call(session, "stop")
            require(await asyncio.wait_for(runner.wait(), 15) == 0, "unclean shutdown")
            require(not ticket.exists(), "leaked ticket")
            print(
                json.dumps(
                    {
                        **result,
                        "mode": setup["mode"],
                        "backend": status["backend"],
                        "exit": runner.returncode,
                    }
                )
            )
        finally:
            if runner.returncode is None:
                runner.terminate()
                await asyncio.wait_for(runner.wait(), 12)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--custom", action="store_true")
    parser.add_argument(
        "--stdio", action="store_true", help="exercise run --mcp instead of a managed ticket"
    )
    parser.add_argument("--example")
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--no-build", action="store_true")
    parser.add_argument("--compose", action="store_true")
    parser.add_argument("--log", type=Path)
    parser.add_argument("--target", default="gate")
    asyncio.run(exercise(parser.parse_args()))
