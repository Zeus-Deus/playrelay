"""Reproduce a Signal Garden campaign failure on a fresh game without trusting its recorded verdict."""

import json
from pathlib import Path

from integration.host import Game, arguments
from integration.lab import patch_rules
from integration.seat import require
from protocol.operations import denial


def scenario(case):
    try:
        steps = case["steps"]
        target = case["target"]
        last = case["trials"][-1]
        distance = last["arrival"]
        (correction,) = case["correction"]
        candidate = correction["value"]
        if (
            target in ("aurora", "solstice", "vesper")
            and last["outcome"] == "out_of_range"
            and correction["key"] == "arrival"
            and type(distance) is int
            and type(candidate) is int
            and 48 <= candidate < distance <= 140
            and not denial("developer", "branch", {"name": "start", "steps": steps})
            and [step["action"] for step in steps] == ["approach", "interact"]
            and all(step.get("target") == target for step in steps)
        ):
            return steps, distance, candidate
    except (TypeError, KeyError, ValueError, IndexError):
        pass
    raise ValueError("Not a supported arrival regression")


def verify(game, plan):
    steps, distance, candidate = plan
    dev = game.client("developer")
    player = game.client()
    lease = player.call("observe")["lease"]
    dev.call("pace", speed=0, lease=lease)
    start = dev.call("checkpoint", name="start")
    settings = dev.call("inspect")
    require(candidate <= settings["reach"] < distance, "interaction range changed")
    failed = dev.call("branch", name="start", steps=steps, changes=patch_rules(arrival=distance))
    require(failed["outcomes"][-1]["reason"] == "out_of_range", "failure not reproduced")
    require(failed["state"]["score"] == 0, "refusal awarded points")
    digests = {}
    for entity in player.call("observe")["entities"]:
        if entity["kind"] != "beacon":
            continue
        target = entity["id"]
        path = [{**step, "target": target} for step in steps]
        trial = dev.call("branch", name="start", steps=path, changes=patch_rules(arrival=candidate))
        require(trial["outcomes"][-1]["kind"] == "activated", f"still blocked at {target}")
        require(trial["state"]["score"] == 100, "award changed")
        digests[target] = trial["digest"]
    require(set(digests) == {"aurora", "solstice", "vesper"}, "incomplete coverage")
    require(dev.call("inspect")["digest"] == start["digest"], "branch mutated main")
    return {"seed": settings["seed"], "failure": failed["outcomes"][-1], "corrected": digests}


if __name__ == "__main__":
    parser = arguments(__doc__)
    parser.add_argument("case", type=Path, help="experiment.json from a campaign")
    args = parser.parse_args()
    with args.case.open("rb") as report:
        data = report.read(65537)
    if len(data) > 65536:
        parser.error("report too large")
    plan = scenario(json.loads(data))
    with Game(args) as active:
        outcome = verify(active, plan)
    print(json.dumps(outcome))
