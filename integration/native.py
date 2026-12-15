"""Exercise the local Unreal keyboard. Follow the prompts in a private desktop."""

import json
import time

from integration.host import Game, arguments
from integration.seat import refused, require


def exercise(game, prompt):
    player = game.client()

    def until(check):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            view = player.call("observe")
            if check(view):
                return view
            time.sleep(0.05)
        raise AssertionError("local input did not reach the game")

    start = player.call("observe")
    lease = start["lease"]
    player.call("act", lease=lease, action="approach", target="gate")
    until(lambda view: view["self"] != start["self"] and view["goal"] == "gate")
    prompt("Hold S briefly, then release")
    moved = until(lambda view: view["driver"] == "human" and view["self"]["y"] > start["self"]["y"])
    require(not moved["goal"] and "lease" not in moved, "local input did not cancel the goal")
    refused("local_control", game.client("human"), "takeover")
    refused("stale_lease", player, "cancel", lease=lease)
    prompt("Press M to open the map")
    until(lambda view: view["ui"]["menu"])
    prompt("Press M to close the map")
    until(lambda view: not view["ui"]["menu"])
    prompt("Press Tab to hand back")
    returned = until(lambda view: view["driver"] == "agent")
    require(returned["lease"] != lease, "old lease revived")
    player.call("act", lease=returned["lease"], action="approach", target="gate")
    arrived = until(lambda view: not view["goal"])
    require(next(e for e in arrived["entities"] if e["id"] == "gate")["in_range"], "failed to resume")
    return {"start": start["self"], "taken": moved["self"], "arrived": arrived["self"]}


if __name__ == "__main__":
    args = arguments(__doc__).parse_args()
    require(args.window and not args.course, "use Signal Garden with --window")
    with Game(args, lab=False) as game:
        report = exercise(game, lambda message: print(message, flush=True))
    print(json.dumps(report))
