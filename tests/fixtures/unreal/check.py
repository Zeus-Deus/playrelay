"""Run against an already installed and built copy of Latch, not the source fixture."""

import argparse
import json
import time
from pathlib import Path
from unittest.mock import patch

from integration import host
from integration.seat import exercise, refused, require


def rooms(game):
    player = game.client()
    before = player.call("observe")
    lease = before["lease"]
    journal = []

    def entities(snapshot):
        return {entity["id"]: entity for entity in snapshot["entities"]}

    def approach(target, refusal=None):
        started = player.call("act", action="approach", target=target, lease=lease)
        cursor = started["seq"]
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            batch = player.call("wait", after=cursor, timeout_ms=1000)
            require(not batch["lost"], batch)
            for event in batch["events"]:
                cursor = event["seq"]
                if event.get("target") != target:
                    continue
                snapshot = player.call("observe")
                require(not snapshot["goal"], snapshot["goal"])
                if refusal:
                    require(event["kind"] == "refused" and event.get("reason") == refusal, event)
                else:
                    require(event["kind"] == "arrived" and entities(snapshot)[target]["in_range"], event)
                journal.append(dict(event, position=snapshot["self"]))
                return snapshot
        raise AssertionError(f"no outcome: {target}")

    def use(target):
        result = player.call("act", action="interact", target=target, lease=lease)
        require(result["kind"] == "interacted", result)
        return player.call("observe")

    first = entities(before)
    require(set(first) == {"call", "gate"}, first)
    for hidden in ("panel", "exit", "lift"):
        refused("unknown_target", player, "act", action="approach", target=hidden, lease=lease)
        require(hidden not in json.dumps(player.call("events", after=before["seq"])), hidden)
    stopped = approach("call", "route_blocked")
    require(stopped["self"] == before["self"], "walked into the closed gate")
    require(first["gate"]["kind"] == "door" and first["gate"]["links"] == ["call"], first)
    require(not first["call"]["links"] and first["call"]["affordances"] == ["approach", "interact"], first)
    if game.options.shutter:
        interrupted = approach("gate", "target_lost")
        require(
            "gate" not in entities(interrupted) and "shutter" in entities(interrupted),
            interrupted["entities"],
        )
        refused("unknown_target", player, "act", action="approach", target="gate", lease=lease)
        require(player.call("observe")["self"] == interrupted["self"], "continued steering after occlusion")
        approach("shutter")
        require("gate" in entities(use("shutter")), "shutter still blocking sight")
    approach("gate")
    opened = entities(use("gate"))
    require("panel" in opened and "gate" not in opened, opened)
    reached = approach("panel")
    require(reached["self"]["x"] > first["gate"]["x"] + 300, reached["self"])
    enabled = entities(use("panel"))
    require(set(enabled) == {"lift"} and enabled["lift"]["kind"] == "lift", enabled)
    for old in ("panel", "call", "exit"):
        refused("unknown_target", player, "act", action="interact", target=old, lease=lease)
    approach("lift")
    upstairs = use("lift")
    require(upstairs["self"]["z"] >= before["self"]["z"] + 490, upstairs["self"])
    require(set(entities(upstairs)) == {"exit"}, upstairs["entities"])
    approach("exit")
    require(not use("exit")["entities"], "exit did not open")
    diagnostics = game.client("inspector").call("inspect")
    require(diagnostics["nav_paths"] > 0 and diagnostics["nav_turns"] > 0, diagnostics)
    return {"engine": game.info["engine"], "journal": journal, "diagnostics": diagnostics}


def check(game):
    player = game.client()
    initial = player.call("observe")
    require([e["id"] for e in initial["entities"]] == ["gate"], "visibility or tag filter failed")
    for target in ("behind", "exit", "hidden"):
        refused("unknown_target", player, "act", action="interact", target=target, lease=initial["lease"])
    refused("out_of_range", player, "act", action="interact", target="gate", lease=initial["lease"])
    report = exercise(game)
    arrived = player.call("observe")
    result = player.call("act", action="interact", target="gate", lease=arrived["lease"])
    require(result["kind"] == "interacted", result)
    opened = player.call("observe")
    require([e["id"] for e in opened["entities"]] == ["exit"], "opening did not expose exit")
    refused("unknown_target", player, "act", action="interact", target="gate", lease=opened["lease"])
    player.call("act", action="approach", target="exit", lease=opened["lease"])
    events = player.call("wait", after=player.call("observe")["seq"], timeout_ms=5000)
    require(any(e["kind"] == "arrived" for e in events["events"]), events)
    end = player.call("observe")
    require(end["self"]["x"] > arrived["entities"][0]["x"], "pawn could not cross the open door")
    refused("interaction_denied", player, "act", action="interact", target="exit", lease=end["lease"])
    require(player.call("observe")["entities"] == end["entities"], "locked door changed")
    diagnostics = game.client("inspector").call("inspect")
    require(diagnostics["possessed"] and diagnostics["input_ticks"] > 2, diagnostics)
    return dict(report, crossed=end["self"], diagnostics=diagnostics)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--startup", type=int, default=120)
    world = parser.add_mutually_exclusive_group()
    world.add_argument("--empty", action="store_true", help="spawn actors without marker tags")
    world.add_argument("--rooms", action="store_true", help="exercise live targets, Recast and a lift")
    world.add_argument(
        "--shutter", action="store_true", help="also interrupt the room route with a shutter"
    )
    parser.add_argument(
        "--uncapped", action="store_true", help="exercise native frames between controller ticks"
    )
    options = parser.parse_args()
    options.rooms = options.rooms or options.shutter
    launch = host.launch_command

    def command(opts):
        args = launch(opts)
        if opts.uncapped:
            args.remove("-ExecCmds=t.MaxFPS 60")
        return args

    options.render = options.window = options.course = False
    flags = [
        "-PlayRelayAuto",
        "-PlayRelayExitOnDisconnect",
        "-DisablePlugins=UdpMessaging,TcpMessaging",
        "-ini:EditorPerProjectUserSettings:[/Script/ModelContextProtocol.ModelContextProtocolSettings]:bAutoStartServer=False",
    ]
    if options.empty:
        flags.append("-NoMarkers")
    if options.rooms:
        flags.extend(
            [
                "-LatchRooms",
                "-ini:Engine:[/Script/NavigationSystem.RecastNavMesh]:RuntimeGeneration=Dynamic",
            ]
        )
    if options.shutter:
        flags.append("-LatchShutter")
    with (
        patch.object(host, "PROJECT", options.project.resolve(strict=True)),
        patch.object(host, "launch_command", command),
        host.Game(options, lab=False, extra=flags) as game,
    ):
        require(game.info["game"] == "Latch", game.info)
        if options.empty:
            player = game.client()
            before = player.call("observe")
            require(not before["entities"] and "self" in before, "invalid empty world")
            refused(
                "unknown_target", player, "act", action="approach", target="gate", lease=before["lease"]
            )
            time.sleep(0.2)
            after = player.call("observe")
            require(after["tick"] > before["tick"] and after["self"] == before["self"], "not idle")
            report = {"engine": game.info["engine"], "entities": after["entities"], "self": after["self"]}
        elif options.rooms:
            report = rooms(game)
        else:
            report = check(game)
    if options.rooms:
        log = (game.out / "engine.log").read_text()
        require(log.count("Latch: opened, collision=0") == 2 + int(options.shutter), "door callbacks")
        require(log.count("Latch: powered") == log.count("Latch: upstairs") == 1, "traversal callbacks")
    elif not options.empty:
        log = (game.out / "engine.log").read_text()
        require(
            log.count("Latch: opened, collision=0") == log.count("Latch: locked") == 1, "callback mismatch"
        )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
