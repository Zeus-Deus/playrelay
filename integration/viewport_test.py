"""Optional Pillow checks for the Signal Garden camera admission test."""

import unittest

from PIL import Image

from integration import capture


class Viewport(unittest.TestCase):
    def test_changing_only_the_hud_is_not_movement(self):
        self.assertTrue(hasattr(capture, "garden_motion"), "No check for a static garden with moving HUD")
        before = Image.new("RGB", (1280, 720), "grey")
        after = before.copy()
        after.paste("white", (0, 0, 1280, 70))
        with self.assertRaises(AssertionError):
            capture.garden_motion(before, after)
        after.paste("white", (610, 340, 655, 375))
        self.assertGreater(capture.garden_motion(before, after), 0)

    def test_admission_drains_queued_frames_after_last_compilation(self):
        self.assertTrue(hasattr(capture, "prewarm"), "first cached frame may still show shader work")
        from itertools import count

        frames = count(1)

        class Peer:
            def call(self, operation):
                if operation == "frame":
                    self.last = next(frames)
                    return {"number": self.last}
                return {"pending_assets": int(self.last == 3)}

        peer = Peer()
        self.assertGreaterEqual(capture.prewarm(peer, peer), 7)
