"""Measure an uninterrupted rolling MCP plan in a real-time Signal Garden game."""

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path

from integration.continuity import game, route
from integration.mcp_managed import call
from integration.seat import require


async def sustain(options):
    async with game(options) as (player, _):
        start = await call(player, "observe")
        require(start["round"] == 1 and not start["score"], "requires a fresh garden")
        names = [e["id"] for e in start["entities"] if e["kind"] == "beacon"]
        require(len(names) == 3, "wrong game")
        lease = start["lease"]

        def segment(i):
            order = i % len(names)
            targets = names[order:] + names[:order] + ["gate"]
            return route(targets) + [{"action": "interact", "target": "gate"}]

        began = time.monotonic()
        plan = await call(player, "plan", steps=segment(0) + segment(1), lease=lease)
        batches = 2
        steps = []
        while True:
            status = await call(player, "progress", id=plan["id"], refill=10, timeout_ms=20000)
            count = status["completed"] - len(steps)
            require(0 <= count <= len(status["steps"]), "lost step history")
            begin = len(steps) - status["base"]
            require(begin >= 0, "lost timing record")
            steps.extend(status["steps"][begin : begin + count])
            require(len(steps) == status["completed"], "bad cursor")
            if status["state"] != "running":
                require(status["state"] == "done" and len(steps) == batches * 9, status)
                break
            if time.monotonic() - began >= options.seconds:
                status = await call(player, "progress", id=plan["id"], timeout_ms=30000)
                require(status["state"] == "done", status)
                continue
            if status["remaining"] <= 10:
                # Simulate expensive planning while the game is still moving.
                await asyncio.sleep(options.delay)
                plan = await call(
                    player,
                    "plan",
                    lease=lease,
                    append=plan["id"],
                    offset=status["total"],
                    steps=segment(batches),
                )
                batches += 1
        elapsed = time.monotonic() - began
        view = await call(player, "observe")
        require(
            view["round"] == 1 + batches % 3 and view["score"] == (0, 600, 1800)[batches % 3], "bad score"
        )
        gaps = [step["gap_ticks"] for step in steps[1:]]
        require(min(gaps) >= 0 and elapsed >= options.seconds, "clock or duration mismatch")
        require(batches > 3, "no rolling refill")
        summary = {
            "seconds": round(elapsed, 2),
            "actions": len(steps),
            "gardens": batches,
            "refills": batches - 2,
            "ticks": view["tick"] - start["tick"],
            "median_gap_ticks": statistics.median(gaps),
            "p95_gap_ticks": sorted(gaps)[int(0.95 * len(gaps))],
            "max_gap_ticks": max(gaps),
            "delay_seconds": options.delay,
        }
        if options.out:
            with options.out.open("x") as output:
                json.dump({"summary": summary, "steps": steps}, output)
        print(json.dumps(summary), flush=True)
        require(summary["p95_gap_ticks"] <= 5 and max(gaps) <= 12, "excessive inter-action idle time")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--unreal", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--delay", type=float, default=2)
    parser.set_defaults(compose=False, godot=None, garden=True)
    asyncio.run(sustain(parser.parse_args()))
