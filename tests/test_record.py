"""Record what a player sees as a normal, small video."""

import base64
import json
import os
import shutil
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playrelay import record
from playrelay.wire import RelayError


def pictures(size, count=8):
    raw = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=10"]
        + ["-frames:v", str(count), "-f", "image2pipe", "-c:v", "mjpeg", "-"]
    )
    return [b"\xff\xd8" + part for part in raw.split(b"\xff\xd8")[1:]]


class Game:
    """Answers `frame` like a broker, and can lose its picture or leave."""

    def __init__(self, images):
        self.images, self.number, self.error = images, 0, None

    def call(self, op):
        assert op == "frame"
        if self.error:
            raise RelayError(self.error)
        self.number += 1
        image = self.images[self.number % len(self.images)]
        return {"number": self.number, "jpeg": base64.b64encode(image).decode()}


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg")
class Recording(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "clip.mp4"

    def begin(self, game, **options):
        clip = record.Recording(game.call, str(self.path), **options)
        self.addCleanup(clip.stop)
        return clip

    def probe(self):
        fields = "stream=width,height,pix_fmt,level:format=duration"
        raw = subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", fields, "-of", "json", self.path]
        )
        value = json.loads(raw)
        return value["streams"][0], float(value["format"]["duration"])

    def test_ends_by_itself_and_keeps_real_time(self):
        clip = self.begin(Game(pictures("321x181")), seconds=2)
        self.assertTrue(clip.facts()["recording"])
        clip.wait(10)
        facts = clip.facts()
        self.assertFalse(facts["recording"])
        self.assertEqual(facts["bytes"], self.path.stat().st_size)
        stream, duration = self.probe()
        self.assertAlmostEqual(duration, 2, delta=0.3)
        self.assertEqual((stream["width"], stream["height"]), (322, 182))
        self.assertEqual(stream["pix_fmt"], "yuv420p")
        self.assertLessEqual(stream["level"], 42, "phones cannot play this")

    def test_a_clip_can_be_cut_without_encoding_it_again(self):
        clip = self.begin(Game(pictures("320x180")), seconds=5)
        clip.wait(12)
        raw = subprocess.check_output(
            ["ffprobe", "-v", "error", "-skip_frame", "nokey", "-show_entries", "frame=pts_time"]
            + ["-of", "csv=p=0", self.path],
            text=True,
        )
        starts = [float(line.strip(",")) for line in raw.split()]
        self.assertGreaterEqual(len(starts), 2)
        self.assertLess(max(b - a for a, b in zip(starts, starts[1:], strict=False)), 2.5)
        self.assertAlmostEqual(
            clip.facts()["fps"], clip.facts()["pictures"] / clip.facts()["seconds"], delta=1
        )

    def test_stop_finishes_a_playable_file(self):
        clip = self.begin(Game(pictures("320x180")), seconds=60)
        time.sleep(1)
        self.assertFalse(clip.stop()["recording"])
        self.assertAlmostEqual(self.probe()[1], 1, delta=0.4)

    def test_survives_a_lost_picture_and_a_new_picture_size(self):
        game = Game(pictures("640x360"))
        clip = self.begin(game, seconds=60)
        time.sleep(0.5)
        game.error = "not_ready"
        time.sleep(0.5)
        game.images, game.error = pictures("320x180"), None
        time.sleep(0.5)
        self.assertNotIn("error", clip.stop())
        stream, duration = self.probe()
        self.assertEqual(stream["width"], 640)
        self.assertAlmostEqual(duration, 1.5, delta=0.5)

    def test_keeps_the_clip_when_the_game_leaves(self):
        game = Game(pictures("320x180"))
        clip = self.begin(game, seconds=60)
        time.sleep(0.5)
        game.error = "no_game"
        with patch.object(record, "_GONE_S", 0.5):
            clip.wait(5)
        facts = clip.facts()
        self.assertEqual(facts["ended"], "no_game")
        self.assertAlmostEqual(self.probe()[1], facts["seconds"], delta=0.2)

    def test_a_picture_lost_until_the_end_does_not_shorten_the_clip(self):
        game = Game(pictures("320x180"))
        clip = self.begin(game, seconds=60)
        time.sleep(0.5)
        game.error = "not_ready"
        time.sleep(2)
        self.assertGreater(clip.stop()["without_picture_s"], 1.5)
        self.assertAlmostEqual(self.probe()[1], 2.5, delta=0.4)

    def test_keeps_up_with_the_asked_frame_rate(self):
        game = Game(pictures("320x180"))
        answer = game.call
        game.call = lambda op: time.sleep(0.01) or answer(op)
        clip = self.begin(game, seconds=60, fps=30)
        time.sleep(3)
        self.assertGreater(clip.stop()["pictures"], 72)  # Sleeping after each call gives 69.

    def test_a_level_change_does_not_end_the_clip(self):
        game = Game(pictures("320x180"))
        clip = self.begin(game, seconds=60)
        for code in ("no_game", "unavailable"):
            game.error = code
            time.sleep(0.6)
            game.error = None
            time.sleep(0.3)
        self.assertEqual(clip.stop()["ended"], "stopped")
        self.assertAlmostEqual(self.probe()[1], 1.8, delta=0.5)

    def test_an_encoder_that_hangs_is_ended_with_the_clip(self):
        stuck = self.path.with_name("ffmpeg")
        stuck.write_text('#!/bin/sh\ncase "$*" in *lavfi*) exit 0;; esac\nexec sleep 60\n')
        stuck.chmod(0o700)
        game = Game(pictures("1280x720"))
        with patch.dict(os.environ, PATH=f"{stuck.parent}:{os.environ['PATH']}"):
            clip = self.begin(game, seconds=60)
        time.sleep(1)
        with patch.object(record, "_CLOSE_S", 0.5):
            facts = clip.stop()
        self.assertFalse(facts["recording"])
        self.assertIn("error", facts)
        self.assertIsNotNone(clip._encoder.poll())

    def test_refuses_without_a_picture_and_leaves_no_file(self):
        game = Game([])
        game.error = "not_ready"
        with self.assertRaises(RelayError) as error:
            self.begin(game, seconds=5)
        self.assertEqual(error.exception.code, "not_ready")
        self.assertFalse(self.path.exists())

    def test_never_overwrites_and_wants_a_clear_path(self):
        game = Game(pictures("320x180"))
        self.path.write_text("mine")
        with self.assertRaises(RelayError) as error:
            self.begin(game, seconds=5)
        self.assertEqual(error.exception.code, "file_exists")
        self.assertEqual(self.path.read_text(), "mine")
        for path in (
            "clip.mp4",
            str(self.path.parent / "missing" / "clip.mp4"),
            str(self.path.parent / "clip"),
        ):
            with self.subTest(path=path), self.assertRaises(RelayError) as error:
                record.Recording(game.call, path, seconds=5)
            self.assertEqual(error.exception.code, "invalid_arguments")


class WithoutEncoder(unittest.TestCase):
    def test_says_what_to_install(self):
        with TemporaryDirectory() as tmp, patch.object(record.shutil, "which", return_value=None):
            with self.assertRaises(RelayError) as error:
                record.Recording(Game([b""]).call, f"{tmp}/clip.mp4", seconds=5)
        self.assertEqual(error.exception.code, "missing_ffmpeg")

    @unittest.skipUnless(os.name == "posix", "shell script")
    def test_refuses_a_build_that_cannot_make_the_file(self):
        with TemporaryDirectory() as tmp:
            old = Path(tmp) / "ffmpeg"
            old.write_text("#!/bin/sh\nexit 1\n")
            old.chmod(0o700)
            with patch.dict(os.environ, PATH=f"{tmp}:{os.environ['PATH']}"):
                with self.assertRaises(RelayError) as error:
                    record.Recording(Game([b""]).call, f"{tmp}/clip.mp4", seconds=5)
        self.assertEqual(error.exception.code, "missing_ffmpeg")
