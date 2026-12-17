"""One latest JPEG per game. The producer gets no gameplay credentials or operations."""

import asyncio
import base64
import secrets
import socket
import struct

from playrelay.wire import RESPONSE_LIMIT, RelayError, encode
from protocol.operations import MAX_CURSOR, VERSION

_HEADER = struct.Struct("!QI")
_TIMED = struct.Struct("!QII")
_MAX_JPEG = 1500 * 1024
_ACK = b"\x01"


class Media:
    def __init__(self, *, timed=False):
        self._header = _TIMED if timed else _HEADER
        self._published = -1
        self._idle_closes = 0
        self._served = self._expired = self._connections = 0
        self.token = secrets.token_hex(32)
        self.writer: asyncio.StreamWriter | None = None
        self._viewers: set[asyncio.StreamWriter] = set()
        self._number = -1
        self._response = b""
        self._expires = 0.0

    def _age(self):
        return max(0, int((asyncio.get_running_loop().time() - self._expires + 2) * 1000))

    def health(self):
        return {
            "connected": self.writer is not None,
            "connections": self._connections,
            "idle_closes": self._idle_closes,
            "number": self._published,
            "age_ms": self._age() if self._published >= 0 else None,
            "expired": self._expired,
            "served": self._served,
        }

    def _parts(self):
        if not self._response or asyncio.get_running_loop().time() >= self._expires:
            raise RelayError("not_ready")
        if self._header is _TIMED:
            return self._response, b',"age_ms":%d}}\n' % self._age()
        return (self._response,)

    def latest(self) -> bytes:
        return b"".join(self._parts())

    async def serve(self, writer: asyncio.StreamWriter):
        response = self._parts()
        if len(self._viewers) >= 8:
            raise RelayError("busy")
        self._viewers.add(writer)
        try:
            # Keep each slow reader charged to this game until the transport buffer
            # drains. Don't let a large kernel queue hide megabytes per connection.
            writer.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)
            writer.transport.set_write_buffer_limits(high=0)
            for part in response:
                writer.write(part)
            await asyncio.wait_for(writer.drain(), 0.5)
            self._served += 1
        finally:
            self._viewers.discard(writer)

    async def _read(self, reader, first):
        number, size, *age = self._header.unpack(first + await reader.readexactly(self._header.size - 1))
        if not self._number < number <= MAX_CURSOR or not 4 <= size <= _MAX_JPEG:
            raise RelayError("invalid_frame")
        image = await reader.readexactly(size)
        if not (image.startswith(b"\xff\xd8") and image.endswith(b"\xff\xd9")):
            raise RelayError("invalid_frame")
        return number, image, age[0] if age else 0

    async def receive(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        if self.writer is not None:
            raise RelayError("already_attached")
        self.writer = writer
        self._connections += 1
        clock = asyncio.get_running_loop().time
        try:
            writer.write(_ACK)
            while self.writer is writer:
                # Idle producers have not started a frame. Only charge transfer time
                # to freshness; a partial frame still has a hard one-second deadline.
                try:
                    first = await asyncio.wait_for(
                        reader.readexactly(1), 15 if self._header is _TIMED else 1
                    )
                except asyncio.TimeoutError:
                    self._idle_closes += 1
                    return
                start = clock()
                number, image, age = await asyncio.wait_for(self._read(reader, first), 1)
                expires = start + 2 - age / 1000
                # Encode once per publication, never once per viewer.
                if expires > clock():
                    response = await asyncio.to_thread(_response, number, image, self._header is _TIMED)
                if self.writer is not writer:
                    return
                self._number = number
                if expires > clock():
                    self._published = number
                    self._response = response
                    self._expires = expires
                else:
                    self._expired += 1
                writer.write(_ACK)
                await asyncio.wait_for(writer.drain(), 0.25)
                # Bound CPU even if a peer pipelines packets without waiting for ACKs.
                await asyncio.sleep(max(0, start + 1 / 60 - clock()))
        except (RelayError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            # After the first ACK this is a binary stream; no JSON errors.
            pass
        finally:
            self.close()

    def close(self):
        if self.writer:
            self.writer.transport.abort()
            self.writer = None
        for viewer in self._viewers:
            viewer.transport.abort()
        self._response = b""


def _response(number: int, image: bytes, timed: bool) -> bytes:
    frame = {"number": number, "jpeg": base64.b64encode(image).decode("ascii")}
    # Leave room to stamp the age at each read, without re-copying the JPEG.
    data = encode({"v": VERSION, "result": frame}, RESPONSE_LIMIT - 32)
    return data[:-3] if timed else data
