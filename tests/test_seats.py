"""Chats that share one MCP process must never share or stop each other's game."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playrelay.seats import LIMIT, Seats
from playrelay.wire import RelayError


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

    def test_nobody_stops_a_game_without_naming_it(self):
        one = self.seats.call("start")
        self.refused("seat_required", "stop")
        self.refused("unknown_seat", "stop", seat="someone-else")
        self.assertTrue(self.seats.call("status", seat=one["seat"])["running"])
        self.assertFalse(self.seats.call("stop", seat=one["seat"])["running"])
        self.refused("unknown_seat", "observe", seat=one["seat"])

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
