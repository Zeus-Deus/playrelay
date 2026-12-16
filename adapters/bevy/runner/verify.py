"""Run the repository's Tidekeeper fixture through the real broker and development runner."""

import argparse
import json
from pathlib import Path

from integration.bevy import run
from integration.seat import exercise, refused, require


def voyage(game):
    require(game.info["game"] == "Tidekeeper", "expected the independent fixture")
    player = game.client()
    initial = player.call("observe")
    require([e["id"] for e in initial["entities"]] == ["gate"], "beacon visible through closed lock")
    for action in ("approach", "interact"):
        refused("unknown_target", player, "act", action=action, target="beacon", lease=initial["lease"])
    refused("out_of_range", player, "act", action="interact", target="gate", lease=initial["lease"])
    require(player.call("observe")["objective"] == initial["objective"], "refusal advanced the game")

    report = exercise(game)  # Seat handoff, expiry, fresh lease and arrival at the gate.
    lease = player.call("observe")["lease"]
    player.call("act", action="interact", target="gate", lease=lease)
    unlocked = player.call("observe")
    require(unlocked["objective"] == "Light the beacon", "lock did not open")
    require([e["id"] for e in unlocked["entities"]] == ["beacon"], "wrong targets after opening")
    refused("unknown_target", player, "act", action="interact", target="gate", lease=lease)
    started = player.call("act", action="approach", target="beacon", lease=lease)
    events = player.call("wait", after=started["seq"], timeout_ms=5000)
    require([e["kind"] for e in events["events"]] == ["arrived"], "second approach failed")
    player.call("act", action="interact", target="beacon", lease=lease)
    final = player.call("observe")
    require(final["objective"] == "Harbor safe" and not final["entities"], "beacon did not light")
    report.update(end=final["self"], objective=final["objective"])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().binary.resolve(), voyage)))
