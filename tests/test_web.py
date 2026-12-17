"""One trusted dev origin, one grant, one adapter attachment."""

import argparse
import asyncio
import importlib.metadata
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from playrelay.broker import Broker
from playrelay.client import Client, RelayError

ORIGIN = "http://127.0.0.1:5173"


def bridge(case):
    case.assertIsNotNone(importlib.util.find_spec("playrelay.web"), "missing local web bridge")
    from playrelay import web

    return web


class WebCommand(unittest.TestCase):
    def test_explicit_origin_and_ticket(self):
        web = bridge(self)
        parser = argparse.ArgumentParser()
        web.register(parser.add_subparsers())
        args = parser.parse_args(["web", "--origin", ORIGIN, "--ticket", "adapter.json", "--pair", "new"])
        self.assertEqual(args.ticket, Path("adapter.json"))
        for origin in [
            "null",
            "http://localhost.evil:80",
            ORIGIN + "/",
            ORIGIN + "\n",
            "http://localhost:65536",
        ]:
            with self.subTest(origin=origin), self.assertRaises(RelayError) as error:
                asyncio.run(web.serve(args.ticket, origin, args.pair))
            self.assertEqual(error.exception.code, "invalid_origin")


def installed():
    try:
        return int(importlib.metadata.version("websockets").split(".")[0]) >= 15
    except importlib.metadata.PackageNotFoundError:
        return False


@unittest.skipUnless(installed(), "requires playrelay[web]")
class Pairing(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.web = bridge(self)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        parent = Path(directory.name)
        self.pair = parent / "join"
        self.session = parent / "session"
        self.ticket = self.session / "adapter.json"
        broker = Broker(self.session)
        await broker.start()
        self.addAsyncCleanup(broker.close)
        self.player = Client(self.session / "player.json")

    async def start(self, timeout=5):
        ready = asyncio.Event()
        task = asyncio.create_task(
            self.web.serve(self.ticket, ORIGIN, self.pair, ready=ready.set, timeout=timeout)
        )
        self.addCleanup(task.cancel)
        await asyncio.wait_for(ready.wait(), 2)
        self.assertEqual(self.pair.stat().st_mode & 0o777, 0o600)
        port, self.secret = self.pair.read_text().strip().split(".")
        self.url = f"ws://127.0.0.1:{port}/"
        return task

    async def test_first_frame_and_single_use(self):
        from websockets.asyncio.client import connect
        from websockets.exceptions import ConnectionClosed, InvalidStatus

        task = await self.start()
        with self.assertNoLogs("websockets.server", level="ERROR"):
            for origin in (None, "http://localhost:5173"):
                with self.assertRaises(InvalidStatus):
                    await connect(self.url, origin=origin, proxy=None)
        with self.assertRaises(InvalidStatus):
            await connect(self.url + "?not-a-grant", origin=ORIGIN, proxy=None)
        async with connect(self.url, origin=ORIGIN, proxy=None) as wrong:
            await wrong.send("wrong")
            with self.assertRaises(ConnectionClosed):
                await wrong.recv()
        with self.assertRaises(RelayError) as error:
            await asyncio.to_thread(self.player.call, "describe")
        self.assertEqual(error.exception.code, "no_game")
        async with connect(self.url, origin=ORIGIN, proxy=None) as ws:
            await ws.send(self.secret)
            self.assertEqual(json.loads(await ws.recv()), {"v": 1, "ready": True})
            self.assertFalse(self.pair.exists())
            async with connect(self.url, origin=ORIGIN, proxy=None) as second:
                with self.assertRaises(ConnectionClosed):
                    await second.send(self.secret)
                    await second.recv()
            answer = asyncio.create_task(asyncio.to_thread(self.player.call, "observe"))
            request = json.loads(await ws.recv())
            self.assertEqual(set(request), {"id", "v", "role", "op", "args"})
            self.assertEqual((request["role"], request["op"]), ("player", "observe"))
            await ws.send(json.dumps({"v": 1, "id": request["id"], "result": {"tick": 7}}))
            self.assertEqual(await answer, {"tick": 7})
        await asyncio.wait_for(task, 3)

    async def test_untrusted_reply_cannot_publish_or_repair(self):
        from websockets.asyncio.client import connect

        task = await self.start()
        async with connect(self.url, origin=ORIGIN, proxy=None) as ws:
            await ws.send(self.secret)
            self.assertTrue(json.loads(await ws.recv())["ready"])
            self.pair.write_text("replacement")
            await ws.send(json.dumps({"v": 1, "frame": {}}))
            with self.assertRaises(RelayError) as error:
                await asyncio.wait_for(task, 3)
            self.assertEqual(error.exception.code, "invalid_response")
        self.assertEqual(self.pair.read_text(), "replacement")

    async def test_expires_and_never_replaces_files(self):
        task = await self.start(timeout=0.1)
        with self.assertRaises(RelayError) as error:
            await task
        self.assertEqual(error.exception.code, "pair_expired")
        self.assertFalse(self.pair.exists())
        self.pair.write_text("existing")
        with self.assertRaises(FileExistsError):
            await self.web.serve(self.ticket, ORIGIN, self.pair)
        self.assertEqual(self.pair.read_text(), "existing")
        with self.assertRaises(RelayError) as error:
            await self.web.serve(self.session / "player.json", ORIGIN, self.pair)
        self.assertEqual(error.exception.code, "invalid_ticket")
