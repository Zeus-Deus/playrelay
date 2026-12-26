"""One private seat per chat, although every chat of an agent host shares this MCP process."""

import secrets
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress

from playrelay import gpu
from playrelay.client import RelayError
from playrelay.managed import LIFECYCLE, ManagedPlayer
from protocol.operations import valid_name

LIMIT = 8
UNUSED_S = 3600  # At the limit, a seat without a game that nobody touched this long may be reclaimed.
IDLE_RELEASE_S = 1800
_TEND_S = 30
_STOPPED = "It was stopped with relay_stop."


class _Seat:
    def __init__(self, compose):
        self.player = ManagedPlayer(compose=compose)
        self.turn = threading.Lock()  # One start or stop at a time. Taken before the registry lock.
        self.used = time.monotonic()
        self.needed = self.used  # Without mere status checks. Any waiting chat may make those.


class Seats:
    role = "player"

    def __init__(self, *, compose=False, idle_release=IDLE_RELEASE_S):
        self._compose = compose
        self._idle_release = idle_release
        self._ended = threading.Event()
        self._tender: threading.Thread | None = None
        self._past: dict[str, str] = {}  # Why the latest closed seats are closed.
        self._lock = threading.Lock()
        self._seats: dict[str, _Seat] = {}
        self._closed = False
        self._none = ManagedPlayer(compose=compose)  # Never started. Answers when there is no seat.

    def call(self, op, seat=None, **args):
        if seat is not None and not valid_name(seat):
            raise RelayError("invalid_arguments", "seat: use the value returned by relay_start")
        if op == "start":
            return self._start(seat, args)
        if op in ("status", "stop") and not args and (reason := self._closed_seat(seat)):
            following = "This seat is closed. Call relay_start for a new one."
            return {"seat": seat, **self._none.call("status"), "closed": reason, "next": following}
        name, found = self._find(op, seat, controls="lease" in args or op in ("stop", "record"))
        if found is None:
            result = self._none.call(op, **args)
            if op == "status" and (listed := self._list()):
                result.update(seats=listed, next="Pass your own seat. Call relay_start for a new one.")
            return result
        if seat is not None:  # Another chat looking around is no sign that the owner is still there.
            found.used = time.monotonic()
            if op != "status":
                found.needed = found.used
        result = self._stop(name, found, args) if op == "stop" else found.player.call(op, **args)
        if op == "status" and seat is None:
            result["next"] = "If this seat is yours, pass it. Otherwise call relay_start for your own."
        return {"seat": name, **result} if op in LIFECYCLE else result

    def _find(self, op, seat, controls):
        with self._lock:
            if self._closed:
                raise RelayError("disconnected")
            seats = dict(self._seats)
        if op == "sessions" or (seat is None and not seats):
            return None, None
        if seat in seats:
            return seat, seats[seat]
        if seat is not None:
            message = " ".join(
                filter(None, ("That seat is closed.", self._past.get(seat), "Call relay_start."))
            )
            raise RelayError("unknown_seat", message, details={"seats": self._list()})
        # Another chat may own the only seat. Reading it is harmless. Playing or stopping it is not.
        if len(seats) == 1 and not controls:
            return next(iter(seats.items()))
        if op == "status":
            return None, None
        raise RelayError(
            "seat_required",
            "Pass the seat relay_start gave you. Other chats have games here too.",
            details={"seats": self._list()},
        )

    def _closed_seat(self, name):
        with self._lock:
            return None if self._closed or name in self._seats else self._past.get(name)

    def _registered(self, name, seat):
        with self._lock:
            return self._seats.get(name) is seat

    def _remove(self, name, seat, reason=None):
        with self._lock:
            if self._seats.get(name) is seat:
                del self._seats[name]
                if reason:
                    self._past.pop(name, None)
                    self._past[name] = reason
                    while len(self._past) > 256:
                        del self._past[next(iter(self._past))]

    def _claim(self, name):
        with self._lock:
            if self._closed:
                raise RelayError("disconnected")
            if name is None:
                name = secrets.token_hex(3)
                while name in self._seats:
                    name = secrets.token_hex(3)
            if name not in self._seats:
                if len(self._seats) >= LIMIT:
                    return name, None
                self._seats[name] = _Seat(self._compose)
            return name, self._seats[name]

    def _start(self, wanted, args):
        while True:
            name, seat = self._claim(wanted)
            if seat is None:
                if self._reclaim():
                    continue
                raise RelayError(
                    "seat_limit",
                    "Stop a seat you no longer use with relay_stop.",
                    details={"seats": self._list()},
                )
            with seat.turn:
                # A stop may have closed this seat while we waited for it.
                if not self._registered(name, seat):
                    continue
                seat.used = seat.needed = time.monotonic()
                try:
                    started = {"seat": name, **seat.player.call("start", **args)}
                    self._tend()
                    return started
                except BaseException:
                    if not seat.player.running:
                        self._remove(name, seat)
                    raise

    def _stop(self, name, seat, args):
        with seat.turn:
            if not self._registered(name, seat):
                raise RelayError("unknown_seat", "That seat is closed. Call relay_start.")
            result = seat.player.call("stop", **args)
            self._remove(name, seat, _STOPPED)
            seat.player.close()
            return result

    def _tend(self):
        with self._lock:
            if self._idle_release and not self._tender and not self._closed:
                self._tender = threading.Thread(target=self._release_unused, daemon=True)
                self._tender.start()

    def _release_unused(self):
        """A chat can end without stopping its game. Then nobody else would ever free its place."""
        waited = False
        while not self._ended.wait(_TEND_S):
            with suppress(RelayError, OSError, subprocess.SubprocessError):
                # Every job passes through the queue. Only one that is still there next time is stuck.
                before, waited = waited, False
                waited = bool(gpu.status()["waiting"])
                if before and waited:
                    self._release_one()

    def _release_one(self):
        with self._lock:
            seats = sorted(self._seats.items(), key=lambda item: item[1].needed)
        for name, seat in seats:
            if time.monotonic() - seat.needed < self._idle_release:
                return
            idle = seat.player.unused(self._idle_release)
            if idle == 0:
                seat.needed = time.monotonic()
            if not idle or idle < self._idle_release or not seat.turn.acquire(blocking=False):
                continue
            try:
                if self._registered(name, seat) and time.monotonic() - seat.needed >= self._idle_release:
                    reason = f"Its game was unused for {idle // 60} minutes while other jobs waited, so it was closed."
                    self._remove(name, seat, reason)
                    seat.player.close()
                    return  # The next job may need no more than this.
            finally:
                seat.turn.release()

    def _reclaim(self):
        """Close the longest unused seat that has no game. Never closes a running game."""
        with self._lock:
            seats = sorted(self._seats.items(), key=lambda item: item[1].used)
        for name, seat in seats:
            if time.monotonic() - seat.used < UNUSED_S:
                return False
            if self._row((name, seat))["game"] is not None or not seat.turn.acquire(blocking=False):
                continue
            try:
                if self._registered(name, seat):
                    self._remove(name, seat, "Its place was needed and it had no game.")
                    seat.player.close()
                    return True
            finally:
                seat.turn.release()
        return False

    @staticmethod
    def _row(item):
        name, seat = item
        row = {"seat": name, "game": None, "unused_s": int(time.monotonic() - seat.used)}
        try:
            game = seat.player.call("describe").get("game")
            row["game"] = game if isinstance(game, str) else "unnamed"
        except RelayError as exc:
            if exc.code not in ("no_game", "not_running", "disconnected"):
                row["game"] = "not responding"
        return row

    def _list(self):
        with self._lock:
            seats = list(self._seats.items())
        if not seats:
            return []
        with ThreadPoolExecutor(len(seats)) as pool:  # Several hung games must not add up.
            return list(pool.map(self._row, seats))

    def close(self):
        with self._lock:
            self._closed = True
            self._ended.set()
            players = [*(seat.player for seat in self._seats.values()), self._none]
            self._seats.clear()
        for player in players:
            player.close()
