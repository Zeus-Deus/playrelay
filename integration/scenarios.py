"""Run the same CLI regression on fresh headless Sunpost and/or Switchyard Courier."""

import argparse
import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from integration.bevy import Courier
from integration.godot import ROOT, Harbor
from integration.seat import require

CLI = [sys.executable, "-B", "-m", "playrelay", "test"]
DISCOVER = {
    "op": "discover",
    "actions": ["approach", "interact"],
    "visible": ["gate"],
    "absent": ["hidden"],
}
ROUTE = {"op": "approach", "target": "gate"}
OPEN = {"op": "interact", "target": "gate", "field": "objective", "equals": "Open"}


def exercise(game, work):
    player = game.client()
    ticket = game.session / "player.json"
    case = work / "case.json"
    baseline = work / "passing.json"
    reports = {}

    def check(name, steps, *flags, error=None):
        case.write_text(json.dumps({"version": 1, "steps": steps}))
        cmd = [*CLI, ticket, case, *flags]
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=30)
        require(result.returncode == int(error is not None), f"{name}: unexpected exit {result.returncode}")
        require(not result.stderr, f"{name}: unexpected stderr")
        report = json.loads(result.stdout)
        require(report["ok"] is (error is None) and report.get("error") == error, f"{name}: wrong verdict")
        require(b"hidden" not in result.stdout and b"lease" not in result.stdout, "report leaked context")
        reports[name] = report
        return report

    before = player.call("observe")
    sample = [DISCOVER, {"op": "sample", "field": "objective"}]
    first = check("before", sample, "--out", baseline)
    require(first == json.loads(baseline.read_text()), "artifact mismatch")
    check("repeat", sample, "--baseline", baseline)
    check("too_far", [OPEN], error="out_of_range")
    require(player.call("observe")["self"] == before["self"], "failed precondition moved the player")
    check(
        "headless",
        [{"op": "media", "duration_ms": 300}],
        "--spectator",
        game.session / "spectator.json",
        error="insufficient_frames",
    )
    timed = check("timeout", [{**ROUTE, "timeout_ms": 100}], error="timeout")
    require(timed["steps"][0]["stopped"] is True, "missed timeout cleanup")
    require(not player.call("observe")["goal"], "timed-out route still active")
    steps = [
        DISCOVER,
        {"op": "check", "field": "ui.menu", "equals": False},
        {"op": "takeover", "target": "gate"},
        ROUTE,
        {"op": "check", "entity": "gate", "field": "in_range", "equals": True},
        OPEN,
    ]
    run = check("delivery", steps, "--human", game.session / "human.json")
    require(run["steps"][2]["handback"] and run["steps"][3]["arrived_seq"] > before["seq"], "no arrival")
    final = player.call("observe")
    require(final["driver"] == "agent" and final["lease"] != before["lease"], "no fresh authority")
    require(not final["goal"] and final["objective"] == "Open", "delivery failed")
    require(final["tick"] > before["tick"] and final["self"] != before["self"], "no movement")
    drift = check("drift", sample, "--baseline", baseline, error="regression")
    require(drift["step"] == 2, "wrong first divergence")
    return {"engine": game.info["engine"], "objective": final["objective"], "reports": reports}


def run(engine, binary, work):
    game = Harbor(work) if engine == "godot" else Courier(work / "session")
    ticket = game.session / "adapter.json"
    command = [binary, ticket]
    if engine == "godot":
        project = shutil.copytree(
            ROOT / "adapters/godot", work / "game", ignore=shutil.ignore_patterns(".godot")
        )
        command = [
            binary,
            "--headless",
            "--path",
            project,
            "--script",
            "res://tests/run.gd",
            "--",
            "--playrelay",
            ticket,
        ]
    env = dict(
        os.environ,
        HOME=str(work),
        XDG_DATA_HOME=str(work / "data"),
        XDG_CACHE_HOME=str(work / "cache"),
        XDG_CONFIG_HOME=str(work / "config"),
    )
    broker_cmd = [sys.executable, "-B", "-m", "playrelay", "broker", game.session]
    with tempfile.TemporaryFile() as log:
        process = None
        broker = subprocess.Popen(broker_cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=log)
        assert broker.stdout is not None
        try:
            require(select.select([broker.stdout], [], [], 5)[0], "broker startup timeout")
            require(
                json.loads(broker.stdout.readline()) == {"ready": True, "lab": False}, "broker not ready"
            )
            probe = work / "probe.json"
            probe.write_text(json.dumps({"version": 1, "steps": [DISCOVER]}))
            no_game = subprocess.run(
                [*CLI, game.session / "player.json", probe], cwd=ROOT, capture_output=True, timeout=10
            )
            require(
                no_game.returncode == 1 and json.loads(no_game.stdout)["error"] == "no_game",
                "missing attach guard",
            )
            process = subprocess.Popen(command, stdout=log, stderr=log, cwd=work, env=env)
            game.connect(process)
            require(game.info["engine"].lower().startswith(engine + " "), "unexpected engine")
            result = exercise(game, work)
        finally:
            broker.stdout.close()
            broker.terminate()
            for child in (broker, process):
                if child is not None:
                    try:
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
        exits = {"game": process.returncode, "broker": broker.returncode}
        require(not any(exits.values()), f"unclean shutdown: {exits}")
        require(not game.session.exists(), "broker tickets not retired")
        log.seek(0)
        output = log.read()
        require(b"ERROR:" not in output, "game error")
        if engine == "godot":
            require(b"Stopped on unload" in output, "missing unload check")
        return {**result, "exits": exits}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--godot", help="Godot 4.8 binary")
    parser.add_argument("--bevy", help="built courier example")
    options = vars(parser.parse_args())
    if not any(options.values()):
        parser.error("pass --godot, --bevy or both")
    results = {}
    for engine, binary in options.items():
        if binary:
            with tempfile.TemporaryDirectory() as work:
                results[engine] = run(
                    engine, Path(shutil.which(binary) or binary).resolve(), Path(work).resolve()
                )
    print(json.dumps(results))


if __name__ == "__main__":
    main()
