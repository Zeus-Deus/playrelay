"""Record a running game over managed MCP while playing it, then check the video itself.

Written for the Latch fixture. It has no lights, so the check draws it unlit.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from integration.mcp_managed import call, connect


def probe(path):
    fields = "stream=width,height,pix_fmt,codec_name,nb_read_frames:format=duration"
    raw = subprocess.check_output(
        ["ffprobe", "-v", "error", "-count_frames", "-show_entries", fields, "-of", "json", path]
    )
    value = json.loads(raw)
    video = value["streams"][0]
    video["frames"] = int(video.pop("nb_read_frames"))
    return {**video, "seconds": float(value["format"]["duration"])}


def moved(path):
    """Mean difference per pixel between the first picture and the most different one after it."""
    size = 160 * 90
    raw = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", path, "-vf", "fps=2,scale=160:90", "-pix_fmt", "gray"]
        + ["-f", "rawvideo", "-"]
    )
    small = [raw[i : i + size] for i in range(0, len(raw), size)]
    return max(sum(abs(a - b) for a, b in zip(small[0], s, strict=True)) / size for s in small)


async def play(session, seconds):
    """Look around with the general player tools. Return how far the game's clock advanced."""
    view = await call(session, "observe")
    first = view["tick"]
    for turn in (60, -90, 45) * (seconds // 3):
        await call(session, "steer", lease=view["lease"], turn=turn, ticks=60)
        await asyncio.sleep(1)
    return (await call(session, "observe"))["tick"] - first


async def main(options):
    options.out.mkdir()
    async with connect() as session:
        ticket = (await call(session, "start"))["adapter_ticket"]
        with (options.out / "run.log").open("xb") as log:
            game = await asyncio.create_subprocess_exec(
                *(sys.executable, "-B", "-m", "playrelay", "run", options.project, "--ticket", ticket),
                *(
                    "--runtime",
                    options.runtime,
                    "--no-build",
                    "--render",
                    "--first-person",
                    "--size",
                    "1600x900",
                    "--startup",
                    "280",
                ),
                stdout=log,
                stderr=log,
                env={**os.environ, "UE_CmdLineArgs": '-ExecCmds="viewmode unlit"'},
            )
        try:
            for _ in range(600):
                if (await call(session, "status"))["attached"]:
                    break
                if game.returncode is not None:
                    raise AssertionError("the game ended before attaching")
                await asyncio.sleep(0.5)
            else:
                raise TimeoutError("game did not attach")
            await asyncio.sleep(5)
            clip = (options.out / "clip.mp4").resolve()
            quiet = await play(session, 9)
            started = await call(session, "record", path=str(clip), seconds=120)
            if not started["recording"]:
                raise AssertionError("record did not start")
            again = str(clip.with_name("other.mp4"))
            await call(session, "record", path=again, error="already_recording")
            busy = await play(session, 9)
            if not (await call(session, "status"))["clip"]["recording"]:
                raise AssertionError("status does not show the clip")
            done = await call(session, "record", stop=True)
            await call(session, "record", path=str(clip), error="file_exists")
            video = probe(clip)
            raw = video["width"] * video["height"] * 4 * video["frames"]
            report = {
                "clip": {k: v for k, v in done.items() if k != "path"},
                "video": video,
                "times_smaller_than_raw": round(raw / done["bytes"]),
                "picture_change": round(moved(clip), 1),
                "ticks_without_recording": quiet,
                "ticks_while_recording": busy,
            }
            print(json.dumps(report))
            if (video["width"], video["height"]) != (1600, 900):
                raise AssertionError("the picture does not have the asked size")
            if done["ended"] != "stopped" or abs(video["seconds"] - done["seconds"]) > 0.3:
                raise AssertionError("the clip does not keep real time")
            if done.get("without_picture_s", 0) > 1 or report["picture_change"] < 2:
                raise AssertionError("the clip does not show the play")
            # A clip still running when the seat closes must be finished, not lost.
            last = clip.with_name("last.mkv")
            await call(session, "record", path=str(last), seconds=120)
            await asyncio.sleep(3)
            await call(session, "stop")
            if probe(last)["seconds"] < 2:
                raise AssertionError("closing the seat lost the clip")
            if await asyncio.wait_for(game.wait(), 90):
                raise AssertionError("the game did not close cleanly")
        finally:
            if game.returncode is None:
                game.terminate()
                await game.wait()
    print("Clip: played while recording, small, in real time, and kept when the seat closed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="built first-person Unreal development project")
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="new private directory")
    asyncio.run(main(parser.parse_args()))
