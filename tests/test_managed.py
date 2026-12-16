import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playrelay.client import RelayError
from playrelay.managed import ManagedPlayer


class Managed(unittest.TestCase):
    def test_dead_broker_retires_tickets_before_restart(self):
        player = ManagedPlayer()
        self.addCleanup(player.close)
        ticket = Path(player.call("start")["adapter_ticket"])
        player._process.kill()
        player._process.wait(timeout=5)
        self.assertFalse(player.call("status")["running"])
        self.assertFalse(ticket.parent.parent.exists())
        self.assertNotEqual(player.call("start")["adapter_ticket"], str(ticket))

    def test_replacement_is_not_removed_or_reused(self):
        with TemporaryDirectory() as tmp, patch("tempfile.tempdir", tmp):
            player = ManagedPlayer()
            ticket = Path(player.call("start")["adapter_ticket"])
            other = ticket.with_name("other")
            other.write_text("replacement")
            other.replace(ticket)
            player.call("stop")
            self.assertEqual(ticket.read_text(), "replacement")
            self.assertFalse(player.call("status")["running"])
            player.close()

    @unittest.skipUnless(sys.platform == "linux" and os.getuid() != 0, "needs a Linux user")
    def test_missing_docker_does_not_fall_back_to_native_or_leak_a_session(self):
        with TemporaryDirectory() as tmp, patch("tempfile.tempdir", tmp), patch.dict(os.environ, PATH=tmp):
            player = ManagedPlayer(compose=True)
            self.assertFalse(player.call("status")["running"])
            with self.assertRaises(RelayError) as failure:
                player.call("start")
            self.assertEqual(failure.exception.code, "missing_docker")
            self.assertFalse(list(Path(tmp).iterdir()))
            player.close()

    def test_multiple_owners_are_independent(self):
        first, second = ManagedPlayer(), ManagedPlayer()
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        one = first.call("start")
        two = second.call("start")
        self.assertNotEqual(one, two)
        first.close()
        self.assertEqual(second.call("status"), two)
        with self.assertRaises(RelayError):
            first.call("start")

    def test_plugin_uses_its_own_root_and_matches_the_sdk_pin(self):
        root = Path(__file__).resolve().parents[1]
        manifest = json.loads((root / "plugin.json").read_text())
        self.assertEqual(manifest["name"], "playrelay")
        servers = json.loads((root / "mcp.json").read_text())["mcpServers"]
        self.assertEqual(list(servers), ["playrelay"])
        entry = servers["playrelay"]
        self.assertEqual(entry["type"], "stdio")
        self.assertEqual(entry["command"], "uv")
        self.assertEqual(entry["args"][-3:], ["-m", "playrelay", "manage"])
        pin = entry["args"][entry["args"].index("--with") + 1]
        self.assertTrue(pin.startswith("mcp=="))
        self.assertIn(f'mcp = ["{pin}"]', (root / "pyproject.toml").read_text())

    def test_managed_is_explicit_and_needs_no_launch_path(self):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "playrelay", "manage", "--help"],
            text=True,
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--compose", result.stdout)
        self.assertNotIn("--lab", result.stdout)
