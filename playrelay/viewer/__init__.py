"""One loopback browser, one client. Broker credentials stay in this process."""

from __future__ import annotations

import base64
import json
import secrets
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Lock, Thread
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playrelay.client import Client


_ASSETS = {
    "/": ("station.html", "text/html; charset=utf-8"),
    "/station.js": ("station.js", "text/javascript"),
    "/station.css": ("station.css", "text/css"),
}
_KEYS = {"up", "down", "left", "right", "interact", "menu", "restart"}
_FIELDS = {"/takeover": {"seq"}, "/release": {"seq", "grant"}, "/input": {"seq", "grant", "keys"}}


def public_state(state):
    match state:
        case {"objective": str(goal), "driver": str(driver), "ui": dict(ui)}:
            menu = ui.get("menu", ui.get("paused"))
            if type(menu) is bool:
                return {"objective": goal, "driver": driver, "ui": {"menu": menu}}
    raise ValueError("Invalid spectator state")


def serve(
    client: Client,
    *,
    port: int = 0,
    forwarded_port: int | None = None,
    ready: Callable[[str], None] = print,
) -> None:
    with _Server(client, port, forwarded_port=forwarded_port) as server:
        server.run(ready)


class _Server(ThreadingHTTPServer):
    def __init__(self, client, port, *, forwarded_port=None):
        if client.role not in ("human", "spectator"):
            raise ValueError("Viewer requires a human or spectator ticket")
        if forwarded_port is not None and (
            type(forwarded_port) is not int or not 1 <= forwarded_port <= 65535
        ):
            raise ValueError("Invalid forwarded port")
        super().__init__(("127.0.0.1", port), _Handler)
        self.client = client
        origin_port = forwarded_port or self.server_port
        self.host = "127.0.0.1" if origin_port == 80 else f"127.0.0.1:{origin_port}"
        self.origin = f"http://{self.host}"
        self.lock = Lock()
        self.invite = secrets.token_urlsafe(32)
        self.expires = time.monotonic() + 120
        self.session = None
        self.lease = None
        self.grant = None
        self.seq = 0
        self.deadline = 0
        self.stopped = Event()

    def run(self, ready):
        ready(f"{self.origin}/#{self.invite}")
        watch = Thread(target=self.watch, daemon=True)
        watch.start()
        try:
            self.serve_forever(poll_interval=0.05)
        finally:
            self.stopped.set()
            watch.join()
            with self.lock:
                self.drop()

    def watch(self):
        while not self.stopped.wait(0.25):
            with self.lock:
                self.expire()

    def expire(self):
        if self.grant and time.monotonic() >= self.deadline:
            self.drop()

    def drop(self):
        lease = self.lease
        self.lease = self.grant = None
        if lease is not None:
            try:
                self.client.call("release", lease=lease)
            except Exception:
                # The engine also expires held keys when the link is down.
                return False
        return True

    def control(self, path, data):
        if self.client.role != "human" or path not in _FIELDS:
            return 403, None
        seq = data.get("seq")
        keys = data.get("keys", [])
        if (
            data.keys() != _FIELDS[path]
            or type(seq) is not int
            or not isinstance(keys, list)
            or not all(isinstance(k, str) and k in _KEYS for k in keys)
            or len(set(keys)) != len(keys)
        ):
            return 400, None

        # Serialize just the transitions, never a socket read, frame or observation.
        with self.lock:
            self.expire()
            if (
                self.stopped.is_set()
                or seq <= self.seq
                or data.get("grant") != self.grant
                or (path != "/takeover" and not self.grant)
            ):
                return 409, None
            self.seq = seq
            if path == "/release":
                return (200 if self.drop() else 503), None
            try:
                if path == "/takeover":
                    self.lease = self.client.call("takeover")["lease"]
                    self.grant = secrets.token_urlsafe(32)
                else:
                    self.client.call("input", lease=self.lease, keys=keys)
            except Exception:
                self.drop()
                return 503, None
            self.deadline = time.monotonic() + 4
            return 200, {"grant": self.grant} if path == "/takeover" else None


def _unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate field")
    return obj


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    timeout = 3

    def handle(self):
        try:
            super().handle()
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        if self.headers.get_all("Host") != [self.server.host] or self.headers.get_all("Origin") not in (
            None,
            [self.server.origin],
        ):
            return self.reply(403)
        if self.path not in _ASSETS:
            return self.reply(404)
        file, mime = _ASSETS[self.path]
        self.reply(200, Path(__file__).with_name(file).read_bytes(), mime=mime)

    def do_OPTIONS(self):
        self.reply(405)

    def reply(self, status, data=None, *, number=None, mime=None):
        self.send_response(status)
        if mime:
            body = data
            self.send_header("Content-Type", mime)
        elif number is not None:
            body = data
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("X-Frame-Number", str(number))
        else:
            body = b"" if status == 204 else json.dumps(data or {}).encode()
            self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            (
                "default-src 'none'; script-src 'self'; style-src 'self'; img-src blob:; "
                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
            ),
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def matches(self, secret):
        values = self.headers.get_all("Authorization", [])
        return (
            secret
            and len(values) == 1
            and values[0].isascii()
            and secrets.compare_digest(values[0], "Bearer " + secret)
        )

    def read_object(self):
        lengths = self.headers.get_all("Content-Length", [])
        if (
            len(lengths) != 1
            or len(lengths[0]) > 4
            or not lengths[0].isascii()
            or not lengths[0].isdigit()
            or int(lengths[0]) > 1024
            or "Transfer-Encoding" in self.headers
        ):
            raise ValueError
        size = int(lengths[0])
        body = self.rfile.read(size)
        data = json.loads(body.decode(), object_pairs_hook=_unique_fields)
        if len(body) != size or not isinstance(data, dict):
            raise ValueError
        return data

    def do_POST(self):
        server = self.server
        if (
            self.headers.get_all("Host") != [server.host]
            or self.headers.get_all("Origin") != [server.origin]
            or self.headers.get_all("Content-Type") != ["application/json"]
        ):
            return self.reply(403)
        try:
            data = self.read_object()
        except (ValueError, RecursionError):
            return self.reply(400)
        if self.path == "/open":
            if data:
                return self.reply(400)
            with server.lock:
                if time.monotonic() >= server.expires or not self.matches(server.invite):
                    return self.reply(403)
                server.invite = ""
                server.session = secrets.token_urlsafe(32)
            return self.reply(200, {"role": server.client.role, "session": server.session})
        if not self.matches(server.session):
            return self.reply(403)
        if self.path == "/frame":
            return self.frame(data)
        if self.path == "/observe":
            if data:
                return self.reply(400)
            try:
                state = public_state(server.client.call("observe"))
                public = {
                    "driver": state["driver"],
                    "objective": state["objective"],
                    "menu": state["ui"]["menu"],
                }
            except Exception:
                return self.reply(503)
            return self.reply(200, public)
        self.reply(*server.control(self.path, data))

    def frame(self, data):
        after = data.get("after", -1)
        if data.keys() - {"after"} or type(after) is not int:
            return self.reply(400)
        try:
            frame = self.server.client.call("frame")
            number = frame["number"]
            if type(number) is not int or number < 0:
                raise ValueError
            if number > after:
                image = base64.b64decode(frame["jpeg"], validate=True)
                if not image.startswith(b"\xff\xd8") or not image.endswith(b"\xff\xd9"):
                    raise ValueError
        except Exception as error:
            status = {"not_ready": 202, "unsupported": 501}.get(getattr(error, "code", None))
            return self.reply(status or 503)
        if number <= after:
            return self.reply(204)
        self.reply(200, image, number=number)
