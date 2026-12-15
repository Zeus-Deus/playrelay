"""Exercise the local file as shipped. Requires Playwright for Python and Chromium."""

import argparse
import shutil
import time
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright


class Preview(unittest.TestCase):
    def wait(self, page, condition, arg=None, timeout=5):
        # Playwright's in-page wait_for_function may use eval, blocked by the file's CSP.
        deadline = time.monotonic() + timeout
        while not page.evaluate(condition, arg):
            if time.monotonic() > deadline:
                self.fail(f"Timed out waiting for {condition}: {page.locator('body').inner_text()}")
            page.wait_for_timeout(40)

    @classmethod
    def setUpClass(cls):
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        cls.browser = driver.chromium.launch(executable_path=shutil.which("chromium"), headless=True)
        cls.addClassCleanup(cls.browser.close)
        print("Chromium", cls.browser.version, flush=True)

    def open_game(self, **options):
        self.assertTrue(html.is_file(), "missing self-contained Signal Garden preview")
        context = self.browser.new_context(offline=True, **options)
        self.addCleanup(context.close)
        page = context.new_page()
        errors, requests = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.on("request", lambda request: requests.append(request.url))
        self.addCleanup(self.assertEqual, requests, [html.as_uri()])
        self.addCleanup(self.assertEqual, errors, [])
        # Observe the real module without adding any test API to the game.
        page.add_init_script("""
            const load = WebAssembly.instantiate;
            WebAssembly.instantiate = async (...args) => {
                const built = await load(...args);
                window.rules = built.instance.exports;
                window.imports = WebAssembly.Module.imports(built.module);
                return built;
            };
        """)
        page.goto(html.as_uri())
        self.wait(page, "() => !!window.rules && rules.round() === 1")
        self.assertEqual(page.evaluate("window.imports"), [])
        return page

    def test_handoff(self):
        p = self.open_game()
        seat = p.locator("#seat")
        self.assertTrue(seat.is_visible(), "no takeover button")
        self.wait(p, "() => rules.goal() >= 0 && rules.x() !== 800")
        seat.click()
        self.assertEqual(p.locator("#pilot").inner_text(), "You’re driving")
        self.assertEqual(p.evaluate("[rules.goal(), rules.keys()]"), [-1, 0])
        stopped = p.evaluate("[rules.x(), rules.y(), rules.tick()]")
        self.wait(p, "t => rules.tick() > t + 40", stopped[2])
        self.assertEqual(p.evaluate("[rules.x(), rules.y()]"), stopped[:2])
        p.keyboard.down("ArrowDown")
        self.wait(p, "y => rules.y() > y", stopped[1])
        seat.click()
        self.assertEqual(p.evaluate("rules.keys()"), 0)
        self.wait(p, "() => rules.goal() >= 0")
        p.keyboard.up("ArrowDown")
        self.assertGreaterEqual(p.evaluate("rules.goal()"), 0)
        p.keyboard.down("d")
        self.assertEqual(p.evaluate("[rules.goal(), rules.keys()]"), [-1, 8])
        p.keyboard.up("d")
        self.assertEqual(p.evaluate("rules.keys()"), 0)
        seat.click()
        self.wait(p, "() => rules.inReach(0) && rules.goal() < 0")
        seat.click()
        p.wait_for_timeout(650)
        self.assertEqual(p.evaluate("rules.score()"), 0, "pending automatic activation survived takeover")
        p.keyboard.press("e")
        self.assertEqual(p.evaluate("rules.score()"), 100)
        p.keyboard.press("m")
        self.assertEqual(p.evaluate("rules.menu()"), 1)
        self.assertTrue(p.locator("#chart").is_visible())
        p.keyboard.press("r")
        self.assertEqual(p.evaluate("rules.score()"), 100)
        p.keyboard.press("m")
        p.keyboard.press("r")
        self.assertEqual(
            p.evaluate("[rules.menu(), rules.score(), rules.x(), rules.y()]"), [0, 0, 800, 480]
        )

    def test_touch(self):
        p = self.open_game(is_mobile=True, has_touch=True, viewport={"width": 390, "height": 844})
        self.assertTrue(p.locator('[aria-label="Move right"]').is_visible(), "no touch steering")
        for w, h in ((844, 390), (375, 700), (390, 844)):
            p.set_viewport_size({"width": w, "height": h})
            self.assertTrue(
                p.evaluate("""() => [...document.querySelectorAll('button')].every(b => {
                const r = b.getBoundingClientRect();
                return !r.width || (r.width >= 44 && r.height >= 44 && r.x >= 0 && r.y >= 0 &&
                    r.right <= innerWidth && r.bottom <= innerHeight);
            })""")
            )
        p.locator("#seat").tap()
        p.locator("#restart").tap()
        p.locator("#map").tap()
        self.assertEqual(p.evaluate("rules.menu()"), 1)
        self.assertTrue(
            p.evaluate("""() => {
            const close = document.getElementById('chart').getBoundingClientRect();
            const area = document.getElementById('stage').getBoundingClientRect();
            return close.top >= area.bottom || close.bottom <= area.top;
        }"""),
            "map dismissal must leave the gate visible",
        )
        p.locator("#map").tap()
        # Hold a real touch on the east arrow. The board transposes in portrait.
        pad = p.locator('[aria-label="Move right"]').bounding_box()
        cdp = p.context.new_cdp_session(p)
        point = {"x": pad["x"] + pad["width"] / 2, "y": pad["y"] + pad["height"] / 2}
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
        self.wait(p, "() => rules.y() > 480")
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        self.assertEqual(p.evaluate("rules.keys()"), 0)
        p.locator("#seat").tap()
        self.wait(p, "() => rules.goal() >= 0")

    def test_map_and_living_courtyard(self):
        p = self.open_game(viewport={"width": 1280, "height": 800})
        self.wait(p, "() => rules.goal() >= 0")
        p.keyboard.press("m")
        self.assertEqual(p.evaluate("[rules.menu(), rules.goal(), rules.keys()]"), [1, -1, 0])

        def capture():
            return p.locator("canvas").evaluate("""c => {
                const ctx = c.getContext('2d');
                return [ctx.getImageData(c.width/2, c.height/2, 1, 1).data.join(), c.toDataURL()];
            }""")

        chart, _ = capture()
        p.locator("#chart").click()
        p.locator("#seat").click()
        center, scene = capture()
        self.assertNotEqual(chart, center, "map must be drawn on the canvas")
        p.wait_for_timeout(350)
        self.assertTrue(scene != capture()[1], "garden should animate even while the courier is idle")
        p.locator("#seat").click()
        self.wait(p, "() => rules.goal() >= 0")

    def test_autopilot_campaign(self):
        p = self.open_game()
        self.assertEqual(p.locator("#pilot").inner_text().lower(), "local autopilot")
        for number, total in enumerate((600, 1800, 3600), start=1):
            self.wait(p, "n => rules.round() === n && rules.open()", number, timeout=45)
            self.assertEqual(p.evaluate("[rules.powered(), rules.score()]"), [7, total])
            self.assertEqual(p.locator("#score").inner_text().replace(",", ""), str(total))
            print("courtyard", number, "gate open at tick", p.evaluate("rules.tick()"), flush=True)
        self.wait(p, "() => rules.round() === 1 && rules.goal() >= 0", timeout=10)
        self.assertEqual(p.evaluate("[rules.powered(), rules.open(), rules.score()]"), [0, 0, 0])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("html", type=Path)
    args, unittest_args = parser.parse_known_args()
    html = args.html.resolve()
    unittest.main(argv=[__file__, *unittest_args], verbosity=2)
