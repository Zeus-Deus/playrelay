import json
import os
import shlex
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playrelay.client import RelayError
from playrelay.managed import ManagedPlayer
from playrelay.version import RELEASE


class Managed(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        private = patch.dict(os.environ, HOME=home.name)
        private.start()
        self.addCleanup(private.stop)

    def test_parses_the_checked_descriptor_without_reopening_a_path(self):
        from playrelay import managed

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "player.json"
            path.write_text(json.dumps({"v": 1, "role": "player", "port": 1, "token": "0" * 64}))
            path.chmod(0o600)
            identity = managed._identity(path)
            with patch.object(Path, "open", side_effect=AssertionError("reopened ticket by name")):
                self.assertEqual(managed._load_role(path, identity, "player").role, "player")

    def test_idle_host_refuses_changed_installation_before_launch(self):
        root = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as work:
            for package in ("playrelay", "protocol"):
                shutil.copytree(root / package, Path(work) / package)
            script = """
from pathlib import Path
from unittest.mock import patch
from playrelay.client import RelayError
from playrelay.managed import ManagedPlayer

owner = ManagedPlayer()
assert not owner.call('status').get('reload_required')
broker = Path('playrelay/broker.py')
broker.write_bytes(broker.read_bytes() + b'\\n# same release')
with patch.object(owner, '_launch', side_effect=AssertionError('attempted stale launch')):
    for backend in ('native', 'compose'):
        try:
            owner.call('start', backend=backend)
        except RelayError as exc:
            assert exc.code == 'reload_required' and 'MCP' in exc.message
        else:
            raise AssertionError('stale start accepted')
    status = owner.call('status')
    assert status['reload_required'] and not status['running'] and 'next' in status
    assert 'adapter_ticket' not in status and owner.call('stop') == status
owner.close()
"""
            result = subprocess.run(
                [sys.executable, "-EBs", "-c", script], cwd=work, capture_output=True, timeout=8
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())

    def test_installation_lost_during_start_does_not_publish_a_new_seat(self):
        from playrelay import managed

        owner = ManagedPlayer()
        self.addCleanup(owner.close)
        ready = managed._ready

        def replaced(*args):
            self.assertTrue(ready(*args))
            missing = patch.object(managed, "_installation", return_value=None)
            missing.start()
            self.addCleanup(missing.stop)
            return True

        with patch.object(managed, "_ready", replaced):
            with self.assertRaises(RelayError) as error:
                owner.call("start")
        self.assertEqual(error.exception.code, "reload_required")
        self.assertFalse(owner.call("status")["running"])
        self.assertIsNone(owner._process)

    def test_does_not_advertise_replaced_adapter_ticket(self):
        with TemporaryDirectory() as tmp, patch("tempfile.tempdir", tmp):
            player = ManagedPlayer()
            try:
                ticket = Path(player.call("start")["adapter_ticket"])
                ticket.unlink()
                ticket.symlink_to(ticket.with_name("human.json"))
                for op in ("status", "start"):
                    with self.assertRaises(RelayError) as error:
                        player.call(op)
                    self.assertEqual(error.exception.code, "invalid_ticket")
            finally:
                player.close()
            self.assertTrue(ticket.is_symlink())

    def test_rejects_symlink_before_publishing_spectator(self):
        from playrelay import managed

        ready = managed._ready
        player = ManagedPlayer()
        self.addCleanup(player.close)

        def substitute(*args):
            self.assertTrue(ready(*args))
            assert player._root is not None
            spectator = player._root / "seat" / "spectator.json"
            original = player._root / "moved"
            spectator.rename(original)
            spectator.symlink_to(original)
            return True

        with (
            TemporaryDirectory() as tmp,
            patch("tempfile.tempdir", tmp),
            patch.object(managed, "_ready", substitute),
        ):
            with self.assertRaises(RelayError) as error:
                player.call("start")
            self.assertEqual(error.exception.code, "invalid_ticket")
            self.assertFalse(player.call("status")["running"])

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
        self.assertIn("cli", one)
        self.assertEqual(one["framework"], RELEASE)
        launcher = subprocess.run(
            [*shlex.split(one["cli"]), "--version"], capture_output=True, text=True, timeout=5
        )
        self.assertEqual(launcher.returncode, 0, launcher.stderr)
        self.assertEqual(launcher.stdout.strip(), RELEASE)
        first.close()
        self.assertEqual(second.call("status"), two)
        with self.assertRaises(RelayError):
            first.call("start")

    def test_plugin_uses_its_own_root_and_matches_the_sdk_pin(self):
        from playrelay import managed

        root = Path(__file__).resolve().parents[1]
        self.assertIn(root / "playrelay/gpu.py", managed._SOURCES)
        manifest = json.loads((root / "plugin.json").read_text())
        self.assertEqual(manifest["name"], "playrelay")
        servers = json.loads((root / "mcp.json").read_text())["mcpServers"]
        self.assertEqual(list(servers), ["playrelay"])
        entry = servers["playrelay"]
        self.assertEqual(entry["type"], "stdio")
        self.assertEqual(entry["command"], "uv")
        version = manifest["version"]
        self.assertIn(f'version = "{version}"', (root / "pyproject.toml").read_text())
        adapter = json.loads((root / "adapters/unreal/PlayRelay/PlayRelay.uplugin").read_text())
        self.assertEqual(adapter["VersionName"], version)
        self.assertEqual(entry["args"][-5:], ["-IB", ".", "manage", "--expect-version", version])
        self.assertEqual(ManagedPlayer().call("status").get("framework"), version)
        stale = subprocess.run(
            [sys.executable, "-B", "-m", "playrelay", "manage", "--expect-version", "0.0.0"],
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(stale.returncode, 1)
        self.assertEqual(json.loads(stale.stderr)["error"]["code"], "host_stale")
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
