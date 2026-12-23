"""Loopback tests. The injected peer is the only substitute for the game."""

import base64
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr
from http.client import HTTPConnection
from io import StringIO
from queue import Queue
from threading import Event, Thread
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit

from playrelay import viewer


class Peer:
    role = "human"

    def __init__(self):
        self.calls = []
        self.jpeg = b"\xff\xd8frame bytes\xff\xd9"
        self.error = None
        self.hold = {}
        self.lease = 0
        self.gone = False
        self.game = None

    def alive(self):
        return not self.gone

    def call(self, op, **args):
        if op == "describe" and self.game:
            return {"game": self.game}
        self.calls.append((op, args))
        if op in self.hold:
            entered, resume = self.hold[op]
            entered.set()
            resume.wait(2)
        if self.error:
            raise self.error
        if op == "frame":
            return {"jpeg": base64.b64encode(self.jpeg).decode(), "number": 17}
        if op == "observe":
            return {
                "driver": "agent",
                "objective": "Explore",
                "ui": {"menu": False},
                "lease": "private",
                "self": {"id": "private"},
            }
        if op == "takeover":
            self.lease += 1
            return {"driver": "human", "lease": f"private{self.lease}"}
        if op in ("release", "input"):
            return {}
        raise AssertionError(op)


class Viewer(TestCase):
    proxied = {}  # Headers a trusted proxy adds, for the shared variant of these tests.

    def setUp(self):

        self.peer = Peer()

    def start(self):
        ready = Queue()
        server = viewer._Server(self.peer, 0)
        self.server = server
        thread = Thread(target=server.run, args=(ready.put,), daemon=True)
        self.thread = thread
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        thread.start()
        self.url = urlsplit(ready.get(timeout=2))
        self.origin = f"http://{self.url.netloc}"

    def request(self, path, token=None, data=None, method="POST", **headers):
        conn = HTTPConnection(self.url.hostname, self.url.port, timeout=2)
        try:
            if method == "POST":
                headers.setdefault("Origin", self.origin)
                headers.setdefault("Content-Type", "application/json")
            if token:
                headers["Authorization"] = f"Bearer {token}"
            conn.request(method, path, json.dumps(data or {}), headers)
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_only_local_one_time_invitation_opens_a_page(self):
        for role in ("agent", "player", "inspector", "developer", "", None):
            self.peer.role = role
            with self.assertRaises(ValueError):
                viewer.serve(self.peer, ready=lambda _: self.fail("started"))
        self.peer.role = "spectator"
        self.start()
        self.assertEqual(self.url.hostname, "127.0.0.1")
        self.assertFalse(self.url.query)
        invite = self.url.fragment
        self.assertRegex(invite, r"^[A-Za-z0-9_-]{32,}$")
        for headers in (
            {"Host": "other.invalid"},
            {"Origin": "null"},
            {"Origin": ""},
            {"Origin": "https://other.invalid"},
            {"Content-Type": "text/plain"},
        ):
            self.assertEqual(self.request("/open", invite, **headers)[0], 403)
        self.assertEqual(self.request("/open", "wrong")[0], 403)
        status, headers, body = self.request("/open", invite)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIsNone(headers["Access-Control-Allow-Origin"])
        self.assertIsNone(headers["Set-Cookie"])
        page = json.loads(body)
        self.assertEqual(page["role"], "spectator")
        self.assertNotEqual(page["session"], invite)
        self.assertEqual(self.request("/open", invite)[0], 403)
        self.assertEqual(self.peer.calls, [])

    def test_expired_invite_is_rejected(self):
        self.start()
        with patch("time.monotonic", return_value=10**14):
            self.assertEqual(self.request("/open", self.url.fragment)[0], 403)

    def test_only_bounded_exact_json_is_accepted(self):
        self.start()
        for extra, body in [
            ([], b"null"),
            ([], b"[]"),
            ([], b"{bad"),
            ([], b'{"role":"human"}'),
            ([], b" " * 4096),
            ([("Host", self.url.netloc)], b"{}"),
            ([("Origin", self.origin)], b"{}"),
            ([("Transfer-Encoding", "chunked")], b"{}"),
            ([("Content-Length", "2")], b"{}"),
        ]:
            with self.subTest(extra=extra, size=len(body)):
                conn = HTTPConnection(self.url.hostname, self.url.port, timeout=1)
                with closing(conn):
                    conn.putrequest("POST", "/open")
                    conn.putheader("Origin", self.origin)
                    conn.putheader("Authorization", "Bearer " + self.url.fragment)
                    conn.putheader("Content-Type", "application/json")
                    conn.putheader("Content-Length", str(len(body)))
                    for key, value in extra:
                        conn.putheader(key, value)
                    conn.endheaders(body)
                    response = conn.getresponse()
                    self.assertIn(response.status, (400, 403))
                    response.read()
        self.assertEqual(self.request("/open", self.url.fragment, **{"Content-Length": "9" * 5000})[0], 400)
        self.assertEqual(self.request("/open", self.url.fragment)[0], 200)

    def open(self):
        self.start()
        status, _, body = self.request("/open", self.url.fragment)
        self.assertEqual(status, 200)
        return json.loads(body)["session"]

    def test_spectator_receives_only_frames_and_public_state(self):
        self.peer.role = "spectator"
        token = self.open()
        for path in ("/frame", "/observe"):
            for wrong in (None, token + "x", self.url.fragment):
                self.assertEqual(self.request(path, wrong)[0], 403)
            self.assertEqual(self.request(path, token, {"op": "takeover"})[0], 400)
        for path in (
            "/input",
            "/takeover",
            "/release",
            "/act",
            "/describe",
            "/observe?inspect",
            "/debug",
            "/events",
            "/call",
        ):
            self.assertEqual(self.request(path, token)[0], 403)
        self.assertEqual(self.peer.calls, [])
        status, headers, body = self.request("/frame", token, {"after": 16})
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/jpeg")
        self.assertEqual(headers["X-Frame-Number"], "17")
        self.assertEqual(body, self.peer.jpeg)
        self.assertEqual(self.request("/frame", token, {"after": 17})[0], 204)
        status, _, body = self.request("/observe", token)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"driver": "agent", "objective": "Explore", "menu": False})
        self.assertEqual(self.peer.calls, [("frame", {}), ("frame", {}), ("observe", {})])

    def test_auto_bound_pause_state_without_menu_flag(self):
        token = self.open()
        with patch.object(
            self.peer, "call", return_value={"driver": "agent", "objective": "Open", "ui": {"paused": True}}
        ):
            status, _, body = self.request("/observe", token)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["menu"])

    def test_unavailable_stream_does_not_expose_internal_errors(self):
        token = self.open()
        self.peer.error = ConnectionError("sensitive message")
        for path in ("/frame", "/observe"):
            status, _, body = self.request(path, token)
            self.assertEqual(status, 503)
            self.assertNotIn(b"sensitive", body)
        self.peer.error.code = "not_ready"
        self.assertEqual(self.request("/frame", token)[0], 202)
        self.peer.error.code = "unsupported"
        self.assertEqual(self.request("/frame", token)[0], 501)
        self.peer.error = None
        self.peer.jpeg = b"not an image"
        self.assertEqual(self.request("/frame", token)[0], 503)

    def take(self, token, seq=1):
        status, _, body = self.request("/takeover", token, {"seq": seq})
        self.assertEqual(status, 200)
        self.assertNotIn(b"private", body)
        return json.loads(body)["grant"]

    def test_ambiguous_commands_fail_before_takeover(self):
        token = self.open()
        with closing(HTTPConnection(self.url.hostname, self.url.port, timeout=1)) as conn:
            conn.request(
                "POST",
                "/takeover",
                b'{"seq":2,"seq":1}',
                {
                    **self.proxied,
                    "Origin": self.origin,
                    "Authorization": "Bearer " + token,
                    "Content-Type": "application/json",
                },
            )
            self.assertEqual(conn.getresponse().status, 400)
        self.assertEqual(self.peer.calls, [])

    def test_only_current_turn_can_move_or_hand_back(self):
        token = self.open()
        first = self.take(token)
        for seq in (1, 2):
            self.assertEqual(self.request("/takeover", token, {"seq": seq})[0], 409)
        for keys in (["act"], ["left", "left"], [None], "right", [["left"]]):
            self.assertEqual(self.request("/input", token, dict(grant=first, seq=3, keys=keys))[0], 400)
        keys = ["up", "right", "interact", "menu", "restart"]
        pressed = dict(grant=first, seq=3, keys=keys)
        self.assertEqual(self.request("/input", token, pressed)[0], 200)
        self.assertEqual(self.request("/input", token, dict(pressed, seq=4, keys=[]))[0], 200)
        self.assertEqual(self.request("/input", token, pressed)[0], 409)
        self.assertEqual(self.request("/release", token, dict(grant=first, seq=5))[0], 200)
        self.assertEqual(self.request("/takeover", token, {"seq": 1})[0], 409)
        second = self.take(token, 6)
        self.assertNotEqual(first, second)
        for bad in (first, "private2", token):
            self.assertEqual(self.request("/input", token, dict(pressed, seq=7, grant=bad))[0], 409)
            self.assertEqual(self.request("/release", token, dict(grant=bad, seq=7))[0], 409)
        self.assertEqual(self.request("/input", token, dict(pressed, seq=8, grant=second))[0], 200)
        self.assertEqual(
            self.peer.calls,
            [
                ("takeover", {}),
                ("input", dict(lease="private1", keys=keys)),
                ("input", dict(lease="private1", keys=[])),
                ("release", dict(lease="private1")),
                ("takeover", {}),
                ("input", dict(lease="private2", keys=keys)),
            ],
        )

    def test_concurrent_clicks_have_one_winner_during_slow_stream_and_observe(self):
        token = self.open()
        resume = Event()
        with ThreadPoolExecutor(4) as pool:
            try:
                for op in ("frame", "observe"):
                    entered = Event()
                    self.peer.hold[op] = entered, resume
                    pool.submit(self.request, "/" + op, token)
                    self.assertTrue(entered.wait(1))
                futures = [pool.submit(self.request, "/takeover", token, {"seq": n}) for n in (1, 2)]
                self.assertEqual(sorted(f.result(timeout=1)[0] for f in futures), [200, 409])
                self.assertEqual(self.peer.lease, 1)
            finally:
                resume.set()

    def test_disconnect_and_shutdown_release_control(self):
        token = self.open()
        first = self.take(token)
        with patch("time.monotonic", return_value=10**14):
            self.assertEqual(self.request("/input", token, dict(grant=first, seq=2, keys=["up"]))[0], 409)
        self.assertEqual(self.peer.calls[-1], ("release", {"lease": "private1"}))
        self.take(token, 3)
        self.server.shutdown()
        self.thread.join(1)
        self.assertEqual(self.peer.calls[-1], ("release", {"lease": "private2"}))

    def test_control_error_retires_authority_until_explicit_takeover(self):
        token = self.open()
        first = self.take(token)
        self.peer.error = ConnectionError("sensitive message")
        with redirect_stderr(StringIO()) as errors:
            try:
                status, _, body = self.request("/input", token, dict(grant=first, seq=2, keys=[]))
            except ConnectionError:
                self.fail("Expected a bounded HTTP refusal, not a dropped connection")
        self.assertEqual(status, 503)
        self.assertNotIn(b"sensitive", body)
        self.assertEqual(errors.getvalue(), "")
        self.peer.error = None
        self.assertEqual(self.request("/input", token, dict(grant=first, seq=3, keys=[]))[0], 409)
        self.assertEqual(self.peer.lease, 1)
        self.assertNotEqual(first, self.take(token, 4))

    def test_public_shell_is_static_restricted_and_secret_free(self):
        token = self.open()
        for path in ("/", "/station.js", "/station.css"):
            status, headers, body = self.request(path, method="GET")
            self.assertEqual(status, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            csp = headers["Content-Security-Policy"]
            self.assertIn("frame-ancestors 'none'", csp)
            self.assertIn("default-src 'none'", csp)
            self.assertNotIn("unsafe", csp)
            self.assertNotIn(token.encode(), body)
            self.assertNotIn(self.url.fragment.encode(), body)
            self.assertEqual(self.request(path, method="GET", Host="elsewhere")[0], 403)
            self.assertEqual(self.request(path, method="GET", Origin="null")[0], 403)
        for path in ("/frame", "/?key=x", "/../__init__.py", "/station.js?x"):
            self.assertEqual(self.request(path, method="GET")[0], 404)
        self.assertEqual(self.request("/open", method="OPTIONS")[0], 405)

    def test_disconnect_during_frame_send_is_not_a_server_fault(self):
        from socketserver import BaseRequestHandler

        with patch.object(BaseRequestHandler, "__init__", return_value=None):
            handler = viewer._Handler(None, None, None)
        with patch("http.server.BaseHTTPRequestHandler.handle", side_effect=BrokenPipeError):
            try:
                handler.handle()
            except BrokenPipeError:
                self.fail("Browser closed a response but server logged a traceback")

    def test_forwarding_replaces_rather_than_relaxes_the_loopback_origin(self):
        import inspect

        self.assertIn("forwarded_port", inspect.signature(viewer.serve).parameters)
        with viewer._Server(self.peer, 0, forwarded_port=1234) as server:
            self.assertEqual(server.server_address[0], "127.0.0.1")
            self.assertEqual(server.host, "127.0.0.1:1234")
            self.assertEqual(server.origin, "http://127.0.0.1:1234")
            self.assertNotEqual(server.server_port, 1234)
