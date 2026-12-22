"""Unused games must be visible and, when asked, released. Used games must never be."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import textwrap
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from playrelay.client import Client, RelayError
from playrelay.wire import decode, encode

ROOT = Path(__file__).resolve().parents[1]


class Presence(unittest.IsolatedAsyncioTestCase):
    async def open(self, **options):
        from playrelay.broker import Broker

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "seat"
        self.broker = Broker(self.root, **options)
        await self.broker.start()
        self.addAsyncCleanup(self.broker.close)
        self.driver = "agent"
        self.goal = ""
        self.stall = 0
        self.seen = []
        self.closed = asyncio.Event()
        ticket = json.loads((self.root / "adapter.json").read_bytes())
        reader, writer = await asyncio.open_connection("127.0.0.1", ticket["port"])
        self.addCleanup(writer.close)
        writer.write(encode({"v": 1, "token": ticket["token"], "op": "attach", "args": {}}))
        self.assertIn("result", decode(await reader.readline()))
        game = asyncio.create_task(self.play(reader, writer))
        self.addAsyncCleanup(asyncio.gather, game, return_exceptions=True)
        self.addCleanup(game.cancel)

    async def play(self, reader, writer):
        writer.write(encode({"v": 1, "frame": {"number": 1, "jpeg": "/9j/2Q=="}}))
        while line := await reader.readline():
            request = decode(line)
            self.seen.append(request["op"])
            if self.stall:
                stall, self.stall = self.stall, 0
                await asyncio.sleep(stall)
            view = {"tick": 1, "driver": self.driver, "goal": self.goal, "events": [], "actions": []}
            writer.write(encode({"v": 1, "id": request["id"], "result": view}))
        self.closed.set()

    async def call(self, role, op, **args):
        return await asyncio.to_thread(Client(self.root / f"{role}.json").call, op, **args)

    async def test_polling_is_not_use_but_playing_and_watching_are(self):
        await self.open()
        self.broker._game.touched -= 100
        for role, op, args in (
            ("player", "observe", {}),
            ("player", "describe", {}),
            ("player", "events", {"after": 0}),
        ):
            await self.call(role, op, **args)
        before = len(self.seen)
        self.assertGreaterEqual((await self.call("spectator", "presence"))["idle_s"], 100)
        self.assertEqual(len(self.seen), before, "presence reached the game")
        for role, op, args in (
            ("player", "act", {"lease": "a", "action": "use"}),
            ("player", "wait", {"after": 0, "timeout_ms": 1}),
            ("spectator", "frame", {}),
            ("human", "takeover", {}),
        ):
            with self.subTest(op=op):
                self.broker._game.touched -= 100
                await self.call(role, op, **args)
                self.assertLess((await self.call("spectator", "presence"))["idle_s"], 5)

    async def test_diagnostics_recording_is_not_use(self):
        await self.open()
        self.broker._game.touched -= 100
        await self.call("inspector", "inspect")
        self.assertGreaterEqual((await self.call("spectator", "presence"))["idle_s"], 100)

    async def test_time_is_counted_from_the_end_of_an_activity(self):
        await self.open()
        await self.call("player", "wait", after=0, timeout_ms=1200)
        self.assertLess(self.broker._game.idle(), 0.6)

        game = self.broker._game
        game.touched -= 100
        task = asyncio.create_task(asyncio.sleep(0))
        game.director.track(task)
        await task
        await asyncio.sleep(0.01)
        self.assertLess(game.idle(), 1)

    async def test_stalled_level_load_is_not_disconnected_by_the_check_itself(self):
        await self.open(idle=0.2)
        self.driver, self.stall = "human", 5.6
        await asyncio.sleep(6.2)
        self.assertIn("observe", self.seen)
        self.assertFalse(self.closed.is_set())

    async def test_unused_game_is_released_but_the_seat_survives(self):
        await self.open(idle=0.3)
        await asyncio.wait_for(self.closed.wait(), 3)
        with self.assertRaises(RelayError) as error:
            await self.call("player", "observe")
        self.assertEqual(error.exception.code, "no_game")
        self.assertTrue((self.root / "adapter.json").exists())

    async def test_local_human_and_viewers_keep_the_game(self):
        await self.open(idle=0.3)
        for self.driver, self.goal in (("human", ""), ("local", ""), ("agent", "gate")):
            await asyncio.sleep(0.8)
            self.assertFalse(self.closed.is_set(), f"closed a game in use: {self.driver} {self.goal}")
        self.goal = ""
        for _ in range(8):
            await self.call("player", "wait", after=0, timeout_ms=100)
        self.assertFalse(self.closed.is_set(), "closed a game during play")
        await asyncio.wait_for(self.closed.wait(), 3)

    async def test_default_never_releases_and_lab_refuses(self):
        from playrelay.broker import Broker

        await self.open()
        self.broker._game.touched -= 10**6
        await asyncio.sleep(0.3)
        self.assertFalse(self.closed.is_set())
        with self.assertRaises(RelayError):
            Broker(self.root / "other", lab=True, idle=1)


class Launcher(unittest.TestCase):
    def test_launcher_stops_only_after_nobody_used_the_game(self):
        from playrelay.projects.run import _wait

        with TemporaryDirectory() as tmp:
            game, client, viewer = Mock(), Mock(), Mock()
            game.poll.return_value = None
            client.call.return_value = {"tick": 1, "driver": "agent"}
            viewer.call.side_effect = [{"idle_s": 3}, RelayError("no_game"), {"idle_s": 61}]
            with patch("time.sleep"), patch("time.monotonic", side_effect=range(0, 10**6, 61)):
                self.assertGreaterEqual(_wait(game, client, Path(tmp), False, viewer=viewer, idle=60), 61)
            self.assertEqual(viewer.call.call_count, 3)

    def test_local_player_counts_even_though_the_broker_cannot_see_the_keyboard(self):
        from playrelay.projects.run import _wait

        with TemporaryDirectory() as tmp:
            game, client, viewer = Mock(), Mock(), Mock()
            game.returncode = 0
            game.poll.side_effect = [None] * 9 + [0]
            viewer.call.return_value = {"idle_s": 9999}
            for view in ({"driver": "human"}, {"driver": "local"}, {"driver": "agent", "goal": "gate"}):
                game.poll.side_effect = [None] * 9 + [0]
                client.call.return_value = {"tick": 1, **view}
                with patch("time.sleep"), patch("time.monotonic", side_effect=range(0, 10**6, 20)):
                    self.assertIsNone(_wait(game, client, Path(tmp), False, viewer=viewer, idle=60))

    def launcher(self, *, ignore=False, stubborn=False):
        code = """
            import signal, subprocess, sys, time
            if IGNORE:
                signal.signal(signal.SIGHUP, signal.SIG_IGN)
            from types import SimpleNamespace
            from playrelay.projects import run
            def launch(options, ready):
                stubborn = "import signal, time; signal.signal(15, signal.SIG_IGN); print(1, flush=True); time.sleep(60)"
                quiet = "import time; print(1, flush=True); time.sleep(60)"
                with run._child(
                    [sys.executable, "-c", stubborn if STUBBORN else quiet], ".", output=subprocess.PIPE
                ) as game:
                    game.stdout.readline()
                    print(game.pid, flush=True)
                    ready()
                    time.sleep(60)
            run.launch = launch
            sys.exit(run.run(SimpleNamespace()))
        """
        code = textwrap.dedent(code).replace("IGNORE", str(ignore)).replace("STUBBORN", str(stubborn))
        child = subprocess.Popen(
            [sys.executable, "-B", "-c", code],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(child.stdout.close)
        self.addCleanup(child.wait, 10)
        self.addCleanup(child.kill)
        game = int(child.stdout.readline())
        self.addCleanup(self.reap, game)
        return child, game

    def reap(self, pid):
        if self.alive(pid):
            os.kill(pid, signal.SIGKILL)

    def alive(self, pid):
        try:
            return Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1][:1] not in b"ZX"
        except (FileNotFoundError, ProcessLookupError):
            return False

    def gone(self, pid):
        deadline = time.monotonic() + 8
        while self.alive(pid) and time.monotonic() < deadline:
            time.sleep(0.02)
        return not self.alive(pid)

    @unittest.skipUnless(sys.platform == "linux", "Linux process lifetime")
    def test_closed_terminal_or_killed_launcher_does_not_orphan_a_game(self):
        for sent in (signal.SIGHUP, signal.SIGKILL):
            with self.subTest(signal=sent.name):
                child, game = self.launcher()
                child.send_signal(sent)
                child.wait(timeout=10)
                self.assertTrue(self.gone(game), "game outlived its launcher")

    @unittest.skipUnless(sys.platform == "linux", "Linux process lifetime")
    def test_second_hangup_does_not_cut_cleanup_short(self):
        # The shell and then the kernel can each send one as a terminal closes.
        child, game = self.launcher(stubborn=True)
        child.send_signal(signal.SIGHUP)
        time.sleep(0.5)
        child.send_signal(signal.SIGHUP)
        child.wait(timeout=10)
        self.assertFalse(self.alive(game), "cleanup stopped before the final kill")

    @unittest.skipUnless(sys.platform == "linux", "Linux process lifetime")
    def test_nohup_still_detaches_from_the_terminal(self):
        child, game = self.launcher(ignore=True)
        child.send_signal(signal.SIGHUP)
        time.sleep(0.5)
        self.assertIsNone(child.poll())
        self.assertTrue(self.alive(game))
