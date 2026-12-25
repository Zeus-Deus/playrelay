"""A session owns exactly one adapter. Only the broker assigns caller roles."""

import asyncio
import base64
import os
import secrets
from contextlib import suppress
from pathlib import Path

from playrelay.director import Director
from playrelay.media import Media
from playrelay.version import RELEASE
from playrelay.wire import REQUEST_LIMIT, RESPONSE_LIMIT, RelayError, decode, encode, in_use, result
from protocol.operations import MAX_CURSOR, ROLES, VERSION, denial, explain

# Launchers and status checks poll these without anyone playing or watching. The inspector
# role is excluded as well: it belongs to recorders that run for as long as the game does.
_POLLS = {"observe", "describe", "events", "presence"}
_PATIENCE_S = 5
# A crowded graphics card can hold a game for minutes. Past this it is not coming back.
_HANG_S = 300
_LETTING_GO = ("cancel", "release")


async def _adapter_line(reader: asyncio.StreamReader) -> bytes:
    # Only an authenticated adapter may send frames larger than the ingress limit.
    data = bytearray()
    while True:
        try:
            data.extend(await reader.readuntil())
            return bytes(data)
        except asyncio.LimitOverrunError as exc:
            if len(data) + exc.consumed >= RESPONSE_LIMIT:
                raise RelayError("too_large") from None
            data.extend(await reader.readexactly(exc.consumed))
        except asyncio.IncompleteReadError:
            return b""


class _Game:
    def __init__(self, writer: asyncio.StreamWriter):
        self.writer = writer
        self.attachment = secrets.token_hex(16)
        self.serial = 0
        self.pending: dict[int, tuple[asyncio.Future, str, str]] = {}
        self.late: dict[int, tuple[str, str]] = {}  # Sent, given up on, still unanswered.
        self.hang: asyncio.TimerHandle | None = None
        self.cursor = 0
        self.touched = asyncio.get_running_loop().time()
        self.advanced = asyncio.Event()
        self.waiters = 0
        self.director = Director(self.call, self.touch)
        self.frame: dict | None = None
        self.frame_time = 0.0
        self.media: Media | None = None

    def touch(self):
        self.touched = asyncio.get_running_loop().time()

    def idle(self) -> float:
        if self.waiters or self.director.running():
            self.touch()
        return asyncio.get_running_loop().time() - self.touched

    async def call(self, role: str, op: str, args: dict, patience: float | None = None) -> dict:
        if op == "frame":
            if self.media:
                return result(decode(self.media.latest()))
            if not self.frame or asyncio.get_running_loop().time() - self.frame_time > 2:
                raise RelayError("not_ready")
            return self.frame
        if op == "wait":
            limit = 24 if role in ("player", "human") else 20
            if self.waiters >= limit and not self.director.executing():
                raise RelayError("busy")
            self.waiters += 1
            try:
                if self.cursor <= args["after"]:
                    with suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(self.advanced.wait(), args.get("timeout_ms", 3000) / 1000)
                events = await self._request(role, "events", {"after": args["after"]})
                return {**events, "timed_out": not events.get("events")}
            finally:
                self.waiters -= 1
        return await self._request(role, op, args, patience)

    async def _request(self, role: str, op: str, args: dict, patience: float | None = None) -> dict:
        if self.writer.is_closing():
            raise RelayError("disconnected")
        # Orders sent to a hung game would all run when it wakes. Only letting go may wait there.
        if self.late and (op not in _LETTING_GO or len(self.late) >= 32):
            raise RelayError("game_timeout", "Game is not responding. Nothing was sent.")
        priority = self.director.executing() or op in ("cancel", "takeover", "release", "input")
        if len(self.pending) >= (32 if priority else 28):
            raise RelayError("busy")
        reply = asyncio.get_running_loop().create_future()
        serial = self._send(role, op, args)
        self.pending[serial] = (reply, role, op)
        try:
            return result(await asyncio.wait_for(reply, patience or _PATIENCE_S))
        except asyncio.TimeoutError:
            if serial in self.pending:
                self.late[serial] = (role, op)
            if self.late and self.hang is None:
                self.hang = asyncio.get_running_loop().call_later(_HANG_S, self.close)
            raise RelayError("game_timeout", "Game unresponsive; outcome unknown.") from None
        finally:
            self.pending.pop(serial, None)

    def _send(self, role: str, op: str, args: dict) -> int:
        request = encode(
            {"v": VERSION, "id": self.serial + 1, "role": role, "op": op, "args": args}, REQUEST_LIMIT
        )
        self.serial += 1
        self.writer.write(request)
        return self.serial

    def _awake(self, serial: int, message: dict):
        """Discard an answer nobody waits for, but never keep a turn nobody received."""
        role, op = self.late.pop(serial)
        if self.hang:
            self.hang.cancel()
        self.hang = None
        given = message.get("result")
        if op == "takeover" and isinstance(given, dict) and isinstance(given.get("lease"), str):
            self.late[self._send(role, "release", {"lease": given["lease"]})] = (role, "release")
        if self.late:
            self.hang = asyncio.get_running_loop().call_later(_HANG_S, self.close)

    async def receive(self, reader: asyncio.StreamReader):
        while line := await _adapter_line(reader):
            message = decode(line)
            if self.media is None and message.keys() == {"v", "frame"}:
                frame = message["frame"]
                if (
                    not isinstance(frame, dict)
                    or type(frame.get("number")) is not int
                    or not 0 <= frame["number"] <= MAX_CURSOR
                    or not isinstance(frame.get("jpeg"), str)
                ):
                    raise RelayError("invalid_frame")
                image = base64.b64decode(frame["jpeg"], validate=True)
                if not (image.startswith(b"\xff\xd8") and image.endswith(b"\xff\xd9")):
                    raise RelayError("invalid_frame")
                if not self.frame or self.frame["number"] < frame["number"]:
                    self.frame = {"number": frame["number"], "jpeg": frame["jpeg"]}
                    self.frame_time = asyncio.get_running_loop().time()
                continue
            if message.keys() == {"v", "seq"}:
                seq = message["seq"]
                if type(seq) is not int or not self.cursor < seq <= MAX_CURSOR:
                    raise RelayError("invalid_cursor")
                self.cursor = seq
                self.advanced.set()
                self.advanced = asyncio.Event()
                continue
            self.answer(message)

    def answer(self, message: dict):
        serial = message.get("id")
        if type(serial) is int and serial in self.pending and self.pending[serial][0].cancelled():
            # It crossed its own timeout, whose handler has not run yet.
            self.late[serial] = self.pending.pop(serial)[1:]
        if type(serial) is int and serial in self.late:
            self._awake(serial, message)
            return
        if type(serial) is not int or serial not in self.pending or self.pending[serial][0].done():
            raise RelayError("invalid_response")
        self.pending[serial][0].set_result(message)

    def close(self):
        if self.hang:
            self.hang.cancel()
        if self.media:
            self.media.close()
        self.writer.close()
        self.advanced.set()
        for reply, _, _ in self.pending.values():
            if not reply.done():
                reply.set_exception(RelayError("disconnected", "Game detached; outcome unknown."))


# Some cleaners delete a temporary folder with nothing changed inside for a day, even with a game
# attached. The tickets themselves must not change: their owner checks their identity.
_KEEP_S = 600


class Broker:
    def __init__(self, directory: str | Path, *, lab: bool = False, idle: float = 0):
        if lab and idle:
            raise RelayError("invalid_arguments", "A lab session is never released for being idle.")
        self._idle = idle
        self._reaper: asyncio.Task | None = None
        self._keeper: asyncio.Task | None = None
        self.directory = Path(directory)
        self.lab = lab
        self._server: asyncio.AbstractServer | None = None
        self._tokens: dict[str, str] = {}
        self._files: dict[Path, tuple[int, int, int]] = {}
        self._tasks: dict[asyncio.Task, asyncio.StreamWriter] = {}
        self._game: _Game | None = None

    @staticmethod
    def _identity(path: Path) -> tuple[int, int, int]:
        stat = path.lstat()
        return stat.st_dev, stat.st_ino, stat.st_ctime_ns

    def _create(self, filename: str, data: bytes):
        path = self.directory / filename
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as file:
            file.write(data)
        self._files[path] = self._identity(path)

    async def start(self):
        if self._server:
            raise RelayError("already_running")
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        except FileExistsError:
            raise RelayError("session_exists", "Use a fresh session directory.") from None
        created = self._identity(self.directory)
        try:
            self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0, limit=REQUEST_LIMIT)
            port = self._server.sockets[0].getsockname()[1]
            self._create(".gitignore", b"*\n")
            for role in (*ROLES, "adapter"):
                if role == "developer" and not self.lab:
                    continue
                token = secrets.token_hex(32)
                data = encode({"v": VERSION, "role": role, "port": port, "token": token})
                self._create(f"{role}.json", data)
                self._tokens[token] = role
            self._keeper = asyncio.create_task(self._keep())
            if self._idle:
                self._reaper = asyncio.create_task(self._reap())
        except BaseException:
            if self._server is None:
                with suppress(OSError):
                    if self._identity(self.directory) == created:
                        self.directory.rmdir()
            else:
                await self.close()
            raise

    async def close(self):
        server, self._server = self._server, None
        if not server:
            return
        server.close()
        for chore in filter(None, (self._keeper, self._reaper)):
            chore.cancel()
            await asyncio.gather(chore, return_exceptions=True)
        for task, writer in self._tasks.items():
            writer.transport.abort()
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await server.wait_closed()
        for path, identity in reversed(self._files.items()):
            with suppress(FileNotFoundError):
                if self._identity(path) == identity:
                    path.unlink()
        self._files.clear()
        self._tokens.clear()
        with suppress(OSError):
            self.directory.rmdir()

    async def _keep(self):
        while True:
            await asyncio.sleep(_KEEP_S)
            with suppress(OSError):
                os.utime(self.directory)

    async def _reap(self):
        """Detach a game nobody uses. Tickets stay valid, and the game decides whether to exit."""
        while True:
            await asyncio.sleep(min(self._idle / 4, 5))
            game = self._game
            if not game or game.writer.is_closing() or game.idle() < self._idle:
                continue
            try:
                # A local keyboard never reaches the broker. Ask the game who is driving, and
                # give it time: a blocking level load must not count as a lost connection.
                view = await game.call("spectator", "observe", {}, patience=60)
            except RelayError:
                continue
            if in_use(view):
                game.touch()
            elif game.idle() >= self._idle:
                game.close()

    def _accept(self, reader, writer):
        if not self._server or len(self._tasks) >= 64:
            writer.close()
            return
        task = asyncio.create_task(self._serve(reader, writer))
        self._tasks[task] = writer
        task.add_done_callback(self._tasks.pop)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            try:
                try:
                    line = await asyncio.wait_for(reader.readline(), 3)
                except ValueError:
                    raise RelayError("too_large") from None
                request = decode(line, REQUEST_LIMIT)
                token = request.get("token")
                media = self._game.media if self._game and not self._game.writer.is_closing() else None
                if (
                    media
                    and token == media.token
                    and request == {"v": VERSION, "token": token, "op": "publish", "args": {}}
                ):
                    await media.receive(reader, writer)
                    return
                role = self._tokens.get(token) if isinstance(token, str) else None
                if not role:
                    raise RelayError("unauthorized")
                if set(request) != {"v", "token", "op", "args"}:
                    raise RelayError("invalid_request")
                op, args = request["op"], request["args"]
                if (
                    role == "adapter"
                    and op == "attach"
                    and args in ({}, {"media": "jpeg-v1"}, {"media": "jpeg-v2"})
                ):
                    if self._game is not None:
                        raise RelayError("already_attached")
                    self._game = _Game(writer)
                    try:
                        hello: dict = {"lab": self.lab}
                        if args:
                            self._game.media = Media(timed=args["media"] == "jpeg-v2")
                            hello["media_token"] = self._game.media.token
                        writer.write(encode({"v": VERSION, "result": hello}))
                        await self._game.receive(reader)
                    finally:
                        self._game.close()
                        await self._game.director.close()
                        self._game = None
                    return
                rejected = denial(role, op, args)
                if rejected:
                    raise RelayError(rejected, explain(op, args) if rejected == "invalid_arguments" else "")
                if not self._game:
                    raise RelayError("no_game", details={"framework": RELEASE})
                if op == "presence":
                    response = encode({"v": VERSION, "result": {"idle_s": int(self._game.idle())}})
                    writer.write(response)
                    await asyncio.wait_for(writer.drain(), 2)
                    return
                used = role != "inspector" and op not in _POLLS
                if used:
                    self._game.touch()
                if op == "frame" and media:
                    await media.serve(writer)
                    return
                game = self._game
                if op in ("takeover", "input", "release") and "attachment" in args:
                    if args["attachment"] != game.attachment:
                        raise RelayError("stale_attachment")
                    args = {key: value for key, value in args.items() if key != "attachment"}
                try:
                    payload = await game.director.call(role, op, args)
                finally:
                    # A long wait counts until it ends, not from when it began.
                    if used:
                        game.touch()
                if op == "profile" and game.media:
                    payload = {**payload, "delivery": game.media.health()}
                if op == "describe" and role in ("human", "spectator"):
                    payload = {**payload, "attachment": game.attachment}
                response = encode({"v": VERSION, "result": payload})
            except RelayError as exc:
                response = encode({"v": VERSION, "error": exc.as_dict()})
            writer.write(response)
            await asyncio.wait_for(writer.drain(), 2)
        except (OSError, ValueError, asyncio.TimeoutError):
            writer.transport.abort()
        finally:
            writer.close()
            with suppress(OSError, asyncio.TimeoutError):
                await asyncio.wait_for(writer.wait_closed(), 1)
