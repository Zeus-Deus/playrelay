"""Local discovery for managed owners. No persistent records or ticket exchange."""

import errno
import hashlib
import json
import os
import re
import secrets
import socket
import socketserver
import struct
import sys
import threading
import time
from pathlib import Path
from typing import cast

from playrelay import gpu
from playrelay.client import Client, RelayError
from playrelay.wire import RESPONSE_LIMIT, decode, encode, result
from protocol.operations import VERSION

_ID = re.compile("[0-9a-f]{24}")
_WATCH = {"frame": b"f", "observe": b"o"}


def _namespace():
    # Abstract sockets are kernel-owned and disappear with the last open fd.
    # HOME also separates disposable test environments from the user's session.
    home = Path.home().stat()
    scope = f"{os.getuid()}:{home.st_dev}:{home.st_ino}".encode()
    return "playrelay.v1." + hashlib.sha256(scope).hexdigest()[:24] + "."


def _peer(sock):
    pid, uid, _ = struct.unpack("iII", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != os.geteuid() or pid <= 0:
        raise RelayError("forbidden")
    return pid


def _usage(pid):
    # Only called by the owner for itself and its direct, unreaped child.
    fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()
    return {
        "rss_bytes": int(fields[21]) * os.sysconf("SC_PAGE_SIZE"),
        "cpu_ms": (int(fields[11]) + int(fields[12])) * 1000 // os.sysconf("SC_CLK_TCK"),
    }


def _identity(owner_id, pid):
    return {"owner_id": owner_id, "owner_pid": pid, "label": f"player-{owner_id[:8]}"}


def identity():
    return _identity(secrets.token_hex(12), os.getpid())


def _read(sock, limit, timeout):
    # One half-closed request per connection. A drip feed cannot extend the deadline.
    deadline = time.monotonic() + timeout
    data = bytearray()
    while len(data) <= limit:
        sock.settimeout(max(0, deadline - time.monotonic()))
        chunk = sock.recv(min(65536, limit + 1 - len(data)))
        if not chunk:
            return bytes(data)
        data.extend(chunk)
    raise RelayError("too_large")


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            command = _read(self.request, 25, 0.5)
            server = cast(Publication, self.server)
            data = server.snapshot() if command == b"?" else server.watch(command)
            self.request.settimeout(1)
            self.request.sendall(encode({"v": VERSION, **data}))
        except (OSError, RelayError):
            pass


class Publication(socketserver.ThreadingMixIn, socketserver.TCPServer):
    """One read-only endpoint per live broker, never a lifecycle command channel."""

    daemon_threads = True
    address_family = getattr(socket, "AF_UNIX", socket.AF_UNSPEC)

    def __init__(self, owner_id, backend, process, spectator):
        self.session_id = secrets.token_hex(12)
        self.started = time.monotonic()
        self.backend = backend
        self.process = process
        self.spectator = spectator
        self.slots = threading.BoundedSemaphore(6)
        try:
            super().__init__("\0" + _namespace() + owner_id, _Handler)
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                raise RelayError("owner_conflict") from None
            raise
        try:
            threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()
        except BaseException:
            self.server_close()
            raise

    def verify_request(self, request, client_address):
        try:
            _peer(request)
            return True
        except (OSError, RelayError):
            return False

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def snapshot(self):
        if self.process.poll() is not None:
            raise RelayError("not_running")
        # presence is broker-local: discovery neither reaches the game nor counts as watching it.
        attached = True
        idle = {}
        try:
            idle = {"idle_s": self.spectator.call("presence")["idle_s"]}
        except RelayError as exc:
            if exc.code != "no_game":
                raise
            attached = False
        worker = _usage(self.process.pid)
        if self.process.poll() is not None:
            raise RelayError("not_running")
        return {
            "session_id": self.session_id,
            "backend": self.backend,
            "attached": attached,
            **idle,
            "uptime_ms": int((time.monotonic() - self.started) * 1000),
            "owner": _usage(os.getpid()),
            "worker": worker,
        }

    def watch(self, command):
        if command[1:] != self.session_id.encode() or self.process.poll() is not None:
            raise RelayError("disconnected")
        try:
            if command[:1] == _WATCH["frame"]:
                frame = self.spectator.call("frame")
                if type(frame.get("number")) is int and isinstance(frame.get("jpeg"), str):
                    result = {"number": frame["number"], "jpeg": frame["jpeg"]}
                    if "age_ms" in frame:
                        result["age_ms"] = _number(frame["age_ms"])
                    return {"result": result}
            if command[:1] == _WATCH["observe"]:
                from playrelay.viewer import public_state

                try:
                    state = self.spectator.call("observe")
                    public = public_state(state)
                    if "tick" in state:
                        public["tick"] = _number(state["tick"])
                    return {"result": public}
                except ValueError:
                    raise RelayError("invalid_response") from None
        except RelayError as exc:
            if exc.code in ("no_game", "not_ready", "unsupported"):
                return {"error": {"code": exc.code}}
        raise RelayError("disconnected")

    def close(self):
        self.shutdown()
        self.server_close()


def _number(value):
    if type(value) is not int or not 0 <= value < 2**63:
        raise RelayError("invalid_response")
    return value


def _metrics(value):
    if not isinstance(value, dict):
        raise RelayError("invalid_response")
    return {key: _number(value.get(key)) for key in ("rss_bytes", "cpu_ms")}


def _exchange(owner_id, query, limit, timeout, expected_pid=None):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(timeout)
        sock.connect("\0" + _namespace() + owner_id)
        pid = _peer(sock)
        if expected_pid is not None and pid != expected_pid:
            raise RelayError("disconnected")
        sock.sendall(query)
        sock.shutdown(socket.SHUT_WR)
        return pid, decode(_read(sock, limit, timeout), limit)


def _row(owner_id, timeout):
    pid, data = _exchange(owner_id, b"?", 1024, timeout)
    backend = data.get("backend")
    session_id = data.get("session_id")
    if (
        backend not in ("compose", "native")
        or type(data.get("attached")) is not bool
        or not isinstance(session_id, str)
        or not _ID.fullmatch(session_id)
    ):
        raise RelayError("invalid_response")
    worker = "broker" if backend == "native" else "compose_launcher"
    return {
        **_identity(owner_id, pid),
        "backend": backend,
        "session_id": session_id,
        "running": True,
        "attached": data["attached"],
        **({"idle_s": _number(data["idle_s"])} if "idle_s" in data else {}),
        "uptime_ms": _number(data.get("uptime_ms")),
        "resources": {"owner": _metrics(data.get("owner")), worker: _metrics(data.get("worker"))},
    }


def catalog():
    if sys.platform != "linux":
        raise RelayError("unsupported", "Local discovery needs Linux.")
    prefix = b"@" + _namespace().encode()
    owners = set()
    with Path("/proc/net/unix").open("rb") as sockets:
        for line in sockets:
            fields = line.rstrip(b"\n").split(maxsplit=7)
            if len(fields) == 8 and fields[7].startswith(prefix):
                owner_id = fields[7][len(prefix) :].decode("ascii", errors="replace")
                if _ID.fullmatch(owner_id):
                    owners.add(owner_id)
    rows = []
    deadline = time.monotonic() + 2
    for owner_id in sorted(owners):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            rows.append(_row(owner_id, min(remaining, 0.4)))
        except (OSError, RelayError):
            # Broker exited, owner busy, wrong uid or malformed response.
            continue
    try:
        queue = gpu.status()
        if queue["waiting"] or queue["running"]:
            return {"sessions": rows, "render_queue": queue}
    except (OSError, RelayError):
        # Discovery remains available if this host has no shared queue directory.
        pass
    return {"sessions": rows}


def unused(least=900):
    """Running games nobody has played or watched for a while. Names no project and closes nothing."""
    try:
        rows = catalog()["sessions"]
    except (
        OSError,
        RelayError,
        RuntimeError,
    ):  # No home folder, for example. Advice must never cost a job its place.
        return []
    return [
        {"label": row["label"], "unused_min": row["idle_s"] // 60}
        for row in rows
        if row.get("idle_s", 0) >= least
    ]


class Spectator:
    """Viewer adapter pinned to one owner process and broker generation."""

    role = "spectator"

    def __init__(self, owner_id):
        if sys.platform != "linux":
            raise RelayError("unsupported")
        if not isinstance(owner_id, str) or not _ID.fullmatch(owner_id):
            raise RelayError("invalid_owner")
        try:
            row = _row(owner_id, 1)
        except (OSError, RelayError):
            raise RelayError("not_running", "Check playrelay sessions for a live owner.") from None
        self.owner_id = owner_id
        self.pid = row["owner_pid"]
        self.session = row["session_id"].encode()

    def alive(self):
        try:
            return _row(self.owner_id, 7)["session_id"].encode() == self.session
        except TimeoutError:
            return True
        except (OSError, RelayError):
            return False

    def call(self, op, **args):
        if op not in _WATCH or args:
            raise RelayError("forbidden")
        try:
            _, reply = _exchange(self.owner_id, _WATCH[op] + self.session, RESPONSE_LIMIT, 7, self.pid)
        except (OSError, RelayError):
            raise RelayError("disconnected") from None
        return result(reply)


def run(options):
    if options.command == "sessions":
        print(json.dumps(catalog(), indent=2))
    else:
        from playrelay.viewer import serve

        if not 0 <= options.port <= 65535:
            raise RelayError("invalid_port")
        viewer = Spectator(options.owner_id)
        serve(
            cast(Client, viewer),
            port=options.port,
            share=options.share,
            discover=False,
            ready=lambda url: print(url, flush=True),
        )
    return 0
