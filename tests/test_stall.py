"""A busy graphics card can hold a game for many seconds. That is not a lost game."""

import asyncio
from contextlib import suppress
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from playrelay import broker
from playrelay.client import RelayError
from playrelay.wire import decode, encode

if __package__:
    from . import test_broker
else:
    import test_broker


class Stall(test_broker.BrokerTests):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for name, seconds in (("_PATIENCE_S", 0.15), ("_HANG_S", 0.8)):
            change = patch.object(broker, name, seconds, create=True)
            change.start()
            self.addCleanup(change.stop)

    async def code(self, role, op, **args):
        reply, _, _ = await self.send(role, op, args)
        return reply["error"]["code"] if "error" in reply else None

    async def request(self, reader):
        return decode(await asyncio.wait_for(reader.readline(), 2))

    async def test_game_keeps_its_seat_after_a_hang(self):
        reader, writer = await self.attach()
        self.assertEqual(await self.code("player", "observe"), "game_timeout")
        late = await self.request(reader)
        # Nothing new may pile up and run when the game wakes. Letting go of controls may.
        self.assertEqual(await self.code("player", "observe"), "game_timeout")
        self.assertEqual(await self.code("human", "takeover"), "game_timeout")
        self.assertEqual(await self.code("human", "release", lease="mine"), "game_timeout")
        released = await self.request(reader)
        self.assertEqual(released["op"], "release")
        writer.write(encode({"v": 1, "id": late["id"], "result": {"tick": 1}}))
        writer.write(encode({"v": 1, "id": released["id"], "result": {}}))
        await asyncio.sleep(0.05)
        call = asyncio.create_task(self.send("player", "observe"))
        fresh = await self.request(reader)
        writer.write(encode({"v": 1, "id": fresh["id"], "result": {"tick": 2}}))
        self.assertEqual((await call)[0]["result"], {"tick": 2})
        await asyncio.sleep(1)
        self.assertFalse(writer.is_closing() or reader.at_eof(), "recovered game was closed")

    async def test_a_takeover_nobody_received_is_handed_back(self):
        reader, writer = await self.attach()
        self.assertEqual(await self.code("human", "takeover"), "game_timeout")
        late = await self.request(reader)
        writer.write(encode({"v": 1, "id": late["id"], "result": {"driver": "human", "lease": "lost"}}))
        undo = await self.request(reader)
        self.assertEqual((undo["op"], undo["role"], undo["args"]), ("release", "human", {"lease": "lost"}))
        writer.write(encode({"v": 1, "id": undo["id"], "result": {}}))
        await asyncio.sleep(0.05)
        self.assertFalse(reader.at_eof())

    async def test_an_answer_that_crosses_its_timeout_keeps_the_game(self):
        reader, writer = await self.attach()
        call = asyncio.create_task(self.send("human", "takeover"))
        request = await self.request(reader)
        ((reply, _, _),) = self.broker._game.pending.values()
        reply.cancel()  # What the timeout does, one loop step before its handler runs.
        self.broker._game.answer({"v": 1, "id": request["id"], "result": {"lease": "crossed"}})
        undo = await self.request(reader)
        self.assertEqual((undo["op"], undo["args"]), ("release", {"lease": "crossed"}))
        writer.write(encode({"v": 1, "id": undo["id"], "result": {}}))
        with suppress(Exception):
            await call
        await asyncio.sleep(0.05)
        self.assertFalse(self.broker._game.late)

    async def test_a_game_that_never_returns_is_released(self):
        reader, _ = await self.attach()
        self.assertEqual(await self.code("player", "observe"), "game_timeout")
        await self.request(reader)
        self.assertEqual(await asyncio.wait_for(reader.read(), 2), b"")
        self.assertEqual(await self.code("player", "observe"), "no_game")


for _name in dir(test_broker.BrokerTests):
    if _name.startswith("test_"):
        setattr(Stall, _name, None)  # Borrow the helpers, not the cases.


class Launcher(TestCase):
    def test_launcher_waits_for_a_hung_game(self):
        from playrelay.projects.run import _wait

        game, client = Mock(returncode=0), Mock()
        game.poll.side_effect = [None] * 40 + [0]
        client.call.side_effect = RelayError("game_timeout")
        with patch("time.sleep") as pause, patch("time.monotonic", side_effect=range(0, 9000, 5)):
            _wait(game, client, Path("/"), False)
        self.assertGreater(client.call.call_count, 10)
        self.assertEqual(pause.call_count, client.call.call_count, "polled without pausing")

    def test_a_slow_broker_does_not_end_a_healthy_game(self):
        from playrelay.projects.run import _connected, _wait

        view = {"tick": 1, "driver": "agent"}

        def play(*replies, step=11):
            game, client = Mock(returncode=0), Mock()
            game.poll.side_effect = lambda: None if client.call.call_count < len(replies) else 0
            client.call.side_effect = replies
            with patch("time.sleep"), patch("time.monotonic", side_effect=range(0, 90000, step)):
                _wait(game, client, Path("/"), False)
            return client.call.call_count

        slow = RelayError("timeout")
        self.assertEqual(play(view, *[slow] * 20, view), 22)
        # Each recovery starts a new allowance, and a detached game is still noticed afterwards.
        self.assertEqual(play(*[slow] * 20, view, *[slow] * 20, view), 42)
        with self.assertRaises(RelayError):
            play(*[slow] * 60)
        with self.assertRaises(RelayError):
            play(slow, *[RelayError("no_game")] * 9)

        game, client = Mock(), Mock()
        game.poll.return_value = None
        ready = {"engine": "e", "game": "g", "actions": []}
        client.call.side_effect = [slow, ready, {"tick": 1}, slow, {"tick": 2}]
        with patch("time.sleep"):
            self.assertEqual(_connected(client, game, 60)["ticks"], 1)

    def test_launcher_connects_through_a_hang(self):
        from playrelay.projects.run import _connected

        game, client = Mock(), Mock()
        game.poll.return_value = None
        ready = {"engine": "e", "game": "g", "actions": []}
        client.call.side_effect = [ready, {"tick": 1}, RelayError("game_timeout"), {"tick": 2}]
        with patch("time.sleep"):
            self.assertEqual(_connected(client, game, 60)["ticks"], 1)
