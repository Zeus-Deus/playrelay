"""Run independent accelerated Signal Garden games; fail on cross-seat or replay drift."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

from integration.host import Game, arguments
from integration.lab import exercise
from integration.seat import refused, require


def run(options):
    root = options.out.resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    results = []
    with ExitStack() as stack:
        lanes = []
        for seed in range(options.workers):
            args = argparse.Namespace(**vars(options))
            args.out = root / str(seed)
            game = stack.enter_context(Game(args, extra=[f"-GardenSeed={seed}"]))
            require(game.client("inspector").call("inspect")["seed"] == seed, "wrong world")
            require("frame" not in game.info["capabilities"], "unexpected video in headless mode")
            lanes.append(game)
        for index, game in enumerate(lanes):
            foreign = lanes[index - 1].client().call("observe")["lease"]
            refused("stale_lease", game.client(), "cancel", lease=foreign)
        with ThreadPoolExecutor(max_workers=len(lanes)) as workers:
            for seed, result in enumerate(workers.map(exercise, lanes)):
                results.append({"seed": seed, **result})
        require(len({result["initial"] for result in results}) == len(lanes), "worlds not distinct")
    require(all(not game.session.exists() for game in lanes), "session not retired")
    (root / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    return results


if __name__ == "__main__":
    parser = arguments(__doc__)
    parser.add_argument("--workers", type=int, choices=range(2, 9), default=2)
    options = parser.parse_args()
    if options.render or options.window or options.course:
        parser.error("requires the headless garden")
    print(json.dumps(run(options)))
