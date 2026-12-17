import unittest
from base64 import b64encode
from importlib.util import find_spec
from io import BytesIO

from playrelay import diagnostics
from playrelay.projects import run
from playrelay.wire import RelayError


class Readiness(unittest.TestCase):
    def test_reject_replacement_between_frame_and_audio(self):
        class Viewer:
            generation = 0

            def call(self, operation, **args):
                if operation == "describe":
                    self.generation += 1
                    return {"attachment": str(self.generation), "capabilities": ["audio"]}
                return {"rate": 44100, "channels": 2, "pcm": "AAAAAA==", "number": 1}

        import time

        with self.assertRaises(RelayError) as error:
            run.check_media(Viewer(), video=False, audio=True, deadline=time.monotonic() + 2)
        self.assertEqual(error.exception.code, "stale_attachment")

    def test_require_advancing_media_not_a_capability(self):
        self.assertTrue(hasattr(run, "check_media"))
        with self.assertRaises(RelayError) as error:
            run.check_media(None, video=True, audio=False, deadline=0)
        self.assertEqual(error.exception.code, "media_timeout")
        self.assertEqual(error.exception.details["pending"], ["frame"])

    @unittest.skipUnless(find_spec("PIL"), "Install the media extra to decode frames")
    def test_reject_incomplete_jpeg_and_decode_real_pixels(self):
        from PIL import Image

        self.assertTrue(hasattr(run, "decode_frame"))
        stream = BytesIO()
        Image.new("RGB", (40, 35), "green").save(stream, format="JPEG")
        raw = stream.getvalue()
        self.assertEqual(run.decode_frame(b64encode(raw).decode()), (40, 35))
        for bogus in (raw[:24] + raw[-2:], b"\xff\xd8image\xff\xd9", raw[:-40]):
            with self.assertRaises(RelayError):
                run.decode_frame(b64encode(bogus).decode())

    def test_profiler_names_stalled_stage_and_preserves_a_recovered_drop(self):
        report = diagnostics._Report()
        for i in range(3):
            report.profile(
                {
                    "tick": 123 + i,
                    "samples": 0,
                    "video": {"presented": 20 + i, "copied": 12, "encoded": 9, "acknowledged": 8},
                    "delivery": {
                        "age_ms": 1800 + i * 500,
                        "expired": 0,
                        "number": 10,
                        "label": "do-not-keep",
                    },
                }
            )
        data = report.summary()
        self.assertIn("video_stalled", data["findings"])
        finding = data["findings"]["video_stalled"]
        self.assertEqual((finding["count"], finding["first"]["stage"]), (1, "readback"))
        report.profile({"tick": 133, "samples": 0, "delivery": {"age_ms": 12, "number": 11}})
        self.assertEqual(data["findings"]["video_stalled"], finding)
        self.assertNotIn("do-not-keep", str(data))
