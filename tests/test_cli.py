import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


class CommandLine(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", "-m", "playrelay", *args], capture_output=True, text=True, timeout=5
        )

    def test_broker_lifecycle_and_role_scoped_cli(self):
        with TemporaryDirectory() as tmp:
            session = Path(tmp) / "run"
            with subprocess.Popen(
                [sys.executable, "-B", "-m", "playrelay", "broker", session, "--lab"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            ) as server:
                try:
                    line = server.stdout.readline()
                    self.assertTrue(line, "Broker must announce readiness")
                    self.assertTrue(json.loads(line)["ready"])
                    player = session / "player.json"
                    self.assertTrue((session / "developer.json").exists())
                    listing = self.run_cli("tools", player)
                    self.assertEqual(listing.returncode, 0, listing.stderr)
                    self.assertIn("act", json.loads(listing.stdout))
                    self.assertNotIn("tune", json.loads(listing.stdout))
                    for op, args, expected in [
                        ("inspect", "{}", "forbidden"),
                        ("observe", "{}", "no_game"),
                        ("observe", "[]", "invalid_arguments"),
                        ("observe", "bad", "invalid_arguments"),
                    ]:
                        refusal = self.run_cli("call", player, op, args)
                        self.assertNotEqual(refusal.returncode, 0)
                        self.assertEqual(json.loads(refusal.stderr)["error"]["code"], expected)
                        self.assertNotIn(tmp, refusal.stderr)
                finally:
                    server.terminate()
                    server.wait(timeout=5)
                self.assertEqual(server.returncode, 0)
                self.assertFalse(session.exists())

    def test_viewer_rejects_an_agent_ticket_without_a_traceback(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "player.json"
            path.write_text(json.dumps({"role": "player", "port": 1, "v": 1, "token": "0" * 64}))
            rejected = self.run_cli("view", path)
            self.assertEqual(rejected.returncode, 1)
            self.assertNotIn("Traceback", rejected.stderr)
            self.assertEqual(json.loads(rejected.stderr)["error"]["code"], "forbidden")

    def test_viewer_explains_that_an_adapter_ticket_needs_a_role_ticket(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "adapter.json"
            path.write_text(json.dumps({"role": "player", "port": 1, "v": 1, "token": "0" * 64}))
            rejected = self.run_cli("view", path)
            self.assertEqual(rejected.returncode, 1)
            error = json.loads(rejected.stderr)["error"]
            self.assertEqual(error["code"], "invalid_ticket")
            self.assertIn("human.json", error["message"])
            self.assertIn("spectator.json", error["message"])

    def test_forwarded_port_requires_explicit_server_port(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "human.json"
            path.write_text(json.dumps({"role": "human", "port": 1, "v": 1, "token": "0" * 64}))
            for args in (("--forwarded-port", "80"), ("--port", "1", "--forwarded-port", "65536")):
                rejected = self.run_cli("view", path, *args)
                self.assertEqual(rejected.returncode, 1)
                self.assertEqual(json.loads(rejected.stderr)["error"]["code"], "invalid_port")
