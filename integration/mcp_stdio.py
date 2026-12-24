"""Exercise the optional MCP transport over OS pipes, replacing only the broker client."""

import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from threading import Event

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError

from playrelay.client import RelayError
from protocol.operations import VERSION, tools_for

ROOT = Path(__file__).resolve().parents[1]


class Peer:
    def __init__(self, role):
        self.role = role
        self.calls = []
        self.started = Event()
        self.release = Event()

    def call(self, op, **args):
        self.calls.append([op, args])
        if op == "cancel":
            raise RelayError("stale_lease", "Observe again", {"retry": True})
        if op == "inspect":
            raise RuntimeError("private diagnostic text")
        if op == "wait":
            self.started.set()
            return {"released": self.release.wait(3)}
        if op == "events":
            started = self.started.wait(3)
            self.release.set()
            return {"started": started}
        if op == "frame":
            return {"number": 7, "jpeg": "/9j/2Q=="}
        if op == "describe":
            return {"started": self.started.wait(3)}
        return {"calls": self.calls.copy(), "note": "✓"}


def command(role):
    return [
        sys.executable,
        "-B",
        "-c",
        "import sys; from integration.mcp_stdio import Peer; "
        "from playrelay.mcp_server import serve; serve(Peer(sys.argv[1]))",
        role,
    ]


@asynccontextmanager
async def connect(role="player", *, exit_log=None):
    executable, *args = command(role)
    if exit_log is not None:
        # A marker on return from serve alone misses a worker keeping the process alive.
        args[2] += "; import atexit; atexit.register(print, 'stopped', file=sys.stderr)"
    params = StdioServerParameters(command=executable, args=args, cwd=ROOT)
    async with stdio_client(params, errlog=exit_log or sys.stderr) as streams:
        async with ClientSession(*streams, read_timeout_seconds=timedelta(seconds=10)) as session:
            yield session, await session.initialize()


class StdioTests(unittest.IsolatedAsyncioTestCase):
    def test_eof_shuts_down_cleanly(self):
        child = subprocess.run(command("player"), cwd=ROOT, input=b"", capture_output=True, timeout=10)
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(child.stdout, b"")
        self.assertEqual(child.stderr, b"")

    def test_cli_startup_refusals_do_not_pollute_stdio(self):
        for role, flags, code in [("human", [], "forbidden"), ("player", ["-S"], "missing_sdk")]:
            with self.subTest(role=role), tempfile.TemporaryDirectory() as directory:
                # Only a valid file shape; no broker is started or contacted.
                ticket = Path(directory) / "ticket"
                ticket.write_text(json.dumps({"v": VERSION, "role": role, "port": 1, "token": "0" * 64}))
                child = subprocess.run(
                    [sys.executable, "-B", "-E", *flags, "-m", "playrelay", "mcp", ticket],
                    cwd=ROOT,
                    input=b"",
                    capture_output=True,
                    timeout=10,
                )
                self.assertEqual(child.returncode, 1)
                self.assertFalse(child.stdout)
                self.assertNotIn(b"Traceback", child.stderr)
                self.assertEqual(json.loads(child.stderr)["error"]["code"], code)

    async def test_role_catalog(self):
        for role in ("player", "spectator", "inspector", "developer"):
            with self.subTest(role=role):
                async with connect(role) as (session, info):
                    tools = (await session.list_tools()).tools if info.capabilities.tools else []
                self.assertEqual(info.protocolVersion, types.LATEST_PROTOCOL_VERSION)
                self.assertEqual(info.serverInfo.name, "PlayRelay")
                self.assertIsNotNone(info.capabilities.tools)
                catalog = tools_for(role)
                self.assertCountEqual([tool.name for tool in tools], ["relay_" + op for op in catalog])
                for tool in tools:
                    spec = catalog[tool.name.removeprefix("relay_")]
                    self.assertEqual(tool.description, spec["description"])
                    self.assertEqual(tool.inputSchema, spec["inputSchema"])
                    self.assertIs(tool.annotations.readOnlyHint, spec["readOnly"])
                    self.assertIs(tool.annotations.openWorldHint, False)

    def check_result(self, result, *, error=False):
        self.assertIsInstance(result, types.CallToolResult)
        self.assertIs(result.isError, error)
        self.assertIsInstance(result.structuredContent, dict)
        self.assertEqual(len(result.content), 1)
        self.assertEqual(json.loads(result.content[0].text), result.structuredContent)
        return result.structuredContent

    async def test_a_picture_arrives_as_an_image(self):
        async with connect() as (session, _):
            seen = await session.call_tool("relay_frame", {})
            wish = {"lease": "a", "ticks": 60, "turn": 30}
            steered = await session.call_tool("relay_steer", {**wish, "see_ms": 5})
            quiet = await session.call_tool("relay_steer", wish)
        self.assertEqual(seen.structuredContent, {"number": 7})
        for result in (seen, steered):
            self.assertEqual([c.type for c in result.content], ["text", "image"])
            self.assertEqual(
                (result.content[1].data, result.content[1].mimeType), ("/9j/2Q==", "image/jpeg")
            )
        self.assertEqual(steered.structuredContent["frame"], {"number": 7})
        self.assertEqual([c.type for c in quiet.content], ["text"])

    async def test_call_before_listing(self):
        args = {"lease": "test-1", "action": "test", "target": "object"}
        async with connect() as (session, _):
            try:
                result = await session.call_tool("relay_act", args)
            except McpError as exc:
                result = exc
        self.assertEqual(self.check_result(result), {"calls": [["act", args]], "note": "✓"})

    async def test_only_listed_well_formed_calls_reach_client(self):
        invalid = [
            ("observe", {}, "forbidden"),
            ("relay_takeover", {}, "forbidden"),
            ("relay_inspect", {}, "forbidden"),
            ("relay_checkpoint", {"name": "x"}, "forbidden"),
            ("relay_observe", {"role": "developer"}, "invalid_arguments"),
            ("relay_act", {"action": "test"}, "invalid_arguments"),
            ("relay_cancel", {"lease": "test\n"}, "invalid_arguments"),
            ("relay_events", {"after": True}, "invalid_arguments"),
            ("relay_events", {"after": 1.0}, "invalid_arguments"),
            ("relay_wait", {"after": 0, "timeout_ms": -1}, "invalid_arguments"),
        ]
        async with connect() as (session, _):
            results = [await session.call_tool(name, args) for name, args, _ in invalid]
            probe = await session.call_tool("relay_observe")
        for (name, args, code), result in zip(invalid, results, strict=True):
            with self.subTest(name=name, args=args):
                self.assertEqual(self.check_result(result, error=True)["code"], code)
        self.assertEqual(self.check_result(probe)["calls"], [["observe", {}]])

    async def test_preserves_relay_refusal(self):
        async with connect() as (session, _):
            result = await session.call_tool("relay_cancel", {"lease": "old"})
        self.assertEqual(
            self.check_result(result, error=True),
            {
                "code": "stale_lease",
                "message": "Observe again",
                "details": {"retry": True},
            },
        )

    async def test_unexpected_exception_is_not_a_public_diagnostic(self):
        async with connect("inspector") as (session, _):
            result = await session.call_tool("relay_inspect")
            probe = await session.call_tool("relay_observe")
        self.assertNotIn("private diagnostic text", result.model_dump_json())
        self.assertEqual(self.check_result(result, error=True)["code"], "internal_error")
        self.assertEqual(self.check_result(probe)["calls"], [["inspect", {}], ["observe", {}]])

    async def test_wait_does_not_block_another_call(self):
        async with connect() as (session, _):
            waiting, other = await asyncio.gather(
                session.call_tool("relay_wait", {"after": 0}),
                session.call_tool("relay_events", {"after": 0}),
            )
        self.assertTrue(self.check_result(other)["started"])
        self.assertTrue(self.check_result(waiting)["released"])

    async def test_cancelled_wait_does_not_hold_stdio_open(self):
        with tempfile.TemporaryFile() as log:
            async with connect(exit_log=log) as (session, _):
                # The SDK allocates the next request ID in send_request, before its first await.
                request_id = session._request_id
                waiting = asyncio.create_task(session.call_tool("relay_wait", {"after": 0}))
                await asyncio.sleep(0)
                probe = await session.call_tool("relay_describe")
                await session.send_notification(
                    types.ClientNotification(
                        types.CancelledNotification(
                            params=types.CancelledNotificationParams(requestId=request_id)
                        )
                    )
                )
                try:
                    outcome = await waiting
                except McpError as exc:
                    outcome = exc
                await session.send_ping()
            log.seek(0)
            self.assertTrue(self.check_result(probe)["started"])
            self.assertIsInstance(outcome, McpError)
            self.assertIn("cancel", str(outcome).lower())
            self.assertEqual(log.read(), b"stopped\n")

    async def test_wait_overload_reserves_capacity_for_controls(self):
        async with connect() as (session, _):
            calls = [asyncio.create_task(session.call_tool("relay_wait", {"after": i})) for i in range(5)]
            await asyncio.wait(calls, return_when=asyncio.FIRST_COMPLETED)
            other = await session.call_tool("relay_events", {"after": 0})
            results = await asyncio.gather(*calls)
            probe = await session.call_tool("relay_observe")
        self.assertTrue(self.check_result(other)["started"])
        failures = [self.check_result(r, error=True)["code"] for r in results if r.isError]
        self.assertEqual(failures, ["busy"])
        for result in results:
            if not result.isError:
                self.assertTrue(self.check_result(result)["released"])
        self.assertEqual(sum(op == "wait" for op, _ in self.check_result(probe)["calls"]), 4)
