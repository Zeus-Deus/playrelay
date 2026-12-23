"""Tie a program's life to the process that started it."""

import os
import sys

# Runs between fork and the real program, which keeps this PID. The kernel then stops that
# program if its owner dies without cleaning up, so a crash cannot leave it behind.
# This covers the direct child only: compilers started by a build script finish on their own.
_BOUND = """
import os, signal, sys
try:
    import ctypes
    ctypes.CDLL(None).prctl(1, signal.SIGTERM)
except Exception:
    pass  # Best effort. The owner's own cleanup does not depend on it.
if os.getppid() != int(sys.argv[1]):
    sys.exit(1)
os.execvp(sys.argv[2], sys.argv[2:])
"""


def bound(command):
    if sys.platform != "linux":
        return list(command)
    return [sys.executable, "-IBS", "-c", _BOUND, str(os.getpid()), *command]
