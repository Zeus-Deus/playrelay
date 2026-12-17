"""Stop just the real JPEG producer socket, leaving gameplay and the tab alive."""

import asyncio
import shutil
import time

from playwright.async_api import async_playwright

from integration.control import page_for, station
from integration.seat import require


async def recover(run, broker):
    player = run.client()
    inspector = run.client("inspector")
    media = broker._game.media
    counters = []
    requests = []
    errors = []

    async def observe():
        return await asyncio.to_thread(player.call, "observe")

    async with station(run, "human") as invitation, async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=shutil.which("chromium"), headless=True)
        try:
            page = await page_for(browser, invitation)
            page.on("pageerror", lambda e: errors.append(e.name))
            page.on("request", lambda req: requests.append(req.url.rsplit("/", 1)[-1]))
            await page.locator("#handoff").click()
            await page.get_by_role("button", name="Hand back", exact=True).wait_for()
            initial = await observe()
            await page.keyboard.down("s")
            await asyncio.sleep(0.35)
            moved = await observe()
            require(moved["driver"] == "human" and initial["self"] != moved["self"], "no human movement")
            producer = media.writer
            started = time.monotonic()
            producer.transport.pause_reading()
            try:
                while time.monotonic() - started < 10:
                    profile = await asyncio.to_thread(inspector.call, "profile")
                    counters.append((profile["tick"], profile["delivery"]["number"]))
                    await asyncio.sleep(0.2)
                    if len(counters) == 20:
                        stopped = await observe()
                frozen = await observe()
                require(counters[-1][0] > counters[0][0], "simulation was not live")
                require(len({frame for _, frame in counters[5:]}) == 1, "fault did not stop production")
                require(frozen["driver"] == "human", "lost human turn during video-only stall")
                require(len(counters) > 20 and frozen["self"] == stopped["self"], "blind movement")
                require(
                    await page.locator("#signal").inner_text() != "Live", "stale pixels presented as live"
                )
            finally:
                producer.transport.resume_reading()
            resume = time.monotonic()
            await page.locator("#signal").filter(has_text="Live").wait_for(timeout=5000)
            elapsed = time.monotonic() - resume
            await asyncio.sleep(0.4)
            restored = await observe()
            require(restored["self"] == frozen["self"], "replayed a key held across a stall")
            require(requests.count("takeover") == 1 and "release" not in requests, "unexpected regrant")
            await page.keyboard.up("s")
            await page.keyboard.down("w")
            await asyncio.sleep(0.4)
            await page.keyboard.up("w")
            require((await observe())["self"] != frozen["self"], "no control after recovery")
            await page.get_by_role("button", name="Hand back", exact=True).click()
            await page.get_by_role("button", name="Take control", exact=True).wait_for()
            require((await observe())["driver"] == "agent" and not errors, "handback failed")
            return {
                "ticks": counters[-1][0] - counters[0][0],
                "recovered_ms": round(1000 * elapsed),
                "samples": len(counters),
            }
        finally:
            await browser.close()
