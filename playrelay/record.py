"""Record what a player sees as a normal, small video. ffmpeg compresses it while the game plays."""

import base64
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from playrelay.wire import RelayError

SUFFIXES = (".mp4", ".mkv", ".webm")
MAX_SECONDS = 1800
MAX_FPS = 60
# The picture can come back after these. Any other refusal ends the clip.
_LOST = ("not_ready", "busy", "timeout")
# Pictures arrive as JPEG. Video players expect even sizes and HD colours.
_FILTER = "scale=ceil(iw/2)*2:ceil(ih/2)*2:in_color_matrix=bt601:out_color_matrix=bt709:out_range=tv"
_COLOURS = (
    "-colorspace",
    "bt709",
    "-color_primaries",
    "bt709",
    "-color_trc",
    "bt709",
    "-color_range",
    "tv",
)


def _whole(value, most):
    return type(value) is int and 1 <= value <= most


class Recording:
    """One clip in the background. It keeps real time: a missing picture repeats the last one."""

    def __init__(self, call, path, *, seconds=60, fps=30):
        target = Path(path) if isinstance(path, str) else Path()
        if not (target.is_absolute() and target.suffix in SUFFIXES and target.parent.is_dir()):
            raise RelayError(
                "invalid_arguments",
                f"path: use an absolute {', '.join(SUFFIXES)} file in an existing folder.",
            )
        if not _whole(seconds, MAX_SECONDS) or not _whole(fps, MAX_FPS):
            raise RelayError("invalid_arguments", f"Use 1-{MAX_SECONDS} seconds and 1-{MAX_FPS} fps.")
        if os.path.lexists(target):
            raise RelayError("file_exists", "Choose a new file. Recordings never overwrite one.")
        if not shutil.which("ffmpeg"):
            raise RelayError("missing_ffmpeg", "Install ffmpeg to record clips.")
        self._call, self.path, self._fps, self._total = call, target, fps, seconds * fps
        self._written = self._frozen = 0
        self._ended = self._error = None
        self._halt = threading.Event()
        image = self._picture()  # Refuse now, not in the background, when there is nothing to see.
        self._log = tempfile.TemporaryFile()
        # A game matters more than its recording. The encoder outlives a killed host just long
        # enough to finish the file, because its input then ends.
        polite = ["nice", "-n", "10"] if shutil.which("nice") else []
        self._encoder = subprocess.Popen(
            [*polite, "ffmpeg", "-v", "error", "-n", "-f", "image2pipe", "-c:v", "mjpeg"]
            + ["-framerate", str(fps), "-i", "-", "-vf", _FILTER, "-pix_fmt", "yuv420p", *_COLOURS]
            + [f"file:{target}"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=self._log,
            start_new_session=True,
        )
        self._thread = threading.Thread(target=self._run, args=(image,), daemon=True)
        self._thread.start()

    def _picture(self):
        return base64.b64decode(self._call("frame")["jpeg"])

    def _run(self, image):
        ended = "encoder_failed"
        try:
            ended = self._feed(image)
        except OSError:
            pass  # The encoder left early. Its own message says why.
        finally:
            self._finish(ended)

    def _feed(self, image):
        start = time.monotonic()
        lost = False
        while True:
            due = min(int((time.monotonic() - start) * self._fps) + 1, self._total)
            for _ in range(due - self._written):
                self._encoder.stdin.write(image)
                self._written += 1
                self._frozen += lost
            if self._written >= self._total:
                return "time"
            if self._halt.wait(max(0, start + self._written / self._fps - time.monotonic())):
                return "stopped"
            try:
                image, lost = self._picture(), False
            except RelayError as exc:
                if exc.code not in _LOST:
                    return exc.code
                lost = True

    def _finish(self, ended):
        try:
            self._encoder.stdin.close()
        except OSError:
            pass
        try:
            self._encoder.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self._encoder.kill()
            self._encoder.wait()
        if self._encoder.returncode:
            ended = "encoder_failed"
            self._log.seek(0)
            lines = self._log.read(4000).decode(errors="replace").strip().splitlines()
            self._error = lines[-1][:300] if lines else "ffmpeg stopped early."
        self._log.close()
        self._ended = ended

    def facts(self):
        facts = {
            "recording": self._ended is None,
            "path": str(self.path),
            "seconds": round(self._written / self._fps, 1),
        }
        if self._frozen:
            facts["without_picture_s"] = round(self._frozen / self._fps, 1)
        if self._ended is not None:
            facts["ended"] = self._ended
            facts["bytes"] = self.path.stat().st_size if self.path.is_file() else 0
        if self._error:
            facts["error"] = self._error
        return facts

    def wait(self, timeout=None):
        self._thread.join(timeout)

    def stop(self):
        self._halt.set()
        self.wait(30)
        return self.facts()
