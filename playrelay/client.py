"""Thread-safe, single-ticket client. A failed mutation is never retried."""

import base64
import socket
from contextlib import nullcontext
from pathlib import Path
from typing import BinaryIO

from playrelay.wire import REQUEST_LIMIT, RESPONSE_LIMIT, RelayError, decode, encode, result
from protocol.operations import MAX_CURSOR, ROLES, VERSION, denial, explain


def pcm_packet(packet, after):
    number, rate, channels, pcm = (packet[k] for k in ("number", "rate", "channels", "pcm"))
    if (
        type(number) is not int
        or not after < number <= MAX_CURSOR
        or type(rate) is not int
        or not 8000 <= rate <= 96000
        or type(channels) is not int
        or channels != 2
        or not isinstance(pcm, str)
        or not 0 < len(pcm) <= 64_000
    ):
        raise ValueError
    raw = base64.b64decode(pcm, validate=True)
    if not raw or len(raw) % 4:
        raise ValueError
    return number, rate, raw


def _load(ticket: str | Path | BinaryIO) -> dict:
    try:
        # A caller that checked an open descriptor retains ownership of it.
        with Path(ticket).open("rb") if isinstance(ticket, (str, Path)) else nullcontext(ticket) as file:
            value = decode(file.read(1025).rstrip(b"\n") + b"\n", 1024)
        if (
            value.get("role") in ROLES
            and type(value.get("port")) is int
            and 0 < value["port"] <= 65535
            and isinstance(value.get("token"), str)
            and len(value["token"]) == 64
            and all(c in "0123456789abcdef" for c in value["token"])
        ):
            return value
    except (OSError, RelayError):
        pass
    raise RelayError("invalid_ticket", "Expected a role ticket from a running broker.")


class Client:
    def __init__(self, ticket: str | Path | BinaryIO):
        config = _load(ticket)
        self.role: str = config["role"]
        self._port: int = config["port"]
        self._token: str = config["token"]

    def alive(self) -> bool:
        """False once the broker has closed its port for good."""
        try:
            socket.create_connection(("127.0.0.1", self._port), timeout=1).close()
        except ConnectionRefusedError:
            return False
        except OSError:
            pass
        return True

    def call(self, op: str, **args) -> dict:
        rejected = denial(self.role, op, args)
        if rejected:
            raise RelayError(rejected, explain(op, args) if rejected == "invalid_arguments" else "")
        payload = encode({"v": VERSION, "token": self._token, "op": op, "args": args}, REQUEST_LIMIT)
        try:
            with socket.create_connection(("127.0.0.1", self._port), timeout=2) as sock:
                sock.settimeout(8 + (args.get("timeout_ms", 3000) + args.get("see_ms", 0)) / 1000)
                sock.sendall(payload)
                with sock.makefile("rb") as stream:
                    response = stream.readline(RESPONSE_LIMIT + 1)
        except TimeoutError:
            raise RelayError("timeout", "No reply; check the current state before retrying.") from None
        except OSError:
            raise RelayError("unavailable", "Cannot reach the local broker.") from None
        if not response:
            raise RelayError("unavailable", "Broker closed the connection without a reply.")
        return result(decode(response))
