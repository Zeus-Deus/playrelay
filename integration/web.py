"""Run the shared seat gate and an MCP journey against the rendered Three.js game."""

import argparse
import asyncio
import json
import sys
import tempfile
from contextlib import contextmanager
from datetime import timedelta
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image
from playwright.async_api import async_playwright, expect

from integration.control import station
from integration.seat import exercise, require
from playrelay.broker import Broker
from playrelay.client import Client
from playrelay.web import serve

ROOT = Path(__file__).resolve().parents[1]


class Game:
    def __init__(self, path):
        self.path = self.session = path

    def client(self, role="player"):
        return Client(self.path / f"{role}.json")


@contextmanager
def static(site):
    require((site / "index.html").is_file(), "build examples/three first")
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=site)) as http:
        thread = Thread(target=http.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}"
        finally:
            http.shutdown()
            thread.join()


async def journey(session, page):
    init = await session.initialize()
    names = {tool.name for tool in (await session.list_tools()).tools}
    require({"relay_observe", "relay_pursue"} <= names and "relay_takeover" not in names, "tool scope")

    async def call(op, *, error=None, **args):
        response = await session.call_tool("relay_" + op, args)
        data = response.structuredContent
        require(data == json.loads(response.content[0].text), "MCP content mismatch")
        require(response.isError == bool(error) and data.get("code") == error, f"unexpected {op} reply")
        return data

    initial = await call("observe")
    lease = initial["lease"]
    await call("act", action="interact", target="east", lease=lease, error="out_of_range")
    await call("act", action="constructor", lease=lease, error="unknown_action")
    require(initial["self"] == (await call("observe"))["self"], "refusal moved pawn")
    await call("act", action="interact", target="gate", lease=lease)
    plan = await call("pursue", lease=lease, target="east", use="interact", limit=2)
    await expect(page.locator("#goal")).to_have_text("east")
    moving = await call("observe")
    require(moving["goal"] == "east", "plan not moving")
    await page.keyboard.down("ArrowLeft")
    try:
        interrupted = await call("progress", id=plan["id"], timeout_ms=2000)
        require(interrupted["state"] == "cancelled", "local input failed to cancel plan")
        await asyncio.sleep(0.15)
    finally:
        await page.keyboard.up("ArrowLeft")
    local = await call("observe")
    require(local["driver"] == "local" and not local["goal"] and "lease" not in local, "seat leak")
    require(local["self"]["x"] < moving["self"]["x"], "keyboard did not steer")
    require(not next(e for e in local["entities"] if e["id"] == "east")["active"], "queued use leaked")
    await page.keyboard.press("r")
    await call("cancel", lease=lease, error="stale_lease")
    fresh = (await call("observe"))["lease"]
    await call("act", lease=fresh, action="approach", target="east")
    await page.keyboard.press("Escape")
    paused = await call("observe")
    require(paused["ui"]["paused"] is True and not paused["goal"] and "lease" not in paused, "pause leak")
    await asyncio.sleep(0.1)
    require(paused["tick"] == (await call("observe"))["tick"], "pause ticked")
    await page.keyboard.press("Escape")
    require("lease" not in await call("observe"), "resume silently handed back")
    await page.keyboard.press("r")
    await call("cancel", lease=fresh, error="stale_lease")
    legs = []
    for target in ["east", "port"]:
        route = await call(
            "pursue", lease=(await call("observe"))["lease"], target=target, use="interact", limit=2
        )
        progress = await call("progress", id=route["id"], timeout_ms=10000)
        require(progress["state"] == "done" and progress["completed"] == 2, "incomplete route")
        view = await call("observe")
        entity = next(e for e in view["entities"] if e["id"] == target)
        require(entity["active"] and entity["in_range"] and not view["goal"], "unconfirmed delivery")
        legs.append({"target": target, "steps": progress["steps"], "objective": view["objective"]})
    require(view["objective"] == "Delivered", "did not finish game")
    return {"protocol": init.protocolVersion, "interruption": interrupted["state"], "legs": legs}


def hull(path, left, right):
    # The HUD and even a live GPUDevice can survive a blank compositor. Require the
    # coral hull in a different location on the landing deck after delivery.
    with Image.open(path) as image:
        pixels = image.convert("RGB").crop((left, 270, right, 410))
        colors = pixels.getcolors(pixels.width * pixels.height)
        visible = sum(n for n, (r, g, b) in colors if r > 200 and g < 140 and b < 120)
        require(visible > 120, "missing rendered courier; check browser and compositor")
        return visible


async def check(page, game, args):
    await page.locator("body[data-backend]").wait_for()
    actual = await page.evaluate("document.body.dataset.backend")
    require(actual == args.backend, f"expected {args.backend}, got {actual}")
    context = await page.evaluate("kind => !!document.querySelector('canvas').getContext(kind)", actual)
    require(context, "wrong live canvas context")
    architecture = await page.evaluate("document.body.dataset.architecture")
    # Compile shaders and present once before granting control. A cold software
    # renderer can stall JS long enough to trip the live seat watchdog.
    await page.screenshot()
    await page.locator("#pair").set_input_files(game.path.parent / "join")
    await expect(page.locator("#driver")).to_have_text("agent")
    game.info = await asyncio.to_thread(game.client().call, "describe")
    require(actual in game.info["engine"], "renderer not reported")
    # Read the stock spectator projection without moving focus out of the game.
    async with station(game, "spectator") as invitation:
        url, _, proof = invitation.partition("#")
        headers = {"Origin": url.rstrip("/"), "Authorization": f"Bearer {proof}"}
        opened = await page.request.post(url + "open", headers=headers, data={})
        require(opened.ok, "station refused the invitation")
        headers["Authorization"] = "Bearer " + (await opened.json())["session"]
        state = await page.request.post(url + "observe", headers=headers, data={})
        require(state.ok, "station cannot read browser game state")
        visible = await state.json()
        require(
            visible["menu"] is False and visible["tick"] >= 0 and "lease" not in visible, "bad projection"
        )
    await page.screenshot(path=args.out / "scene.png")
    launch = hull(args.out / "scene.png", 315, 435)
    seat = await asyncio.to_thread(exercise, game)
    params = StdioServerParameters(
        command=sys.executable,
        cwd=ROOT,
        args=["-EBs", "-m", "playrelay", "mcp", str(game.path / "player.json")],
    )
    async with stdio_client(params) as io:
        async with ClientSession(*io, read_timeout_seconds=timedelta(seconds=15)) as session:
            mcp = await journey(session, page)
    await expect(page.locator("#objective")).to_have_text("Delivered")
    await page.screenshot(path=args.out / "won.png")
    landed = hull(args.out / "won.png", 450, 600)
    await page.keyboard.press("n")
    restart = await asyncio.to_thread(game.client().call, "observe")
    require(
        restart["driver"] == "local" and not any(e["active"] for e in restart["entities"]), "restart failed"
    )
    return {
        "backend": actual,
        "architecture": architecture,
        "hull_pixels": [launch, landed],
        "seat": seat,
        "mcp": mcp,
    }


async def run(args):
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with static(args.site.resolve()) as origin, tempfile.TemporaryDirectory() as tmp:
        game = Game(Path(tmp) / "session")
        errors = []
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                executable_path=args.chromium,
                args=[
                    "--use-angle=swiftshader",
                    "--enable-unsafe-swiftshader",
                    "--enable-unsafe-webgpu",
                    "--enable-features=Vulkan",
                    "--use-vulkan=swiftshader",
                    "--disable-vulkan-surface",
                ],
            )
            try:
                page = await browser.new_page(viewport={"width": 960, "height": 600})
                page.on("pageerror", lambda exc: errors.append(type(exc).__name__))
                page.set_default_timeout(12000)
                await page.goto(origin + ("/?webgl" if args.backend == "webgl2" else "/"))
                broker = Broker(game.path)
                await broker.start()
                ready = asyncio.Event()
                bridge = asyncio.create_task(
                    serve(game.path / "adapter.json", origin, Path(tmp) / "join", ready=ready.set)
                )
                try:
                    await asyncio.wait_for(ready.wait(), 3)
                    report = await check(page, game, args)
                finally:
                    await broker.close()
                    if not bridge.done() and (Path(tmp) / "join").exists():
                        bridge.cancel()
                    await asyncio.wait_for(asyncio.gather(bridge, return_exceptions=True), 6)
                bridge.result()
                await expect(page.locator("#pair")).to_be_enabled()
                require(not game.path.exists() and not (Path(tmp) / "join").exists(), "grant not retired")
                require(not errors, f"browser errors: {errors}")
                report["chromium"] = browser.version
            finally:
                await browser.close()
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path, default=ROOT / "examples/three/dist")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--chromium", help="override Playwright's browser executable")
    parser.add_argument("--backend", choices=("webgpu", "webgl2"), default="webgpu")
    options = parser.parse_args()
    result = asyncio.run(run(options))
    (options.out / "web.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
