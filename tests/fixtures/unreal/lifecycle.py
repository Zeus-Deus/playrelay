"""Negative controls: only a successfully attached, opted-in session may quit the game."""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from integration import host
from integration.seat import require
from playrelay.client import Client, RelayError


def run(options, mode):
    out = options.out / mode
    out.mkdir(mode=0o700, parents=True)
    session = out / "session"
    broker = subprocess.Popen(
        [sys.executable, "-B", "-m", "playrelay", "broker", session], cwd=host.ROOT, stdout=subprocess.PIPE
    )
    game = None
    try:
        assert broker.stdout is not None
        require(json.loads(broker.stdout.readline())["ready"], "broker startup")
        ticket = session / "adapter.json"
        if mode == "rejected":
            config = json.loads(ticket.read_text())
            ticket = out / "rejected.json"
            ticket.write_text(json.dumps(dict(config, token="0" * 64)))
        flags = [
            "-LatchTimedRun",
            f"-PlayRelay={ticket}",
            f"-abslog={out / 'engine.log'}",
            "-DisablePlugins=UdpMessaging,TcpMessaging",
            "-ini:EditorPerProjectUserSettings:[/Script/ModelContextProtocol.ModelContextProtocolSettings]:bAutoStartServer=False",
        ]
        if mode != "manual":
            flags.append("-PlayRelayAuto")
        if mode != "keep":
            flags.append("-PlayRelayExitOnDisconnect")
        client = Client(session / "player.json")
        with (out / "game.log").open("wb") as log:
            game = subprocess.Popen(
                host.launch_command(options) + flags, stdout=log, stderr=subprocess.STDOUT
            )
        attached = False
        deadline = time.monotonic() + 120
        while game.poll() is None and time.monotonic() < deadline:
            try:
                client.call("describe")
            except RelayError as exc:
                require(exc.code == "no_game", exc.code)
            else:
                attached = True
                require(mode == "keep", "unexpected attach")
                broker.terminate()
                broker.wait(timeout=10)
                break
            time.sleep(0.1)
        require(game.wait(timeout=15) == 0, "unclean game exit")
        require(attached == (mode == "keep"), "wrong connection state")
        require("Latch: timed run completed" in (out / "engine.log").read_text(), "premature exit: " + mode)
    finally:
        for process in (game, broker):
            if process and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        if broker.stdout is not None:
            broker.stdout.close()
    require(broker.returncode == 0, "unclean broker exit")
    print(mode, "passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    host.PROJECT = args.project.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir(mode=0o700, parents=True)
    args.render = args.window = args.course = False
    for scenario in ("rejected", "manual", "keep"):
        run(args, scenario)
