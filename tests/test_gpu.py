"""Exercise render admission across independent processes and sudden exits."""

import json
import os
import selectors
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


@unittest.skipUnless(sys.platform == "linux", "Linux render admission")
class Admission(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = dict(os.environ, PLAYRELAY_GPU_DIR=tmp.name)
        self.root = Path(tmp.name)
        self.cli = [sys.executable, "-EBs", "-m", "playrelay", "gpu"]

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

    def test_session_discovery_reports_aggregate_queue_not_paths_or_argv(self):
        first = self.start("--slots", "1")
        self.assertEqual(self.line(first.stdout), "ready")
        second = self.start()
        self.assertEqual(json.loads(self.line(second.stderr))["position"], 1)
        state = json.loads(subprocess.check_output([*self.cli[:-1], "sessions"], env=self.env))
        self.assertEqual(state.get("render_queue"), {"running": 1, "waiting": 1, "limit": 1})

    def test_bad_ticket_is_rejected_before_render_queue(self):
        first = self.start("--slots", "1")
        self.assertEqual(self.line(first.stdout), "ready")
        (self.root / "project.godot").write_text("config_version=5\n")
        subprocess.check_output([*self.cli[:-1], "init", self.root], env=self.env)
        result = subprocess.run(
            [
                *self.cli[:-1],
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
            [*self.cli[:-1], "run", self.root, "--render", "--gpu-wait", "0"],
            env=self.env,
            capture_output=True,
        )
        self.assertEqual(json.loads(invalid.stderr)["error"]["code"], "unsupported")

    def test_invalid_budget_and_untrusted_runtime_are_rejected(self):
        for opts in (["--slots", "0"], ["--wait", "-1"], ["--min-free-mib", "-1"]):
            child = self.start(*opts)
            child.wait(timeout=3)
            self.assertEqual(json.loads(child.stderr.read())["error"]["code"], "invalid_arguments")
        self.root.chmod(0o755)
        child = self.start()
        child.wait(timeout=3)
        self.assertEqual(json.loads(child.stderr.read())["error"]["code"], "unsafe_runtime")
