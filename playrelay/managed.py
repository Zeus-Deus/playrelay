"""One host-owned, player-only session per managed MCP process."""

import json
import os
import selectors
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path

from playrelay.client import Client, RelayError
from protocol.operations import ROLES


def _tool(description, read_only=False):
    return {
        "description": description,
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "readOnly": read_only,
    }


# These are local host operations. Never send them across the game protocol.
LIFECYCLE = {
    "status": _tool(
        "Check whether this broker is running and a game is attached. Does not start anything.", True
    ),
    "start": _tool(
        "Start or reuse this player's private broker. For a trusted, initialized project, a coding agent "
        "can run playrelay run PROJECT --ticket PATH in the background using the returned adapter_ticket "
        "path. Do not read the file. Check status then describe the game's actions."
    ),
    "stop": _tool(
        "Disconnect the game and retire this server's broker and tickets. The game may exit on disconnect."
    ),
}


def _identity(path):
    info = path.lstat()
    return info.st_dev, info.st_ino, info.st_ctime_ns


def _ready(stream, timeout):
    # Compose can split a line across multiple pipe writes. Bound both size and total wait.
    deadline = time.monotonic() + timeout
    line = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(stream, selectors.EVENT_READ)
        while len(line) < 512 and selector.select(deadline - time.monotonic()):
            chunk = os.read(stream.fileno(), 512 - len(line))
            if not chunk:
                break
            line.extend(chunk)
            if b"\n" in line:
                try:
                    return json.loads(line) == {"ready": True, "lab": False}
                except ValueError:
                    break
    return False


class ManagedPlayer:
    role = "player"

    def __init__(self, *, compose=False):
        self.backend = "compose" if compose else "native"
        self._lock = threading.Lock()
        self._closed = False
        self._root: Path | None = None
        self._process: subprocess.Popen | None = None
        self._code: tempfile.TemporaryDirectory | None = None
        self._client: Client | None = None
        self._files = {}

    def _compose(self, base: Path, root: Path):
        if sys.platform != "linux" or os.getuid() == 0:
            raise RelayError(
                "unsupported", "Compose needs a non-root Linux user with a local Docker Engine."
            )
        if not shutil.which("docker"):
            raise RelayError("missing_docker", "Install Docker with Compose or use native mode.")
        # Do not mount the checkout, site-packages, a Docker socket or the user's home.
        self._code = tempfile.TemporaryDirectory(prefix="relay-code-")
        code = Path(self._code.name).resolve()
        for package, files in {
            "playrelay": ("__init__", "__main__", "broker", "client", "wire"),
            "protocol": ("__init__", "operations", "seat"),
        }.items():
            (code / package).mkdir()
            for name in files:
                shutil.copyfile(base / package / f"{name}.py", code / package / f"{name}.py")
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(Path.home()),
            "RELAY_UID": str(os.getuid()),
            "RELAY_GID": str(os.getgid()),
            "RELAY_SESSION": str(root),
            "RELAY_CODE": str(code),
        }
        # Pin the local endpoint and ignore ambient Compose files and project names.
        argv = [
            "docker",
            "--host",
            "unix:///var/run/docker.sock",
            "compose",
            "--env-file",
            os.devnull,
            "--project-directory",
            str(root),
            "-f",
            str(base / "playrelay" / "compose.yaml"),
            "-p",
            root.name,
            "run",
            "--rm",
            "-T",
            "--no-deps",
            "broker",
        ]
        return subprocess.Popen(argv, cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def _launch(self, root: Path):
        base = Path(__file__).resolve().parent.parent
        if self.backend == "compose":
            return self._compose(base, root)
        argv = [
            sys.executable,
            "-E",
            "-s",
            "-B",
            "-m",
            "playrelay",
            "broker",
            str(root / "seat"),
            "--parent",
        ]
        return subprocess.Popen(
            argv,
            cwd=base,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

    def _start(self):
        if os.name != "posix":
            raise RelayError("unsupported", "Managed broker startup requires POSIX pipes and permissions.")
        self._root = Path(tempfile.mkdtemp(prefix="playrelay-")).resolve()
        seat = self._root / "seat"
        try:
            self._process = self._launch(self._root)
            # The broker announces readiness only after closing the last ticket file.
            if not _ready(self._process.stdout, 60 if self.backend == "compose" else 8):
                raise RelayError(
                    "start_failed", f"{self.backend} broker did not become ready. Check the runtime."
                )
            files = [seat / f"{r}.json" for r in (*ROLES, "adapter") if r != "developer"]
            self._files = {p: _identity(p) for p in [*files, seat / ".gitignore"]}
            self._client = Client(seat / "player.json")
            return self._status()
        except BaseException:
            self._stop()
            raise

    def _stop(self):
        proc = self._process
        if proc is not None:
            proc.stdin.close()
            proc.stdout.close()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
        self._process = None
        self._client = None
        if self._code is not None:
            self._code.cleanup()
            self._code = None
        if self._root is not None:
            # A crashed broker cannot revoke its files. Never remove replacements.
            for path, identity in self._files.items():
                with suppress(FileNotFoundError):
                    if _identity(path) == identity:
                        path.unlink()
            self._files.clear()
            with suppress(OSError):
                (self._root / "seat").rmdir()
            with suppress(OSError):
                self._root.rmdir()
            self._root = None

    def _status(self):
        status = {"backend": self.backend, "running": False, "attached": False}
        if self._client is not None:
            try:
                self._client.call("describe")
                status["attached"] = True
            except RelayError as exc:
                if exc.code != "no_game":
                    raise
            status.update(running=True, adapter_ticket=str(self._root / "seat" / "adapter.json"))
        return status

    def call(self, op, **args):
        with self._lock:
            if self._closed:
                raise RelayError("disconnected")
            if op in LIFECYCLE:
                if args:
                    raise RelayError("invalid_arguments")
                try:
                    if op == "stop" or (self._process and self._process.poll() is not None):
                        self._stop()
                    if op == "start" and self._process is None:
                        return self._start()
                    return self._status()
                except (OSError, subprocess.SubprocessError):
                    raise RelayError(
                        "lifecycle_error", "Check broker startup and session cleanup."
                    ) from None
            client = self._client
            if client is None or self._process.poll() is not None:
                raise RelayError("not_running", "Call relay_start first, then connect a development game.")
        # Never hold the lifecycle lock across a game wait. Never retry against a new generation.
        return client.call(op, **args)

    def close(self):
        with self._lock:
            self._closed = True
            self._stop()
