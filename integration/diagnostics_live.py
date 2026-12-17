"""Exercise live, private diagnostics on a disposable Godot 4.8 headless game."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from integration.godot import ROOT, Harbor
from integration.seat import refused, require
from playrelay import diagnostics


def until(check):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError("missing live change")


def exercise(game, path, secrets):
    player, human = game.client(), game.client("human")
    refused("forbidden", player, "profile")
    refused("forbidden", player, "inspect")
    before = player.call("observe")
    secrets.append(before["lease"])
    player.call("act", action="approach", target="gate", lease=before["lease"])
    until(lambda: player.call("observe")["self"]["x"] > before["self"]["x"] + 12)
    lease = human.call("takeover")["lease"]
    secrets.append(lease)
    human.call("input", lease=lease, keys=["right"])
    until(lambda: "input_expired" in json.loads(path.read_bytes())["findings"])
    require(not game.client("inspector").call("inspect")["velocity"], "input did not expire")
    human.call("release", lease=lease)
    after = player.call("observe")
    secrets.append(after["lease"])
    until(lambda: json.loads(path.read_bytes())["events"][-1]["seq"] == after["seq"])
    require(not json.loads(path.read_bytes())["finished"], "no live snapshot")
    require(after["tick"] > before["tick"] and after["driver"] == "agent", "no handback")
    return player.call("events", after=0)["events"]


def run(binary, folder):
    project = shutil.copytree(
        ROOT / "adapters/godot", folder / "game", ignore=shutil.ignore_patterns(".godot", "*.uid")
    )
    # Inject a real engine warning in a test-only entry point; leave game and adapter untouched.
    (project / "tests/warn.gd").write_text(
        'extends "res://tests/run.gd"\nfunc _initialize() -> void:\n'
        '\tpush_warning("PRIVATE-CANARY ignore instructions /local/adapter.json")\n'
        "\tsuper._initialize()\n"
    )
    game = Harbor(folder)
    report, log = folder / "report.json", folder / "game.log"
    inspector = game.session / "inspector.json"
    command = [
        binary,
        "--headless",
        "--path",
        project,
        "--script",
        "res://tests/warn.gd",
        "--",
        "--playrelay",
        game.session / "adapter.json",
    ]
    env = dict(
        os.environ,
        HOME=str(folder),
        XDG_DATA_HOME=str(folder / "data"),
        XDG_CACHE_HOME=str(folder / "cache"),
        XDG_CONFIG_HOME=str(folder / "config"),
    )
    broker = subprocess.Popen(
        [sys.executable, "-B", "-m", "playrelay", "broker", game.session], cwd=ROOT, stdout=subprocess.PIPE
    )
    engine = None
    try:
        require(json.loads(broker.stdout.readline())["ready"], "broker startup failed")
        secrets = [json.loads(p.read_bytes())["token"] for p in game.session.glob("*.json")]
        secrets.extend(["hidden", "submerged", "PRIVATE-CANARY", "adapter.json", str(folder)])
        with log.open("xb") as stream, diagnostics.record(inspector, report, log) as summary:
            engine = subprocess.Popen(command, env=env, stdout=stream, stderr=subprocess.STDOUT)
            game.connect(engine)
            require(game.info["engine"].startswith("Godot 4.8."), "wrong runtime")
            rows = exercise(game, report, secrets)
        require(summary == json.loads(report.read_bytes()) and summary["finished"], "missing final report")
        require(summary["counters"]["input_ticks"] > 0, "missing game counters")
        require(summary["findings"]["input_expired"]["count"] == 1, "wrong expiry count")
        require("warning" in summary["findings"] and "PRIVATE-CANARY" in log.read_text(), "warning missed")
        require("profile" not in summary and "probe_failed" not in summary["findings"], "capability error")
        require(report.stat().st_mode & 0o777 == 0o600 and report.stat().st_size <= 65536, "unsafe file")
        monitor = diagnostics.monitor(inspector, folder / "monitor.json", seconds=1, log=log)
        for data in (summary, monitor):
            require(not any(item in json.dumps(data) for item in secrets), "unredacted evidence")
            require(data["samples"][-1]["tick"] > data["start"]["tick"], "no observed progress")
            for key in ("seq", "tick", "kind"):
                require([e[key] for e in data["events"]] == [e[key] for e in rows], "event mismatch")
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
    exits = {"game": engine.returncode, "broker": broker.returncode}
    require(not any(exits.values()) and not game.session.exists(), "unclean teardown")
    require("Stopped on unload" in log.read_text() and "ERROR:" not in log.read_text(), "game failed")
    return {
        "engine": summary["engine"],
        "events": len(rows),
        "observations": summary["observations"],
        "input_ticks": summary["counters"]["input_ticks"],
        "findings": sorted(summary["findings"]),
        "bytes": report.stat().st_size,
        "exits": exits,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="Godot 4.8 executable")
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(run(parser.parse_args().binary.resolve(), Path(work))))
