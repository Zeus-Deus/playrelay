"""Prove that a live spectator gets successive native frames, not a reconstruction."""

import base64
import json
import time
from io import BytesIO

from PIL import Image, ImageChops

from integration.host import Game, arguments
from integration.seat import require
from playrelay.client import RelayError


def garden_motion(first, last):
    # The courier starts on the central pad. Exclude water, animated beacons and HUD.
    require(first.size == last.size == (1280, 720), "expected the sample camera at 720p")
    pad = (596, 316, 684, 404)
    delta = ImageChops.difference(first.crop(pad), last.crop(pad)).convert("L")
    changed = sum(delta.histogram()[40:])
    require(changed > 500, "no visible departure from the central pad")
    return changed


def prewarm(client, inspector):
    # GPU readback, encoding and presentation can lag the asset counter.
    deadline = time.monotonic() + 90
    last = -1
    consecutive = 0
    while time.monotonic() < deadline:
        try:
            number = client.call("frame")["number"]
        except RelayError as exc:
            if exc.code != "not_ready":
                raise
            time.sleep(0.05)
            continue
        if number == last:
            time.sleep(0.01)
            continue
        require(number > last, "frame number regressed during prewarm")
        last = number
        consecutive = 0 if inspector.call("inspect").get("pending_assets", 0) else consecutive + 1
        if consecutive == 12:
            return number
    raise AssertionError("viewport never reached 12 consecutive shader-ready frames")


def frames(game, *, count=15, timeout=10):
    client = game.client("spectator")
    inspector = game.client("inspector")
    last = prewarm(client, inspector)
    start = time.monotonic()
    stamps = []
    first = None
    motion = {}
    while time.monotonic() - start < timeout:
        try:
            frame = client.call("frame")
        except RelayError as exc:
            if exc.code != "not_ready":
                raise
            time.sleep(0.05)
            continue
        if last == frame["number"]:
            time.sleep(0.01)
            continue
        require(frame["number"] > last, "frame number regressed")
        last = frame["number"]
        require(not inspector.call("inspect").get("pending_assets", 0), "asset compilation during capture")
        image = base64.b64decode(frame["jpeg"], validate=True)
        with Image.open(BytesIO(image)) as decoded:
            decoded.load()
            require(decoded.format == "JPEG", "wrong codec")
            width, height = decoded.size
            require(width > 320 and height > 180, "unexpected viewport size")
            if first is None:
                first = decoded.copy()
                current = game.client().call("observe")
                game.client().call("act", action="approach", target="gate", lease=current["lease"])
            if len(stamps) + 1 == count:
                require(decoded.convert("L").getextrema()[1] > 50, "black viewport")
                require(ImageChops.difference(first, decoded).getbbox(), "unchanging viewport while moving")
                moved = game.client().call("observe")
                require(moved["self"] != current["self"], "scene changed but player did not move")
                motion = {"start": current["self"], "end": moved["self"]}
                if not game.options.course:
                    motion["changed_pixels"] = garden_motion(first, decoded)
        stamps.append([last, time.monotonic() - start, len(image)])
        if len(stamps) in {1, count}:
            (game.out / f"frame-{last}.jpg").write_bytes(image)
        if len(stamps) == count:
            return {
                "width": width,
                "height": height,
                "frames": stamps,
                "motion": motion,
                "fps": (count - 1) / (stamps[-1][1] - stamps[0][1]),
            }
    raise AssertionError(f"Only {len(stamps)} decodable native frames; expected {count}")


if __name__ == "__main__":
    options = arguments(__doc__).parse_args()
    require(options.render or options.window, "pass --render or --window")
    with Game(options) as run:
        result = frames(run)
        (run.out / "frames.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
