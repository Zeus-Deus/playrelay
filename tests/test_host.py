"""A launcher should work independent of the current game and host process."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from playrelay.client import RelayError
from playrelay.managed import ManagedPlayer
from playrelay.version import RELEASE

ROOT = Path(__file__).resolve().parents[1]


class Host(unittest.TestCase):
    def test_self_check_separates_chat_visibility_from_local_mcp(self):
        with tempfile.TemporaryDirectory() as work:
            shadow = Path(work) / "playrelay"
            shadow.mkdir()
            (shadow / "__init__.py").write_text('raise RuntimeError("imported game code")')
            args = [sys.executable, "-IB", ROOT, "doctor"]
            env = {**os.environ, "PYTHONPATH": work, "HOME": work}
            p = subprocess.run(args, capture_output=True, cwd=work, env=env, timeout=8)
            self.assertEqual(p.returncode, 0, p.stderr)
            result = json.loads(p.stdout)
            self.assertEqual(result["framework"], RELEASE)
            self.assertIn("relay_pursue", result["tools"])
            self.assertEqual(result["chat"], "unverified")
            self.assertNotIn(work, str(result))
            for version, issue in [("missing", "not_exposed"), ("0.1.0", "stale_connection")]:
                stale = subprocess.run(
                    [*args, "--chat-version", version], cwd=work, capture_output=True, env=env, timeout=8
                )
                self.assertEqual(stale.returncode, 1, stale.stderr)
                report = json.loads(stale.stdout)
                self.assertEqual(report["chat"], issue)
                self.assertIn("playrelay sessions", report["next"])
                self.assertIn("player.json", report["next"])
                self.assertIn("playrelay call", report["next"])
                self.assertNotIn(work, str(report))
                self.assertFalse(any(Path(work).glob("playrelay-*")))

    def test_missing_sdk_launcher_still_explains_the_existing_seat_route(self):
        with tempfile.TemporaryDirectory() as work:
            check = subprocess.run(
                [sys.executable, "-IB", ROOT, "doctor", "--mcp", "--chat-version", "missing"],
                cwd=work,
                env={"HOME": work, "PATH": work},
                capture_output=True,
                timeout=8,
            )
            self.assertEqual(check.returncode, 1, check.stderr)
            report = json.loads(check.stdout)
            self.assertEqual(report["error"], "missing_uv")
            self.assertEqual(report["stdio"], "not_checked")
            self.assertIn("playrelay call", report["next"])

    def test_backend_choice_is_closed_and_cannot_replace_a_live_broker(self):
        with closing(ManagedPlayer()) as client:
            with self.assertRaises(RelayError):
                client.call("start", backend="arbitrary")
            self.assertFalse(client.call("status")["running"])
            info = client.call("start", backend="native")
            with self.assertRaises(RelayError) as err:
                client.call("start", backend="compose")
            self.assertEqual(err.exception.code, "backend_conflict")
            self.assertEqual(client.call("status"), info)
            self.assertTrue(Path(info["adapter_ticket"]).is_file())

    def test_preview_does_not_read_an_interposed_viewer_ticket(self):
        from playrelay.host import _viewer

        with tempfile.TemporaryDirectory() as work, closing(ManagedPlayer()) as owner:
            ticket = Path(owner.call("start")["adapter_ticket"]).with_name("human.json")
            try:
                replacement = Path(work) / "replacement"
                replacement.write_bytes(ticket.read_bytes())
                replacement.chmod(0o600)
                replacement.replace(ticket)
                with self.assertRaises(RelayError):
                    _viewer(owner, ticket, False)
            finally:
                ticket.unlink(missing_ok=True)

    def test_terminal_preview_holds_one_session_and_revokes_it_on_stop(self):
        with tempfile.TemporaryDirectory() as home:
            with subprocess.Popen(
                [sys.executable, "-IB", ROOT, "preview", "--share", "local"],
                env={**os.environ, "HOME": home},
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ) as runner:
                try:
                    import select

                    self.assertTrue(select.select([runner.stdout], [], [], 8)[0])
                    line = runner.stdout.readline()
                    self.assertTrue(line, "no preview")
                    report = json.loads(line)
                    self.assertTrue(report["url"].startswith("http://127.0.0.1:"))
                    self.assertIn("#", report["url"])
                    self.assertNotIn("token", report)
                    path = Path(report["adapter_ticket"])
                    self.assertTrue(path.exists())
                    self.assertTrue(Path(report["player_ticket"]).exists())
                finally:
                    runner.terminate()
                    runner.wait(timeout=10)
                self.assertEqual(runner.returncode, 0)
                self.assertFalse(path.exists())
