import asyncio
import importlib.util
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playrelay.client import Client, RelayError
from playrelay.wire import decode, encode


class BrokerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.assertIsNotNone(importlib.util.find_spec("playrelay.broker"), "No local broker")
        from playrelay.broker import Broker

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "session"
        self.broker = Broker(self.root)
        await self.broker.start()
        self.addAsyncCleanup(self.broker.close)
        self.player = Client(self.root / "player.json")

    def ticket(self, role):
        return json.loads((self.root / (role + ".json")).read_bytes())

    async def send(self, credential, op, args=None, **extra):
        ticket = self.ticket(credential)
        reader, writer = await asyncio.open_connection("127.0.0.1", ticket["port"])
        self.addCleanup(writer.close)
        frame = {"v": 1, "token": ticket["token"], "op": op, "args": args or {}}
        writer.write(encode({**frame, **extra}))
        reply = await asyncio.wait_for(reader.readline(), timeout=2)
        return decode(reply), reader, writer

    async def attach(self):
        reply, reader, writer = await self.send("adapter", "attach")
        self.assertIn("result", reply)
        return reader, writer

    async def test_a_long_session_does_not_look_abandoned_to_a_file_cleaner(self):
        import os

        from playrelay import broker

        with patch.object(broker, "_KEEP_S", 0.05):
            session = broker.Broker(self.root.parent / "long")
            await session.start()
            self.addAsyncCleanup(session.close)
            os.utime(session.directory, (1, 1))
            await asyncio.sleep(0.3)
            self.assertGreater(session.directory.stat().st_mtime, 1000)

    async def test_human_takeover_can_be_bound_to_an_exact_attachment(self):
        reader, writer = await self.attach()
        pending = asyncio.create_task(self.send("human", "describe"))
        request = decode(await reader.readline())
        writer.write(encode({"v": 1, "id": request["id"], "result": {"attachment": "spoof"}}))
        reply, _, _ = await pending
        generation = reply["result"]["attachment"]
        self.assertNotEqual(generation, "spoof")
        rejected, _, _ = await self.send("human", "takeover", {"attachment": "stale"})
        self.assertEqual(rejected["error"]["code"], "stale_attachment")
        pending = asyncio.create_task(self.send("human", "takeover", {"attachment": generation}))
        request = decode(await asyncio.wait_for(reader.readline(), 2))
        self.assertEqual(request["args"], {})
        writer.write(encode({"v": 1, "id": request["id"], "result": {"lease": "new"}}))
        self.assertEqual((await pending)[0]["result"]["lease"], "new")
        for op, args in (("input", {"lease": "new", "keys": []}), ("release", {"lease": "new"})):
            rejected, _, _ = await self.send("human", op, {**args, "attachment": "old"})
            self.assertEqual(rejected["error"]["code"], "stale_attachment")
            pending = asyncio.create_task(self.send("human", op, {**args, "attachment": generation}))
            request = decode(await asyncio.wait_for(reader.readline(), 2))
            self.assertEqual(request["args"], args)
            writer.write(encode({"v": 1, "id": request["id"], "result": {}}))
            self.assertEqual((await pending)[0]["result"], {})

    async def test_authenticated_round_trip_assigns_role_and_never_forwards_ticket(self):
        with self.assertRaises(RelayError) as caught:
            await asyncio.to_thread(self.player.call, "observe")
        self.assertEqual(caught.exception.code, "no_game")
        self.assertEqual(
            caught.exception.details.get("framework"),
            json.loads((Path(__file__).parents[1] / "plugin.json").read_bytes())["version"],
        )
        reader, writer = await self.attach()
        call = asyncio.create_task(asyncio.to_thread(self.player.call, "observe"))
        request = decode(await asyncio.wait_for(reader.readline(), 2))
        self.assertEqual(request, {"v": 1, "id": 1, "role": "player", "op": "observe", "args": {}})
        writer.write(encode({"v": 1, "id": 1, "result": {"tick": 27}}))
        self.assertEqual(await call, {"tick": 27})

    async def test_saturated_spectator_waits_cannot_abort_player_plan(self):
        reader, writer = await self.attach()
        waits = [
            asyncio.create_task(self.send("spectator", "wait", {"after": 0, "timeout_ms": 1800}))
            for _ in range(20)
        ]
        try:
            for _ in range(100):
                if self.broker._game.waiters == 20:
                    break
                await asyncio.sleep(0.005)
            self.assertEqual(self.broker._game.waiters, 20)
            plan = asyncio.create_task(
                self.send(
                    "player", "plan", {"lease": "one", "steps": [{"action": "approach", "target": "gate"}]}
                )
            )
            view = {
                "tick": 1,
                "lease": "one",
                "driver": "agent",
                "entities": [{"id": "gate", "in_range": False}],
            }

            async def answer(expected, result):
                packet = decode(await asyncio.wait_for(reader.readline(), 1))
                self.assertEqual((packet["role"], packet["op"]), ("player", expected))
                writer.write(encode({"v": 1, "id": packet["id"], "result": result}))

            await answer("describe", {"actions": [{"name": "approach", "permission": "player"}]})
            await answer("observe", view)
            self.assertEqual((await plan)[0]["result"]["state"], "running")
            await answer("observe", view)
            await answer("act", {"tick": 2, "seq": 0})
            await answer("events", {"events": [{"kind": "arrived", "tick": 7, "seq": 1}]})
            view["entities"][0]["in_range"] = True
            await answer("observe", view)
            status = await self.send("player", "progress", {"timeout_ms": 200})
            self.assertEqual(status[0]["result"]["state"], "done")
            direct = asyncio.create_task(self.send("player", "wait", {"after": 0, "timeout_ms": 1}))
            await answer("events", {"events": []})
            self.assertTrue((await direct)[0]["result"]["timed_out"])
        finally:
            for task in waits:
                task.cancel()
            await asyncio.gather(*waits, return_exceptions=True)

    async def test_roles_are_authoritative_at_ingress_even_for_raw_clients(self):
        for role, op, args, extra, code in [
            ("player", "inspect", {}, {}, "forbidden"),
            ("human", "act", {}, {}, "forbidden"),
            ("inspector", "restore", {}, {}, "forbidden"),
            ("spectator", "takeover", {}, {}, "forbidden"),
            ("player", "act", {"action": "menu"}, {}, "invalid_arguments"),
            ("player", "act", {}, {"role": "human"}, "invalid_request"),
            ("player", "observe", {}, {"v": 2}, "incompatible_version"),
            ("player", "observe", {}, {"token": "invalid"}, "unauthorized"),
        ]:
            with self.subTest(role=role, op=op, code=code):
                reply, _, _ = await self.send(role, op, args, **extra)
                self.assertEqual(reply["error"]["code"], code)
        self.assertFalse((self.root / "developer.json").exists())
        self.assertEqual(self.root.stat().st_mode & 0o077, 0)
        self.assertTrue(all(not path.stat().st_mode & 0o077 for path in self.root.iterdir()))
        await self.attach()
        reply, _, _ = await self.send("adapter", "attach")
        self.assertEqual(reply["error"]["code"], "already_attached")

    async def test_wait_sleeps_in_broker_and_handoff_wakes_it(self):
        reader, writer = await self.attach()
        waiting = asyncio.create_task(self.send("player", "wait", {"after": 0}))
        self.addCleanup(waiting.cancel)
        await asyncio.sleep(0)
        takeover = asyncio.create_task(self.send("human", "takeover"))
        self.addCleanup(takeover.cancel)
        request = decode(await asyncio.wait_for(reader.readline(), 2))
        self.assertEqual(request["op"], "takeover")
        writer.write(encode({"v": 1, "id": request["id"], "result": {"seq": 1}}))
        writer.write(encode({"v": 1, "seq": 1}))
        self.assertEqual((await takeover)[0]["result"]["seq"], 1)
        query = decode(await asyncio.wait_for(reader.readline(), 2))
        self.assertEqual(query["op"], "events")
        self.assertEqual(query["args"], {"after": 0})
        writer.write(encode({"v": 1, "id": query["id"], "result": {"seq": 1, "events": [{"seq": 1}]}}))
        self.assertFalse((await waiting)[0]["result"]["timed_out"])

    async def test_wait_timeout_drains_events_once_and_disconnect_wakes_all(self):
        reader, writer = await self.attach()
        wait = asyncio.create_task(self.send("player", "wait", {"after": 0, "timeout_ms": 10}))
        query = decode(await asyncio.wait_for(reader.readline(), 2))
        writer.write(encode({"v": 1, "id": query["id"], "result": {"seq": 0, "events": []}}))
        payload = (await wait)[0]["result"]
        self.assertTrue(payload.get("timed_out"))
        other = asyncio.create_task(self.send("player", "wait", {"after": 0}))
        pending = asyncio.create_task(self.send("player", "observe"))
        await asyncio.wait_for(reader.readline(), 2)
        writer.close()
        for reply, _, _ in await asyncio.gather(other, pending):
            self.assertEqual(reply["error"]["code"], "disconnected")

    async def test_frame_is_latest_only_and_never_queued_on_the_control_path(self):
        _, writer = await self.attach()
        writer.write(encode({"v": 1, "frame": {"number": 1, "jpeg": "/9j/2Q=="}}))
        writer.write(encode({"v": 1, "frame": {"number": 2, "jpeg": "/9j/2Q=="}}))
        reply, _, _ = await self.send("spectator", "frame")
        self.assertEqual(reply.get("result", {}).get("number"), 2)
        self.assertEqual((await self.send("player", "frame"))[0]["result"]["number"], 2)
        self.assertEqual((await self.send("inspector", "frame"))[0]["error"]["code"], "forbidden")

    async def test_close_releases_live_game_before_joining_server(self):
        reader, writer = await self.attach()
        try:
            await asyncio.wait_for(self.broker.close(), 0.5)
        except asyncio.TimeoutError:
            writer.close()
            self.fail("Broker is waiting on the very connection it must close")
        self.assertEqual(await asyncio.wait_for(reader.read(), 0.5), b"")
        self.assertFalse(self.root.exists())

    async def test_pre_auth_line_has_a_hard_limit_even_without_a_newline(self):
        from playrelay.wire import REQUEST_LIMIT

        reader, writer = await asyncio.open_connection("127.0.0.1", self.ticket("player")["port"])
        self.addCleanup(writer.close)
        writer.write(b"a" * (REQUEST_LIMIT + 1))
        try:
            reply = await asyncio.wait_for(reader.readline(), 1)
        except asyncio.TimeoutError:
            self.fail("An unauthenticated connection can buffer more than a request")
        self.assertEqual(decode(reply)["error"]["code"], "too_large")

    async def test_large_adapter_frames_do_not_use_the_client_request_budget(self):
        reader, writer = await self.attach()
        call = asyncio.create_task(asyncio.to_thread(self.player.call, "observe"))
        request = decode(await asyncio.wait_for(reader.readline(), 2))
        state = {"description": "a" * 160000}
        writer.write(encode({"v": 1, "id": request["id"], "result": state}))
        self.assertEqual(await call, state)

    async def test_session_credentials_are_ignored_and_foreign_successors_survive_cleanup(self):
        path = self.root / "player.json"
        path.unlink()
        path.write_text("unrelated")
        ignore = self.root / ".gitignore"
        with self.subTest("ignore"):
            self.assertTrue(ignore.exists() and ignore.read_text().strip() == "*")
        await self.broker.close()
        self.assertTrue(path.exists() and path.read_text() == "unrelated")
        self.assertFalse((self.root / "human.json").exists())

    async def test_client_cannot_reconnect_without_new_session_credentials(self):
        reader, writer = await self.attach()
        pending = asyncio.create_task(asyncio.to_thread(self.player.call, "observe"))
        request = decode(await asyncio.wait_for(reader.readline(), 2))
        writer.write(encode({"v": 1, "id": request["id"] + 1, "result": {"tick": 9}}))
        with self.assertRaises(RelayError) as caught:
            await pending
        self.assertEqual(caught.exception.code, "disconnected")
        await self.broker.close()
        await self.broker.start()
        with self.assertRaises(RelayError) as outdated:
            await asyncio.to_thread(self.player.call, "observe")
        self.assertIn(outdated.exception.code, {"unauthorized", "unavailable"})

    async def test_failed_listener_start_releases_owned_directory_for_retry(self):
        from unittest.mock import patch

        await self.broker.close()
        with patch("asyncio.start_server", side_effect=OSError("bind failed")):
            with self.assertRaises(OSError):
                await self.broker.start()
        self.assertFalse(self.root.exists(), "unbound session blocks retry")
        await self.broker.start()
        self.assertTrue((self.root / "player.json").exists())
