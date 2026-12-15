"""Negative control: offer a genuine broker ticket to a local Shipping build."""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from integration.seat import require
from playrelay.client import Client, RelayError


def verify(binary, out, seconds):
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    session = out / "session"

    with (out / "retail.log").open("wb") as log:
        broker = subprocess.Popen(
            [sys.executable, "-B", "-m", "playrelay", "broker", session, "--lab"],
            stdout=subprocess.PIPE,
            stderr=log,
        )
        game = None
        try:
            require(json.loads(broker.stdout.readline())["ready"], "broker unavailable")
            args = [
                binary.resolve(),
                "-windowed",
                "-ResX=1280",
                "-ResY=720",
                "-nosound",
                "-nosplash",
                "-PlayRelayLab",
                "-PlayRelayVideo",
                f"-PlayRelay={session.resolve() / 'adapter.json'}",
            ]
            game = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
            client = Client(session / "player.json")
            start = time.monotonic()
            probes = 0
            while game.poll() is None and time.monotonic() - start < seconds:
                try:
                    client.call("observe")
                except RelayError as exc:
                    require(exc.code == "no_game", "unexpected response from retail game")
                else:
                    raise AssertionError("Shipping build exposed a seat")
                probes += 1
                time.sleep(0.25)
            require(probes >= 12, "game exited before observation")
            if game.poll() is None:
                game.terminate()
            status = game.wait(timeout=10)
            report = {"game_exit": status, "denied_probes": probes, "seconds": time.monotonic() - start}
            (out / "retail.json").write_text(json.dumps(report, indent=2) + "\n")
            print(json.dumps(report))
            require(status == 0, "expected a clean game shutdown")
        finally:
            if game and game.poll() is None:
                game.kill()
                game.wait()
            broker.terminate()
            broker.stdout.close()
            broker.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--binary", type=Path, required=True, help="Shipping executable, not the shell wrapper"
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=90, help="close the window before this deadline")
    opts = parser.parse_args()
    verify(opts.binary, opts.out, opts.seconds)
