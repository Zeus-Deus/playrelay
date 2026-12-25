"""Replace a disposable plugin under a live stdio player and a headless Godot game."""

import argparse
import asyncio
import json
import os
import shutil
import sys
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from integration.host import ROOT
from integration.mcp_managed import call
from integration.seat import require
from integration.sessions import attached, child
from playrelay.sessions import Spectator
from playrelay.version import RELEASE
from protocol.operations import tools_for


@asynccontextmanager
async def connect(plugin, env, *args):
    params = StdioServerParameters(command=sys.executable, args=["-IB", ".", *args], cwd=plugin, env=env)
    async with stdio_client(params) as streams:
        async with ClientSession(*streams, read_timeout_seconds=timedelta(seconds=15)) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            expected = set(tools_for("player"))
            if args[0] == "manage":
                expected.update({"start", "status", "stop", "sessions", "record"})
            require(tools == {"relay_" + key for key in expected}, "wrong player catalog")
            yield session


async def exercise(binary, home):
    env = {"HOME": str(home), "TMPDIR": str(home), "PATH": os.environ["PATH"]}
    game = shutil.copytree(ROOT / "adapters/godot", home / "game", ignore=shutil.ignore_patterns(".godot"))
    plugin = home / "plugin"
    staged = home / "staged"
    for name in ("playrelay", "protocol"):
        shutil.copytree(ROOT / name, staged / name, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("__main__.py", "plugin.json", "mcp.json"):
        shutil.copyfile(ROOT / name, staged / name)
    shutil.copytree(staged, plugin)
    # The fixture runs this host's code under a distinct version, not a historical release.
    old = "0.0.0"
    for name in ("playrelay/version.py", "plugin.json", "mcp.json"):
        path = plugin / name
        path.write_text(path.read_text().replace(RELEASE, old))

    async with connect(plugin, env, "manage", "--expect-version", old) as owner:
        start = await call(owner, "start")
        ticket = Path(start["adapter_ticket"])
        player = ticket.with_name("player.json")
        async with child(
            binary, "--headless", "--path", game, "--", "--playrelay", ticket, "--playrelay-exit", env=env
        ) as process:
            before = await attached(owner)
            plugin.rename(home / "retired")
            staged.rename(plugin)
            shutil.rmtree(home / "retired")
            status = await call(owner, "status")
            require(status.get("reload_required") is True, "live owner missed replacement")
            require(status["attached"] and status["framework"] == old, "live game was replaced")
            await call(owner, "start", error="reload_required")
            require((await call(owner, "observe"))["lease"] == before["lease"], "lost the original seat")
            # Even the first spectator call must not import code from the replacement.
            viewer = plugin / "playrelay/viewer"
            viewer.rename(home / "viewer")
            queue = plugin / "playrelay/gpu.py"
            queue.rename(home / "gpu.py")
            require(
                len((await call(owner, "sessions"))["sessions"]) == 1, "discovery loaded replacement code"
            )
            (home / "gpu.py").rename(queue)
            with patch.dict(os.environ, HOME=str(home)):
                watch = Spectator(start["owner_id"])
                require("lease" not in watch.call("observe"), "spectator gained authority")
            (home / "viewer").rename(viewer)

            async with child(sys.executable, "-IB", plugin, "call", player, "observe", env=env) as cli:
                output, _ = await asyncio.wait_for(cli.communicate(), 10)
                require(cli.returncode == 0 and json.loads(output)["lease"] == before["lease"], "CLI drift")
            async with connect(plugin, env, "mcp", str(player)) as fallback:
                await call(fallback, "stop", error="forbidden")
                await call(fallback, "takeover", error="forbidden")
                await call(fallback, "inspect", error="forbidden")
                state = await call(fallback, "observe")
                require(state["lease"] == before["lease"], "fallback changed seat")
                goal = {"target": "gate", "lease": state["lease"]}
                await call(fallback, "act", action="approach", **goal)
                for _ in range(120):
                    view = await call(fallback, "observe")
                    if any(e["id"] == "gate" and e["in_range"] for e in view["entities"]):
                        break
                    await asyncio.sleep(0.05)
                await call(fallback, "act", action="interact", **goal)
            require((await call(owner, "observe"))["objective"] == "Open", "delivery failed")
            rows = (await call(owner, "sessions"))["sessions"]
            require(len(rows) == 1 and rows[0]["attached"], "fallback changed broker count")
            for key in ("owner_id", "owner_pid", "session_id"):
                require(start[key] == status[key] == rows[0][key], "owner or generation drift")
            stopped = await call(owner, "stop")
            require(not stopped["running"] and not ticket.exists(), "stop failed")
            require(await asyncio.wait_for(process.wait(), 10) == 0, "unclean game exit")
        await call(owner, "start", error="reload_required")
        require(not (await call(owner, "sessions"))["sessions"], "stale start created a broker")
        async with connect(plugin, env, "manage", "--expect-version", RELEASE) as fresh:
            idle = await call(fresh, "status")
            require(not idle["running"] and idle["framework"] == RELEASE, "wrong fresh host")
            new = await call(fresh, "start")
            require(new["session_id"] != start["session_id"], "old broker reused")
            require(not (await call(fresh, "stop"))["running"], "fresh stop failed")
        require(not (await call(owner, "sessions"))["sessions"], "broker leak")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--godot", type=Path, required=True, help="Godot 4.8 binary")
    with TemporaryDirectory() as work:
        asyncio.run(exercise(parser.parse_args().godot.resolve(), Path(work)))
    print("Swap: live seat preserved; CLI + player stdio delivery; explicit stop and fresh start passed")
