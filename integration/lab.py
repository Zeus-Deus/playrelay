"""Exercise deterministic checkpoints, a failed interaction, replay and an isolated fix."""

import json
import time

from integration.host import Game, arguments
from integration.seat import refused, require


def patch_rules(**changes):
    return [{"key": key, "value": value} for key, value in changes.items()]


def exercise(game):
    player = game.client()
    dev = game.client("developer")
    inspector = game.client("inspector")
    human = game.client("human")
    lease = player.call("observe")["lease"]
    refused("forbidden", player, "checkpoint", name="start")
    refused("forbidden", inspector, "step", lease=lease, ticks=1)
    require("branch" in dev.call("describe")["capabilities"], "missing simulation capability")
    dev.call("pace", lease=lease, speed=0)
    saved = dev.call("checkpoint", name="start")
    initial = inspector.call("inspect")
    require(initial["digest"] == saved["digest"], "checkpoint diverged from the paused game")
    player.call("act", action="menu", lease=lease)
    refused("menu_open", player, "act", action="interact", target="gate", lease=lease)
    route = inspector.call("events", after=saved["seq"])["events"][-1]
    require(route["route"] == "map" and route["reason"] == "menu_open", route)
    player.call("act", action="menu", lease=lease)
    dev.call("step", ticks=5, lease=lease)
    require(inspector.call("inspect")["world_tick"] == initial["world_tick"] + 5, "incorrect fixed step")
    dev.call("restore", name="start", lease=lease)
    refused("stale_lease", player, "cancel", lease=lease)
    lease = player.call("observe")["lease"]
    restored = inspector.call("inspect")
    require(restored["digest"] == saved["digest"], "restore didn't round trip")
    changes = patch_rules(reach=48, arrival=140)
    revision = restored["revision"]
    refused(
        "invalid_rules",
        dev,
        "tune",
        revision=revision,
        lease=lease,
        changes=patch_rules(reach=64, arrival=1),
    )
    require(inspector.call("inspect")["digest"] == saved["digest"], "rejected patch mutated world")
    steps = [
        {"action": "approach", "target": "aurora", "ticks": 400},
        {"action": "interact", "target": "aurora", "ticks": 1},
    ]
    baseline = dev.call("branch", name="start", steps=steps)
    branch = dev.call("branch", name="start", steps=steps, changes=changes)
    require(baseline["state"]["score"] == 100, baseline)
    require(branch["state"]["score"] == 0 and branch["outcomes"][-1]["reason"] == "out_of_range", branch)
    require(inspector.call("inspect")["digest"] == saved["digest"], "branch changed main")
    dev.call("tune", revision=revision, lease=lease, changes=changes)
    refused("revision_conflict", dev, "tune", revision=revision, lease=lease, changes=changes)
    dev.call("record", name="mismatch")
    player.call("act", action="approach", target="aurora", lease=lease)
    dev.call("step", ticks=400, lease=lease)
    actual = player.call("observe")
    require(not actual["goal"], "navigation never stopped")
    refused("out_of_range", player, "act", action="interact", target="aurora", lease=lease)
    dev.call("step", ticks=1, lease=lease)
    seal = dev.call("finish")
    replay = dev.call("replay", name="mismatch")
    require(replay["matches"] and replay["digest"] == seal["digest"] == branch["digest"], replay)
    require(replay["outcomes"][-1]["reason"] == "out_of_range", replay)
    fix = patch_rules(arrival=48)
    fixed = dev.call("replay", name="mismatch", changes=fix)
    require(not fixed["matches"] and fixed["state"]["score"] == 100, fixed)
    require(inspector.call("inspect")["digest"] == seal["digest"], "comparison mutated the game")
    dev.call("tune", revision=inspector.call("inspect")["revision"], lease=lease, changes=fix)
    player.call("act", action="approach", target="aurora", lease=lease)
    dev.call("step", ticks=400, lease=lease)
    player.call("act", action="interact", target="aurora", lease=lease)
    require(player.call("observe")["score"] == 100, "fix was not active in main")
    dev.call("pace", lease=lease, speed=16)
    t0 = time.monotonic()
    t = player.call("observe")["tick"]
    time.sleep(0.5)
    speed = (player.call("observe")["tick"] - t) / (time.monotonic() - t0) / game.info["rate"]
    require(speed > 5, "no accelerated execution")
    human_lease = human.call("takeover")["lease"]
    refused("stale_lease", dev, "restore", lease=lease, name="start")
    require(inspector.call("inspect")["speed"] == 1, "human inherited accelerated time")
    human.call("release", lease=human_lease)
    return {
        "initial": saved["digest"],
        "route": route,
        "recording": seal,
        "replayed": replay["matches"],
        "before_score": replay["state"]["score"],
        "after_score": fixed["state"]["score"],
        "divergence": fixed["first_divergence"],
        "measured_speed": speed,
    }


if __name__ == "__main__":
    options = arguments(__doc__).parse_args()
    with Game(options) as run:
        result = exercise(run)
        (run.out / "lab.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
