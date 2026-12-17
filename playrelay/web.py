"""One-shot loopback transport for a browser development adapter, not a file server."""

import asyncio
import logging
import os
import re
import secrets
from contextlib import suppress
from pathlib import Path

from playrelay.wire import REQUEST_LIMIT, RESPONSE_LIMIT, RelayError, decode, encode, result
from protocol.operations import VERSION, denial


def register(commands):
    parser = commands.add_parser("web", help="pair one local development game tab")
    parser.add_argument("--ticket", type=Path, required=True, help="private adapter ticket")
    parser.add_argument("--origin", required=True, help="exact game origin, e.g. http://localhost:5173")
    parser.add_argument(
        "--pair", type=Path, required=True, help="new private pairing file outside web roots"
    )


def run(args) -> int:
    def ready():
        print("Choose the pairing file in the game within 90 seconds. Never share it.", flush=True)

    asyncio.run(serve(args.ticket, args.origin, args.pair, ready=ready))
    return 0


def _ticket(path):
    try:
        with path.open("rb") as file:
            data = decode(file.read(1025), 1024)
        if (
            data.get("role") == "adapter"
            and type(data.get("port")) is int
            and 0 < data["port"] <= 65535
            and isinstance(data.get("token"), str)
            and re.fullmatch("[0-9a-f]{64}", data["token"])
        ):
            return data
    except (OSError, RelayError):
        pass
    raise RelayError("invalid_ticket", "Expected a running broker's adapter ticket.")


async def _requests(reader, ws):
    while line := await reader.readline():
        request = decode(line, REQUEST_LIMIT)
        if (
            request.keys() != {"v", "id", "role", "op", "args"}
            or type(request["id"]) is not int
            or denial(request["role"], request["op"], request["args"])
        ):
            raise RelayError("invalid_request")
        await ws.send(line[:-1].decode())


async def _responses(ws, writer):
    async for text in ws:
        if not isinstance(text, str):
            raise RelayError("invalid_frame")
        line = text.encode() + b"\n"
        reply = decode(line)
        if reply.keys() not in ({"v", "seq"}, {"v", "id", "result"}, {"v", "id", "error"}):
            raise RelayError("invalid_response")
        writer.write(line)
        await writer.drain()


async def _heartbeat(ws):
    # Browser JS cannot observe protocol-level pings. A stalled bridge must stop motion too.
    while True:
        await asyncio.sleep(0.5)
        await ws.send(encode({"v": VERSION, "pulse": True}).decode().strip())


async def _relay(ws, ticket):
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection("127.0.0.1", ticket["port"], limit=REQUEST_LIMIT), 3
    )
    tasks = []
    try:
        writer.write(encode({"v": VERSION, "op": "attach", "args": {}, "token": ticket["token"]}))
        hello = result(decode(await asyncio.wait_for(reader.readline(), 3), REQUEST_LIMIT))
        if type(hello.get("lab")) is not bool:
            raise RelayError("invalid_response")
        await ws.send(encode({"v": VERSION, "ready": True}).decode().strip())
        tasks = [
            asyncio.create_task(coro)
            for coro in (_requests(reader, ws), _responses(ws, writer), _heartbeat(ws))
        ]
        finished, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in finished:
            task.result()
    finally:
        writer.close()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        with suppress(OSError):
            await writer.wait_closed()


async def serve(ticket: Path, origin: str, pair: Path, *, ready=None, timeout=90):
    match = re.fullmatch(r"http://(?:localhost|127\.0\.0\.1):([1-9][0-9]{0,4})", origin)
    if not match or int(match[1]) > 65535 or match[1] == "80":
        raise RelayError("invalid_origin", "Use the exact HTTP loopback origin with a non-default port.")
    adapter = _ticket(ticket)
    try:
        from websockets.asyncio.server import serve as listen
        from websockets.exceptions import ConnectionClosed
    except ImportError:
        raise RelayError("missing_sdk", "Install the playrelay[web] extra.") from None

    secret = secrets.token_hex(32)
    claimed = asyncio.Event()
    done = asyncio.get_running_loop().create_future()

    def retire():
        nonlocal identity
        with suppress(FileNotFoundError):
            if identity is not None and os.path.samestat(identity, pair.lstat()):
                pair.unlink()
        identity = None

    def validate(ws, request):
        if (
            request.path != "/"
            or request.headers.get_all("Host") != [f"127.0.0.1:{port}"]
            or request.headers.get_all("Origin") != [origin]
            or len(server.connections) >= 8
        ):
            return ws.respond(403, "Forbidden")
        return None

    async def accept(ws):
        if claimed.is_set():
            return
        try:
            proof = await asyncio.wait_for(ws.recv(), 3)
        except (ConnectionClosed, asyncio.TimeoutError):
            return
        if (
            not isinstance(proof, str)
            or not secrets.compare_digest(proof.encode(), secret.encode())
            or claimed.is_set()
            or asyncio.get_running_loop().time() >= deadline
        ):
            return
        claimed.set()  # No await between the check and claim.
        try:
            retire()
            if _ticket(ticket) != adapter:
                raise RelayError("stale_ticket")
            await _relay(ws, adapter)
        except ConnectionClosed:
            pass
        except RelayError as exc:
            done.set_result(exc)
        except (OSError, asyncio.TimeoutError, ValueError):
            done.set_result(RelayError("unavailable"))
        finally:
            if not done.done():
                done.set_result(None)

    # Never send frames (including first-frame proof) to application debug logs.
    logger = logging.Logger("playrelay.web")
    logger.disabled = True
    async with listen(
        accept,
        "127.0.0.1",
        0,
        origins=[origin],
        compression=None,
        max_size=RESPONSE_LIMIT,
        max_queue=8,
        open_timeout=3,
        close_timeout=1,
        ping_interval=2,
        ping_timeout=2,
        start_serving=False,
        process_request=validate,
        logger=logger,
    ) as server:
        port = server.sockets[0].getsockname()[1]
        deadline = asyncio.get_running_loop().time() + timeout
        with os.fdopen(os.open(pair, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as file:
            identity = os.fstat(file.fileno())
            file.write(f"{port}.{secret}\n")
        try:
            await server.start_serving()
            if ready:
                ready()
            try:
                await asyncio.wait_for(claimed.wait(), timeout)
            except asyncio.TimeoutError:
                raise RelayError("pair_expired") from None
            if error := await asyncio.shield(done):
                raise error
        finally:
            retire()
