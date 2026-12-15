"""Shared, black-box conformance scenario. Run on a fresh game with a visible gate."""

import json
import time

from integration.host import Game, arguments
from playrelay.client import RelayError


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def refused(code, client, op, **args):
    try:
        client.call(op, **args)
    except RelayError as exc:
        require(exc.code == code, f"expected {code}, received {exc.code}")
    else:
        raise AssertionError(f"{op} should have returned {code}")


def exercise(game):
    player, human, spectator = game.client(), game.client("human"), game.client("spectator")
    require(game.info["game"] and game.info["engine"] and game.info["rate"] > 0, "missing game identity")
    actions = game.info["actions"]
    require({"approach", "interact"} <= {a["name"] for a in actions}, "missing core verbs")
    for action in actions:
        require(
            action["mechanic"] and action["version"] > 0 and action["precondition"], "incomplete action"
        )
        require(action["permission"] == "player", "unsafe player action")
    require("lease" not in spectator.call("observe"), "spectator received a lease")
    refused("forbidden", player, "inspect")
    refused("forbidden", player, "takeover")
    before = player.call("observe")
    require(before["driver"] == "agent" and not before["goal"], "start from an idle agent seat")
    require(any(entity["id"] == "gate" for entity in before["entities"]), "no visible gate")
    require(not any(entity["id"] == "hidden" for entity in before["entities"]), "hidden target leaked")
    refused("unknown_target", player, "act", action="approach", target="hidden", lease=before["lease"])
    refused("unknown_action", player, "act", action="undeclared", lease=before["lease"])
    require(player.call("observe")["self"] == before["self"], "refusal moved the player")
    started = player.call("act", action="approach", target="gate", lease=before["lease"])
    time.sleep(0.25)  # Deliberately no inference or client I/O during motion.
    moving = player.call("observe")
    require(moving["tick"] > started["tick"] + 2 and moving["goal"] == "gate", "not ticking independently")
    require(before["self"] != moving["self"], "goal produced no movement")
    taken = human.call("takeover")
    stopped = player.call("observe")
    require(stopped["driver"] == "human" and not stopped["goal"], "takeover didn't cancel movement")
    time.sleep(0.2)
    require(stopped["self"] == player.call("observe")["self"], "stale input after takeover")
    require("lease" not in stopped, "agent got human authority")
    refused("stale_lease", player, "cancel", lease=before["lease"])
    human.call("input", lease=taken["lease"], keys=["right"])
    expired = human.call("wait", after=taken["seq"], timeout_ms=1500)
    require(any(e["kind"] == "input_expired" for e in expired["events"]), "input had no deadman")
    require(stopped["self"] != player.call("observe")["self"], "human input did not move the pawn")
    human.call("release", lease=taken["lease"])
    refused("stale_lease", human, "input", lease=taken["lease"], keys=["up"])
    refused("stale_lease", player, "act", action="approach", target="gate", lease=before["lease"])
    returned = player.call("observe")
    player.call("act", action="approach", target="gate", lease=returned["lease"])
    time.sleep(5)
    arrived = player.call("observe")
    events = player.call("events", after=returned["seq"])
    require(not arrived["goal"] and any(e["kind"] == "arrived" for e in events["events"]), events)
    require(next(e for e in arrived["entities"] if e["id"] == "gate")["in_range"], "stopped outside reach")
    return {
        "engine": game.info["engine"],
        "ticks_in_gap": moving["tick"] - started["tick"],
        "start": before["self"],
        "stopped": stopped["self"],
        "arrived": arrived["self"],
        "events": events,
    }


if __name__ == "__main__":
    options = arguments(__doc__).parse_args()
    with Game(options) as run:
        require(run.info["engine"].startswith("Unreal"), "not the Unreal adapter")
        result = exercise(run)
        if options.course:
            player = run.client()
            player.call("act", action="interact", target="gate", lease=player.call("observe")["lease"])
            require(player.call("observe")["objective"] == "Open", "game did not open gate")
            diagnostics = run.client("inspector").call("inspect")
            require(diagnostics["possessed"] and diagnostics["input_ticks"] > 2, "not a possessed pawn")
            result["diagnostics"] = diagnostics
        (run.out / "seat.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
