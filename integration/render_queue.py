"""Exercise queued renders with two separate Night Shift games on a private display."""

import argparse
import json
import os
import selectors
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from integration.seat import require
from playrelay.client import Client

CLI = [sys.executable, "-EBs", "-m", "playrelay"]


def line(stream, timeout=30):
    with selectors.DefaultSelector() as selector:
        selector.register(stream, selectors.EVENT_READ)
        require(selector.select(timeout), "missing launcher response")
    raw = stream.readline()
    require(raw, "launcher exited without readiness")
    return json.loads(raw)


@contextmanager
def start(env, game, runtime, *extra):
    with subprocess.Popen(
        [*CLI, "run", game, "--runtime", runtime, "--gpu-slots", "1", *extra],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    ) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                raise


def exercise(root, runtime):
    # Use a private queue, not the user's running render jobs.
    env = dict(os.environ, PLAYRELAY_GPU_DIR=str(root))
    games = [root / name for name in ("one", "two", "headless")]
    for game in games:
        shutil.copytree(Path(__file__).resolve().parents[1] / "tests/fixtures/godot", game)
        subprocess.check_output([*CLI, "init", game], env=env)
    with start(env, games[0], runtime, "--window") as first:
        state = line(first.stdout)
        player = Client(state["player_ticket"])
        before = player.call("observe")
        player.call("act", action="approach", target="gate", lease=before["lease"])
        with start(env, games[1], runtime, "--window", "--check") as second:
            notice = line(second.stderr)
            require(notice["reason"] == "slots" and notice["position"] == 1, "not queued")
            with start(env, games[2], runtime, "--check") as headless:
                require(line(headless.stdout)["ticks"] > 0 and not headless.wait(15), "headless blocked")
            require(second.poll() is None, "queue abandoned")
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                view = player.call("observe")
                if any(e["id"] == "gate" and e["in_range"] for e in view["entities"]):
                    break
                time.sleep(0.1)
            require(
                view["self"] != before["self"] and view["lease"] == before["lease"], "lost motion or seat"
            )
            player.call("act", action="interact", target="gate", lease=view["lease"])
            require(player.call("observe")["objective"] == "Open", "game did not open gate")
            first.terminate()
            require(first.wait(20) == 0, "first launcher shutdown failed")
            receipt = line(second.stdout)
            require(receipt["ready"] and receipt["media"]["frame"]["number"] > 0, "no new render")
            require(second.wait(20) == 0, "queued launcher shutdown failed")
    final = json.loads(subprocess.check_output([*CLI, "gpu", "--status"], env=env))
    require(final["waiting"] == final["running"] == 0, "reservations leaked")
    print({"queue": notice, "first": "Open", "second": receipt["media"], "final": final})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    with tempfile.TemporaryDirectory() as private:
        exercise(Path(private), parser.parse_args().runtime.resolve())
