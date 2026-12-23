"""One browser, one client, one loopback listener. Broker credentials stay in this process."""

from __future__ import annotations

import base64
import json
import secrets
import sys
import time
from collections.abc import Callable
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Lock, RLock, Thread
from typing import TYPE_CHECKING

from playrelay.client import RelayError, pcm_packet
from playrelay.tailnet import Share
from protocol.operations import MAX_CURSOR

if TYPE_CHECKING:
    from playrelay.client import Client


_ASSETS = {
    "/": ("station.html", "text/html; charset=utf-8"),
    "/station.js": ("station.js", "text/javascript"),
    "/station.css": ("station.css", "text/css"),
}
_KEYS = {"up", "down", "left", "right", "interact", "menu", "restart"}
_AXES = {"dx": (-2048, 2048), "dy": (-2048, 2048), "aux": (0, 65535)}
_FIELDS = {"/takeover": {"seq"}, "/release": {"seq", "grant"}, "/input": {"seq", "grant", "keys"}}
_FRAME_MS = 1500
_VIDEO_GRACE = 20
_CHECK_S = 1


def public_state(state):
    match state:
        case {"objective": str(goal), "driver": str(driver), "ui": dict(ui)}:
            menu = ui.get("menu", ui.get("paused"))
            if type(menu) is bool:
                return {"objective": goal, "driver": driver, "ui": {"menu": menu}}
    raise ValueError("Invalid spectator state")


def _game(client):
    """The running game's own name, or the project folder this was started from."""
    try:
        name = client.call("describe").get("game")
        if isinstance(name, str) and name:
            return name
    except Exception:
        pass  # Only a label. Links are usually made before the game starts.
    here = Path.cwd()
    return next((p.name for p in (here, *here.parents) if (p / ".playrelay/project.json").is_file()), None)


def serve(
    client: Client,
    *,
    port: int = 0,
    forwarded_port: int | None = None,
    share: str = "local",
    discover: bool = True,
    ready: Callable[[str], None] = print,
) -> None:
    """Hold one station. `share` is local, tailnet, or auto: tailnet where available."""
    with _Server(client, port, forwarded_port=forwarded_port, discover=discover) as server:
        if share == "local" or forwarded_port is not None:
            return server.run(ready)
        with ExitStack() as stack:
            try:
                link = stack.enter_context(Share(server.server_port, _game(client)))
                server.publish(link.host, link.owner, link.path)
                server.tend = link.tend
            except RelayError as error:
                if share != "auto":
                    raise
                # Wrappers may merge these streams. Never put a second address in the notice.
                print(
                    f"This link opens on this computer only. {error.message}", file=sys.stderr, flush=True
                )
            server.run(ready)


class _Server(ThreadingHTTPServer):
    def __init__(self, client, port, *, forwarded_port=None, discover=False):
        if client.role not in ("human", "spectator"):
            raise ValueError("Viewer requires a human or spectator ticket")
        if forwarded_port is not None and (
            type(forwarded_port) is not int or not 1 <= forwarded_port <= 65535
        ):
            raise ValueError("Invalid forwarded port")
        super().__init__(("127.0.0.1", port), _Handler)
        self.client = client
        self.discover = discover
        self.epoch = 0
        self.attachment = None
        self.features = None
        origin_port = forwarded_port or self.server_port
        self.host = "127.0.0.1" if origin_port == 80 else f"127.0.0.1:{origin_port}"
        self.origin = f"http://{self.host}"
        self.lock = RLock()
        self.audio_lock = Lock()
        self.invite = secrets.token_urlsafe(32)
        self.path = "/"
        self.owner = None
        self.allowed = 120
        self.expires = 0.0
        self.tend = None
        self.session = None
        self.lease = None
        self.grant = None
        self.seq = 0
        self.deadline = 0
        self.video_deadline = 0
        self.delivered: dict[int, float] = {}
        self.latest = -1
        self.stopped = Event()

    def publish(self, host, owner, path):
        """Answer on one tailnet address instead of loopback, to one Tailscale account."""
        self.host, self.origin, self.owner, self.path = host, f"https://{host}", owner, path
        self.allowed = 900

    def admit(self):
        """Exchange an invitation for the only live page."""
        with self.lock:
            self.reset()
            self.seq = 0
            if self.owner is None:
                self.invite = ""
            else:
                # Every request proves the account, so its owner may reload or change device.
                self.expires = float("inf")
            self.session = secrets.token_urlsafe(32)
            return self.session

    def run(self, ready):
        self.expires = time.monotonic() + self.allowed
        ready(f"{self.origin}{self.path}#{self.invite}")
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
        checked, missed = 0.0, 0
        while not self.stopped.wait(0.25):
            with self.lock:
                self.expire()
            if time.monotonic() - checked > _CHECK_S:
                checked = time.monotonic()
                try:
                    missed = 0 if self.client.alive() else missed + 1
                except Exception:
                    missed = 0  # Unknown is not gone. This thread also releases held keys.
                if missed == 2:
                    print(
                        "The PlayRelay session ended, so its link is closed.", file=sys.stderr, flush=True
                    )
                    self.shutdown()
                    return
            if self.tend:
                try:
                    self.tend()
                except Exception:
                    pass  # Retried with backoff. This thread must live on to release held keys.

    def expire(self):
        if self.grant and time.monotonic() >= self.deadline:
            self.drop()

    def drop(self):
        lease = self.lease
        self.lease = self.grant = None
        if lease is not None:
            try:
                guard = {"attachment": self.attachment} if self.attachment else {}
                self.client.call("release", lease=lease, **guard)
            except Exception as error:
                self.failure(error)
                # The engine also expires held keys when the link is down.
                return False
        return True

    def failure(self, error, epoch=None):
        code = getattr(error, "code", None)
        with self.lock:
            if epoch is not None and epoch != self.epoch:
                return 409
            if code in ("no_game", "disconnected", "unauthorized", "unavailable", "stale_attachment"):
                # Never send even a release to a replacement game or broker.
                self.lease = self.grant = None
                self.reset()
                if code == "stale_attachment":
                    return 409
                if code in ("unauthorized", "unavailable"):
                    self.session = None
                    return 403
        return 503

    def reset(self):
        # A browser session belongs to this broker, a grant to one game.
        with self.lock:
            self.epoch += 1
            self.latest = -1
            self.delivered.clear()
            self.features = None
            self.drop()

    def describe(self):
        epoch = self.epoch
        allowed = {"frame", "audio"}
        if self.client.role == "human":
            allowed.update(("takeover", "first_person"))
        try:
            description = self.client.call("describe")
            attachment = description.get("attachment")
            capabilities = description["capabilities"]
            if not isinstance(capabilities, list) or not all(isinstance(c, str) for c in capabilities):
                raise ValueError
            features = allowed.intersection(capabilities)
            if self.discover and not (isinstance(attachment, str) and attachment):
                features.discard("takeover")
        except Exception as error:
            with self.lock:
                status = self.failure(error, epoch)
                if self.epoch == epoch and self.features is not None:
                    self.reset()
                return status, None
        with self.lock:
            if epoch != self.epoch:
                return 409, None
            if self.features is not None and (features != self.features or self.attachment != attachment):
                if self.attachment != attachment:
                    self.lease = self.grant = None
                self.reset()
            self.attachment = attachment
            self.features = features
            return 200, {"capabilities": sorted(features), "epoch": self.epoch}

    def control(self, path, data, session):
        if self.client.role != "human" or path not in _FIELDS:
            return 403, None
        seq = data.get("seq")
        keys = data.get("keys", [])
        optional = {"/input": _AXES.keys() | {"presented"}, "/takeover": {"epoch", "presented"}}.get(
            path, set()
        )
        presented = data.get("presented")
        axes = {k: data[k] for k in _AXES if k in data}
        if (
            data.keys() - optional != _FIELDS[path]
            or type(seq) is not int
            or not 1 <= seq <= MAX_CURSOR
            or any(type(v) is not int or not _AXES[k][0] <= v <= _AXES[k][1] for k, v in axes.items())
            or ("epoch" in data and type(data["epoch"]) is not int)
            or ("presented" in data and type(presented) is not int)
            or not isinstance(keys, list)
            or not all(isinstance(k, str) and k in _KEYS for k in keys)
            or len(set(keys)) != len(keys)
        ):
            return 400, None

        # Serialize just the transitions, never a socket read, frame or observation.
        with self.lock:
            self.expire()
            if session != self.session:
                return 403, None
            if (
                self.stopped.is_set()
                or seq <= self.seq
                or data.get("grant") != self.grant
                or (path != "/takeover" and not self.grant)
            ):
                return 409, None
            if path == "/takeover" and (self.discover or self.features is not None or "epoch" in data):
                if data.get("epoch") != self.epoch or "takeover" not in (self.features or ()):
                    return 409, None
            if axes and "first_person" not in (self.features or ()):
                return 409, None
            if self.discover and path != "/release":
                # Only a recent picture acknowledged by this page permits movement.
                # A neutral heartbeat must neither require nor renew a picture.
                fresh_until = self.delivered.get(presented, 0)
                if fresh_until > time.monotonic():
                    self.video_deadline = fresh_until + _VIDEO_GRACE
                elif path == "/takeover" or keys or any(axes.values()):
                    return 412, None
                else:
                    self.delivered.clear()
            self.seq = seq
            if path == "/release":
                return (200 if self.drop() else 503), None
            try:
                guard = {"attachment": self.attachment} if self.attachment else {}
                if path == "/takeover":
                    self.lease = self.client.call("takeover", **guard)["lease"]
                    self.grant = secrets.token_urlsafe(32)
                else:
                    self.client.call("input", lease=self.lease, keys=keys, **axes, **guard)
            except Exception as error:
                status = self.failure(error)
                self.drop()
                return status, None
            self.deadline = time.monotonic() + 4
            if self.discover:
                self.deadline = min(self.deadline, self.video_deadline)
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

    def welcome(self):
        # The proxy replaces any login the visitor supplies. Tagged and public visitors have none.
        owner = self.server.owner
        return self.headers.get_all("Host") == [self.server.host] and (
            owner is None or self.headers.get_all("Tailscale-User-Login") == [owner]
        )

    def do_GET(self):
        if not self.welcome() or self.headers.get_all("Origin") not in (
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

    def reply(self, status, data=None, *, number=None, mime=None, rate=None, age_ms=0):
        self.send_response(status)
        if rate is not None:
            body = data
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("X-Audio-Rate", str(rate))
            self.send_header("X-Audio-Number", str(number))
        elif mime:
            body = data
            self.send_header("Content-Type", mime)
        elif number is not None:
            body = data
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("X-Frame-Number", str(number))
            self.send_header("X-Frame-Age-Ms", str(age_ms))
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
            not self.welcome()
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
                session = server.admit()
            return self.reply(
                200, {"role": server.client.role, "session": session, "discover": server.discover}
            )
        session = server.session
        if not self.matches(session):
            return self.reply(403)
        if self.path == "/features":
            if data:
                return self.reply(400)
            return self.reply(*server.describe())
        if self.path == "/audio":
            return self.audio(data)
        if self.path == "/frame":
            return self.frame(data)
        if self.path == "/observe":
            if data:
                return self.reply(400)
            epoch = server.epoch
            try:
                snapshot = server.client.call("observe")
                state = public_state(snapshot)
                public = {
                    "driver": state["driver"],
                    "objective": state["objective"],
                    "menu": state["ui"]["menu"],
                }
                tick = snapshot.get("tick")
                if type(tick) is int and 0 <= tick <= MAX_CURSOR:
                    public["tick"] = tick
            except Exception as error:
                return self.reply(server.failure(error, epoch))
            if epoch != server.epoch:
                return self.reply(409)
            return self.reply(200, public)
        self.reply(*server.control(self.path, data, session))

    def audio(self, data):
        server = self.server
        after, epoch = data.get("after"), data.get("epoch")
        if (
            data.keys() != {"after", "epoch"}
            or type(after) is not int
            or not 0 <= after <= MAX_CURSOR
            or type(epoch) is not int
        ):
            return self.reply(400)
        if epoch != server.epoch or "audio" not in (server.features or ()):
            return self.reply(409)
        if not server.audio_lock.acquire(blocking=False):
            return self.reply(429)
        try:
            try:
                packet = server.client.call("audio", after=after)
                number, rate, raw = pcm_packet(packet, after)
            finally:
                # A reader may submit the next cursor as soon as the reply arrives.
                server.audio_lock.release()
        except Exception as error:
            code = getattr(error, "code", None)
            status = {"not_ready": 202, "unsupported": 501, "busy": 429}.get(code)
            return self.reply(status or server.failure(error, epoch))
        if epoch != server.epoch:
            return self.reply(409)
        return self.reply(200, raw, number=number, rate=rate)

    def frame(self, data):
        server = self.server
        epoch = server.epoch
        after = data.get("after", -1)
        if (
            data.keys() - {"after", "epoch"}
            or type(after) is not int
            or not -1 <= after <= MAX_CURSOR
            or type(data.get("epoch", epoch)) is not int
        ):
            return self.reply(400)
        if data.get("epoch", epoch) != epoch or (server.discover and "epoch" not in data):
            return self.reply(409)
        started = time.monotonic()
        try:
            frame = server.client.call("frame")
            number = frame["number"]
            age = frame.get("age_ms", 0)
            if type(age) is not int or age < 0:
                raise ValueError
            if type(number) is not int or not 0 <= number <= MAX_CURSOR:
                raise ValueError
            if number > after and age < _FRAME_MS:
                image = base64.b64decode(frame["jpeg"], validate=True)
                if not image.startswith(b"\xff\xd8") or not image.endswith(b"\xff\xd9"):
                    raise ValueError
        except Exception as error:
            with server.lock:
                if epoch != server.epoch:
                    status = 409
                else:
                    server.delivered.clear()
                    status = {"not_ready": 202, "unsupported": 501}.get(getattr(error, "code", None))
                    status = status or server.failure(error, epoch)
                    if server.discover and status == 503:
                        status = 409 if epoch != server.epoch else 202
            return self.reply(status)
        # A replacement may publish a higher frame number between health polls.
        # Recheck the broker identity before reopening the video gate.
        if server.discover and not server.delivered and server.grant and number != after:
            status, _ = server.describe()
            if status != 200:
                return self.reply(status)
        with server.lock:
            if epoch != server.epoch:
                status = 409
            elif number < after:
                server.reset()
                status = 409
            elif age >= _FRAME_MS or time.monotonic() - started >= (_FRAME_MS - age) / 1000:
                server.delivered.clear()
                status = 202
            elif number == after or (server.discover and number <= server.latest):
                status = 204
            else:
                # Bound overlap between video polling and acknowledgments. Re-reading
                # a cached JPEG never advances its presentation deadline.
                server.latest = number
                if len(server.delivered) >= 64:
                    del server.delivered[next(iter(server.delivered))]
                server.delivered[number] = started + (_FRAME_MS - age) / 1000
                status = 200
        if status != 200:
            return self.reply(status)
        self.reply(200, image, number=number, age_ms=age)
