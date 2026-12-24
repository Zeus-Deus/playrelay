"""Exercise the v1 adapter extension over real, independent loopback sockets."""

import asyncio
import base64
import json
import socket
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from playrelay.broker import Broker
from playrelay.wire import RESPONSE_LIMIT, decode, encode

JPEG = b"\xff\xd8image\xff\xd9"


def packet(number, data=JPEG):
    return struct.pack("!QI", number, len(data)) + data


class MediaTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "session"
        self.broker = Broker(self.root)
        await self.broker.start()
        self.addAsyncCleanup(self.broker.close)
        self.adapter = self.ticket("adapter")
        self.authority = await self.attach()

    def ticket(self, role):
        return json.loads((self.root / (role + ".json")).read_bytes())

    async def connect(self, token, op, *, stall=False, **args):
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", self.adapter["port"], limit=RESPONSE_LIMIT
        )
        self.addCleanup(writer.close)
        if stall:
            writer.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
            writer.transport.pause_reading()
        writer.write(encode({"v": 1, "token": token, "op": op, "args": args}))
        return reader, writer

    async def request(self, token, op, **args):
        reader, writer = await self.connect(token, op, **args)
        reply = decode(await asyncio.wait_for(reader.readline(), 2))
        return reply, reader, writer

    async def attach(self, mode="jpeg-v1"):
        reply, self.control, self.game = await self.request(self.adapter["token"], "attach", media=mode)
        self.assertIn("media_token", reply.get("result", {}), "adapter cannot negotiate isolated media")
        return reply["result"]["media_token"]

    async def publish(self):
        reader, writer = await self.connect(self.authority, "publish")
        self.assertEqual(await asyncio.wait_for(reader.readexactly(1), 1), b"\x01")
        return reader, writer

    async def frame(self):
        return (await self.request(self.ticket("spectator")["token"], "frame"))[0]

    async def healthy(self):
        call = asyncio.create_task(self.request(self.ticket("human")["token"], "takeover"))
        self.addCleanup(call.cancel)
        command = decode(await asyncio.wait_for(self.control.readline(), 1))
        self.assertEqual(command["op"], "takeover")
        self.assertEqual(command["role"], "human")
        self.assertNotIn("token", command)
        self.game.write(encode({"v": 1, "id": command["id"], "result": {"tick": 42}}))
        self.assertEqual((await call)[0]["result"], {"tick": 42})

    async def test_publish_only_capability_not_a_role_or_second_game(self):
        self.assertRegex(self.authority, "^[0-9a-f]{64}$")
        self.assertNotEqual(self.authority, self.adapter["token"])
        for role in ("player", "spectator", "adapter", "human", "inspector"):
            reply, *_ = await self.request(self.ticket(role)["token"], "publish")
            self.assertIn("error", reply)
        for op in ("attach", "takeover", "observe", "frame"):
            reply, *_ = await self.request(self.authority, op)
            self.assertIn("error", reply)
        self.assertIn("error", (await self.request(self.authority, "publish", role="human"))[0])
        self.assertEqual(
            (await self.request(self.ticket("inspector")["token"], "frame"))[0]["error"]["code"],
            "forbidden",
        )
        reader, writer = await self.publish()
        for token, op in [(self.adapter["token"], "attach"), (self.authority, "publish")]:
            reply, *_ = await self.request(token, op)
            self.assertEqual(reply["error"]["code"], "already_attached")
        writer.write(packet(2) + packet(4))
        self.assertEqual(await asyncio.wait_for(reader.readexactly(2), 1), b"\x01\x01")
        self.assertEqual(
            (await self.frame())["result"], {"number": 4, "jpeg": base64.b64encode(JPEG).decode()}
        )
        await self.healthy()

    async def test_trickle_deadline_and_malformed_media_leave_control_live(self):
        reader, writer = await self.publish()
        writer.write(packet(1)[:-1])
        await self.healthy()
        self.assertEqual(await asyncio.wait_for(reader.read(1), 2), b"")
        for bad in (
            struct.pack("!QI", 1, RESPONSE_LIMIT),
            packet(1, b"bad!"),
            packet(1 << 53),
            b'{"v":1,"id":1}',
        ):
            reader, writer = await self.publish()
            writer.write(bad)
            self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"")
            self.assertEqual((await self.frame())["error"]["code"], "not_ready")
            await self.healthy()

    async def test_reconnect_keeps_watermark_but_detach_revokes_producer(self):
        reader, writer = await self.publish()
        writer.write(packet(8))
        self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"\x01")
        writer.write_eof()
        self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"")
        self.assertEqual((await self.frame())["error"]["code"], "not_ready")
        reader, writer = await self.publish()
        writer.write(packet(7))
        self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"")
        reader, writer = await self.publish()
        writer.write(packet(9))
        self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"\x01")
        self.game.close()
        self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"")
        old, self.authority = self.authority, await self.attach()
        self.assertNotEqual(old, self.authority)
        self.assertEqual((await self.request(old, "publish"))[0]["error"]["code"], "unauthorized")
        self.assertEqual((await self.frame())["error"]["code"], "not_ready")
        reader, writer = await self.publish()
        writer.write(packet(1))
        self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"\x01")
        self.assertEqual((await self.frame())["result"]["number"], 1)
        await self.healthy()

    async def test_large_frames_and_stalled_viewers_do_not_wait_on_game(self):
        reader, writer = await self.publish()
        writer.write(packet(1, b"\xff\xd8" + b"x" * 1_500_000 + b"\xff\xd9"))
        self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"\x01")
        clients = [
            await self.connect(self.ticket("spectator")["token"], "frame", stall=True) for _ in range(8)
        ]
        await self.healthy()
        self.assertEqual(
            (await self.frame()).get("error", {}).get("code"), "busy", "unbounded viewer backlog"
        )
        writer.write(packet(2))
        self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"\x01")
        for _, peer in clients:
            peer.transport.abort()
        await self.healthy()
        self.assertEqual((await self.frame())["result"]["number"], 2)
        await asyncio.wait_for(self.broker.close(), 1)
        self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"")

    async def test_stalled_frame_never_replaces_successor(self):
        reader, writer = await self.publish()
        writer.write(packet(50)[:-1])
        await self.healthy()
        self.game.close()
        self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"")
        self.authority = await self.attach()
        reader, writer = await self.publish()
        writer.write(packet(2))
        self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"\x01")
        self.assertEqual((await self.frame())["result"]["number"], 2)
        await self.healthy()

    async def test_capture_age_excludes_idle_and_recovers_after_late_frame(self):
        self.game.close()
        await self.control.read()
        self.authority = await self.attach("jpeg-v2")
        reader, writer = await self.publish()

        async def send(number, age):
            writer.write(struct.pack("!QII", number, len(JPEG), age) + JPEG)
            self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"\x01")

        await send(1, 2001)
        self.assertEqual((await self.frame())["error"]["code"], "not_ready")
        await self.healthy()
        await asyncio.sleep(1.1)
        await send(2, 340)
        frame = (await self.frame())["result"]
        self.assertEqual(frame["number"], 2)
        self.assertTrue(340 <= frame["age_ms"] < 1000, frame)
        await asyncio.sleep(0.03)
        self.assertGreater((await self.frame())["result"]["age_ms"], frame["age_ms"])
        call = asyncio.create_task(self.request(self.ticket("inspector")["token"], "profile"))
        command = decode(await asyncio.wait_for(self.control.readline(), 1))
        self.game.write(encode({"v": 1, "id": command["id"], "result": {"tick": 56}}))
        health = (await call)[0]["result"]["delivery"]
        self.assertEqual((health["number"], health["expired"], health["served"]), (2, 1, 2))
        self.assertEqual(health["idle_closes"], 0)
        self.assertGreaterEqual(health["age_ms"], frame["age_ms"])
        writer.write(b"\0")
        self.assertEqual(await asyncio.wait_for(reader.read(1), 2), b"")
        await self.healthy()
