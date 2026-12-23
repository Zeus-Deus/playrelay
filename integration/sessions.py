"""Two independent managed MCP processes, two live games, one read-only Station."""

import argparse
import asyncio
import json
import os
import signal
import sys
from contextlib import asynccontextmanager
from datetime import timedelta
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from integration.mcp_managed import call, containers

CLI = (sys.executable, "-B", "-m", "playrelay")


def require(condition, message):
    if not condition:
        raise AssertionError(message)


@asynccontextmanager
async def owner(env, compose):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-m", "playrelay", "manage", *(["--compose"] if compose else [])],
        env=env,
    )
    async with stdio_client(params) as streams:
        async with ClientSession(*streams, read_timeout_seconds=timedelta(seconds=90)) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            require("relay_sessions" in tools and "relay_watch" not in tools, "wrong discovery surface")
            yield session


@asynccontextmanager
async def child(*argv, env):
    process = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE, env=env)
    try:
        yield process
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def listed(env):
    async with child(*CLI, "sessions", env=env) as cli:
        output, _ = await asyncio.wait_for(cli.communicate(), 5)
        require(cli.returncode == 0, "CLI discovery failed")
        return json.loads(output)["sessions"]


def post(url, op, token, status=200, **args):
    require(url.hostname == "127.0.0.1", "viewer is not local")
    conn = HTTPConnection("127.0.0.1", url.port, timeout=4)
    try:
        headers = {
            "Origin": f"http://{url.netloc}",
            "Content-Type": "application/json",
            "Authorization": "Bearer " + token,
        }
        conn.request("POST", f"/{op}", json.dumps(args), headers)
        response = conn.getresponse()
        require(response.status == status, f"unexpected {op} status: {response.status}")
        return json.loads(response.read())
    finally:
        conn.close()


async def attached(session):
    for _ in range(100):
        if (await call(session, "status"))["attached"]:
            return await call(session, "observe")
        await asyncio.sleep(0.05)
    raise AssertionError("game did not attach")


async def deliver(session, initial):
    gate = {"target": "gate", "lease": initial["lease"]}
    goal = await call(session, "act", action="approach", **gate)
    reply = await call(session, "wait", after=goal["seq"], timeout_ms=7000)
    require(any(e["kind"] == "arrived" for e in reply["events"]), "no gate arrival")
    state = await call(session, "observe")
    require(any(e["id"] == "gate" and e["in_range"] for e in state["entities"]), "out of range")
    await call(session, "act", action="interact", **gate)
    require((await call(session, "observe"))["objective"] == "Open", "delivery failed")


async def exercise(binary, compose, home):
    env = {"HOME": home, "TMPDIR": home, "PATH": os.environ["PATH"]}
    async with owner(env, compose) as a, owner(env, compose) as b:
        require(not await listed(env), "discovery must not start a broker")
        one, two = await asyncio.gather(call(a, "start"), call(b, "start"))
        for key in ("owner_id", "owner_pid", "session_id", "adapter_ticket"):
            require(one[key] != two[key], f"owners share {key}")
        left, right = (Path(s["adapter_ticket"]) for s in (one, two))
        async with (
            child(binary, left, env=env) as first,
            child(binary, right, env=env) as second,
            child(*CLI, "watch", one["owner_id"], "--share", "local", env=env) as viewer,
        ):
            before, idle = await asyncio.gather(attached(a), attached(b))
            require(before["lease"] != idle["lease"], "games share a lease")
            for rows in (await listed(env), (await call(b, "sessions"))["sessions"]):
                require(len(rows) == 2, "expected two live brokers")
                require({r["owner_id"] for r in rows} == {one["owner_id"], two["owner_id"]}, "wrong owners")
                require(all(r["attached"] and r["resources"] for r in rows), "missing game or metrics")
                require(
                    not any(k in json.dumps(rows) for k in ("ticket", "token", "lease", "/")), "disclosure"
                )
                worker = "compose_launcher" if compose else "broker"
                for row in rows:
                    require(set(row["resources"]) == {"owner", worker}, "unidentified resource use")
                    require(row["resources"][worker]["rss_bytes"] > 0, "missing worker RSS")
            url = urlsplit((await asyncio.wait_for(viewer.stdout.readline(), 5)).decode().strip())
            invite = post(url, "open", url.fragment)
            require(invite["role"] == "spectator", "viewer has control")
            post(url, "open", url.fragment, 403)
            post(url, "takeover", invite["session"], 403, seq=1)
            await call(b, "stop", owner_id=one["owner_id"], error="invalid_arguments")
            await call(b, "takeover", error="forbidden")
            await call(b, "cancel", lease=before["lease"], error="stale_lease")
            await call(a, "act", lease=idle["lease"], action="approach", target="gate", error="stale_lease")
            await deliver(a, before)
            seen = post(url, "observe", invite["session"])
            require(seen["objective"] == "Open" and "lease" not in seen, "wrong spectator state")
            after = await call(b, "observe")
            require(after["tick"] > idle["tick"], "other game stopped ticking")
            for key in ("lease", "goal", "objective", "self", "driver", "seq"):
                require(idle[key] == after[key], f"other game changed {key}")
            await call(a, "stop")
            require(await asyncio.wait_for(first.wait(), 5) == 0 and not left.exists(), "first game leaked")
            post(url, "observe", invite["session"], 503)
            viewer.send_signal(signal.SIGINT)
            require(await asyncio.wait_for(viewer.wait(), 5) == 130, "viewer failed to stop")
            rows = await listed(env)
            require([r["owner_id"] for r in rows] == [two["owner_id"]], "wrong owner retired")
            require(right.exists() and second.returncode is None, "neighbor disconnected")
            await deliver(b, idle)
            await call(b, "stop")
            require(
                await asyncio.wait_for(second.wait(), 5) == 0 and not right.exists(), "second game leaked"
            )
    require(not await listed(env), "stale session")
    if compose:
        require(not any(containers(p.parent.parent.name) for p in (left, right)), "Compose broker leaked")
    print(
        "Two independent deliveries; cross-lease, foreign stop and spectator takeover denied; clean exits"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--courier", type=Path, required=True, help="built Bevy courier example")
    parser.add_argument("--compose", action="store_true", help="run both brokers with local Docker Compose")
    options = parser.parse_args()
    with TemporaryDirectory() as home:
        asyncio.run(exercise(options.courier.resolve(), options.compose, home))


if __name__ == "__main__":
    main()
