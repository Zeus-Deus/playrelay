"""Measure native JPEG delivery under continuous RPCs, then stall the producer socket."""

import asyncio
import base64
import json
import math
import subprocess
import time
from io import BytesIO

from PIL import Image

from integration.capture import frames
from integration.host import Game, arguments, launch_command
from integration.seat import require
from playrelay.broker import Broker
from playrelay.client import RelayError


def timing(samples):
    ordered = sorted(samples)
    if not ordered:
        return {"count": 0}
    return {"count": len(ordered), "p95": ordered[math.ceil(0.95 * len(ordered)) - 1], "max": ordered[-1]}


def decode_image(frame):
    with Image.open(BytesIO(base64.b64decode(frame["jpeg"], validate=True))) as image:
        image.load()
        require(image.format == "JPEG" and image.size == (1280, 720), "unexpected frame")
        require(image.convert("L").getextrema()[1] > 50, "black frame")


async def measure(run, broker):
    player, human = run.client(), run.client("human")
    inspector, viewer = run.client("inspector"), run.client("spectator")
    capture = await asyncio.to_thread(frames, run)
    latest = capture["frames"][-1][0]
    stamps = []
    latency = {"observe": [], "inspect": []}
    initial = await asyncio.to_thread(inspector.call, "profile")
    start = time.monotonic()

    async def drive(client, op):
        while time.monotonic() - start < 3:
            sent = time.monotonic()
            reply = await asyncio.to_thread(client.call, op)
            latency[op].append((time.monotonic() - sent) * 1000)
            require(not reply.get("pending_assets"), "late compilation")

    async def sample():
        last = latest
        while time.monotonic() - start < 3:
            try:
                frame = await asyncio.to_thread(viewer.call, "frame")
            except RelayError as exc:
                if exc.code != "not_ready":
                    raise
            else:
                require(frame["number"] >= last, "frame number regressed")
                if frame["number"] > last:
                    last = frame["number"]
                    await asyncio.to_thread(decode_image, frame)
                    stamps.append([last, time.monotonic() - start])
            await asyncio.sleep(0.01)

    await asyncio.gather(drive(player, "observe"), drive(inspector, "inspect"), sample())
    profile = await asyncio.to_thread(inspector.call, "profile")
    elapsed = time.monotonic() - start
    require(profile["tick"] > initial["tick"], "simulation did not advance under load")
    state = await asyncio.to_thread(player.call, "observe")
    media = getattr(broker._game, "media", None)  # Also measure a legacy, single-socket baseline.
    pauses = []
    for op in ("cancel", "takeover"):
        await asyncio.to_thread(player.call, "act", action="restart", lease=state["lease"])
        await asyncio.to_thread(player.call, "act", action="approach", target="gate", lease=state["lease"])
        state = await asyncio.to_thread(player.call, "observe")
        require(state["goal"], "need active motion before interrupt")
        producer = media.writer if media else broker._game.writer
        require(producer is not None, "no producer")
        before = await asyncio.to_thread(inspector.call, "profile")
        producer.transport.pause_reading()
        try:
            await asyncio.sleep(0.15)
            sent = time.monotonic()
            call = human.call if op == "takeover" else player.call
            args = {} if op == "takeover" else {"lease": state["lease"]}
            pending = asyncio.create_task(asyncio.to_thread(call, op, **args))
            done, _ = await asyncio.wait([pending], timeout=0.45)
            if done:
                duration = time.monotonic() - sent
                await asyncio.sleep(max(0, 0.45 - duration))
        finally:
            producer.transport.resume_reading()
        receipt = await pending
        if not done:
            duration = time.monotonic() - sent
        after = await asyncio.to_thread(player.call, "observe")
        resumed = await asyncio.to_thread(inspector.call, "profile")
        require(not after["goal"] and after["tick"] > state["tick"], "interrupt failed")
        superseded = None
        if media:
            superseded = resumed["video"]["superseded"] - before["video"]["superseded"]
            require(superseded > 0, "did not exercise producer backpressure")
        pauses.append(
            {
                "op": op,
                "ms": duration * 1000,
                "ticks": after["tick"] - state["tick"],
                "live": bool(done),
                "superseded": superseded,
            }
        )
        if op == "takeover":
            require(after["driver"] == "human", "wrong seat")
            await asyncio.to_thread(human.call, "release", lease=receipt["lease"])
        state = await asyncio.to_thread(player.call, "observe")
        await asyncio.sleep(0.25)
    # Drop a real producer and require a fresh connection, not just a cached frame.
    recovery = None
    if media:
        old = media.writer
        number = (await asyncio.to_thread(viewer.call, "frame"))["number"]
        disconnected = time.monotonic()
        old.transport.abort()
        deadline = disconnected + 4
        while time.monotonic() < deadline:
            await asyncio.to_thread(player.call, "observe")
            try:
                fresh = await asyncio.to_thread(viewer.call, "frame")
            except RelayError as exc:
                if exc.code != "not_ready":
                    raise
            else:
                if media.writer is not old and fresh["number"] > number:
                    await asyncio.to_thread(decode_image, fresh)
                    recovery = {
                        "old": number,
                        "new": fresh["number"],
                        "ms": 1000 * (time.monotonic() - disconnected),
                    }
                    break
            await asyncio.sleep(0.025)
        else:
            raise AssertionError("producer failed to recover")
    gaps = [(b[1] - a[1]) * 1000 for a, b in zip(stamps, stamps[1:], strict=False)]
    return {
        "engine": run.info["engine"],
        "split": bool(media),
        "capture": capture,
        "initial": initial,
        "profile": profile,
        "ticks_per_second": (profile["tick"] - initial["tick"]) / elapsed,
        "rates": {
            key: (value - initial["video"][key]) / elapsed
            for key, value in profile.get("video", {}).items()
        },
        "stalls": pauses,
        "recovery": recovery,
        "seconds": elapsed,
        "frames": stamps,
        "gap_ms": timing(gaps),
        "delivered_fps": len(stamps) / elapsed,
        "latency_ms": {op: timing(v) for op, v in latency.items()},
        "samples_ms": latency,
    }


async def exercise(options):
    run = Game(options, lab=False)
    run.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    broker = Broker(run.session)
    await broker.start()
    try:
        argv = launch_command(options) + [
            f"-PlayRelay={run.session / 'adapter.json'}",
            "-GardenExitOnDisconnect",
            f"-abslog={run.out / 'engine.log'}",
        ]
        with (run.out / "game.log").open("wb") as log:
            game = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + options.startup
            while broker._game is None:
                require(game.poll() is None and time.monotonic() < deadline, "startup failed")
                await asyncio.sleep(0.1)
            run.info = await asyncio.to_thread(run.client().call, "describe")
            result = await measure(run, broker)
            if options.picture_loss:
                from integration.picture_loss import recover

                result["picture_loss"] = await recover(run, broker)
        finally:
            await broker.close()
            forced = False
            try:
                await asyncio.to_thread(game.wait, timeout=30)
            except subprocess.TimeoutExpired:
                forced = True
                game.kill()
                game.wait()
            exits = {"game": game.returncode, "forced": forced, "broker_closed": not broker._tasks}
            (run.out / "exits.json").write_text(json.dumps(exits) + "\n")
            require(not forced and game.returncode == 0 and not broker._tasks, "unclean teardown")
    finally:
        await broker.close()
    (run.out / "media.json").write_text(json.dumps(result, indent=2) + "\n")
    print(
        json.dumps(
            {key: value for key, value in result.items() if key not in ("frames", "samples_ms", "capture")}
        )
    )
    require(result["split"], "video still shares the gameplay channel")
    require(result["delivered_fps"] > 5, "video starved during control traffic")
    require(all(row["live"] for row in result["stalls"]), "control waited for video")


if __name__ == "__main__":
    parser = arguments(__doc__)
    parser.add_argument(
        "--picture-loss", action="store_true", help="also interrupt video for ten seconds in Chromium"
    )
    options = parser.parse_args()
    require(options.render and not options.window and not options.course, "use --render on Signal Garden")
    asyncio.run(exercise(options))
