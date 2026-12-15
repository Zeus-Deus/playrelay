"""Live profiling and gameplay refusal attribution, separated from player visibility."""

import json
import time

from integration.host import Game, arguments
from integration.seat import refused, require


def exercise(game):
    player = game.client()
    inspector = game.client("inspector")
    before = player.call("observe")
    refused("forbidden", player, "profile")
    refused("out_of_range", player, "act", action="interact", target="gate", lease=before["lease"])
    observed = player.call("events", after=before["seq"])["events"]
    debug = inspector.call("events", after=before["seq"])["events"]
    require("route" not in observed[-1] and debug[-1]["route"], "routing information leaked or unavailable")
    require(debug[-1]["kind"] == "refused" and debug[-1]["reason"] == "out_of_range", debug[-1])
    player.call("act", action="approach", target="gate", lease=before["lease"])
    time.sleep(0.75)
    profile = inspector.call("profile")
    require(10 <= profile["samples"] <= 256, "invalid sampling window")
    require(0 < profile["frame_ms"]["p50"] <= profile["frame_ms"]["p95"], profile)
    require(0 < profile["controller_us"]["p50"] <= profile["controller_us"]["max"], profile)
    require(profile["tick"] > before["tick"], "no tick progress")
    return {"refusal": debug[-1], "timings": profile}


if __name__ == "__main__":
    options = arguments(__doc__).parse_args()
    with Game(options) as run:
        result = exercise(run)
        (run.out / "diagnostics.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
