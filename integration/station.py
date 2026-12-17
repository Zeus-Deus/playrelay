"""Headless Chromium → station → broker → disposable wire adapter, not an engine."""

import base64
import io
import json
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event

from PIL import Image
from playwright.sync_api import sync_playwright

from integration.viewer import layout, until
from playrelay.wire import decode, encode, result


@contextmanager
def command(*args):
    with subprocess.Popen([sys.executable, "-B", "-m", "playrelay", *args], stdout=subprocess.PIPE) as proc:
        try:
            assert select.select([proc.stdout], [], [], 5)[0], "startup timed out"
            line = proc.stdout.readline().decode().strip()
            assert line, "startup failed"
            yield line
        finally:
            proc.send_signal(signal.SIGINT)
            try:
                assert proc.wait(8) in (0, 130), "unclean exit"
            finally:
                if proc.poll() is None:
                    proc.kill()


@contextmanager
def preview(browser, role="human", **options):
    with tempfile.TemporaryDirectory() as home:
        session = Path(home) / "session"
        with command("broker", session) as ready, command("view", session / f"{role}.json") as invitation:
            assert json.loads(ready)["ready"]
            errors = []
            page = browser.new_page(**options)
            page.set_default_timeout(4000)
            page.on("pageerror", lambda e: errors.append(e.name))
            try:
                page.goto(invitation)
                yield page, json.loads((session / "adapter.json").read_bytes())
                assert not errors, errors
                assert "#" not in page.url and not page.context.cookies()
                assert not page.evaluate("localStorage.length + sessionStorage.length")
            finally:
                page.close()


@contextmanager
def attach(ticket, number, caps=("frame", "takeover")):
    image = io.BytesIO()
    Image.new("RGB", (640, 360), "#285960").save(image, format="JPEG")
    jpeg = base64.b64encode(image.getvalue()).decode()
    calls = []
    stop = Event()

    def serve(sock, stream):
        nonlocal number
        driver = "agent"
        while not stop.is_set():
            number += 1
            sock.sendall(encode({"v": 1, "frame": {"number": number, "jpeg": jpeg}}))
            end = time.monotonic() + 0.06
            while select.select([sock], [], [], max(0, end - time.monotonic()))[0]:
                request = decode(stream.readline())
                op, args = request["op"], request["args"]
                calls.append((op, args))
                if op == "describe":
                    answer = {"capabilities": list(caps)}
                elif op == "observe":
                    answer = {"driver": driver, "objective": "Explore", "ui": {"menu": False}}
                elif op == "audio":
                    pcm = struct.pack("<hh", 6000, 2000) * 24 + struct.pack("<hh", -6000, -2000) * 24
                    answer = dict(
                        number=args["after"] + 1,
                        rate=48000,
                        channels=2,
                        pcm=base64.b64encode(pcm * 50).decode(),
                    )
                elif op == "takeover":
                    driver = "human"
                    answer = {"lease": "test-lease"}
                else:
                    assert op in ("input", "release") and args["lease"] == "test-lease"
                    if op == "release":
                        driver = "agent"
                    answer = {}
                sock.sendall(encode({"v": 1, "id": request["id"], "result": answer}))

    with socket.create_connection(("127.0.0.1", ticket["port"]), timeout=3) as sock:
        with sock.makefile("rb", buffering=0) as stream, ThreadPoolExecutor(1) as pool:
            sock.sendall(encode({"v": 1, "token": ticket["token"], "op": "attach", "args": {}}))
            result(decode(stream.readline()))
            task = pool.submit(serve, sock, stream)
            try:
                yield calls
            finally:
                stop.set()
                task.result(timeout=3)


def live(page):
    return page.locator("#signal").inner_text() == "Live"


def reattach(browser):
    with preview(browser) as (page, ticket):
        url = page.url
        until(page, lambda: page.locator("#signal").inner_text() == "Offline", "missing standby")
        for start in (100000, 50000, 1):
            with attach(ticket, start) as calls:
                until(page, lambda: live(page), "new frame counter did not replace the old stream")
                assert not any(op in ("input", "takeover") for op, _ in calls)
                assert page.url == url and not page.locator("#handoff").is_disabled()
                page.get_by_role("button", name="Take control").click()
                page.get_by_role("button", name="Hand back").wait_for()
                page.keyboard.down("w")
                until(page, lambda: any(a.get("keys") == ["up"] for _, a in calls), "no input")
                assert not page.locator("#look").is_visible() and not page.locator("#audio").is_visible()
                assert not any(a.keys() & {"dx", "dy", "aux"} for _, a in calls)
            until(page, lambda: not live(page), "lost game still marked live")
            page.keyboard.up("w")
            assert page.locator("#handoff").is_disabled()
            assert not page.locator("#stage img").is_visible()
        print("Three attaches, one authenticated page, no stale control: OK")


def controls(browser, touch=False):
    options = dict(is_mobile=True, has_touch=True, viewport=dict(width=390, height=844)) if touch else {}
    caps = ("frame", "takeover", "first_person", "audio")
    with preview(browser, **options) as (page, ticket), attach(ticket, 1, caps) as calls:
        until(page, lambda: live(page), "missing first-person stream")
        page.get_by_role("button", name="Enable audio").click()
        until(page, lambda: any(op == "audio" for op, _ in calls), "missing human audio")
        page.locator("#handoff").click()
        page.get_by_role("button", name="Hand back").wait_for()

        def inputs():
            return [a for op, a in calls if op == "input"]

        if touch:
            assert page.get_by_role("button", name="Jump").is_visible(), "missing touch jump"
            for i, key in enumerate(("Crouch", "Jump", "Sprint", "Primary", "Secondary")):
                page.get_by_role("button", name=key).tap()
                until(page, lambda i=i: any(a.get("aux") == 1 << i for a in inputs()), key)
            cdp = page.context.new_cdp_session(page)
            rect = page.locator("#stage").bounding_box()
            x, y = rect["x"] + 80, rect["y"] + 60
            for kind, points in [
                ("touchStart", [dict(x=x, y=y)]),
                ("touchMove", [dict(x=x + 45, y=y - 22)]),
                ("touchEnd", []),
            ]:
                cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})
            until(page, lambda: any(a.get("dx", 0) > 0 and a.get("dy", 0) < 0 for a in inputs()), "no drag")
            up = page.get_by_role("button", name="Up").bounding_box()
            finger = dict(id=1, x=up["x"] + 20, y=up["y"] + 20)
            cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [finger]})
            for kind, delta in [("touchStart", 0), ("touchMove", 36)]:
                points = [finger, dict(id=2, x=x + delta, y=y)]
                cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})
            until(page, lambda: any(a["keys"] == ["up"] and a.get("dx") for a in inputs()), "move + look")
            cdp.send("Input.dispatchTouchEvent", {"type": "touchCancel", "touchPoints": []})
            until(page, lambda: not inputs()[-1]["keys"], "stuck tap")
            for width, height in ((390, 844), (375, 700), (320, 640), (844, 390), (568, 320)):
                page.set_viewport_size(dict(width=width, height=height))
                layout(page, f"station-{width}")
                assert page.evaluate("document.documentElement.scrollHeight <= innerHeight"), "pad overflow"
        else:
            layout(page, "station-desktop")
            page.locator("#stage").click()
            until(page, lambda: page.evaluate("!!document.pointerLockElement"), "no pointer lock")
            page.mouse.move(110, 150)
            until(page, lambda: any(a.get("dx") or a.get("dy") for a in inputs()), "no relative motion")
            for key in ("c", "Space", "Shift"):
                page.keyboard.down(key)
            page.mouse.down()
            page.mouse.down(button="right")
            until(page, lambda: any(a.get("aux") == 31 for a in inputs()), "incomplete aux mask")
            assert not inputs()[-1]["dx"] and not inputs()[-1]["dy"], "relative input replayed"
            page.evaluate("document.exitPointerLock()")
            until(page, lambda: inputs()[-1].get("aux") == 0, "lock loss left buttons down")
            page.mouse.up(button="right")
            page.mouse.up()
            for key in ("c", "Space", "Shift"):
                page.keyboard.up(key)
        page.locator("#handoff").click()
        until(page, lambda: any(op == "release" for op, _ in calls), "no release")
        assert sum(op == "audio" for op, _ in calls) >= 2, "audio starved by controls"
        print("Touch" if touch else "Pointer lock", "/ first-person input with audio: OK")


def sound(browser):
    with preview(browser, role="spectator") as (page, ticket):
        with attach(ticket, 1, ("frame", "takeover", "audio")) as calls:
            until(page, lambda: live(page), "missing spectator stream")
            button = page.locator("#audio")
            assert button.is_visible(), "advertised mix is missing"
            assert not page.locator("#handoff").is_visible()
            # Tap the real Web Audio graph, keeping its output routed to the destination.
            page.evaluate("""() => {
              const connect = AudioNode.prototype.connect;
              window.peak = 0;
              AudioNode.prototype.connect = function(target, ...args) {
                if (target === this.context.destination && !window.probe) {
                  const probe = window.probe = this.context.createAnalyser();
                  connect.call(this, probe);
                  const samples = new Float32Array(probe.fftSize);
                  const timer = setInterval(() => {
                    probe.getFloatTimeDomainData(samples);
                    window.peak = Math.max(window.peak, ...samples);
                    if (window.peak > .01 || probe.context.state === 'closed') clearInterval(timer);
                  }, 10);
                }
                return connect.call(this, target, ...args);
              };
              document.querySelector('#audio').click();
            }""")
            page.wait_for_timeout(150)
            assert not any(op == "audio" for op, _ in calls), "untrusted click started audio"
            button.click()
            until(page, lambda: page.evaluate("window.peak > .01"), "browser rendered no audio")
            until(page, lambda: sum(op == "audio" for op, _ in calls) >= 3, "audio stopped")
            cursors = [args["after"] for op, args in calls if op == "audio"]
            assert cursors == list(range(len(cursors)))
            assert page.evaluate("probe.context.state === 'running'")
            button.click()
            until(page, lambda: page.evaluate("probe.context.state === 'closed'"), "mute left graph alive")
            before = len(calls)
            page.wait_for_timeout(200)
            assert not any(op == "audio" for op, _ in calls[before:])
            page.evaluate("window.probe = null; window.peak = 0")
            button.click()
            until(page, lambda: page.evaluate("window.peak > .01"), "no audio on second gesture")
        until(page, lambda: not live(page), "lost game")
        until(page, lambda: page.evaluate("probe.context.state === 'closed'"), "audio survived disconnect")
        with attach(ticket, 100, ("frame",)) as silent:
            until(page, lambda: live(page), "silent attach")
            assert not button.is_visible()
            assert not any(op == "audio" for op, _ in silent)
        print("Spectator / trusted gesture / nonzero Web Audio / mute / reset: OK")


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=shutil.which("google-chrome") or shutil.which("chromium"),
            headless=True,
            chromium_sandbox=True,
        )
        try:
            reattach(browser)
            controls(browser)
            controls(browser, touch=True)
            sound(browser)
        finally:
            browser.close()
