"""Exercise the stock pawn controls and a game-owned mechanic in an installed Latch copy."""

import argparse
import json
import time
from pathlib import Path
from unittest.mock import patch

from integration import host
from integration.seat import refused, require


def until(player, predicate):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        view = player.call("observe")
        if predicate(view):
            return view
        time.sleep(0.03)
    raise AssertionError("pawn state did not settle")


def outcome(player, receipt, kind, target):
    cursor = receipt["seq"]
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        batch = player.call("wait", after=cursor, timeout_ms=1000)
        require(not batch["lost"], "event history lost")
        for event in batch["events"]:
            cursor = event["seq"]
            require(event["kind"] not in ("refused", "cancelled"), event)
            if event["kind"] == kind and event.get("target") == target:
                return event
    raise AssertionError(f"missing {kind} for {target}")


def exercise(game):
    player, human = game.client(), game.client("human")
    require("first_person" in game.info["capabilities"], "first-person controls not registered")
    actions = {a["name"]: a for a in game.info["actions"]}
    require(all(a["permission"] == "player" for a in actions.values()), "unexpected authority")
    for name in ("walk", "look", "crouch"):
        require(actions[name]["target_kind"] == "choice" and actions[name]["choices"], name)
    require(actions["use"]["target_kind"] == "none", actions["use"])
    # The character spawns above the floor; don't attribute first-contact Z correction to a refusal.
    start = until(player, lambda v: v["tick"] >= 8)
    before = until(player, lambda v: v["tick"] >= start["tick"] + 4 and v["self"] == start["self"])
    lease = before["lease"]
    (gate,) = before["entities"]
    require(gate["id"] == "gate" and gate["direction"] == "ahead", gate)
    require("hidden" not in json.dumps(before) and "exit" not in json.dumps(before), "leaked target")
    require(before["obstacles"] and not before["focus"], "missing obstacle or premature use")
    require("lease" not in game.client("spectator").call("observe"), "spectator lease")
    refused("forbidden", player, "input", lease=lease, keys=[], dx=90)
    refused("invalid_target", player, "act", action="walk", target="teleport", lease=lease)
    refused("out_of_range", player, "act", action="use", lease=lease)
    require(player.call("observe")["self"] == before["self"], "refusal moved pawn")

    def act(action, target=None):
        args = {} if target is None else {"target": target}
        return player.call("act", action=action, lease=lease, **args)

    for choice, crouched in (("lower", True), ("stand", False)):
        outcome(player, act("crouch", choice), "stance_changed", choice)
        view = player.call("observe")
        require(view["self"]["crouched"] is crouched, "incorrect stance")
        require((view["self"]["z"] < before["self"]["z"] - 20) is crouched, "capsule did not move")
    act("look", "right")
    turned = until(player, lambda v: v["self"]["yaw"] > 40)
    require(not turned["entities"] or turned["entities"][0]["direction"] == "left", "stale bearing")
    act("look", "left")
    until(player, lambda v: abs(v["self"]["yaw"]) < 1)
    outcome(player, act("walk", "forward"), "walked", "forward")
    walked = player.call("observe")["self"]
    require(walked["x"] > before["self"]["x"] + 20, "walk had no displacement")
    taken = human.call("takeover")["lease"]
    refused("stale_lease", player, "act", action="look", target="left", lease=lease)
    refused("invalid_arguments", human, "input", lease=taken, keys=[], dx=2049)
    refused("invalid_arguments", human, "input", lease=taken, keys=[], aux=65536)
    crouch = human.call("input", lease=taken, keys=[], aux=1)
    until(player, lambda v: v["self"]["crouched"])
    outcome(player, crouch, "input_expired", None)
    until(player, lambda v: not v["self"]["crouched"])
    if not game.options.auto:
        human.call("input", lease=taken, keys=[], aux=8)
        until(player, lambda v: v["routes"])
    sample = human.call("input", lease=taken, keys=["up"], dx=900, dy=-100, aux=1)
    moving = until(player, lambda v: v["self"]["crouched"] and v["self"]["y"] > walked["y"] + 5)
    require(abs(moving["self"]["yaw"] - 90) < 1 and abs(moving["self"]["pitch"] - 10) < 1, "look")
    require(not moving["entities"] and not moving.get("routes"), "off-camera target")
    outcome(player, sample, "input_expired", None)
    until(player, lambda v: not v["self"]["crouched"])
    human.call("input", lease=taken, keys=[], dx=-900, dy=100)
    until(player, lambda v: abs(v["self"]["yaw"]) < 1 and v["entities"])
    if not game.options.auto:
        until(player, lambda v: v["routes"])
        human.call("input", lease=taken, keys=[], aux=16)
        until(player, lambda v: not v["routes"])
    human.call("release", lease=taken)
    refused("stale_lease", human, "input", lease=taken, keys=[], dx=100, aux=1)
    returned = player.call("observe")
    lease = returned["lease"]
    time.sleep(0.12)
    require(returned["self"] == player.call("observe")["self"], "stale movement or look")
    if game.options.auto:
        require("follow" not in actions, "project session in auto mode")
        event = outcome(player, act("approach", "gate"), "arrived", "gate")
    else:
        require(actions["follow"]["target_kind"] == "route", actions["follow"])
        require(actions["follow"]["completion"] == "at_gate", actions["follow"])
        require(actions["signal"]["choices"] == ["brass", "off"], actions["signal"])
        require(not returned["routes"], "route before signal")
        refused("unknown_target", player, "act", action="follow", target="aisle", lease=lease)
        refused("invalid_target", player, "act", action="signal", target="gate", lease=lease)
        act("signal", "brass")
        (route,) = player.call("observe")["routes"]
        require(route["id"] == "aisle" and route["label"], route)
        act("follow", "aisle")
        until(player, lambda v: v["self"]["x"] > returned["self"]["x"] + 5)
        switched = act("signal", "off")
        stopped = until(player, lambda v: v["tick"] > switched["tick"])
        require(not stopped["goal"] and not stopped["routes"], "continued after route withdrawal")
        events = player.call("events", after=switched["seq"])["events"]
        require(
            any(e.get("reason") == "target_lost" and e.get("target") == "aisle" for e in events), events
        )
        time.sleep(0.1)
        require(stopped["self"] == player.call("observe")["self"], "stale route input")
        refused("unknown_target", player, "act", action="follow", target="aisle", lease=lease)
        act("signal", "brass")
        if game.options.plan:
            plan = player.call("plan", lease=lease, steps=[{"action": "follow", "target": "aisle"}])
            result = player.call("progress", id=plan["id"], timeout_ms=8000)
            require(result["state"] == "done" and result["completed"] == 1, result)
            event = result["steps"][0]
        else:
            event = outcome(player, act("follow", "aisle"), "at_gate", "aisle")
    arrived = player.call("observe")
    require(arrived["focus"] == "gate" and arrived["entities"][0]["in_range"], "wrong focus")
    require(arrived["self"]["x"] > walked["x"] + 500 and not arrived["goal"], "early completion")
    if game.options.auto:
        held = human.call("takeover")["lease"]
        outcome(player, human.call("input", lease=held, keys=["interact"]), "interacted", "gate")
        human.call("release", lease=held)
    else:
        require(act("use")["kind"] == "interacted", "contextual use failed")
    opened = player.call("observe")
    require([e["id"] for e in opened["entities"]] == ["exit"] and not opened.get("routes"), "door state")
    return {"engine": game.info["engine"], "walked": walked, "human": moving["self"], "arrival": event}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--startup", type=int, default=120)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--auto", action="store_true", help="stock automatic binding instead of Latch's")
    mode.add_argument("--plan", action="store_true", help="also exercise route completion via the director")
    options = parser.parse_args()
    options.render = options.window = options.course = False
    flags = [
        "-PlayRelayFirstPerson",
        "-PlayRelayExitOnDisconnect",
        "-DisablePlugins=UdpMessaging,TcpMessaging",
    ]
    if options.auto:
        flags.append("-PlayRelayAuto")
    with (
        patch.object(host, "PROJECT", options.project.resolve(strict=True)),
        host.Game(options, lab=False, extra=flags) as game,
    ):
        report = exercise(game)
    require(
        (game.out / "engine.log").read_text().count("Latch: opened, collision=0") == 1, "door callbacks"
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
