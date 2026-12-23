"""Exercise SDK → stdio → broker → running game alongside a live Chromium spectator."""

import asyncio
import json
import shutil
import signal
import sys
from contextlib import asynccontextmanager
from datetime import timedelta

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from playwright.async_api import async_playwright

from integration.host import ROOT, Game, arguments
from integration.seat import require
from protocol.operations import tools_for


@asynccontextmanager
async def connect(game, role="player"):
    ticket = str(game.session / f"{role}.json")
    params = StdioServerParameters(
        command=sys.executable, args=["-B", "-m", "playrelay", "mcp", ticket], cwd=ROOT
    )
    async with stdio_client(params) as streams:
        async with ClientSession(*streams, read_timeout_seconds=timedelta(seconds=40)) as client:
            info = await client.initialize()
            tools = (await client.list_tools()).tools
            require({t.name for t in tools} == {"relay_" + op for op in tools_for(role)}, "wrong catalog")
            yield client, info.protocolVersion


async def call(client, op, *, refusal=None, **args):
    reply = await client.call_tool("relay_" + op, args)
    value = reply.structuredContent
    require(isinstance(value, dict), f"unstructured {op}")
    require(json.loads(reply.content[0].text) == value, "MCP result representations disagree")
    if refusal:
        require(reply.isError and value.get("code") == refusal, f"expected {refusal} for {op}")
    else:
        require(not reply.isError, f"{op} refused: {value.get('code')}")
    return value


@asynccontextmanager
async def station(game, role, *options):
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-B",
        "-m",
        "playrelay",
        "view",
        game.session / f"{role}.json",
        "--share",
        "local",
        *options,
        stdout=asyncio.subprocess.PIPE,
        cwd=ROOT,
    )
    try:
        url = (await asyncio.wait_for(process.stdout.readline(), 5)).decode().strip()
        require(url.startswith("http://127.0.0.1:"), "viewer did not start")
        yield url
    finally:
        if process.returncode is None:
            process.send_signal(signal.SIGINT)
            try:
                await asyncio.wait_for(process.wait(), 6)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
        require(process.returncode in (0, 130), "viewer did not close cleanly")


async def page_for(browser, invitation):
    page = await browser.new_page(viewport={"width": 1440, "height": 960})
    page.set_default_timeout(8000)
    await page.goto(invitation)
    await page.locator("#signal").filter(has_text="Live").wait_for()
    require("#" not in page.url, "invitation still in URL")
    require(await page.locator("#stage img").evaluate("img => img.naturalWidth") > 320, "empty frame")
    return page


async def exercise(game):
    async with connect(game) as (client, protocol):
        await call(client, "inspect", refusal="forbidden")
        before = await call(client, "observe")
        require("lease" in before, "no player lease")
        async with station(game, "human") as invitation, station(game, "spectator") as watch:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path=shutil.which("chromium"), headless=True)
                try:
                    spectator = await page_for(browser, watch)
                    require(not await spectator.locator("#handoff").is_visible(), "spectator got controls")
                    page = await page_for(browser, invitation)
                    lease = before["lease"]
                    started = await call(
                        client,
                        "plan",
                        lease=lease,
                        steps=[{"action": "approach", "target": "gate"}] * 2,
                    )
                    await asyncio.sleep(0.25)
                    moving = await call(client, "observe")
                    require(moving["self"] != before["self"] and moving["goal"] == "gate", "not moving")
                    waiting = asyncio.create_task(
                        call(client, "wait", after=moving["seq"], timeout_ms=3000)
                    )
                    finishing = asyncio.create_task(
                        call(client, "progress", id=started["id"], timeout_ms=3000)
                    )
                    await page.locator("#handoff").click()
                    wake = await waiting
                    require(any(e["kind"] == "handoff" for e in wake["events"]), "handoff did not wake MCP")
                    result = await finishing
                    require(
                        result["state"] == "cancelled"
                        and not result["completed"]
                        and "started" not in result["steps"][1],
                        "queued movement survived takeover",
                    )
                    taken = await call(client, "observe")
                    require(taken["driver"] == "human" and not taken["goal"], "takeover failed")
                    await page.get_by_role("button", name="Hand back", exact=True).wait_for()
                    await page.keyboard.down("s")
                    await asyncio.sleep(0.6)
                    await page.keyboard.up("s")
                    moved = await call(client, "observe")
                    require(moved["self"] != taken["self"], "browser input never reached game")
                    if not game.options.course:
                        await page.keyboard.press("m")
                        await asyncio.sleep(0.35)
                        require((await call(client, "observe"))["ui"]["menu"], "browser did not open map")
                        await page.screenshot(path=game.out / "map.png")
                        await page.keyboard.press("m")
                        await asyncio.sleep(0.35)
                        require(not (await call(client, "observe"))["ui"]["menu"], "map did not close")
                    await page.screenshot(path=game.out / "driving.png")
                    await page.locator("#handoff").click()
                    await page.get_by_role("button", name="Take control", exact=True).wait_for()
                    await call(client, "cancel", lease=lease, refusal="stale_lease")
                    returned = await call(client, "observe")
                    require(
                        returned["driver"] == "agent" and returned["lease"] != lease, "agent not restored"
                    )
                    action = await call(
                        client, "act", action="approach", target="gate", lease=returned["lease"]
                    )
                    arrived = await call(client, "wait", after=action["seq"], timeout_ms=9000)
                    require(any(e["kind"] == "arrived" for e in arrived["events"]), arrived)
                    await spectator.screenshot(path=game.out / "watching.png")
                    return {
                        "engine": game.info["engine"],
                        "protocol": protocol,
                        "interrupted_plan": result["state"],
                        "before": before["self"],
                        "taken": taken["self"],
                        "after_keys": moved["self"],
                        "events": arrived["events"],
                    }
                finally:
                    await browser.close()


if __name__ == "__main__":
    options = arguments(__doc__).parse_args()
    require(options.render or options.window, "pass --render or --window")
    with Game(options) as run:
        result = asyncio.run(exercise(run))
        (run.out / "control.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
