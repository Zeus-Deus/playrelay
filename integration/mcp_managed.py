"""Exercise managed stdio with real brokers, including startup before a game exists."""

import argparse
import asyncio
import json
import subprocess
import sys
import unittest
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from protocol.operations import tools_for


@asynccontextmanager
async def connect(*flags, env=None):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-m", "playrelay", "manage", *flags],
        env=env,  # Added to the few variables an MCP client passes on by itself.
    )
    async with stdio_client(params) as streams:
        async with ClientSession(*streams, read_timeout_seconds=timedelta(seconds=90)) as session:
            await session.initialize()
            yield session


async def call(session, op, *, error=None, **args):
    # Like any client, pass the seat this session opened. seat=None leaves it out on purpose.
    own = getattr(session, "relay_seat", None)
    if op not in ("start", "sessions") and own is not None:
        args.setdefault("seat", own)
    if args.get("seat", own) is None:
        args.pop("seat", None)
    reply = await session.call_tool("relay_" + op, args)
    value = reply.structuredContent
    if not isinstance(value, dict) or json.loads(reply.content[0].text) != value:
        raise AssertionError(f"Invalid response for {op}")
    if bool(reply.isError) != bool(error) or (error and value["code"] != error):
        raise AssertionError(f"{op}: expected {error}, received {value.get('code')}")
    if op == "start" and "seat" in value:
        session.relay_seat = value["seat"]
    if op == "stop" and not error and args.get("seat") == own:
        session.relay_seat = None
    return value


async def lifecycle(*flags):
    async with connect(*flags) as session:
        tools = {t.name for t in (await session.list_tools()).tools}
        expected = set(tools_for("player")) | {"start", "status", "stop", "sessions", "record"}
        if tools != {"relay_" + name for name in expected}:
            raise AssertionError("wrong managed tool set")
        await call(session, "start", path=".", error="invalid_arguments")
        await call(session, "observe", error="not_running")
        before = await call(session, "status")
        if before["running"] or before["backend"] != ("compose" if flags else "native"):
            raise AssertionError("discovery must not start a broker")
        first, second = await asyncio.gather(call(session, "start"), call(session, "start"))
        if first["seat"] == second["seat"] or first["adapter_ticket"] == second["adapter_ticket"]:
            raise AssertionError("two chats were given one seat")
        if not first["running"] or first["attached"]:
            raise AssertionError("a new seat must run without a game")
        await call(session, "observe", seat=None, error="seat_required")
        if (await call(session, "stop", seat=second["seat"]))["running"]:
            raise AssertionError("stop left a broker")
        if not (await call(session, "status", seat=first["seat"]))["running"]:
            raise AssertionError("one chat stopped another chat's seat")
        if await call(session, "start", seat=first["seat"]) != first:
            raise AssertionError("a named seat was not reused")
        ticket = Path(first["adapter_ticket"])
        if flags:
            project = ticket.parent.parent.name
            names = containers(project)
            if len(names) != 1:
                raise AssertionError("expected one live Compose broker")
            settings = json.loads(
                subprocess.check_output(
                    ["docker", "--host", "unix:///var/run/docker.sock", "inspect", names[0]]
                )
            )[0]
            host = settings["HostConfig"]
            if not (
                host["ReadonlyRootfs"]
                and host["NetworkMode"] == "host"
                and not host["Privileged"]
                and "ALL" in host["CapDrop"]
                and settings["Config"]["User"].split(":")[0] not in {"", "0"}
                and {m["Destination"] for m in settings["Mounts"] if m["RW"]} == {"/session"}
                and len(settings["Mounts"]) == 3
            ):
                raise AssertionError("unexpected broker isolation")
        if not ticket.is_absolute() or not ticket.is_file() or (ticket.parent / "developer.json").exists():
            raise AssertionError("invalid or privileged session")
        if set(first) != {
            "seat",
            "framework",
            "build",
            "next",
            "running",
            "backend",
            "attached",
            "adapter_ticket",
            "owner_id",
            "session_id",
            "label",
            "owner_pid",
            "cli",
        }:
            raise AssertionError("unexpected session disclosure")
        await call(session, "describe", error="no_game")
        await call(session, "stop", error="invalid_arguments", force=True)
        if not ticket.exists():
            raise AssertionError("invalid stop took effect")
        if (await call(session, "stop", seat=first["seat"]))["running"] or ticket.parent.exists():
            raise AssertionError("stop leaked session")
        if (await call(session, "stop", seat=first["seat"]))["running"]:
            raise AssertionError("a closed seat runs")
        if await call(session, "status") != before:
            raise AssertionError("a closed seat is still listed")
        if flags and containers(project):
            raise AssertionError("Compose container survived stop")
        last = Path((await call(session, "start"))["adapter_ticket"])
        if ticket == last or not last.is_file():
            raise AssertionError("restarted with old identity")
    if last.parent.exists():
        raise AssertionError("MCP EOF leaked session")
    if flags and containers(last.parent.parent.name):
        raise AssertionError("Compose container survived EOF")


def containers(project):
    return subprocess.check_output(
        [
            "docker",
            "--host",
            "unix:///var/run/docker.sock",
            "ps",
            "-aq",
            "--filter",
            f"label=com.docker.compose.project={project}",
        ],
        text=True,
    ).splitlines()


async def delivery(binary, *flags):
    async with connect(*flags) as session:
        ticket = Path((await call(session, "start"))["adapter_ticket"])
        game = await asyncio.create_subprocess_exec(binary, ticket)
        try:
            for _ in range(100):
                if (await call(session, "status"))["attached"]:
                    break
                await asyncio.sleep(0.05)
            else:
                raise TimeoutError("game did not attach")
            if (await call(session, "describe"))["engine"] != "Bevy 0.20.1":
                raise AssertionError("wrong game adapter")
            before = await call(session, "observe")
            goal = {"target": "gate", "lease": before["lease"]}
            receipt = await call(session, "act", action="approach", **goal)
            arrived = await call(session, "wait", after=receipt["seq"], timeout_ms=6000)
            if not any(e["kind"] == "arrived" for e in arrived["events"]):
                raise AssertionError("missing gate arrival")
            at_gate = await call(session, "observe")
            if at_gate["goal"] or not any(e["id"] == "gate" and e["in_range"] for e in at_gate["entities"]):
                raise AssertionError("stopped outside reach")
            await call(session, "act", action="interact", **goal)
            after = await call(session, "observe")
            if after["objective"] != "Open" or after["self"] == before["self"]:
                raise AssertionError("delivery failed")
            await call(session, "stop")
            if await asyncio.wait_for(game.wait(), 5) != 0 or ticket.exists():
                raise AssertionError("unclean teardown")
            print("Bevy delivery: gate opened, game exited, ticket retired")
        finally:
            if game.returncode is None:
                game.kill()
                await game.wait()


class ManagedTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_lifecycle(self):
        await lifecycle()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compose", action="store_true")
    parser.add_argument("--courier", type=Path, help="also play a built Bevy development game")
    options = parser.parse_args()
    flags = ["--compose"] if options.compose else []
    asyncio.run(lifecycle(*flags))
    print("Managed broker: discovery, concurrent start, restart, stop and EOF passed")
    if options.courier:
        asyncio.run(delivery(options.courier, *flags))
