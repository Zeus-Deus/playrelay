"""A link that opens on the user's other devices, and on nobody else's."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from playrelay import tailnet, viewer
from playrelay.client import RelayError

if __package__:
    from . import test_viewer
else:
    import test_viewer

ROOT = Path(__file__).resolve().parents[1]
OWNER = "owner@example.invalid"
NAME = "game-host.example.ts.net"

# Stands in for the CLI only. It listens where tailscaled would, without TLS.
FAKE = r"""#!{python} -IBS
import json, os, signal, socket, sys, time
home = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
with open(home + "/calls", "a") as log:
    log.write(json.dumps(args) + "\n")
if args[0] == "status":
    print(open(home + "/status").read())
    sys.exit()
if "serve" in args and "status" in args:
    print(open(home + "/serving").read())
    sys.exit()
port = int(next(a for a in args if a.startswith("--https=")).split("=")[1])
mode = open(home + "/mode").read()
if mode == "denied":
    sys.exit("Access denied: serve config denied")
if mode == "busy":
    open(home + "/mode", "w").write("ok")
    sys.exit("updating config: listener already exists for port %d" % port)
if mode != "silent":
    listener = socket.create_server(("127.0.0.2", port))
with open(home + "/pids", "a") as log:
    log.write("%d %d\n" % (os.getpid(), port))
time.sleep(60)
"""


def status(**changes):
    node = {"DNSName": NAME + ".", "UserID": 7, "TailscaleIPs": ["127.0.0.2"], **changes.pop("node", {})}
    return {
        "BackendState": "Running",
        "Self": node,
        "User": {"7": {"LoginName": OWNER}},
        "CertDomains": [NAME],
        **changes,
    }


def alive(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def until(condition, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


@unittest.skipUnless(sys.platform == "linux", "process checks need /proc")
class Share(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        cli = self.home / "tailscale"
        cli.write_text(FAKE.replace("{python}", sys.executable))
        cli.chmod(0o700)
        self.set(status())
        (self.home / "mode").write_text("ok")
        path = patch.dict(os.environ, PATH=f"{self.home}{os.pathsep}{os.environ['PATH']}")
        path.start()
        self.addCleanup(path.stop)
        # No certificate authority signs a test name. The live check covers TLS.
        handshake = patch.object(tailnet, "_handshake", lambda connection, name: connection.close())
        handshake.start()
        self.addCleanup(handshake.stop)
        with socket.create_server(("127.0.0.1", 0)) as reservation:
            self.port = reservation.getsockname()[1]

    def set(self, value):
        (self.home / "status").write_text(json.dumps(value))

    def calls(self):
        return [json.loads(line) for line in (self.home / "calls").read_text().splitlines()]

    def children(self):
        file = self.home / "pids"
        return (
            [tuple(map(int, line.split())) for line in file.read_text().splitlines()]
            if file.exists()
            else []
        )

    def test_shares_the_loopback_port_and_stops_with_the_station(self):
        with tailnet.Share(self.port) as share:
            self.assertEqual((share.host, share.owner), (f"{NAME}:{self.port}", OWNER))
            ((pid, port),) = self.children()
            self.assertTrue(alive(pid))
            self.assertEqual(port, self.port)
        self.assertFalse(alive(pid))
        serve = self.calls()[-1]
        self.assertEqual(serve[-1], f"http://127.0.0.1:{self.port}")
        self.assertIn("--set-path=/playrelay", serve)
        for forbidden in ("--bg", "funnel", "reset", "off"):
            self.assertNotIn(forbidden, str(self.calls()))

    def test_links_are_named_after_the_game(self):
        for name, path in (
            ("Night Shift", "/playrelay/night-shift/"),
            ("../../Ärger?#x", "/playrelay/arger-x/"),
            ("Lighthouse" * 9, "/playrelay/" + ("lighthouse" * 9)[:40] + "/"),
            ("", "/playrelay/"),
            (None, "/playrelay/"),
        ):
            with self.subTest(name), tailnet.Share(self.port, name) as share:
                self.assertEqual(share.path, path)
                self.assertIn(f"--set-path={path.rstrip('/')}", self.calls()[-1])

    def test_only_playrelay_links_are_listed(self):
        def site(port, path):
            return {"Web": {f"{NAME}:{port}": {"Handlers": {path: {"Proxy": "http://127.0.0.1:1"}}}}}

        serving = {
            **site(443, "/"),
            "Foreground": {
                "a": site(4001, "/playrelay/lighthouse"),
                "b": site(4002, "/playrelay"),
                "c": site(4003, "/playrelayed"),
                "d": site(4004, "/"),
            },
        }
        (self.home / "serving").write_text(json.dumps(serving))
        self.assertEqual(
            tailnet.links(),
            [
                {"game": "lighthouse", "address": f"https://{NAME}:4001/playrelay/lighthouse/"},
                {"game": None, "address": f"https://{NAME}:4002/playrelay/"},
            ],
        )
        for broken in ("not json", "[]", '{"Foreground": {"a": {"Web": {"h:1": {"Handlers": 3}}}}}'):
            (self.home / "serving").write_text(broken)
            with self.assertRaises(RelayError):
                tailnet.links()
        (self.home / "serving").write_text("{}")
        self.assertEqual(tailnet.links(), [])
        with patch.dict(os.environ, PATH="/nonexistent"):
            self.assertEqual(tailnet.links(), [])

    def test_one_missed_check_does_not_close_a_link(self):
        peer = test_viewer.Peer()
        answers = iter([False, True, OSError(), True, False, False])

        def alive():
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return answer

        peer.alive = alive
        with redirect_stderr(StringIO()), patch.object(viewer, "_CHECK_S", 0.01):
            viewer.serve(peer, ready=lambda url: None)
        self.assertIsNone(next(answers, None))

    def test_link_closes_with_its_session(self):
        peer = test_viewer.Peer()
        peer.game = "Night Shift"
        links = []

        def ready(url):
            links.append(url)
            peer.gone = True

        with redirect_stderr(StringIO()) as notice:
            viewer.serve(peer, share="auto", ready=ready)
        self.assertEqual(urlsplit(links[0]).path, "/playrelay/night-shift/")
        self.assertIn("session ended", notice.getvalue())
        self.assertFalse(any(alive(pid) for pid, _ in self.children()))

    def test_another_owner_of_the_port_is_left_alone(self):
        (self.home / "mode").write_text("busy")
        with tailnet.Share(self.port) as share:
            self.assertNotEqual(share.host, f"{NAME}:{self.port}")
        with socket.create_server(("127.0.0.2", 0)) as other:
            taken = other.getsockname()[1]
            with tailnet.Share(taken) as share:
                self.assertNotEqual(share.host, f"{NAME}:{taken}")
            self.assertFalse(any(f"--https={taken}" in call for call in self.calls()))

    def test_unavailable_tailnets_say_why_without_a_link(self):
        cases = {
            "stopped": status(BackendState="Stopped"),
            "HTTPS": status(CertDomains=None),
            "tagged": status(node={"Tags": ["tag:server"]}),
            "account": status(User={}),
            "status": ["not", "an", "object"],
        }
        for word, value in cases.items():
            with self.subTest(word):
                self.set(value)
                with self.assertRaises(RelayError) as error, tailnet.Share(self.port):
                    self.fail("shared")
                self.assertEqual(error.exception.code, "share_unavailable")
                self.assertIn(word, error.exception.message)
                self.assertNotRegex(error.exception.message, "https?://|" + NAME)
        self.assertFalse(self.children())
        with patch.dict(os.environ, PATH="/nonexistent"), self.assertRaises(RelayError) as error:
            with tailnet.Share(self.port):
                self.fail("shared")
        self.assertIn("not installed", error.exception.message)

    def test_a_refused_or_stuck_share_is_reported_and_reaped(self):
        for mode, word in (("denied", "--operator"), ("silent", "in time")):
            with self.subTest(mode), patch.object(tailnet, "_MAPPING_S", 1.5):
                (self.home / "mode").write_text(mode)
                with self.assertRaises(RelayError) as error, tailnet.Share(self.port):
                    self.fail("shared")
                self.assertIn(word, error.exception.message)
        self.assertFalse(any(alive(pid) for pid, _ in self.children()))

    def test_a_lost_share_returns_on_the_same_address(self):
        with patch.object(tailnet, "_RETRY_S", 0.05), tailnet.Share(self.port) as share:
            host = share.host
            os.kill(self.children()[0][0], signal.SIGKILL)

            def back():
                share.tend()
                return len(self.children()) == 2

            self.assertTrue(until(back), "share did not return")
            self.assertEqual(share.host, host)
            self.assertEqual(self.children()[1][1], self.port)
        self.assertFalse(any(alive(pid) for pid, _ in self.children()))

    def test_a_lost_link_is_reported_without_its_address(self):
        with (
            patch.object(tailnet, "_RETRY_S", 0.05),
            patch.object(tailnet, "_SETTLED_S", 0.1),
            redirect_stderr(StringIO()) as notice,
            tailnet.Share(self.port) as share,
        ):
            os.kill(self.children()[0][0], signal.SIGKILL)

            def reported():
                share.tend()
                return len(notice.getvalue().splitlines()) == 2

            self.assertTrue(until(reported), notice.getvalue())
            for _ in range(5):
                share.tend()
        lost, back = notice.getvalue().splitlines()
        self.assertIn("lost", lost)
        self.assertIn("back", back)
        self.assertNotRegex(notice.getvalue(), "https?://|" + NAME)

    def test_a_failed_restart_is_tried_again(self):
        with patch.object(tailnet, "_RETRY_S", 0.05), tailnet.Share(self.port) as share:
            os.kill(self.children()[0][0], signal.SIGKILL)
            with patch.object(tailnet.subprocess, "Popen", side_effect=OSError) as start:

                def attempted():
                    try:
                        share.tend()
                    except OSError:
                        pass
                    return start.called

                self.assertTrue(until(attempted))

            def back():
                share.tend()
                return len(self.children()) == 2

            self.assertTrue(until(back), "gave up after one failed restart")

    def test_killed_station_does_not_leave_its_port_shared(self):
        code = (
            "import sys,time;from playrelay import tailnet;tailnet._handshake=lambda c,n:c.close();"
            "s=tailnet.Share(int(sys.argv[1]));s.__enter__();print('up',flush=True);time.sleep(60)"
        )
        with subprocess.Popen(
            [sys.executable, "-c", code, str(self.port)], cwd=ROOT, stdout=subprocess.PIPE
        ) as station:
            self.assertEqual(station.stdout.readline(), b"up\n")
            ((pid, _),) = self.children()
            station.kill()
        self.assertTrue(until(lambda: not alive(pid)), "orphaned share")

    def test_automatic_sharing_falls_back_and_explicit_sharing_does_not(self):
        self.set(status(BackendState="Stopped"))
        peer = test_viewer.Peer()
        links = []

        def ready(url):
            links.append(url)
            raise KeyboardInterrupt

        with redirect_stderr(StringIO()) as notice, self.assertRaises(KeyboardInterrupt):
            viewer.serve(peer, share="auto", ready=ready)
        self.assertEqual(urlsplit(links[0]).hostname, "127.0.0.1")
        self.assertIn("this computer only", notice.getvalue())
        self.assertNotRegex(notice.getvalue(), "https?://")
        with self.assertRaises(RelayError):
            viewer.serve(peer, share="tailnet", ready=ready)
        self.set(status())
        for options in ({}, {"share": "auto", "forwarded_port": 4000}):
            with self.assertRaises(KeyboardInterrupt):
                viewer.serve(peer, ready=ready, **options)
        self.assertEqual({urlsplit(link).hostname for link in links}, {"127.0.0.1"})
        with self.assertRaises(KeyboardInterrupt):
            viewer.serve(peer, share="auto", ready=ready)
        self.assertEqual((urlsplit(links[-1]).scheme, urlsplit(links[-1]).hostname), ("https", NAME))
        self.assertFalse(any(alive(pid) for pid, _ in self.children()))


class Shared(test_viewer.Viewer):
    """The whole viewer contract again, as a browser sees it through the proxy."""

    proxied = {"Host": "game-host.example.ts.net:4000", "Tailscale-User-Login": OWNER}

    def start(self):
        super().start()
        self.server.publish("game-host.example.ts.net:4000", OWNER, "/playrelay/game/")
        self.server.expires = time.monotonic() + self.server.allowed  # As run() does after publishing.
        self.origin = "https://game-host.example.ts.net:4000"

    def request(self, path, token=None, data=None, method="POST", **headers):
        headers = {k: v for k, v in (self.proxied | headers).items() if v is not None}
        return super().request(path, token, data, method, **headers)

    # These two describe the loopback link. Its shared counterparts follow.
    test_only_local_one_time_invitation_opens_a_page = None
    test_forwarding_replaces_rather_than_relaxes_the_loopback_origin = None

    def test_only_the_owner_reaches_anything(self):
        self.start()
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        invite = self.url.fragment
        for headers in (
            {"Tailscale-User-Login": None},
            {"Tailscale-User-Login": ""},
            {"Tailscale-User-Login": "guest@example.invalid"},
            {"Tailscale-User-Login": f"{OWNER}, {OWNER}"},
            {"Host": self.url.netloc},
            {"Origin": f"http://{self.url.netloc}"},
        ):
            with self.subTest(headers):
                self.assertEqual(self.request("/open", invite, **headers)[0], 403)
                if "Origin" not in headers:
                    self.assertEqual(self.request("/", method="GET", **headers)[0], 403)
        self.assertEqual(self.request("/open", "wrong")[0], 403)
        self.assertEqual(self.request("/", method="GET")[0], 200)
        self.assertEqual(self.peer.calls, [])

    def test_reopening_moves_the_page_and_returns_the_seat(self):
        self.start()
        first = json.loads(self.request("/open", self.url.fragment)[2])["session"]
        self.assertEqual(self.request("/takeover", first, {"seq": 9})[0], 200)
        second = json.loads(self.request("/open", self.url.fragment)[2])["session"]
        self.assertEqual(self.peer.calls[-1][0], "release")
        self.assertEqual(self.request("/observe", first)[0], 403)
        self.assertEqual(self.request("/takeover", first, {"seq": 10})[0], 403)
        self.assertEqual(self.request("/takeover", second, {"seq": 1})[0], 200)

    def test_a_new_page_inherits_no_picture_from_the_old_one(self):
        self.start()
        self.request("/open", self.url.fragment)
        self.server.latest, self.server.delivered[4] = 4, time.monotonic()
        before = self.server.epoch
        self.request("/open", self.url.fragment)
        self.assertEqual((self.server.latest, self.server.delivered), (-1, {}))
        self.assertGreater(self.server.epoch, before)

    def test_link_trouble_never_stops_the_watch_on_held_keys(self):
        self.start()
        calls = []

        def tend():
            calls.append(1)
            raise RuntimeError

        self.server.tend = tend
        self.assertTrue(until(lambda: len(calls) > 1), "watch thread stopped")

    def test_an_opened_link_outlives_the_time_allowed_to_open_it(self):
        self.start()
        allowed = self.server.expires - time.monotonic()
        self.assertTrue(600 < allowed <= 900, allowed)
        self.assertEqual(self.request("/open", self.url.fragment)[0], 200)
        with patch("time.monotonic", return_value=10**14):
            self.assertEqual(self.request("/open", self.url.fragment)[0], 200)


if __name__ == "__main__":
    unittest.main()
