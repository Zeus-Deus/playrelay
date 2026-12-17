"""Install with the preceding release, then play twice through the new CLI and stdio MCP."""

import argparse
import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

from integration.mcp_managed import call, connect
from integration.projects import CLI, play
from integration.seat import require

PLUGIN = [sys.executable, "-IB", str(Path(__file__).resolve().parents[1])]


async def command(*args, cwd=None):
    p = await asyncio.create_subprocess_exec(*CLI, *args, cwd=cwd, stdout=asyncio.subprocess.PIPE)
    out, _ = await p.communicate()
    require(p.returncode == 0, f"failed: {args[0]}")
    return json.loads(out)


async def verify(game, runtime, expected, upgrade, compose):
    async with connect("--expect-version", expected, *(["--compose"] if compose else [])) as session:
        owner = await call(session, "start")
        ticket = Path(owner["adapter_ticket"])
        runner = await asyncio.create_subprocess_exec(
            *PLUGIN, "run", game, "--runtime", runtime, "--ticket", ticket, stdout=asyncio.subprocess.PIPE
        )
        try:
            line = await asyncio.wait_for(runner.stdout.readline(), 600)
            require(line, "launcher exited without readiness")
            info = json.loads(line)
            require(info.get("adapter_release") == expected, "running game still uses the old adapter")
            require(bool(info["sync"]["changes"]) == upgrade, "wrong synchronization outcome")
            require(info["sync"]["release"] == owner["framework"] == expected, "split framework")
            blocked = await asyncio.create_subprocess_exec(
                *PLUGIN, "sync", game, "--pin", stderr=asyncio.subprocess.PIPE
            )
            _, err = await blocked.communicate()
            require(
                blocked.returncode == 1 and json.loads(err)["error"]["code"] == "busy",
                "live project lock failed",
            )
            require((await call(session, "describe"))["adapter_release"] == expected, "stale engine")
            await call(session, "discover")
            result = await play(session, "gate")
            await call(session, "stop")
            require(await asyncio.wait_for(runner.wait(), 20) == 0 and not ticket.exists(), "unclean exit")
            print(
                json.dumps({**result, "adapter": expected, "changed": info["sync"]["changes"]}), flush=True
            )
            return info["sync"]["previous"]
        finally:
            if runner.returncode is None:
                runner.terminate()
                await asyncio.wait_for(runner.wait(), 15)


async def exercise(opts):
    root = Path(__file__).resolve().parents[1]
    release = json.loads((root / "plugin.json").read_bytes())["version"]
    with tempfile.TemporaryDirectory() as work:
        game = Path(work) / "game"
        shutil.copytree(
            root / "tests/fixtures" / opts.engine / ("Latch" if opts.engine == "unreal" else ""), game
        )
        original = await command("init", game, cwd=opts.previous.resolve())
        require(original["version"] in (1, 2), "expected a prior installation")
        meta = game / ".playrelay/project.json"
        descriptor = game / original["descriptor"]
        before = descriptor.read_bytes()
        prior = await verify(game, opts.runtime, release, True, opts.compose)
        require(prior != release, "expected a different previous release")
        stamp = meta.stat().st_mtime_ns
        await verify(game, opts.runtime, release, False, opts.compose)
        require(meta.stat().st_mtime_ns == stamp, "second run rewrote lock")
        require(descriptor.read_bytes() == before, "changed game descriptor")
        back = await command("sync", game, "--rollback")
        require(back["policy"] == "pinned" and back["release"] == prior, "rollback did not pin")
        pinned = await command("run", game, "--runtime", opts.runtime, "--check")
        require(not pinned["sync"]["changes"] and pinned["sync"]["release"] == prior, "pin ignored")
        require((await command("sync", game, "--follow"))["release"] == release, "follow failed")
        await command("init", game, "--undo")
        require(not meta.exists(), "undo failed")
        print("rollback, pinned launch, follow and undo passed")
        if opts.engine == "godot":
            await command("init", game, cwd=opts.previous.resolve())
            (game / ".playrelay").rename(Path(work) / "detached")
            await command("init", game, "--adopt")
            adopted = await command("run", game, "--runtime", opts.runtime, "--check")
            require(adopted["adapter_release"] == release, "adopted autoload did not connect")
            print("adopted autoload connected")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", required=True, type=Path)
    parser.add_argument("--engine", required=True, choices=("godot", "bevy", "unreal"))
    parser.add_argument("--runtime", required=True, type=Path)
    parser.add_argument("--compose", action="store_true")
    asyncio.run(exercise(parser.parse_args()))
