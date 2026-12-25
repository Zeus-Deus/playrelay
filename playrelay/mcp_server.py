"""Optional MCP stdio transport for one role-bound PlayRelay client."""

import asyncio
import json
from concurrent.futures import Future
from contextlib import suppress
from threading import BoundedSemaphore, Thread

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from playrelay.client import Client, RelayError
from playrelay.managed import LIFECYCLE, valid_options
from playrelay.seats import LIMIT, Seats
from playrelay.version import RELEASE
from protocol.operations import denial, explain, tools_for

_GUIDE = (
    "Play-test games with these tools. After changing gameplay, levels, UI or input, and before calling it "
    "done, run the game and perform the changed behaviour as a player. A scripted camera or automation run "
    "is not a play-test. When the user wants to play it themselves, export a finished build and open that with the "
    "`play` command of the cli in relay_status; `--on DEVICE` opens it on another of their computers."
)

_TAKES = {
    "start": "only backend: native or compose",
    "record": "path with optional seconds and fps, or only stop: true",
}
_SEAT = {"type": "string", "maxLength": 64, "description": "Your seat, from relay_start."}


def serve(client: Client | Seats) -> None:
    """Run until the MCP host closes stdin."""
    role = client.role
    if role == "human":
        raise RelayError("forbidden", "The human seat is not available over MCP")

    server = Server("PlayRelay", version=RELEASE, instructions=_GUIDE if role == "player" else None)
    catalog = {"relay_" + op: spec for op, spec in tools_for(role).items()}
    seated = isinstance(client, Seats)
    if seated:
        catalog.update({"relay_" + op: {"name": op, **spec} for op, spec in LIFECYCLE.items()})
        for name, spec in catalog.items():
            if name != "relay_sessions":
                schema = spec["inputSchema"]
                properties = {**schema["properties"], "seat": _SEAT}
                catalog[name] = {**spec, "inputSchema": {**schema, "properties": properties}}
    # One chat's long waits must not make another chat's game look busy.
    room = 4 * LIMIT if seated else 4
    waits = BoundedSemaphore(room)
    controls = BoundedSemaphore(room)

    async def dispatch(op: str, arguments: dict) -> dict:
        # Cancellation stops delivery, not a blocking socket call. The worker owns
        # its slot until completion, but must not keep the process alive on EOF.
        slots = waits if op in ("wait", "progress") else controls
        result: Future[dict] = Future()

        def invoke():
            if not result.set_running_or_notify_cancel():
                return
            try:
                result.set_result(client.call(op, **arguments))
            except Exception as exc:
                result.set_exception(exc)

        if not slots.acquire(blocking=False):
            raise RelayError("busy", "Too many concurrent calls")
        result.add_done_callback(lambda _: slots.release())
        try:
            Thread(target=invoke, daemon=True).start()
        except RuntimeError:
            result.cancel()
            raise RelayError("busy", "Cannot start client call") from None
        return await asyncio.wrap_future(result)

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(
                name=name,
                description=spec["description"],
                inputSchema=spec["inputSchema"],
                annotations=types.ToolAnnotations(readOnlyHint=spec["readOnly"], openWorldHint=False),
            )
            for name, spec in catalog.items()
        ]

    def refusal(exc: RelayError) -> types.CallToolResult:
        error = exc.as_dict()
        return types.CallToolResult(
            isError=True,
            structuredContent=error,
            content=[types.TextContent(type="text", text=json.dumps(error))],
        )

    def picture(facts: dict, frame: dict) -> types.CallToolResult:
        return types.CallToolResult(
            structuredContent=facts,
            content=[
                types.TextContent(type="text", text=json.dumps(facts)),
                types.ImageContent(type="image", data=frame["jpeg"], mimeType="image/jpeg"),
            ],
        )

    # The protocol rejects integral floats and trailing newlines that JSON Schema accepts.
    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict) -> dict | types.CallToolResult:
        if name not in catalog:
            return refusal(RelayError("forbidden", "Tool not available"))
        op = catalog[name]["name"]
        seat = {}
        if seated and op != "sessions" and "seat" in arguments:
            arguments = dict(arguments)
            seat["seat"] = arguments.pop("seat")
        if op in LIFECYCLE and not valid_options(op, arguments):
            allowed = _TAKES.get(op, "no arguments")
            return refusal(RelayError("invalid_arguments", f"{name} takes {allowed}"))
        if op not in LIFECYCLE and (code := denial(role, op, arguments)):
            return refusal(RelayError(code, explain(op, arguments)))
        try:
            reply = await dispatch(op, {**arguments, **seat})
            if op == "frame":
                return picture({k: v for k, v in reply.items() if k != "jpeg"}, reply)
            if op == "steer" and "see_ms" in arguments:
                with suppress(RelayError):  # Headless games have no picture. The view is still useful.
                    frame = await dispatch("frame", seat)
                    facts = {key: value for key, value in frame.items() if key != "jpeg"}
                    return picture({**reply, "frame": facts}, frame)
            return reply
        except RelayError as exc:
            return refusal(exc)
        except Exception:
            return refusal(RelayError("internal_error", "Client call failed"))

    async def run():
        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())

    asyncio.run(run())
