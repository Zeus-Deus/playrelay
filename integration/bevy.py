"""Exercise the headless Bevy courier against a fresh, non-lab broker."""

import argparse
import json
import select
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from integration.seat import exercise, refused, require
from playrelay.client import Client, RelayError


class Courier:
    def __init__(self, session):
        self.session = session

    def client(self, role="player"):
        return Client(self.session / f"{role}.json")

    def connect(self, process):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            require(process.poll() is None, "courier exited before attach")
            try:
                self.info = self.client().call("describe")
                require(self.info["engine"] == "Bevy 0.20.1", "wrong engine")
                return
            except RelayError as exc:
                if exc.code != "no_game":
                    raise
                time.sleep(0.05)
        raise TimeoutError("courier did not attach")


def scenario(game):
    report = exercise(game)
    player = game.client()
    lease = player.call("observe")["lease"]
    player.call("act", action="interact", target="gate", lease=lease)
    opened = player.call("observe")
    require(opened["objective"] == "Open", "gate didn't open")
    diagnostics = game.client("inspector").call("inspect")
    require(diagnostics["delivered"] and diagnostics["drive"] == 0, "delivery did not settle")
    report["objective"] = opened["objective"]
    return report


def hand_delivery(game):
    player = game.client()
    lease = player.call("observe")["lease"]
    refused("out_of_range", player, "act", action="interact", target="gate", lease=lease)
    player.call("act", action="approach", target="gate", lease=lease)
    player.call("cancel", lease=lease)
    idle = player.call("observe")
    require(not idle["goal"] and idle["self"] == player.call("observe")["self"], "failed cancel")
    require("interact" in game.info["keys"], "no human delivery binding")
    human = game.client("human")
    token = human.call("takeover")["lease"]
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        human.call("input", lease=token, keys=["right"])
        time.sleep(0.1)
        entities = player.call("observe")["entities"]
        if any(e["id"] == "gate" and e["in_range"] for e in entities):
            break
    else:
        raise TimeoutError("manual drive never reached the gate")
    human.call("input", lease=token, keys=["interact"])
    objective = player.call("observe")["objective"]
    require(objective == "Open", "manual delivery failed")
    human.call("input", lease=token, keys=["left"])
    require(game.client("inspector").call("inspect")["drive"] < 0, "not moving at disconnect")
    return {"objective": objective}


def run(binary, check):
    with tempfile.TemporaryDirectory() as directory:
        game = Courier(Path(directory) / "session")
        command = [sys.executable, "-B", "-m", "playrelay", "broker", game.session]
        with subprocess.Popen(command, stdout=subprocess.PIPE) as broker:
            courier = None
            try:
                require(select.select([broker.stdout], [], [], 5)[0], "broker startup timeout")
                require(
                    json.loads(broker.stdout.readline()) == {"ready": True, "lab": False},
                    "expected non-lab broker",
                )
                courier = subprocess.Popen([binary, game.session / "adapter.json"])
                game.connect(courier)
                report = check(game)
            finally:
                broker.terminate()
                for process in (broker, courier):
                    if process is not None:
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
        report["exits"] = {"game": courier.returncode, "broker": broker.returncode}
        require(not any(report["exits"].values()), "unclean shutdown")
        require(not game.session.exists(), "broker tickets not retired")
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    args = parser.parse_args()
    binary = args.binary.resolve()
    print(json.dumps({"manual": run(binary, hand_delivery), "seat": run(binary, scenario)}))
