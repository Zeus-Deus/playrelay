"""One private seat per chat, although every chat of an agent host shares this MCP process."""

import secrets
import threading

from playrelay.client import RelayError
from playrelay.managed import LIFECYCLE, ManagedPlayer
from protocol.operations import valid_name

LIMIT = 8


class Seats:
    role = "player"

    def __init__(self, *, compose=False):
        self._compose = compose
        self._lock = threading.Lock()
        self._players: dict[str, ManagedPlayer] = {}
        self._closed = False
        self._none = ManagedPlayer(compose=compose)  # Never started. Answers when there is no seat.

    def call(self, op, seat=None, **args):
        if seat is not None and not valid_name(seat):
            raise RelayError("invalid_arguments", "seat: use the value returned by relay_start")
        if op == "start":
            return self._start(seat, args)
        name, player = self._find(op, seat)
        if name is None:
            result = player.call(op, **args)
            if op == "status" and (listed := self._list()):
                result.update(seats=listed, next="Pass your own seat. Call relay_start for a new one.")
            return result
        result = player.call(op, **args)
        if op == "stop":
            with self._lock:
                if self._players.get(name) is player:
                    del self._players[name]
            player.close()
        return {"seat": name, **result} if op in LIFECYCLE else result

    def _find(self, op, seat):
        with self._lock:
            if self._closed:
                raise RelayError("disconnected")
            players = dict(self._players)
        if op == "sessions" or (seat is None and not players):
            return None, self._none
        if seat in players:
            return seat, players[seat]
        if seat is not None:
            raise RelayError(
                "unknown_seat", "That seat is closed. Call relay_start.", details={"seats": self._list()}
            )
        # Another chat may own the only seat. Reading it is harmless, stopping it is not.
        if len(players) == 1 and op != "stop":
            return next(iter(players.items()))
        if op == "status":
            return None, self._none
        raise RelayError(
            "seat_required",
            "Pass the seat relay_start gave you. Other chats have games here too.",
            details={"seats": self._list()},
        )

    def _start(self, seat, args):
        with self._lock:
            if self._closed:
                raise RelayError("disconnected")
            name = seat or secrets.token_hex(3)
            player = self._players.get(name)
            if player is None:
                if len(self._players) >= LIMIT:
                    raise RelayError("seat_limit", "Stop a seat you no longer use with relay_stop.")
                player = self._players[name] = ManagedPlayer(compose=self._compose)
        try:
            return {"seat": name, **player.call("start", **args)}
        except BaseException:
            with self._lock:
                if not player.running and self._players.get(name) is player:
                    del self._players[name]
            raise

    def _list(self):
        with self._lock:
            players = list(self._players.items())
        rows = []
        for name, player in players:
            row = {"seat": name, "game": None}
            try:
                game = player.call("describe").get("game")
                row["game"] = game if isinstance(game, str) else "unnamed"
            except RelayError as exc:
                if exc.code == "game_timeout":
                    row["game"] = "not responding"
            rows.append(row)
        return rows

    def close(self):
        with self._lock:
            self._closed = True
            players = [*self._players.values(), self._none]
            self._players.clear()
        for player in players:
            player.close()
