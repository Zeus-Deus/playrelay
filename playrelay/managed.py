"""One host-owned, player-only session per managed MCP process."""

import hashlib
import json
import os
import selectors
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path

# Pin the spectator projection before an update, not on the first watch request.
from playrelay import sessions, viewer
from playrelay.client import Client, RelayError
from playrelay.record import MAX_FPS, MAX_SECONDS, SUFFIXES, Recording
from playrelay.version import RELEASE
from playrelay.wire import in_use
from protocol.operations import ROLES


def _tool(description, read_only=False):
    return {
        "description": description,
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "readOnly": read_only,
    }


# These are local host operations. Never send them across the game protocol.
BROKER_MODULES = (
    "__init__",
    "__main__",
    "broker",
    "client",
    "wire",
    "director",
    "media",
    "version",
    "contracts",
)
PROTOCOL_MODULES = ("__init__", "operations", "seat")

# Keep the original absolute pathname: an updater can unlink even the host's cwd.
_BASE = Path(__file__).absolute().parents[1]
_SOURCES = (
    *(
        _BASE / "playrelay" / f"{name}.py"
        for name in (
            *BROKER_MODULES,
            "managed",
            "seats",
            "mcp_server",
            "sessions",
            "record",
            "gpu",
            "tailnet",
            "child",
        )
    ),
    *(_BASE / "protocol" / f"{name}.py" for name in PROTOCOL_MODULES),
    Path(viewer.__file__),
    _BASE / "playrelay/compose.yaml",
    *(_BASE / name for name in ("plugin.json", "mcp.json", "__main__.py") if (_BASE / name).is_file()),
)
RECOVERY = (
    "Keep live games connected. Run playrelay sessions and match your saved owner_id and session_id. "
    "For your own seat, use playrelay call PLAYER observe with player.json beside your saved adapter_ticket. "
    "Do not start a second broker. When idle, reconnect PlayRelay MCP or use playrelay preview --spectator."
)
_PLAY = (
    "Perform the changed behaviour as a player with relay_pursue or relay_plan, then confirm the result "
    "with relay_observe. Call relay_stop when finished."
)
_RELOAD = "PlayRelay installation changed. " + RECOVERY


def _installation():
    # Metadata only: never import or execute the replacement to check its version.
    try:
        return tuple((s.st_dev, s.st_ino, s.st_ctime_ns) for s in (path.stat() for path in _SOURCES))
    except OSError:
        return None


def _build():
    """Short content identity. Two installs of one release can still hold different code."""
    digest = hashlib.sha256()
    try:
        for package in ("playrelay", "protocol"):
            for path in sorted((_BASE / package).rglob("*.py")):
                digest.update(
                    path.relative_to(_BASE).as_posix().encode() + b"\0" + path.read_bytes() + b"\0"
                )
    except OSError:
        return "unknown"
    return digest.hexdigest()[:12]


def _cli():
    if (_BASE / "__main__.py").is_file():
        return shlex.join((sys.executable, "-IB", str(_BASE)))
    return shlex.join((sys.executable, "-IB", "-m", "playrelay"))


_LOADED = _installation()
BUILD = _build()


def _reload_required():
    return _LOADED is None or _installation() != _LOADED


LIFECYCLE = {
    "sessions": _tool(
        "List live local managed brokers and resource use. Use status to list the seats of this process.",
        True,
    ),
    "status": _tool(
        "Check this first to play-test: is a game connected, and what to do next. Also reports idle_s "
        "(time since anyone played or watched), version, build and reload_required. Does not start anything.",
        True,
    ),
    "start": _tool(
        "Start here to play-test a change as a player. If the user wants to play it themselves, don't start a seat: export a "
        "finished build and run this installation's cli with `play BUILD`, plus `--on DEVICE` for another of their "
        "computers. Otherwise this opens your own private seat and returns its name: pass seat to "
        "every later relay call, because other chats play their own games here. Pass seat to start to reuse yours. For a trusted, initialized project, a coding agent "
        "can launch with this installation's CLI; use the cli field from relay_status rather than an unrelated "
        "playrelay on PATH, then run `run PROJECT --ticket PATH`. Managed adapters sync on launch. "
        "Use the returned adapter_ticket path without reading it. After the game is attached, a browser link "
        "uses the sibling human.json or spectator.json with this installation's `view` command; view is persistent and does not "
        "exit. Do not use preview for an already-started session because preview creates a separate broker. "
        "Give the user the printed link exactly as it is. An https link opens on any of their own Tailscale "
        "devices, including a phone, so do not add an SSH command. A 127.0.0.1 link opens on this computer "
        "only; stderr says why. Never expose the station publicly. Check status and describe the game. "
        "Only when explicitly requested, backend=compose starts the bundled Docker Compose broker instead."
    ),
    "stop": _tool(
        "Call with your seat when play-testing is finished, so an unused game does not keep holding memory. Disconnects "
        "the game and retires this server's broker and tickets. The game may exit on disconnect. A game its chat leaves "
        "unused, by default for 30 minutes, is closed this way when other jobs wait for the graphics card."
    ),
    "record": _tool(
        "Save what the player sees as a small, compressed video. Returns at once and records in the "
        "background while you play; stop=true finishes early, and relay_status shows the clip. Use this for "
        "footage instead of saving frames one by one: raw frames take hundreds of times more space. If you "
        "must render frames with a game's own tool, pipe them straight into a video encoder, with a lossless "
        "codec when exact pixels matter. Needs ffmpeg 5.1 or newer and a game that shows a picture. No sound."
    ),
}


LIFECYCLE["start"]["inputSchema"]["properties"]["backend"] = {
    "type": "string",
    "enum": ["native", "compose"],
}


LIFECYCLE["record"]["inputSchema"]["properties"] = {
    "path": {"type": "string", "description": f"New absolute file: {', '.join(SUFFIXES)}."},
    "seconds": {"type": "integer", "minimum": 1, "maximum": MAX_SECONDS, "description": "Default 60."},
    "fps": {"type": "integer", "minimum": 1, "maximum": MAX_FPS, "description": "Default 30."},
    "stop": {"type": "boolean", "description": "Finish the current clip now. Pass it alone."},
}


def valid_options(op, args):
    if op == "record":
        return args == {"stop": True} or "path" in args and args.keys() <= {"path", "seconds", "fps"}
    return not args or (
        op == "start" and args.keys() == {"backend"} and args["backend"] in ("native", "compose")
    )


def _identity(path):
    info = path.lstat()
    return info.st_dev, info.st_ino, info.st_ctime_ns


def _private(info, *, directory=False):
    kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not kind or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RelayError("invalid_ticket")
    return info.st_dev, info.st_ino, info.st_ctime_ns


def _load_role(path, identity, role):
    # Pin the checked file through parsing, even if a pathname is replaced during startup.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as file:
        if _private(os.fstat(file.fileno())) != identity:
            raise RelayError("invalid_ticket")
        client = Client(file)
        if client.role != role or _identity(path) != identity:
            raise RelayError("invalid_ticket")
        return client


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
        self._owner = sessions.identity()
        self._publication: sessions.Publication | None = None
        self.default_backend = "compose" if compose else "native"
        self.backend = self.default_backend
        self._lock = threading.Lock()
        self._closed = False
        self._root: Path | None = None
        self._process: subprocess.Popen | None = None
        self._code: tempfile.TemporaryDirectory | None = None
        self._client: Client | None = None
        self._files = {}
        self._clip: Recording | None = None
        self._clips = threading.Lock()  # Finishing a file must not hold up play.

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
            "playrelay": BROKER_MODULES,
            "protocol": PROTOCOL_MODULES,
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
            "RELAY_HOST_RELEASE": RELEASE,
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
        if self.backend == "compose":
            return self._compose(_BASE, root)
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
            "--host-release",
            RELEASE,
        ]
        return subprocess.Popen(
            argv,
            cwd=_BASE,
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
            ready = _ready(self._process.stdout, 60 if self.backend == "compose" else 8)
            if _reload_required():
                raise RelayError("reload_required", _RELOAD)
            if not ready:
                raise RelayError(
                    "start_failed", f"{self.backend} broker did not become ready. Check the runtime."
                )
            files = [seat / f"{r}.json" for r in (*ROLES, "adapter") if r != "developer"]
            _private(self._root.lstat(), directory=True)
            _private(seat.lstat(), directory=True)
            self._files = {p: _private(p.lstat()) for p in [*files, seat / ".gitignore"]}
            player = seat / "player.json"
            self._client = _load_role(player, self._files[player], "player")
            if sys.platform == "linux":
                path = seat / "spectator.json"
                spectator = _load_role(path, self._files[path], "spectator")
                self._publication = sessions.Publication(
                    self._owner["owner_id"], self.backend, self._process, spectator
                )
            return self._status()
        except BaseException:
            self._stop()
            raise

    def _stop(self):
        if self._clip is not None:
            self._clip.stop()
        if self._publication is not None:
            self._publication.close()
            self._publication = None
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
        self.backend = self.default_backend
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
        status = {
            **self._owner,
            "framework": RELEASE,
            "build": BUILD,
            "cli": _cli(),
            "backend": self.backend,
            "running": False,
            "attached": False,
            "next": "Call relay_start, then launch the game with the cli field.",
        }
        if self._client is not None:
            assert self._root is not None
            try:
                description = self._client.call("describe")
                status["attached"] = True
                release = description.get("adapter_release")
                status["adapter_release"] = (
                    release if isinstance(release, str) and len(release) <= 32 else None
                )
            except RelayError as exc:
                if exc.code != "no_game":
                    raise
                if exc.details.get("framework") != RELEASE:
                    raise RelayError(
                        "host_stale", "Reload PlayRelay before starting another game."
                    ) from None
            ticket = self._root / "seat" / "adapter.json"
            _private(self._root.lstat(), directory=True)
            _private(ticket.parent.lstat(), directory=True)
            if _private(ticket.lstat()) != self._files[ticket]:
                raise RelayError("invalid_ticket")
            status.update(
                running=True,
                adapter_ticket=str(ticket),
                next="Launch the game: run the cli field with `run PROJECT --ticket` and adapter_ticket.",
            )
            if self._publication is not None:
                status["session_id"] = self._publication.session_id
            if status["attached"]:
                status["next"] = _PLAY
                self._presence(status)
        if self._clip is not None:
            status["clip"] = self._clip.facts()
        if _reload_required():
            status.update(reload_required=True, next=_RELOAD)
        return status

    def _record(self, stop=False, **options):
        with self._clips:
            clip, client = self._clip, self._client
            if stop:
                if clip is None:
                    raise RelayError("not_recording", "Pass a path to start a clip.")
                return clip.stop()
            if client is None:
                raise RelayError("not_running", "Call relay_start first, then connect a development game.")
            if clip is not None and clip.facts()["recording"]:
                raise RelayError("already_recording", "Finish the current clip with stop=true first.")
            # If the seat closes meanwhile, its broker is gone and the clip ends by itself.
            self._clip = Recording(client.call, **options)
            return self._clip.facts()

    def unused(self, limit):
        """Seconds since anyone played or watched, 0 while in use, None without a game that answers."""
        publication = self._publication
        if publication is None:
            return None
        try:
            idle = publication.spectator.call("presence")["idle_s"]
            # A keyboard at the game itself never reaches the broker. Only the game knows.
            return 0 if idle >= limit and in_use(publication.spectator.call("observe")) else idle
        except RelayError:
            return None

    def _presence(self, status):
        if self._publication is None:
            return
        with suppress(RelayError):
            idle = self._publication.spectator.call("presence")["idle_s"]
            status["idle_s"] = idle
            if idle >= 900:
                status["next"] = (
                    f"Nobody has played or watched for {idle // 60} minutes and the game still holds "
                    "memory. Call relay_stop if you are finished."
                )

    def call(self, op, **args):
        if os.getpid() != self._owner["owner_pid"] or self._closed:
            raise RelayError("disconnected")
        if op in LIFECYCLE and not valid_options(op, args):
            raise RelayError("invalid_arguments")
        # Discovery is independent of this owner's broker, even if a peer stalls.
        if op == "sessions":
            try:
                return sessions.catalog()
            except OSError:
                raise RelayError("lifecycle_error", "Cannot discover local sessions.") from None
        if op == "record":
            try:
                return self._record(**args)
            except (OSError, subprocess.SubprocessError):
                raise RelayError("record_failed", "Cannot start ffmpeg or write there.") from None
        with self._lock:
            if self._closed:
                raise RelayError("disconnected")
            if op in LIFECYCLE:
                try:
                    if op == "stop" or (self._process and self._process.poll() is not None):
                        self._stop()
                    if op == "start":
                        if _reload_required():
                            raise RelayError("reload_required", _RELOAD)
                        backend = args.get("backend", self.backend)
                        if backend != self.backend and (
                            self._process is not None or self.default_backend == "compose"
                        ):
                            raise RelayError(
                                "backend_conflict", "Do not switch a running or Compose-only broker."
                            )
                        if self._process is None:
                            self.backend = backend
                            return self._start()
                    return self._status()
                except (OSError, subprocess.SubprocessError):
                    raise RelayError(
                        "lifecycle_error", "Check broker startup and session cleanup."
                    ) from None
            client = self._client
            if client is None or self._process is None or self._process.poll() is not None:
                raise RelayError("not_running", "Call relay_start first, then connect a development game.")
        # Never hold the lifecycle lock across a game wait. Never retry against a new generation.
        return client.call(op, **args)

    @property
    def running(self):
        return self._process is not None

    def close(self):
        if os.getpid() != self._owner["owner_pid"]:
            return
        with self._lock:
            self._closed = True
            self._stop()
