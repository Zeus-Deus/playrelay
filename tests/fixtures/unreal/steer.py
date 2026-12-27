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


MIDDLE = 480  # Latch walks at 360 and sprints at 600. A stuttering game is not measured to the percent.


def speed(a, b):
    way = math.dist(*((v["self"]["x"], v["self"]["y"]) for v in (a, b)))
    return round(way / (b["tick"] - a["tick"]) * 60)


def later(client, tick):
    """The view at a moment of game time. A busy computer runs behind the clock."""
    deadline = time.monotonic() + 30
    while (view := client.call("observe"))["tick"] < tick:
        require(time.monotonic() < deadline, "the game stands still")
        time.sleep(0.01)
    return view


def rest(client, ticks):
    return later(client, client.call("observe")["tick"] + ticks)


def pace(hand, way, **wish):
    """Ground covered per second of game time, once up to speed."""
    start = hand.steer(ticks=200, move=way, **wish)["tick"]
    a = later(hand.client, start + 50)
    b = later(hand.client, start + 90)
    require(a["driver"] == b["driver"] == "agent", "our own key looked like a person")
    return speed(a, b)


def refused(code, call):
    try:
        call()
    except RelayError as exc:
        require(exc.code == code, exc.code)
    else:
        raise AssertionError(f"accepted, expected {code}")


def keys(game):
    """Everything on the keyboard, while walking and looking, without looking like a person."""
    hand = Hand(game)
    client = hand.client

    def press(key):
        receipt = client.call("act", lease=hand.lease, action="press", target=key)
        end = time.monotonic() + 5
        while time.monotonic() < end:
            events = client.call("events", after=receipt["seq"])["events"]
            if any(e["kind"] == "pressed" and e["target"] == key for e in events):
                return
            time.sleep(0.02)
        raise AssertionError(f"{key} never came up again")

    require("keys" in game.info["capabilities"], game.info["capabilities"])
    walk = pace(hand, "left")
    sprint = pace(hand, "right", hold=["LeftShift"])
    kept = pace(hand, "left")  # Not named, so still held.
    press("K")
    flushed = pace(hand, "right")
    require(flushed > MIDDLE, f"a key was lost with the focus: {flushed}")
    again = pace(hand, "left", hold=[])
    require(walk < MIDDLE < sprint, (walk, sprint))
    require(again < MIDDLE < kept, (kept, again))

    ground = hand.me()["z"]
    before = hand.me()
    hand.steer(ticks=120, move="back", turn=30)
    press("SpaceBar")
    start, peak = client.call("observe"), ground
    while (view := client.call("observe"))["tick"] < start["tick"] + 36:
        peak = max(peak, view["self"]["z"])
    after = view["self"]
    require(peak > ground + 30, (ground, peak))
    require(
        abs(wrap(after["yaw"] - before["yaw"])) > 10 and before["x"] != after["x"],
        "the jump stopped the walk",
    )

    hand.ending(hand.steer(ticks=90))
    receipt = hand.steer(ticks=60, hold=["LeftControl"])  # Keys alone. Nothing to turn or walk.
    rest(client, 24)
    require(hand.me()["crouched"], "not crouched")
    require(hand.ending(receipt)["reason"] in ("time", "done"), "wrong end")
    rest(client, 18)
    require(not hand.me()["crouched"], "still crouched after the wish ended")
    hand.steer(ticks=600, hold=["LeftControl"])
    rest(client, 24)
    require(hand.me()["crouched"], "not crouched again")
    client.call("cancel", lease=hand.lease)
    rest(client, 18)
    require(not hand.me()["crouched"], "cancel kept a key down")

    press("F1")
    press("M")
    press("Down")
    press("Enter")
    press("SpaceBar")
    for key, code in (
        ("Tilde", "reserved_key"),
        ("Apostrophe", "reserved_key"),
        ("F8", "reserved_key"),
        ("Nonsense", "unknown_key"),
        ("MouseX", "unknown_key"),
    ):
        refused(code, lambda key=key: client.call("act", lease=hand.lease, action="press", target=key))
        refused(code, lambda key=key: hand.steer(ticks=5, hold=[key]))
    rest(client, 72)  # Down again from the jump above.
    steps = [{"action": "press", "target": k} for k in ("One", "One", "Two")]
    steps += [{"action": "press", "target": "SpaceBar", "until": "landed"}] * 3
    plan = client.call("plan", lease=hand.lease, steps=steps)
    done = client.call("progress", id=plan["id"], timeout_ms=30000)
    require(done["state"] == "done", done)
    hops = [s["finished"] - s["started"] for s in done["steps"][3:]]
    require(min(hops) > 25, f"did not wait for the ground: {hops}")
    require(client.call("observe")["driver"] == "agent", "lost the seat")
    log = (game.out / "engine.log").read_text()
    require("Latch: F1 with view mode 3" in log, "F1 ran an engine command or never arrived")
    require("Latch: menu got Down" in log and "Latch: menu got Enter" in log, "the menu got no keys")
    return {
        "walk": walk,
        "sprint": sprint,
        "jump": round(peak - ground),
        "ticks_per_jump": hops,
        "controls": game.info["controls"][:4],
    }


def person(game):
    """A real key ends the agent's turn at once, even while the agent holds keys, and its keys come up."""
    hand = Hand(game)
    hand.steer(ticks=600, move="left", hold=["LeftShift"])
    deadline = time.monotonic() + 30
    while (view := game.client("spectator").call("observe"))["driver"] == "agent":
        require(time.monotonic() < deadline, "the person was ignored")
        time.sleep(0.02)
    a = rest(game.client("spectator"), 30)
    b = rest(game.client("spectator"), 60)
    log = (game.out / "engine.log").read_text()
    after = [line for line in log.splitlines() if "Latch: after the person" in line]
    require(after and "W 1, Shift 0, top speed 360" in after[0], after)
    require(speed(a, b) > 100, "the person does not walk")
    refused("stale_lease", lambda: hand.steer(ticks=5, hold=["LeftShift"]))
    return {"driver": view["driver"], "speed_after": speed(a, b)}


def vault(game):
    """Four leaps back to back. Each one is refused until the player has landed."""
    client = game.client()
    lease = client.call("observe")["lease"]
    plan = client.call("plan", lease=lease, steps=[{"action": "vault"}] * 2)
    failed = client.call("progress", id=plan["id"], timeout_ms=30000)
    require((failed["state"], failed["reason"]) == ("failed", "airborne"), failed)
    rest(client, 90)
    seq = client.call("observe")["seq"]
    plan = client.call("plan", lease=lease, steps=[{"action": "vault", "within_ms": 5000}] * 4)
    ground, landed, high = client.call("observe")["self"]["z"], [], False
    while (now := client.call("progress", id=plan["id"]))["state"] == "running":
        view = client.call("observe")
        if view["self"]["z"] < ground + 6 and high:
            landed.append(view["tick"])
        high = view["self"]["z"] > ground + 20 or (high and view["self"]["z"] >= ground + 6)
    require(now["state"] == "done" and now["completed"] == 4, now)
    gaps = [b["started"] - a["started"] for a, b in pairwise(now["steps"])]
    waits = [s["started"] - t for s, t in zip(now["steps"][1:], landed, strict=False)]
    require(max(gaps) - min(gaps) < 8, gaps)
    events = client.call("events", after=seq)
    require(not events["lost"] and len(events["events"]) < 20, "asking again flooded the journal")
    return {"ticks_between_leaps": gaps, "ticks_after_landing": waits}


CASES = {
    "keys": (keys, []),
    "person": (person, ["-LatchPerson"]),
    "vault": (vault, ["-LatchVault"]),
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
    parser.add_argument("--render", action="store_true", help="render offscreen instead of NullRHI")
    options = parser.parse_args()
    options.window = options.course = False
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
