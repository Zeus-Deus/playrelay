"""Chats that share one MCP process must never share or stop each other's game."""

import itertools
import json
import os
import socket
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playrelay.seats import LIMIT, Seats
from playrelay.wire import RelayError, decode, encode


@unittest.skipUnless(os.name == "posix", "managed brokers need POSIX")
class SeatTests(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        private = patch.dict(os.environ, HOME=home.name)
        private.start()
        self.addCleanup(private.stop)
        self.seats = Seats()
        self.addCleanup(self.seats.close)

    def refused(self, code, op, **args):
        with self.assertRaises(RelayError) as error:
            self.seats.call(op, **args)
        self.assertEqual(error.exception.code, code)
        return error.exception

    def test_two_chats_get_their_own_seat_even_at_the_same_moment(self):
        with ThreadPoolExecutor(2) as chats:
            one, two = chats.map(lambda _: self.seats.call("start"), range(2))
        self.assertNotEqual(one["seat"], two["seat"])
        self.assertNotEqual(one["adapter_ticket"], two["adapter_ticket"])
        self.seats.call("stop", seat=two["seat"])
        self.assertTrue(self.seats.call("status", seat=one["seat"])["running"])
        self.assertTrue(Path(one["adapter_ticket"]).exists())
        self.assertFalse(Path(two["adapter_ticket"]).exists())

    def test_a_named_seat_is_reused(self):
        one = self.seats.call("start", seat="lighthouse")
        self.assertEqual(one["seat"], "lighthouse")
        self.assertEqual(
            self.seats.call("start", seat="lighthouse")["adapter_ticket"], one["adapter_ticket"]
        )

    def test_calls_without_a_seat_work_only_while_they_are_unambiguous(self):
        self.refused("not_running", "observe")
        self.assertFalse(self.seats.call("status")["running"])
        self.assertFalse(self.seats.call("stop")["running"])
        one = self.seats.call("start")
        self.refused("no_game", "observe")
        self.assertEqual(self.seats.call("status")["seat"], one["seat"])
        two = self.seats.call("start")
        error = self.refused("seat_required", "observe")
        self.assertEqual({s["seat"] for s in error.details["seats"]}, {one["seat"], two["seat"]})
        self.assertEqual(
            {s["seat"] for s in self.seats.call("status")["seats"]}, {one["seat"], two["seat"]}
        )
        self.refused("no_game", "observe", seat=one["seat"])

    def test_nobody_records_or_finishes_another_chats_clip(self):
        one = self.seats.call("start")
        self.refused("seat_required", "record", stop=True)
        self.refused("not_recording", "record", seat=one["seat"], stop=True)
        self.refused("invalid_arguments", "record", seat=one["seat"])
        self.refused("invalid_arguments", "record", seat=one["seat"], path="/clip.mp4", stop=True)

    def test_nobody_stops_a_game_without_naming_it(self):
        one = self.seats.call("start")
        self.refused("seat_required", "stop")
        self.refused("unknown_seat", "stop", seat="someone-else")
        self.assertTrue(self.seats.call("status", seat=one["seat"])["running"])
        self.assertFalse(self.seats.call("stop", seat=one["seat"])["running"])
        self.refused("unknown_seat", "observe", seat=one["seat"])

    def test_checking_a_closed_seat_is_an_answer_not_an_error(self):
        one = self.seats.call("start")["seat"]
        self.seats.call("stop", seat=one)
        for op in ("status", "stop"):
            closed = self.seats.call(op, seat=one)
            self.assertEqual((closed["seat"], closed["running"], closed["attached"]), (one, False, False))
            self.assertIn("relay_start", closed["next"])
        self.refused("unknown_seat", "status", seat="never-opened")
        self.assertTrue(self.seats.call("start", seat=one)["running"])

    def test_nobody_plays_a_game_without_naming_it(self):
        self.seats.call("start")
        for op, args in (
            ("act", {"action": "jump"}),
            ("steer", {"ticks": 60}),
            ("cancel", {}),
            ("plan", {}),
        ):
            self.refused("seat_required", op, lease="another-chat", **args)

    def test_a_stop_and_a_start_of_one_seat_never_leave_a_dead_ticket(self):
        for _ in range(6):
            self.seats.call("start", seat="shared")
            with ThreadPoolExecutor(2) as chats:
                stop = chats.submit(self.seats.call, "stop", seat="shared")
                start = chats.submit(self.seats.call, "start", seat="shared")
                stop.result()
                ticket = Path(start.result()["adapter_ticket"])
            rows = self.seats.call("status").get("seats", [])
            open_ = self.seats.call("status").get("seat") == "shared" or bool(rows)
            self.assertEqual(ticket.exists(), open_)
            if open_:
                self.seats.call("stop", seat="shared")

    def test_one_failed_start_does_not_orphan_the_next(self):
        from playrelay.managed import ManagedPlayer

        real, first = ManagedPlayer._start, []

        def flaky(player):
            first.append(1)
            if len(first) == 1:
                raise RelayError("start_failed")
            return real(player)

        with patch.object(ManagedPlayer, "_start", flaky), ThreadPoolExecutor(2) as chats:
            tries = [chats.submit(self.seats.call, "start", seat="shared") for _ in range(2)]
            good = [t.result() for t in tries if not t.exception()]
        self.assertEqual(len(good), 1)
        self.assertTrue(self.seats.call("status", seat="shared")["running"])

    def test_at_the_limit_only_an_old_seat_without_a_game_is_reclaimed(self):
        names = [self.seats.call("start")["seat"] for _ in range(LIMIT)]
        self.refused("seat_limit", "start")
        with patch("playrelay.seats.UNUSED_S", 0):
            fresh = self.seats.call("start")
        self.assertFalse(self.seats.call("status", seat=names[0])["running"])
        self.assertTrue(self.seats.call("status", seat=fresh["seat"])["running"])
        playing = patch.object(
            Seats, "_row", staticmethod(lambda item: {"seat": item[0], "game": "Garden"})
        )
        with patch("playrelay.seats.UNUSED_S", 0), playing:
            self.refused("seat_limit", "start")

    def test_seats_are_bounded_and_a_failed_start_leaves_none(self):
        with patch("playrelay.managed.ManagedPlayer._start", side_effect=RelayError("start_failed")):
            self.refused("start_failed", "start")
        self.assertNotIn("seats", self.seats.call("status"))
        with patch("playrelay.managed.ManagedPlayer.call", return_value={"running": True}):
            for _ in range(LIMIT):
                self.seats.call("start")
            self.refused("seat_limit", "start")

    def test_closing_the_host_closes_every_seat(self):
        tickets = [Path(self.seats.call("start")["adapter_ticket"]) for _ in range(2)]
        self.seats.close()
        self.assertFalse(any(t.exists() for t in tickets))
        self.refused("disconnected", "start")


class FakeGame:
    """Attach to a seat like a running game does."""

    def __init__(self, ticket):
        self.driver = "agent"
        data = json.loads(Path(ticket).read_bytes())
        self.socket = socket.create_connection(("127.0.0.1", data["port"]), timeout=20)
        self.socket.sendall(encode({"v": 1, "token": data["token"], "op": "attach", "args": {}}))
        self.lines = self.socket.makefile("rb")
        assert "result" in decode(self.lines.readline())
        self.gone = threading.Event()
        threading.Thread(target=self.play, daemon=True).start()

    def play(self):
        try:
            while line := self.lines.readline():
                view = {
                    "tick": 1,
                    "driver": self.driver,
                    "goal": "",
                    "events": [],
                    "actions": [],
                    "game": "Garden",
                }
                self.socket.sendall(encode({"v": 1, "id": decode(line)["id"], "result": view}))
        except OSError:
            pass
        self.gone.set()


@unittest.skipUnless(sys.platform == "linux", "Linux render admission")
class UnusedGames(unittest.TestCase):
    """A forgotten game must not hold the graphics card while others wait. A game in use always may."""

    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        private = patch.dict(os.environ, HOME=home.name)
        private.start()
        self.addCleanup(private.stop)
        self.waiting = 1
        queue = patch("playrelay.gpu.status", lambda: {"running": 2, "limit": 2, "waiting": self.waiting})
        queue.start()
        self.addCleanup(queue.stop)
        often = patch("playrelay.seats._TEND_S", 0.2)
        often.start()
        self.addCleanup(often.stop)

    def open(self, idle):
        self.seats = Seats(idle_release=idle)
        self.addCleanup(self.seats.close)
        started = self.seats.call("start")
        game = FakeGame(started["adapter_ticket"])
        self.addCleanup(game.socket.close)
        self.assertTrue(self.seats.call("status", seat=started["seat"])["attached"])
        return started["seat"], game

    def test_is_released_and_says_so(self):
        seat, game = self.open(idle=1)
        self.assertTrue(game.gone.wait(6), "a forgotten game kept its place")
        status = self.seats.call("status", seat=seat)
        self.assertFalse(status["running"])
        self.assertIn("other jobs", status["closed"])
        with self.assertRaises(RelayError) as error:
            self.seats.call("observe", seat=seat)
        self.assertIn("other jobs", str(error.exception))

    def test_stays_while_nobody_waits_or_when_told_to(self):
        self.waiting = 0
        _, game = self.open(idle=1)
        self.assertFalse(game.gone.wait(3))
        self.waiting = 1
        self.assertTrue(game.gone.wait(6))
        _, kept = self.open(idle=0)
        self.assertFalse(kept.gone.wait(3))

    def test_stays_while_its_chat_checks_on_it(self):
        seat, game = self.open(idle=2)
        for _ in range(8):
            self.seats.call("observe", seat=seat)
            self.assertFalse(game.gone.wait(0.5))
        self.assertTrue(game.gone.wait(8))

    def test_a_job_that_only_passes_through_the_queue_closes_nothing(self):
        looks = itertools.cycle((1, 0))  # A different job each time, gone at the next look.
        with patch("playrelay.gpu.status", lambda: {"running": 1, "limit": 2, "waiting": next(looks)}):
            _, game = self.open(idle=1)
            self.assertFalse(game.gone.wait(4))

    def test_another_chat_looking_around_does_not_count(self):
        seat, game = self.open(idle=2)
        end = time.monotonic() + 8
        while not game.gone.is_set() and time.monotonic() < end:
            self.seats.call("status")
            self.seats.call("status", seat=seat)  # It may look up every seat to find the one in its way.
            time.sleep(0.2)
        self.assertTrue(game.gone.is_set())

    def test_someone_at_the_games_own_keyboard_keeps_it_and_gets_the_full_time_after(self):
        _, game = self.open(idle=2)
        game.driver = "human"
        self.assertFalse(game.gone.wait(5))
        game.driver = "agent"
        self.assertFalse(game.gone.wait(1))
        self.assertTrue(game.gone.wait(8))
