"""Open the printed link in a browser on another of your Tailscale devices.

Needs a second Linux computer on the same tailnet and account, reachable by SSH alias,
with uv and Chromium. SSH only starts that browser. The game is reached over the tailnet.
"""

import json
import shlex
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from urllib.parse import urlsplit

from integration.host import ROOT, Game, arguments
from integration.seat import require

# Commands arrive on stdin so that the invitation never appears in a process list.
BROWSER = r"""
import json, shutil, sys, time, urllib.error, urllib.request
from playwright.sync_api import sync_playwright

frames = []
pages = []

def show(page):
    page.on("response", lambda r: r.url.endswith("/frame") and r.status == 200 and frames.append(time.monotonic()))
    page.get_by_text("Live", exact=True).wait_for(timeout=30000)
    page.wait_for_function("document.querySelector('#stage img').naturalWidth > 0")

def refused(url, **headers):
    base = url.split("#")[0]
    request = urllib.request.Request(base + "open", b"{}", {
        "Origin": base.rstrip("/"), "Content-Type": "application/json", **headers})
    try:
        return urllib.request.urlopen(request, timeout=10).status
    except urllib.error.HTTPError as error:
        return error.code

with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=shutil.which("chromium"), headless=True)
    for line in sys.stdin:
        ask = json.loads(line)
        do, reply = ask["do"], {}
        if do == "refuse":
            reply["status"] = refused(ask["url"], Authorization="Bearer wrong")
        elif do == "open":
            page = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
            pages.append(page)
            page.goto(ask["url"])
            show(page)
        elif do == "reload":
            pages[-1].reload()
            show(pages[-1])
        elif do == "rate":
            start, first = time.monotonic(), len(frames)
            pages[-1].wait_for_timeout(3000)
            reply["fps"] = round((len(frames) - first) / (time.monotonic() - start), 1)
        elif do == "take":
            pages[-1].get_by_role("button", name="Take control", exact=True).click()
            pages[-1].get_by_role("button", name="Hand back", exact=True).wait_for()
        elif do == "hold":
            pages[-1].keyboard.down(ask["key"])
        elif do == "lift":
            pages[-1].keyboard.up(ask["key"])
        elif do == "live":
            show(pages[-1])
            reply["title"] = pages[-1].title()
        elif do == "message":
            page = pages[ask["page"]]
            page.get_by_text("Closed", exact=True).wait_for(timeout=10000)
            reply["message"] = page.locator("#message").inner_text()
        print(json.dumps(reply), flush=True)
"""


@contextmanager
def remote_browser(host):
    command = shlex.join(
        ["uv", "run", "-q", "--no-project", "--with", "playwright", "python", "-c", BROWSER]
    )
    with subprocess.Popen(
        [
            "ssh",
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            host,
            f"bash -lc {shlex.quote(command)}",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as process:

        def ask(do, **args):
            process.stdin.write(json.dumps({"do": do, **args}) + "\n")
            process.stdin.flush()
            line = process.stdout.readline()
            require(line, f"remote browser stopped during {do}")
            return json.loads(line)

        try:
            yield ask, process
        finally:
            process.kill()


@contextmanager
def view(ticket):
    with subprocess.Popen(
        [sys.executable, "-B", "-m", "playrelay", "view", ticket],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            yield process, process.stdout.readline().strip()
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                process.wait(10)


def mapped(port):
    report = subprocess.run(
        ["tailscale", "serve", "status", "--json"], capture_output=True, text=True, check=True
    )
    return f":{port}" in report.stdout


def listed():
    report = subprocess.run(
        [sys.executable, "-B", "-m", "playrelay", "links"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    require("#" not in report.stdout, "listing disclosed an invitation")
    return [link["address"] for link in json.loads(report.stdout)["links"]]


def survive_freeze(game, player, ask):
    """Hold a key from the other device while the whole game stops, as on a crowded GPU."""
    ask("take")
    ask("hold", key="s")
    time.sleep(0.5)
    game.game.send_signal(signal.SIGSTOP)
    time.sleep(15)
    game.game.send_signal(signal.SIGCONT)
    ask("lift", key="s")
    title = ask("live")["title"]
    time.sleep(6)
    before = player.call("observe")
    time.sleep(1)
    after = player.call("observe")
    require(after["tick"] > before["tick"], "game did not resume")
    require(after["self"] == before["self"] and after["driver"] == "agent", "old input or turn survived")
    return title


def travel(player, ask, key="s"):
    before = player.call("observe")["self"]
    ask("hold", key=key)
    time.sleep(1)
    moving = player.call("observe")
    require(moving["driver"] == "human" and moving["self"] != before, "no movement from the remote key")


def check(game, host):
    player = game.client()
    ticket = game.session / "human.json"
    with (
        remote_browser(host) as (ask, browser),
        view(ticket) as (station, link),
        view(game.session / "spectator.json") as (watcher, second),
    ):
        address = urlsplit(link)
        require(address.scheme == "https" and address.hostname.endswith(".ts.net"), "no tailnet link")
        base = link.split("#")[0]
        require(address.path.startswith("/playrelay/") and address.path != "/playrelay/", "unnamed link")
        require(
            {base, second.split("#")[0]} <= set(listed()) and base != second.split("#")[0], "not listed"
        )
        require(ask("refuse", url=link)["status"] == 403, "wrong invitation accepted")
        ask("open", url=link)
        rate = ask("rate")["fps"]
        require(rate > 1, "no continuous picture")
        ask("take")
        travel(player, ask)
        ask("lift", key="s")

        ask("reload")
        require(player.call("observe")["driver"] == "agent", "reload kept the old seat")
        ask("open", url=link)
        closed = ask("message", page=0)["message"]
        require("Reload" in closed, "replaced page does not explain itself")

        title = survive_freeze(game, player, ask)
        require(address.path.split("/")[2] in title, "page does not name its game")

        ask("take")
        travel(player, ask, "w")
        browser.kill()  # The key is still down.
        time.sleep(6)
        stopped = player.call("observe")
        time.sleep(1)
        require(player.call("observe")["self"] == stopped["self"], "stuck key after the device vanished")
        require(stopped["driver"] == "agent", "seat not returned")

        require(mapped(address.port), "mapping missing while the station runs")
        station.kill()
        station.wait()
        deadline = time.monotonic() + 5
        while mapped(address.port):
            require(time.monotonic() < deadline, "mapping outlived a killed station")
            time.sleep(0.1)
        # Ending the session must close every link it had, with nobody there to do it.
        require(second.split("#")[0] in listed(), "second link closed early")
        game.broker.terminate()
        require(watcher.wait(10) == 0, "viewer outlived its session")
        require(not mapped(urlsplit(second).port), "link outlived its session")
    return {"fps": rate, "driver": stopped["driver"], "froze_s": 15, "path": address.path}


if __name__ == "__main__":
    parser = arguments(__doc__)
    parser.add_argument("--device", required=True, help="SSH alias of the other computer")
    args = parser.parse_args()
    require(args.render and not args.course, "use Signal Garden with --render")
    with Game(args, lab=False) as game:
        print(json.dumps(check(game, args.device)))
