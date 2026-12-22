"""Walk up to a floor-level target beside the path in an installed Latch copy."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from integration import host
from integration.seat import require


def play(game):
    player = game.client()
    before = player.call("observe")
    seen = {e["id"]: e for e in before["entities"]}
    require("gem" in seen and not seen["gem"]["in_range"], before)
    plan = player.call(
        "pursue", lease=before["lease"], target="gem", use="interact", limit=3, timeout_ms=8000
    )
    result = player.call("progress", id=plan["id"], timeout_ms=20000)
    after = player.call("observe")
    require(not after["goal"], after)
    if game.options.stiff:
        # The camera cannot tilt far enough. Say so; never claim arrival at an unseen target.
        require((result["state"], result["reason"]) == ("failed", "out_of_view"), result)
        require(not any(e["id"] == "gem" for e in after["entities"]), after)
    else:
        require((result["state"], result["reason"]) == ("done", "target_used"), result)
        require(after["self"]["pitch"] < -10 and after["self"]["yaw"] > 5, after["self"])
    return {"engine": game.info["engine"], "result": result, "self": after["self"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--startup", type=int, default=120)
    parser.add_argument("--stiff", action="store_true", help="limit camera pitch to five degrees")
    options = parser.parse_args()
    options.render = options.window = options.course = False
    flags = [
        "-PlayRelayAuto",
        "-PlayRelayFirstPerson",
        "-PlayRelayExitOnDisconnect",
        "-LatchLow",
        "-DisablePlugins=UdpMessaging,TcpMessaging",
    ]
    if options.stiff:
        flags.append("-LatchStiff")
    with (
        patch.object(host, "PROJECT", options.project.resolve(strict=True)),
        host.Game(options, lab=False, extra=flags) as game,
    ):
        report = play(game)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
