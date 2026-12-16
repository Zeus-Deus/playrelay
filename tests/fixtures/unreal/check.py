"""Run against an already installed and built copy of Latch, not the source fixture."""

import argparse
import json
import time
from pathlib import Path
from unittest.mock import patch

from integration import host
from integration.seat import exercise, refused, require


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
    parser.add_argument("--empty", action="store_true", help="spawn actors without marker tags")
    parser.add_argument(
        "--uncapped", action="store_true", help="exercise native frames between controller ticks"
    )
    options = parser.parse_args()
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
        else:
            report = check(game)
    if not options.empty:
        log = (game.out / "engine.log").read_text()
        require(
            log.count("Latch: opened, collision=0") == log.count("Latch: locked") == 1, "callback mismatch"
        )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
