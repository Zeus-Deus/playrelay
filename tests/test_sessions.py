import json
import os
import selectors
import socket
import subprocess
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from playrelay import sessions
from playrelay.client import Client, RelayError
from playrelay.managed import LIFECYCLE, ManagedPlayer
from playrelay.wire import decode, encode


@unittest.skipUnless(sys.platform == "linux", "Linux abstract sockets")
class Sessions(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        home = stack.enter_context(TemporaryDirectory())
        stack.enter_context(patch.dict(os.environ, HOME=home, PLAYRELAY_GPU_DIR=home))
        stack.enter_context(patch("tempfile.tempdir", home))
        self.first = self.owner()
        self.second = self.owner()

    def owner(self):
        owner = ManagedPlayer()
        self.addCleanup(owner.close)
        return owner

    def test_only_live_owners_and_no_foreign_authority(self):
        self.assertIn("sessions", LIFECYCLE)
        self.assertTrue(LIFECYCLE["sessions"]["readOnly"])
        self.assertEqual(self.first.call("sessions"), {"sessions": []})
        idle = self.first.call("status")
        one = self.first.call("start")
        two = self.second.call("start")
        self.assertEqual(one["owner_id"], idle["owner_id"])
        self.assertNotEqual(one["owner_id"], two["owner_id"])
        rows = self.first.call("sessions")["sessions"]
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["owner_id"] for row in rows}, {one["owner_id"], two["owner_id"]})
        for row in rows:
            self.assertEqual(row["owner_pid"], os.getpid())
            self.assertTrue(row["running"])
            self.assertFalse(row["attached"])
            self.assertGreater(row["resources"]["owner"]["rss_bytes"], 0)
            self.assertGreater(row["resources"]["broker"]["rss_bytes"], 0)
            self.assertNotRegex(json.dumps(row), r"ticket|lease|token|port|/")
        for op in LIFECYCLE:
            with self.assertRaises(RelayError) as error:
                self.first.call(op, owner_id=two["owner_id"])
            self.assertEqual(error.exception.code, "invalid_arguments")
        self.assertEqual(self.first.call("stop"), idle)
        self.assertEqual(self.second.call("status"), two)
        self.assertTrue(Path(two["adapter_ticket"]).exists())
        self.assertEqual(
            [r["owner_id"] for r in self.first.call("sessions")["sessions"]], [two["owner_id"]]
        )
        again = self.first.call("start")
        self.assertEqual(again["owner_id"], one["owner_id"])
        self.assertNotEqual(again["session_id"], one["session_id"])

    def test_discovery_cannot_hold_up_owner_stop(self):
        self.first.call("start")
        reading = threading.Event()
        release = threading.Event()

        def stalled():
            reading.set()
            release.wait(5)
            return {"sessions": []}

        with ThreadPoolExecutor(2) as pool, patch.object(sessions, "catalog", stalled):
            pending = pool.submit(self.first.call, "sessions")
            try:
                self.assertTrue(reading.wait(2))
                stopped = pool.submit(self.first.call, "stop")
                try:
                    stopped.result(timeout=2)
                except TimeoutError:
                    self.fail("discovery blocks owner stop")
                self.assertFalse(stopped.result()["running"])
            finally:
                release.set()
            self.assertEqual(pending.result(), {"sessions": []})

    def test_watch_is_spectator_only_and_cannot_follow_a_restart(self):
        one = self.first.call("start")
        owner_id = one["owner_id"]
        self.assertTrue(hasattr(sessions, "Spectator"))
        view = sessions.Spectator(owner_id)
        self.assertEqual(view.role, "spectator")
        self.assertNotIn("_token", vars(view))
        for op in ("takeover", "act", "input", "sessions", "stop", "describe", "inspect"):
            with self.assertRaises(RelayError) as error:
                view.call(op)
            self.assertEqual(error.exception.code, "forbidden")
        for op in ("observe", "frame"):
            with self.assertRaises(RelayError) as error:
                view.call(op)
            self.assertEqual(error.exception.code, "no_game")
        self.first.call("stop")
        self.first.call("start")
        with self.assertRaises(RelayError) as stale:
            view.call("observe")
        self.assertEqual(stale.exception.code, "disconnected")

    def test_discovery_ignores_dead_brokers_and_other_homes(self):
        self.assertTrue(hasattr(sessions, "Spectator"))
        one = self.first.call("start")
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home):
            self.assertEqual(self.second.call("sessions"), {"sessions": []})
            with self.assertRaises(RelayError):
                sessions.Spectator(one["owner_id"])
        self.first._process.kill()
        self.first._process.wait(timeout=5)
        self.assertEqual(self.second.call("sessions"), {"sessions": []})
        with self.assertRaises(RelayError):
            sessions.Spectator(one["owner_id"])

    def test_owner_conflicts_fail_closed_and_ticket_clients_do_not_discover(self):
        one = self.first.call("start")
        with patch.object(sessions, "identity", return_value=self.first._owner):
            other = self.owner()
            with self.assertRaises(RelayError) as conflict:
                other.call("start")
            self.assertEqual(conflict.exception.code, "owner_conflict")
        self.assertEqual(one, self.first.call("status"))
        self.assertEqual(len(sessions.catalog()["sessions"]), 1)
        for role in ("player", "spectator", "human", "inspector"):
            client = Client(Path(one["adapter_ticket"]).with_name(f"{role}.json"))
            with self.assertRaises(RelayError) as denied:
                client.call("sessions")
            self.assertEqual(denied.exception.code, "forbidden")

    def test_id_is_not_a_path_and_peer_must_match(self):
        one = self.first.call("start")
        self.assertTrue(hasattr(sessions, "Spectator"))
        with patch.object(socket.socket, "connect", side_effect=AssertionError("unexpected connect")):
            for value in ("", "..", "./spectator.json", one["owner_id"] + "\n", "/", "a" * 1024):
                with self.assertRaises(RelayError):
                    sessions.Spectator(value)
        with patch.object(socket.socket, "getsockopt", return_value=bytes(12)):
            self.assertEqual(sessions.catalog()["sessions"], [])
            with self.assertRaises(RelayError):
                sessions.Spectator(one["owner_id"])

    def test_watch_does_not_read_replaced_ticket_or_forward_raw_observation(self):
        one = self.first.call("start")
        path = Path(one["adapter_ticket"])
        ticket = json.loads(path.read_bytes())
        spectator = path.with_name("spectator.json")
        spectator.unlink()
        spectator.symlink_to(path.with_name("human.json"))
        with (
            socket.create_connection(("127.0.0.1", ticket["port"]), timeout=3) as game,
            game.makefile("rb") as reader,
        ):
            game.sendall(encode({"v": 1, "op": "attach", "args": {}, "token": ticket["token"]}))
            self.assertIn("result", decode(reader.readline()))
            frame = {"number": 1, "jpeg": "/9j/2Q=="}
            game.sendall(encode({"v": 1, "frame": frame}))
            view = sessions.Spectator(one["owner_id"])
            with ThreadPoolExecutor(1) as pool:
                pending = pool.submit(view.call, "observe")
                request = decode(reader.readline())
                self.assertEqual((request["op"], request["role"]), ("observe", "spectator"))
                public = {"driver": "agent", "objective": "Explore", "ui": {"menu": False}}
                state = {
                    **public,
                    "ui": {"paused": False, "local": False},
                    "self": {"x": 1},
                    "lease": "private",
                }
                game.sendall(encode({"v": 1, "id": request["id"], "result": state}))
                self.assertEqual(pending.result(timeout=3), public)
            self.assertEqual(view.call("frame"), frame)
            self.assertTrue(view.alive())
            with patch("playrelay.viewer.serve") as serve:
                sessions.run(
                    SimpleNamespace(command="watch", port=0, share="local", owner_id=one["owner_id"])
                )
            self.assertIs(serve.call_args.kwargs["discover"], False)
            self.assertTrue(sessions.catalog()["sessions"][0]["attached"])
            self.first.call("stop")
            self.assertFalse(view.alive())

    def test_watch_forwards_only_public_health_counters(self):
        one = self.first.call("start")
        view = sessions.Spectator(one["owner_id"])
        public = {"driver": "agent", "objective": "Explore", "ui": {"menu": False}, "tick": 18}
        frame = {"number": 19, "age_ms": 1530, "jpeg": "/9j/2Q=="}
        for op, payload in (("observe", public), ("frame", frame)):
            with self.subTest(op=op), patch.object(Client, "call", return_value={**payload, "extra": 17}):
                self.assertEqual(view.call(op), payload)

    def test_raw_socket_cannot_run_lifecycle_or_takeover(self):
        one = self.first.call("start")
        for command in (b"stop", b"takeover", b"x" + one["session_id"].encode()):
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(2)
                sock.connect("\0" + sessions._namespace() + one["owner_id"])
                sock.sendall(command)
                sock.shutdown(socket.SHUT_WR)
                self.assertEqual(sock.recv(100), b"")
        self.assertEqual(self.first.call("status"), one)

    def test_bad_socket_data_is_not_relayed(self):
        self.first.call("start")
        with patch.object(sessions.Publication, "snapshot", return_value={"adapter_ticket": "/private"}):
            self.assertEqual(sessions.catalog(), {"sessions": []})
        with patch.object(sessions.Publication, "snapshot", return_value={"junk": "x" * 1024}):
            self.assertEqual(sessions.catalog(), {"sessions": []})

    def test_watch_does_not_forward_nested_private_fields(self):
        one = self.first.call("start")
        view = sessions.Spectator(one["owner_id"])
        malformed = {"driver": "agent", "objective": {"lease": "private"}, "ui": {"menu": False}}
        with patch.object(Client, "call", return_value=malformed), self.assertRaises(RelayError):
            view.call("observe")

    def test_owner_crash_does_not_leave_discoverable_record_or_harm_neighbor(self):
        one = self.first.call("start")
        code = (
            "import sys; from playrelay.managed import ManagedPlayer; "
            "player = ManagedPlayer(); print(player.call('start')['owner_id'], flush=True); "
            "sys.stdin.read()"
        )
        with subprocess.Popen(
            [sys.executable, "-B", "-c", code],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env={**os.environ, "TMPDIR": os.environ["HOME"]},
            text=True,
        ) as child:
            try:
                assert child.stdout is not None
                with selectors.DefaultSelector() as selector:
                    selector.register(child.stdout, selectors.EVENT_READ)
                    self.assertTrue(selector.select(10))
                other = child.stdout.readline().strip()
                rows = sessions.catalog()["sessions"]
                self.assertEqual({one["owner_id"], other}, {r["owner_id"] for r in rows})
                self.assertEqual({child.pid, os.getpid()}, {r["owner_pid"] for r in rows})
                seats = set(Path.home().glob("playrelay-*/seat")) - {Path(one["adapter_ticket"]).parent}
                self.assertEqual(len(seats), 1)
            finally:
                child.kill()
                child.wait(timeout=3)
        seat = seats.pop()
        deadline = time.monotonic() + 5
        while seat.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(seat.exists(), "broker did not retire on owner EOF")
        self.assertEqual([r["owner_id"] for r in sessions.catalog()["sessions"]], [one["owner_id"]])
        self.assertEqual(self.first.call("status"), one)

    def test_no_inherited_authority(self):
        one = self.first.call("start")
        with patch.object(os, "getpid", return_value=one["owner_pid"] + 1):
            self.first.close()
            with self.assertRaises(RelayError) as error:
                self.first.call("stop")
            self.assertEqual(error.exception.code, "disconnected")
        self.assertEqual(self.first.call("status"), one)
