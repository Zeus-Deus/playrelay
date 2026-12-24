"""Look and move at once in an installed Latch copy, at any frame rate, and always let go."""

import argparse
import json
import math
import threading
import time
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

from integration import host
from integration.seat import require
from playrelay.client import RelayError


def wrap(angle):
    return (angle + 180) % 360 - 180


class Hand:
    def __init__(self, game):
        self.client = game.client()
        self.lease = self.client.call("observe")["lease"]

    def me(self):
        return self.client.call("observe")["self"]

    def steer(self, **wish):
        return self.client.call("steer", lease=self.lease, **wish)

    def ending(self, receipt, wait=12):
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            events = self.client.call("events", after=receipt["seq"])["events"]
            ends = [e for e in events if e["kind"] == "steered"]
            if ends:
                time.sleep(0.2)
                events = self.client.call("events", after=receipt["seq"])["events"]
                require(sum(e["kind"] == "steered" for e in events) == 1, events)
                return ends[0]
            time.sleep(0.02)
        raise AssertionError("steering never ended")

    def turn(self, angle, within=1.5):
        before = self.me()["yaw"]
        end = self.ending(self.steer(ticks=500, turn=angle))
        turned = wrap(self.me()["yaw"] - before)
        require(end["reason"] == "done" and abs(wrap(turned - angle)) < within, (angle, turned, end))
        return round(turned, 2)


def steady(game):
    hand = Hand(game)
    report = {"turns": [hand.turn(a) for a in (90, -45, 180, -180, 5)]}
    rows, stop = [], threading.Event()
    spectator = game.client("spectator")

    def sample():
        while not stop.is_set():
            view = spectator.call("observe")
            if not rows or view["tick"] != rows[-1][0]:
                rows.append((view["tick"], view["self"]["yaw"], view["self"]["x"], view["self"]["y"]))

    thread = threading.Thread(target=sample)
    thread.start()
    try:
        for wish in (
            {"move": "forward", "turn": 60},
            {"turn": -90},
            {"move": "left"},
            {"turn": 40, "pitch": -15},
        ):
            hand.steer(ticks=120, **wish)
            time.sleep(0.6)
        time.sleep(0.8)  # Let the last turn finish: a turn may outlive its wish.
        # The client goes quiet. The game lets go at the promised tick.
        last = hand.steer(ticks=30, move="forward")
        end = hand.ending(last)
    finally:
        stop.set()
        thread.join()
    require(end["tick"] - last["tick"] == 30, (last, end))
    fastest = max(abs(wrap(b[1] - a[1])) / (b[0] - a[0]) for a, b in pairwise(rows))
    both = sum(abs(wrap(b[1] - a[1])) > 0.05 and math.dist(a[2:], b[2:]) > 0.05 for a, b in pairwise(rows))
    require(fastest < 3.5 and both > 20, (fastest, both))
    report.update(degrees_per_tick=round(fastest, 2), ticks_turning_while_moving=both)

    # A person takes over in the middle of a turn.
    hand.steer(ticks=300, turn=-170, move="forward")
    time.sleep(0.4)
    remembered = hand.client.call("observe")["recalled"]
    human = game.client("human")
    seat = human.call("takeover")["lease"]
    time.sleep(0.2)
    before = hand.me()
    require(remembered, "nothing was remembered before the takeover")
    time.sleep(0.3)
    require(hand.me() == before, "the agent still moves after a takeover")
    require(not hand.client.call("observe").get("recalled"), "the next driver inherits a memory")
    try:
        hand.steer(ticks=60, turn=10)
        raise AssertionError("an old lease still steers")
    except RelayError as error:
        require(error.code == "stale_lease", error.code)
    human.call("release", lease=seat)
    return report


def recall(game):
    """Walk up to something, turn away, look back at it from memory and return to it."""
    hand = Hand(game)
    hand.turn(180)  # Notice what is behind before walking on.
    hand.turn(180)
    end = hand.ending(hand.steer(ticks=600, face="gem", move="forward"))
    view = hand.client.call("observe")
    near = {e["id"]: e["in_range"] for e in view["entities"]}
    require(end["reason"] == "reached" and near.get("gem"), (end, view["self"], near))
    hand.ending(hand.steer(ticks=200, turn=150, pitch=0))
    view = hand.client.call("observe")
    memory = {e["id"] for e in view["recalled"]}
    require("gem" in memory and "gem" not in {e["id"] for e in view["entities"]}, view)
    end = hand.ending(hand.steer(ticks=300, face="gem"))
    seen = {e["id"]: e for e in hand.client.call("observe")["entities"]}
    require(end["reason"] == "done" and abs(seen["gem"]["bearing"]) < 4, (end, seen))
    # The gate was in view at the start. From here something hides it: look there once, then say so.
    end = hand.ending(hand.steer(ticks=400, face="gate"))
    require(end["reason"] == "lost", end)
    # Walking to where it was brings it back into view.
    end = hand.ending(hand.steer(ticks=600, face="gate", move="forward"))
    require(end["reason"] == "reached", end)
    # On the way back an unmarked block hides the gem and stops the player square on.
    end = hand.ending(hand.steer(ticks=600, face="gem", move="forward"))
    require(end["reason"] == "stuck", end)
    # Turn round, slide off the block and walk to the other door from memory.
    require("behind" in {e["id"] for e in hand.client.call("observe")["recalled"]}, "behind was forgotten")
    end = hand.ending(hand.steer(ticks=600, face="behind", move="forward"))
    require(end["reason"] == "reached", end)
    plan = hand.client.call("pursue", lease=hand.lease, target="behind", use="interact", limit=3)
    done = hand.client.call("progress", id=plan["id"], timeout_ms=20000)
    require(done["reason"] == "target_used", done)
    # From this side nothing is in the way of the gem. Once taken, it is no memory either.
    end = hand.ending(hand.steer(ticks=600, face="gem", move="forward"))
    require(end["reason"] == "reached", end)
    hand.client.call("act", lease=hand.lease, action="interact", target="gem")
    time.sleep(0.2)
    view = hand.client.call("observe")
    require("gem" not in {e["id"] for e in view["entities"] + view["recalled"]}, view)
    return {
        "stopped_in_front": True,
        "looked_back": True,
        "hidden_is_lost": True,
        "blocked_is_stuck": True,
        "taken_is_forgotten": True,
        "returned_to": "behind",
    }


def wall(game):
    """Walk into something without naming it. Say so within a second or two, not when the time is up."""
    hand = Hand(game)
    hand.turn(180)
    begin = hand.steer(ticks=600, move="forward")
    end = hand.ending(begin)
    require(end["reason"] == "stuck" and end["tick"] - begin["tick"] < 300, (begin, end))
    # One call can cover the whole move, and says how it ended.
    reply = hand.steer(ticks=600, move="forward", see_ms=3000)
    require(reply["ended"] == "stuck" and not reply["view"]["steering"], reply)
    reply = hand.steer(ticks=40, move="back", see_ms=3000)
    require(reply["ended"] == "done", reply)
    return {"stuck_after_ticks": end["tick"] - begin["tick"]}


def shelf(game):
    """Walk to something that turns out to be overhead. Give up below it instead of circling."""
    hand = Hand(game)
    view = hand.client.call("observe")
    require("prize" in {e["id"] for e in view["entities"]}, view)
    begin = hand.steer(ticks=600, face="prize", move="forward")
    end = hand.ending(begin)
    view = hand.client.call("observe")
    require(end["reason"] == "stuck", (begin, end, view["self"], view["recalled"]))
    start, stop = begin["tick"], end["tick"]
    # Trying once more from right below it is no reason to circle until the time is up.
    end = hand.ending(hand.steer(ticks=600, face="prize", move="forward"))
    require(end["reason"] == "stuck", ("retry", end))
    # Neither are walks too short to notice it on their own.
    ends = [hand.ending(hand.steer(ticks=120, face="prize", move="forward"))["reason"] for _ in range(4)]
    require("stuck" in ends, ("short walks", ends))
    # Asking again and again is still the same walk.
    hand.steer(ticks=60, move="back", see_ms=3000)
    for _ in range(8):
        reply = hand.steer(ticks=300, face="prize", move="forward", see_ms=1500)
        if reply.get("ended"):
            break
    require(reply.get("ended") == "stuck", reply)
    return {"gave_up_after_ticks": stop - start}


def follow(game):
    """Follow someone who never lets the player come closer. That is not being stuck."""
    hand = Hand(game)
    begin = hand.steer(ticks=400, face="guide", move="forward")
    end = hand.ending(begin)
    walked = hand.client.call("observe")["self"]["x"] - begin["view"]["self"]["x"]
    require(end["reason"] in ("done", "time") and walked > 1000, (end, walked))
    return {"followed_for_ticks": end["tick"] - begin["tick"], "walked": round(walked)}


def slow(game):
    """Ten frames a second: six controller steps share each picture."""
    hand = Hand(game)
    return {"turns": [hand.turn(a, 2) for a in (90, -45, 120)]}


def stiff(game):
    """The camera cannot tilt past five degrees. Say so, and keep later turns right."""
    hand = Hand(game)
    end = hand.ending(hand.steer(ticks=400, pitch=-40))  # The room is too short to also walk.
    require(end["reason"] == "limited", end)
    require(hand.me()["pitch"] > -6, hand.me())
    turned = hand.turn(45)
    end = hand.ending(hand.steer(ticks=300, pitch=4))
    require(end["reason"] == "done" and abs(hand.me()["pitch"] - 4) < 1.5, (end, hand.me()))
    return {"limited": True, "turn_after": turned}


def scene(game):
    """A scene takes the controls. Steering ends and must not resume when they come back."""
    hand = Hand(game)
    end = hand.ending(hand.steer(ticks=600, move="forward", turn=5))
    require(end["reason"] == "interrupted", end)
    before = hand.me()
    time.sleep(1.6)
    after = hand.me()
    require(math.dist((before["x"], before["y"]), (after["x"], after["y"])) < 40, (before, after))
    return {"interrupted": True, "turn_after": hand.turn(90)}


CASES = {
    "steady": (steady, []),
    "recall": (recall, ["-LatchLow"]),
    "wall": (wall, []),
    "shelf": (shelf, ["-LatchHigh"]),
    "follow": (follow, ["-LatchGuide"]),
    "slow": (slow, []),
    "stiff": (stiff, ["-LatchLow", "-LatchStiff"]),
    "scene": (scene, ["-LatchScene"]),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--startup", type=int, default=120)
    parser.add_argument("--case", choices=CASES, default="steady")
    options = parser.parse_args()
    options.render = options.window = options.course = False
    play, extra = CASES[options.case]
    flags = [
        "-PlayRelayAuto",
        "-PlayRelayFirstPerson",
        "-PlayRelayExitOnDisconnect",
        "-DisablePlugins=UdpMessaging,TcpMessaging",
        *extra,
    ]
    command = host.launch_command

    def launch(launched):
        argv = command(launched)
        # The last ExecCmds would otherwise win over the slow case.
        return [a.replace("t.MaxFPS 60", "t.MaxFPS 10") if options.case == "slow" else a for a in argv]

    with (
        patch.object(host, "PROJECT", options.project.resolve(strict=True)),
        patch.object(host, "launch_command", launch),
        host.Game(options, lab=False, extra=flags) as game,
    ):
        report = play(game)
    print(json.dumps({"engine": game.info["engine"], "case": options.case, **report}))


if __name__ == "__main__":
    main()
