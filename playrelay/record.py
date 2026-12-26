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

SUFFIXES = (".mp4", ".mkv")
MAX_SECONDS = 1800
MAX_FPS = 60
# A game without a picture for a moment is still there. Any other failure may be a level change or a
# full broker, so it ends the clip only when it lasts.
_LOST = ("not_ready", "busy", "timeout")
_GONE_S = 5
_CLOSE_S = 30
# Each picture is stamped when it arrives, so a slow encoder costs pictures, never time or a backlog.
# A finer clock than this would mark the file as needing a decoder that phones do not have.
_INPUT = f"-use_wallclock_as_timestamps 1 -f image2pipe -framerate {MAX_FPS} -c:v mjpeg -i -".split()
# Pictures arrive as JPEG. Video players expect even sizes and HD colours.
_FILTER = "scale=ceil(iw/2)*2:ceil(ih/2)*2:in_color_matrix=bt601:out_color_matrix=bt709:out_range=tv"
# The result is often encoded again for sharing, and the first loss stays. 19 looks much better than the
# usual 23 for about twice the size. A complete picture every two seconds allows cuts without encoding.
# Reordered pictures (B-frames) would make a file that ends in a long still look too short to players.
_OUTPUT = (
    "-fps_mode vfr -c:v libx264 -preset veryfast -crf 19 -bf 0 -pix_fmt yuv420p "
    "-force_key_frames expr:gte(t,n_forced*2) "
    "-colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv"
).split()


def _whole(value, most):
    return type(value) is int and 1 <= value <= most


def _encodes():
    """Some builds of ffmpeg are too old or lack the encoder. Say so now, not after the play."""
    if not shutil.which("ffmpeg"):
        return False
    source = "-v error -f lavfi -i color=size=64x64:duration=0.1".split()
    try:
        test = subprocess.run(
            ["ffmpeg", *source, *_OUTPUT, "-f", "null", "-"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
        )
    except subprocess.TimeoutExpired:
        return True  # A busy computer, not a missing encoder.
    return test.returncode == 0


class Recording:
    """One clip in the background, in real time. While the picture is missing, the last one stays."""

    def __init__(self, call, path, *, seconds=60, fps=30):
        target = Path(path) if isinstance(path, str) else Path()
        if not (target.is_absolute() and target.suffix in SUFFIXES and target.parent.is_dir()):
            raise RelayError(
                "invalid_arguments",
                f"path: use an absolute {' or '.join(SUFFIXES)} file in an existing folder.",
            )
        if not _whole(seconds, MAX_SECONDS) or not _whole(fps, MAX_FPS):
            raise RelayError("invalid_arguments", f"Use 1-{MAX_SECONDS} seconds and 1-{MAX_FPS} fps.")
        if os.path.lexists(target):
            raise RelayError("file_exists", "Choose a new file. Recordings never overwrite one.")
        if not _encodes():
            raise RelayError(
                "missing_ffmpeg", "Install ffmpeg 5.1 or newer with H.264 (libx264) to record."
            )
        self._call, self.path, self._fps, self._limit = call, target, fps, seconds
        self._pictures = 0
        self._length = self._blind = 0.0
        self._ended = self._error = None
        self._halt = threading.Event()
        first = self._picture()  # Refuse now, not in the background, when there is nothing to see.
        self._log = tempfile.TemporaryFile()
        # A game matters more than its recording. The encoder outlives a killed host just long
        # enough to finish the file, because its input then ends.
        polite = ["nice", "-n", "10"] if shutil.which("nice") else []
        self._encoder = subprocess.Popen(
            [*polite, "ffmpeg", "-v", "error", "-n", *_INPUT, "-vf", _FILTER, *_OUTPUT, f"file:{target}"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=self._log,
            start_new_session=True,
        )
        self._thread = threading.Thread(target=self._run, args=first, daemon=True)
        self._thread.start()

    def _picture(self):
        frame = self._call("frame")
        return frame["number"], base64.b64decode(frame["jpeg"])

    def _run(self, number, image):
        ended = "encoder_failed"
        try:
            ended = self._feed(number, image)
        except OSError:
            pass  # The encoder left early. Its own message says why.
        finally:
            self._finish(ended)

    def _write(self, image):
        self._encoder.stdin.write(image)
        self._encoder.stdin.flush()
        self._pictures += 1

    def _feed(self, number, image):
        start = seen = due = time.monotonic()
        failing = ended = None
        self._write(image)
        while True:
            now = time.monotonic()
            due = max(due + 1 / self._fps, now)  # Never a burst after a slow moment.
            if not ended and now - start >= self._limit:
                ended = "time"
            if ended or self._halt.wait(min(due, start + self._limit) - now):
                now = time.monotonic()
                self._length = min(now - start, self._limit)
                if now - seen > 1:
                    self._blind += now - seen
                self._write(image)  # Without it the clip would end at its last change.
                return ended or "stopped"
            self._length = time.monotonic() - start
            try:
                latest, picture = self._picture()
            except RelayError as exc:
                now = time.monotonic()
                failing = None if exc.code in _LOST else failing or now
                if failing and now - failing >= _GONE_S:
                    ended = exc.code
                continue
            now = time.monotonic()
            if now - seen > 1:
                self._blind += now - seen
            seen, failing = now, None
            if latest != number:
                number, image = latest, picture
                self._write(image)

    def _finish(self, ended):
        try:
            self._encoder.stdin.close()
        except OSError:
            pass
        if self._encoder.wait():
            ended = "encoder_failed"
            self._log.seek(0)
            lines = self._log.read(4000).decode(errors="replace").strip().splitlines()
            self._error = lines[-1][:300] if lines else "ffmpeg stopped early. The file may not play."
        self._log.close()
        self._ended = ended

    def facts(self):
        facts = {
            "recording": self._ended is None,
            "path": str(self.path),
            "seconds": round(self._length, 1),
            "pictures": self._pictures,
            "fps": round(self._pictures / self._length, 1) if self._length else 0,
        }
        if self._blind:
            facts["without_picture_s"] = round(self._blind, 1)
        if self._ended is not None:
            facts["ended"] = self._ended
            facts["bytes"] = self.path.stat().st_size if self.path.is_file() else 0
        if self._error:
            facts["error"] = self._error
        return facts

    def wait(self, timeout=None):
        self._thread.join(timeout)

    def stop(self):
        """Finish the file. An encoder that cannot do that in time is ended, never left behind."""
        self._halt.set()
        self.wait(_CLOSE_S)
        if self._thread.is_alive():
            self._encoder.kill()
            self.wait(_CLOSE_S)
        return self.facts()
