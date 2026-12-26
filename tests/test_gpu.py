"""Exercise render admission across independent processes and sudden exits."""

import json
import os
import selectors
import subprocess
import sys
import tempfile
import time
import unittest
from argparse import Namespace
from contextlib import nullcontext, redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from playrelay import gpu
from playrelay.wire import RelayError


@unittest.skipUnless(sys.platform == "linux", "Linux render admission")
class Admission(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = dict(os.environ, PLAYRELAY_GPU_DIR=tmp.name)
        self.root = Path(tmp.name)
        # These cases must not depend on how busy the machine running them is.
        self.base = [sys.executable, "-EBs", "-m", "playrelay"]
        self.cli = [*self.base, "gpu", "--min-free-ram-mib", "0"]

    def start(self, *args):
        child = subprocess.Popen(
            [*self.cli, *args, "--", sys.executable, "-IB", "-c", "print('ready', flush=True);input()"],
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.stop, child)
        return child

    def stop(self, child):
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=5)

    def line(self, stream):
        with selectors.DefaultSelector() as selector:
            selector.register(stream, selectors.EVENT_READ)
            self.assertTrue(selector.select(5), "admission did not respond")
        return stream.readline().strip()

    def queue(self):
        return json.loads(subprocess.check_output([*self.cli, "--status"], env=self.env))

    def test_fifo_no_barging_or_queue_residue_after_owner_death(self):
        first = self.start("--slots", "1")
        self.assertEqual(self.line(first.stdout), "ready")
        second = self.start("--slots", "3")
        notice = json.loads(self.line(second.stderr))
        self.assertEqual((notice["position"], notice["reason"], notice["eta_s"]), (1, "slots", None))
        third = self.start("--slots", "1")
        self.assertEqual(json.loads(self.line(third.stderr))["position"], 2)
        self.assertEqual(self.queue(), {"running": 1, "waiting": 2, "limit": 1})
        for child in (first, second):
            child.kill()
            child.wait(timeout=5)
            if child is first:
                self.assertEqual(self.line(second.stdout), "ready")
                self.assertEqual(self.queue()["waiting"], 1)
        self.assertEqual(self.line(third.stdout), "ready")
        third.communicate("\n", timeout=3)
        self.assertEqual(self.queue()["running"], 0)

    def test_timeout_does_not_launch_or_stop_running_job(self):
        running = self.start("--slots", "1")
        self.assertEqual(self.line(running.stdout), "ready")
        before = time.monotonic()
        other = self.start("--wait", "1")
        other.wait(timeout=5)
        self.assertEqual(other.returncode, 1)
        self.assertGreaterEqual(time.monotonic() - before, 1)
        self.assertEqual(other.stdout.read(), "")
        error = json.loads(other.stderr.read().splitlines()[-1])["error"]
        self.assertEqual((error["code"], error["details"]["position"]), ("gpu_timeout", 1))
        self.assertEqual(self.queue()["waiting"], 0)
        self.assertIsNone(running.poll())

    def test_helpers_cannot_hold_finished_foreground_reservation(self):
        code = "import subprocess;subprocess.Popen(['sleep','3'],close_fds=False)"
        subprocess.run([*self.cli, "--", sys.executable, "-IB", "-c", code], env=self.env, check=True)
        self.assertEqual(self.queue()["running"], 0)

    def test_memory_admission_waits_for_previous_launch_to_settle(self):
        first = self.start()
        self.assertEqual(self.line(first.stdout), "ready")
        other = self.start("--wait", "0", "--min-free-mib", "1")
        self.assertEqual(json.loads(self.line(other.stderr))["error"]["details"]["reason"], "settling")

    def test_a_job_waits_until_another_gives_its_ram_back(self):
        args = Namespace(slots=2, wait=30, min_free_mib=0, min_free_ram_mib=1000, memory_flag="")
        notices = StringIO()
        with (
            patch.dict(os.environ, self.env),
            patch.object(gpu, "_ram", side_effect=[(900, 4000), (999, 4000), (1000, 4000)]) as reads,
            patch.object(gpu.time, "sleep"),
            redirect_stderr(notices),
            gpu.reserve(args),
        ):
            self.assertEqual(gpu.status()["running"], 1)
        self.assertEqual(reads.call_count, 3)
        self.assertEqual(json.loads(notices.getvalue().splitlines()[0])["reason"], "ram")

    def test_a_card_too_busy_to_answer_does_not_lose_the_place_in_the_queue(self):
        busy = subprocess.TimeoutExpired("nvidia-smi", 5)
        refused = subprocess.CalledProcessError(15, "nvidia-smi")
        for floor, failures in ((1000, [busy, refused]), (None, [busy])):
            args = Namespace(slots=2, wait=30, min_free_mib=floor, min_free_ram_mib=0, memory_flag="")
            notices = StringIO()
            answers = [*failures, b"9000, 16000\n"]
            with (
                self.subTest(floor=floor),
                patch.dict(os.environ, self.env),
                patch.object(gpu.subprocess, "check_output", side_effect=answers) as reads,
                patch.object(gpu.time, "sleep"),
                redirect_stderr(notices),
                gpu.reserve(args),
            ):
                self.assertEqual(gpu.status()["running"], 1)
            self.assertEqual(reads.call_count, len(answers))
            self.assertEqual(json.loads(notices.getvalue().splitlines()[0])["reason"], "unreadable")

    def test_a_waiting_job_names_the_games_nobody_uses(self):
        args = Namespace(slots=1, wait=1, min_free_mib=0, min_free_ram_mib=0, memory_flag="")
        first = self.start("--slots", "1")
        self.assertEqual(self.line(first.stdout), "ready")
        forgotten = [{"label": "player-1a2b3c4d", "unused_min": 45}]
        with (
            patch.dict(os.environ, self.env),
            redirect_stderr(StringIO()) as notices,
            self.assertRaises(RelayError) as error,
            gpu.reserve(args, unused=lambda: forgotten),
        ):
            self.fail("started without a slot")
        self.assertEqual(json.loads(notices.getvalue().splitlines()[0])["unused_games"], forgotten)
        self.assertEqual(error.exception.details["unused_games"], forgotten)

    def test_a_missing_card_is_reported_soon_even_with_a_long_wait(self):
        args = Namespace(slots=2, wait=3600, min_free_mib=1000, min_free_ram_mib=0, memory_flag="")
        refused = subprocess.CalledProcessError(9, "nvidia-smi")
        with (
            patch.dict(os.environ, self.env),
            patch.object(gpu.subprocess, "check_output", side_effect=refused) as reads,
            patch.object(gpu.time, "sleep"),
            redirect_stderr(StringIO()),
            self.assertRaises(RelayError) as error,
            gpu.reserve(args),
        ):
            self.fail("started without a card")
        self.assertEqual((error.exception.code, reads.call_count), ("gpu_unknown", 5))

    def test_a_card_that_never_answers_is_named_as_the_reason(self):
        args = Namespace(slots=2, wait=0, min_free_mib=1000, min_free_ram_mib=0, memory_flag="")
        with (
            patch.dict(os.environ, self.env),
            patch.object(gpu.subprocess, "check_output", side_effect=subprocess.TimeoutExpired("x", 5)),
            self.assertRaises(RelayError) as error,
            gpu.reserve(args),
        ):
            self.fail("started without knowing the free memory")
        self.assertEqual(error.exception.code, "gpu_timeout")
        self.assertIn("did not answer", error.exception.message)

    def test_a_queued_job_gets_what_it_needs_only_when_its_turn_comes(self):
        args = Namespace(
            slots=2,
            wait=0,
            min_free_mib=0,
            min_free_ram_mib=0,
            memory_flag="",
            status=False,
            job=["--", "game"],
        )
        turns = []

        def environment(owner):
            turns.append((owner, gpu.status()["running"]))
            return {"RELAY_TEST_SWITCH": "on"}

        def launch(*_):
            self.assertEqual(os.environ["RELAY_TEST_SWITCH"], "on")
            raise FileNotFoundError

        with patch.dict(os.environ, self.env), patch.object(gpu.os, "execvp", launch):
            with self.assertRaises(FileNotFoundError):
                gpu.run(args, environment)
        self.assertEqual(turns, [(os.getpid(), 1)])

    def test_ram_is_checked_without_being_asked(self):
        def admit(free, total, settling=0, **options):
            args = Namespace(slots=2, wait=0, min_free_mib=0, memory_flag="--min-free-mib", **options)
            state = {"running": 0, "limit": None, "waiting": 1}
            with (
                patch.object(gpu, "_ram", return_value=(free, total)),
                patch.object(gpu, "_locked", lambda _: nullcontext()),
                patch.object(gpu, "_snapshot", return_value=(["w-x"], settling, state)),
                patch.object(gpu.os, "rename"),
                redirect_stderr(StringIO()),
            ):
                try:
                    gpu._wait(0, "w-x", args, time.monotonic())
                    return "started"
                except RelayError as error:
                    self.assertIn(f"{free} MiB of RAM is free", str(error))
                    return error.details["ram_needed_mib"]

        # A quarter of the computer, at most 16 GiB, and as much again for a launch still loading.
        self.assertEqual(admit(9000, 64000), 16000)
        self.assertEqual(admit(20000, 256000), "started")
        self.assertEqual(admit(16000, 256000), 16384)
        self.assertEqual(admit(20000, 64000, settling=1), 32000)
        self.assertEqual(admit(9000, 32000), "started")
        # Never demand more than half, or a small computer could not start a second game.
        self.assertEqual(admit(8200, 16000, settling=3), "started")
        self.assertEqual(admit(10, 64000, min_free_ram_mib=0), "started")
        self.assertEqual(admit(900, 64000, min_free_ram_mib=1000), 1000)

    def test_session_discovery_reports_aggregate_queue_not_paths_or_argv(self):
        first = self.start("--slots", "1")
        self.assertEqual(self.line(first.stdout), "ready")
        second = self.start()
        self.assertEqual(json.loads(self.line(second.stderr))["position"], 1)
        state = json.loads(subprocess.check_output([*self.base, "sessions"], env=self.env))
        self.assertEqual(state.get("render_queue"), {"running": 1, "waiting": 1, "limit": 1})

    def test_bad_ticket_is_rejected_before_render_queue(self):
        first = self.start("--slots", "1")
        self.assertEqual(self.line(first.stdout), "ready")
        (self.root / "project.godot").write_text("config_version=5\n")
        subprocess.check_output([*self.base, "init", self.root], env=self.env)
        result = subprocess.run(
            [
                *self.base,
                "run",
                self.root,
                "--window",
                "--ticket",
                self.root / "missing",
                "--gpu-wait",
                "0",
            ],
            env=self.env,
            capture_output=True,
        )
        self.assertEqual(json.loads(result.stderr)["error"]["code"], "invalid_ticket")
        invalid = subprocess.run(
            [*self.base, "run", self.root, "--render", "--gpu-wait", "0"],
            env=self.env,
            capture_output=True,
        )
        self.assertEqual(json.loads(invalid.stderr)["error"]["code"], "unsupported")

    def test_invalid_budget_and_untrusted_runtime_are_rejected(self):
        for opts in (
            ["--slots", "0"],
            ["--wait", "-1"],
            ["--min-free-mib", "-1"],
            ["--min-free-ram-mib", "-1"],
        ):
            child = self.start(*opts)
            child.wait(timeout=3)
            self.assertEqual(json.loads(child.stderr.read())["error"]["code"], "invalid_arguments")
        self.root.chmod(0o755)
        child = self.start()
        child.wait(timeout=3)
        self.assertEqual(json.loads(child.stderr.read())["error"]["code"], "unsafe_runtime")
