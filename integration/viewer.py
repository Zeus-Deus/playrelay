"""Optional Playwright checks of the station with a transport peer, not a game.

Run python -B -m integration.viewer from the project root in a private desktop.
An optional output directory receives screenshots of a solid JPEG test swatch.
"""

import shutil
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from queue import Queue
from threading import Thread

from playwright.sync_api import sync_playwright

from playrelay.viewer import _Server


class Peer:
    def __init__(self, role, jpeg):
        self.role = role
        self.jpeg = jpeg
        self.calls = []
        self.number = 0
        self.stream = "live"
        self.driver = "agent"

    def alive(self):
        return True

    def call(self, op, **args):
        self.calls.append((time.monotonic(), op, args))
        if op == "observe":
            return {"driver": self.driver, "objective": "Test <b>signal</b>", "ui": {"menu": False}}
        if op == "frame":
            if self.stream == "live":
                self.number += 1
            elif self.stream != "paused":
                error = ConnectionError()
                error.code = self.stream
                raise error
            return {"number": self.number, "jpeg": self.jpeg}
        if op == "takeover":
            self.driver = "human"
            return {"driver": self.driver, "lease": "test-lease"}
        if op == "release":
            self.driver = "agent"
            return {"driver": self.driver}
        if op == "input":
            return {}
        raise AssertionError(op)

    def inputs(self):
        return [args["keys"] for _, op, args in self.calls if op == "input"]


@contextmanager
def station(browser, role, **options):
    errors = []
    context = browser.new_context(**options)
    context.set_default_timeout(3000)
    page = context.new_page()
    page.on("pageerror", lambda e: errors.append(e.name))
    jpeg = page.evaluate("""() => {
      const image = document.createElement('canvas');
      image.width = 800; image.height = 450;
      const ctx = image.getContext('2d');
      ctx.fillStyle = '#294652'; ctx.fillRect(0, 0, image.width, image.height);
      return image.toDataURL('image/jpeg').split(',')[1];
    }""")
    peer = Peer(role, jpeg)
    ready = Queue()
    with _Server(peer, 0) as server:
        thread = Thread(target=server.run, args=(ready.put,), daemon=True)
        thread.start()
        try:
            address = ready.get(timeout=2)
            result = page.goto(address)
            assert result.status == 200, f"Viewer shell returned HTTP {result.status}"
            yield peer, page, address
            assert not errors, errors
        finally:
            context.close()
            server.shutdown()
            thread.join(2)
            assert not thread.is_alive()


def until(page, condition, message):
    start = time.monotonic()
    while not condition():
        assert time.monotonic() - start < 3, message
        page.wait_for_timeout(20)


def layout(page, name):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
    assert page.evaluate("""[...document.querySelectorAll('button')].every(b =>
      !b.offsetWidth || (b.offsetHeight >= 44 && b.offsetWidth >= 44))"""), name
    if len(sys.argv) > 1:
        page.screenshot(path=Path(sys.argv[1]) / (name + ".png"), full_page=True)


def watch(browser):
    with station(browser, "spectator", viewport={"width": 1280, "height": 800}) as (peer, page, url):
        assert "#" not in page.url, "Invitation still in address bar"
        assert page.title() == "PlayRelay"
        until(page, lambda: peer.number >= 3, "No continuous frame stream")
        assert page.evaluate("document.querySelector('img')?.naturalWidth") == 800
        assert page.get_by_text("Spectator", exact=True).is_visible()
        assert page.get_by_text("Live", exact=True).is_visible()
        assert page.get_by_text("Test <b>signal</b>", exact=True).is_visible()
        assert not page.get_by_role("button", name="Take control").count()
        assert not page.evaluate("localStorage.length + sessionStorage.length")
        assert not page.context.cookies()
        assert not page.evaluate("'post' in window || 'release' in window"), "Global control API"
        layout(page, "watch")
        page.get_by_role("button", name="Enter fullscreen").click()
        until(page, lambda: page.evaluate("!!document.fullscreenElement"), "No fullscreen")
        page.get_by_role("button", name="Exit fullscreen").click()
        page.keyboard.press("w")
        other = page.context.new_page()
        other.goto(url)
        until(other, lambda: "new link" in other.locator("body").inner_text(), "Invite replay")
        assert all(op in ("observe", "frame") for _, op, _ in peer.calls)


def drive(peer, page):
    until(page, lambda: page.get_by_text("Live", exact=True).is_visible(), "No live frame")
    take = page.get_by_role("button", name="Take control")
    assert take.is_visible(), "No takeover button"
    before = len(peer.inputs())
    page.keyboard.press("w")
    assert len(peer.inputs()) == before and peer.driver == "agent"
    take.click()
    back = page.get_by_role("button", name="Hand back")
    until(page, back.is_visible, "Control not granted")
    return back


def keyboard(browser):
    with station(browser, "human", viewport={"width": 1440, "height": 900}) as (peer, page, _):
        back = drive(peer, page)
        layout(page, "drive")
        page.keyboard.down("w")
        until(page, lambda: peer.inputs().count(["up"]) >= 4, "Missing input refresh")
        held = [t for t, op, args in peer.calls if op == "input" and args["keys"]]
        gaps = [b - a for a, b in zip(held, held[1:], strict=False)]
        print("Longest observed held refresh (ms):", round(max(gaps) * 1000))
        assert max(gaps) <= 0.150
        page.keyboard.down("ArrowRight")
        until(page, lambda: set(peer.inputs()[-1]) == {"up", "right"}, "Diagonal lost")
        page.evaluate("window.dispatchEvent(new Event('blur'))")
        until(page, lambda: not peer.inputs()[-1], "Focus loss did not clear")
        page.keyboard.up("w")
        page.keyboard.up("ArrowRight")
        for key, action in zip(
            "asdemr", ("left", "down", "right", "interact", "menu", "restart"), strict=True
        ):
            page.keyboard.press(key)
            until(page, lambda action=action: [action] in peer.inputs() and not peer.inputs()[-1], action)
        back.click()
        until(page, lambda: peer.driver == "agent", "Release missing")
        before = len(peer.inputs())
        page.keyboard.press("e")
        drive(peer, page)
        assert ["interact"] not in peer.inputs()[before:]
        page.keyboard.down("w")
        until(page, lambda: ["up"] in peer.inputs()[before:], "Fresh lease not used")
        page.goto("about:blank")
        until(page, lambda: peer.driver == "agent", "No release on page exit")
        assert all(
            args["lease"] == "test-lease" for _, op, args in peer.calls if op in ("input", "release")
        )


def touch(browser):
    with station(
        browser, "human", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    ) as (peer, page, _):
        drive(peer, page)
        layout(page, "touch")
        for action in ("left", "right", "up", "down", "interact", "menu", "restart"):
            button = page.get_by_role("button", name=action.capitalize(), exact=True)
            assert button.is_visible(), action
            button.tap()
            until(page, lambda action=action: [action] in peer.inputs() and not peer.inputs()[-1], action)
        page.set_viewport_size({"width": 375, "height": 700})
        layout(page, "small")
        page.set_viewport_size({"width": 844, "height": 390})
        layout(page, "landscape")
        assert page.evaluate("document.documentElement.scrollHeight <= innerHeight"), "Landscape"


def reconnect(browser):
    with station(browser, "human") as (peer, page, _):
        drive(peer, page)
        page.keyboard.down("a")
        until(page, lambda: ["left"] in peer.inputs(), "Movement not started")
        peer.stream = "offline"
        take = page.get_by_role("button", name="Take control")
        until(page, lambda: page.get_by_text("Offline", exact=True).is_visible(), "No offline status")
        until(page, lambda: peer.driver == "agent", "Moving without a stream")
        assert take.is_disabled()
        page.keyboard.up("a")
        peer.stream = "not_ready"
        until(page, lambda: page.get_by_text("Waiting", exact=True).is_visible(), "No waiting state")
        assert take.is_disabled()
        peer.stream = "live"
        until(page, take.is_enabled, "Stream did not recover")
        assert sum(op == "takeover" for _, op, _ in peer.calls) == 1, "Automatic takeover"
        peer.stream = "paused"
        until(page, lambda: page.get_by_text("Waiting", exact=True).is_visible(), "Old frame marked live")
        assert take.is_disabled()
        peer.stream = "live"
        until(page, take.is_enabled, "Frozen frame did not recover")


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"), headless=True)
        try:
            watch(browser)
            print("Spectator / fullscreen / single page: OK")
            keyboard(browser)
            print("Human / refresh / blur / handoff / exit: OK")
            touch(browser)
            print("Touch / small / landscape: OK")
            reconnect(browser)
            print("Stream loss / waiting / reconnect / freeze: OK")
        finally:
            browser.close()
