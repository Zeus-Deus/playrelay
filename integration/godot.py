"""Run the live seat scenario on the sunny harbor sample (Godot 4.8)."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from integration.seat import exercise, refused, require
from playrelay.client import Client, RelayError

ROOT = Path(__file__).resolve().parents[1]


class Harbor:
    def __init__(self, directory):
        self.session = directory / "session"

    def client(self, role="player"):
        return Client(self.session / f"{role}.json")

    def connect(self, process):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and process.poll() is None:
            try:
                self.info = self.client().call("describe")
                return
            except RelayError as exc:
                if exc.code != "no_game":
                    raise
                time.sleep(0.05)
        raise AssertionError("Godot did not attach")


def delivery(game):
    player, human = game.client(), game.client("human")
    inspect = game.client("inspector")
    before = player.call("observe")
    old = human.call("takeover")["lease"]
    lease = human.call("takeover")["lease"]
    refused("stale_lease", human, "input", lease=old, keys=["right"])
    human.call("input", lease=lease, keys=["right"])
    time.sleep(0.35)
    human.call("release", lease=lease)
    docked = player.call("observe")
    require(before["self"]["x"] < docked["self"]["x"] < 900, "closed gate failed to block hull")
    opened = player.call("act", action="interact", target="gate", lease=docked["lease"])
    view = player.call("observe")
    require(view["objective"] == "Open" and view["score"] > 0, "no delivery")
    require(not inspect.call("inspect")["gate_blocking"], "gate collider still active")
    require(
        any(e["kind"] == "opened" for e in player.call("events", after=docked["seq"])["events"]),
        "missing gate event",
    )
    require(opened["seq"] == view["seq"], "wrong interaction cursor")
    refused("already_open", player, "act", action="interact", target="gate", lease=docked["lease"])
    lease = human.call("takeover")["lease"]
    human.call("input", lease=lease, keys=["right"])
    time.sleep(0.35)
    human.call("input", lease=lease, keys=[])
    require(player.call("observe")["self"]["x"] > 930, "boat could not pass open gate")
    human.call("input", lease=lease, keys=["restart"])
    human.call("input", lease=lease, keys=["menu"])
    human.call("release", lease=lease)
    chart = player.call("observe")
    require(chart["ui"]["menu"] and chart["score"] == 0, "restart or chart failed")
    refused("menu_open", player, "act", action="approach", target="gate", lease=chart["lease"])
    lease = human.call("takeover")["lease"]
    human.call("input", lease=lease, keys=["menu"])
    human.call("release", lease=lease)
    start = player.call("observe")
    require(start["self"]["x"] < 200 and inspect.call("inspect")["gate_blocking"], "restart failed")
    require(inspect.call("inspect")["submerged"]["id"] == "hidden", "missing private marker")
    require("hidden" not in json.dumps([start, player.call("events", after=0)]), "private marker leaked")
    refused("out_of_range", player, "act", action="interact", target="gate", lease=start["lease"])
    player.call("act", action="approach", target="gate", lease=start["lease"])
    player.call("cancel", lease=start["lease"])
    require(not player.call("observe")["goal"] and not inspect.call("inspect")["velocity"], "cancel failed")
    player.call("act", action="approach", target="gate", lease=start["lease"])
    require(inspect.call("inspect")["velocity"] > 0, "must disconnect while underway")
    return {"objective": view["objective"], "score": view["score"]}


def run(binary, directory):
    source = ROOT / "adapters" / "godot"
    require((source / "project.godot").is_file(), "missing playable Godot project")
    project = shutil.copytree(source, directory / "game", ignore=shutil.ignore_patterns(".godot", "*.uid"))
    version = subprocess.check_output([binary, "--headless", "--version"], text=True, timeout=10).strip()
    require(version.startswith("4.8.stable."), f"expected Godot 4.8 stable, got {version}")
    game = Harbor(directory)
    broker_cmd = [sys.executable, "-B", "-m", "playrelay", "broker", str(game.session)]
    command = [
        binary,
        "--headless",
        "--path",
        str(project),
        "--script",
        "res://tests/run.gd",
        "--",
        "--playrelay",
        str(game.session / "adapter.json"),
    ]
    with tempfile.TemporaryFile() as log:
        engine = None
        broker = subprocess.Popen(broker_cmd, cwd=ROOT, stdout=subprocess.PIPE)
        try:
            require(json.loads(broker.stdout.readline())["ready"], "broker failed to start")
            env = dict(
                os.environ,
                HOME=str(directory),
                XDG_DATA_HOME=str(directory / "data"),
                XDG_CACHE_HOME=str(directory / "cache"),
                XDG_CONFIG_HOME=str(directory / "config"),
            )
            engine = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT)
            game.connect(engine)
            require(game.info["engine"] == f"Godot {version}", "version mismatch")
            require("frame" not in game.info["capabilities"], "headless frame advertised")
            refused("not_ready", game.client("spectator"), "frame")
            result = exercise(game)
            result["delivery"] = delivery(game)
        finally:
            broker.stdout.close()
            broker.terminate()
            for process in (broker, engine):
                if process is not None:
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
            log.seek(0)
            output = log.read().decode(errors="replace")
            if "ERROR:" in output or (engine and engine.returncode):
                print(output, file=sys.stderr)
        exits = {"game": engine.returncode, "broker": broker.returncode}
        require(not any(exits.values()) and "ERROR:" not in output, f"unclean shutdown: {exits}")
        require("Stopped on unload" in output, "disconnect check did not run")
        return {**result, "unload": "stopped", "exits": exits}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, help="Godot 4.8 executable")
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(run(parser.parse_args().binary, Path(work))))
