"""Black-box contracts for installing bindings into existing projects."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch


class Projects(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "A real game"
        self.root.mkdir()
        self.godot = self.root / "project.godot"
        self.ue = self.root / "Flight.uproject"
        self.cargo = self.root / "Cargo.toml"
        self.meta = self.root / ".playrelay/project.json"

    def cli(self, *args, error=None):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "playrelay", *args], capture_output=True, text=True, timeout=8
        )
        if error is not None:
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertNotIn(str(self.root), result.stderr)
            self.assertEqual(json.loads(result.stderr)["error"]["code"], error)
            self.assertFalse(result.stdout)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_explicit_descriptor_resolves_ambiguity_without_walking_parent_or_children(self):
        self.cli("init", self.root, error="no_project")
        self.ue.write_text('{"FileVersion":3}')
        self.godot.write_text("config_version=5\n")
        self.cli("init", self.root, error="ambiguous_project")
        planned = self.cli("init", self.ue, "--dry-run")
        self.assertEqual(planned["engine"], "unreal")
        self.assertIn("Plugins/PlayRelay/PlayRelay.uplugin", planned["changes"])
        self.assertFalse(self.meta.parent.exists())
        self.assertFalse((self.root / "Plugins").exists())
        self.assertEqual(self.ue.read_text(), '{"FileVersion":3}')
        self.cli("run", self.ue, error="not_initialized")

    def test_adapter_upgrade_never_replaces_custom_work_or_changes_the_descriptor(self):
        self.ue.write_text('{"FileVersion":3}')
        self.cli("init", self.root)
        before = self.ue.read_bytes()
        self.assertEqual(self.cli("init", self.root, "--upgrade")["changes"], [])
        plugin = self.root / "Plugins/PlayRelay/PlayRelay.uplugin"
        plugin.write_bytes(b"my plugin")
        self.cli("init", self.root, "--upgrade", error="modified")
        self.assertEqual(plugin.read_bytes(), b"my plugin")
        self.assertEqual(self.ue.read_bytes(), before)

    def test_no_upgrade_without_existing_automatic_install(self):
        self.ue.write_text('{"FileVersion":3}')
        self.cli("init", self.root, "--upgrade", error="not_initialized")
        self.cli("init", self.root, "--custom")
        self.cli("init", self.root, "--upgrade", error="custom_binding")
        self.assertFalse((self.root / "Plugins").exists())

    def test_stop_can_close_socket_just_before_removing_ticket(self):
        from playrelay.projects.run import _wait
        from playrelay.wire import RelayError

        game, client = Mock(), Mock()
        game.poll.return_value = None
        ticket = self.root / "adapter.json"
        ticket.touch()
        client.call.side_effect = RelayError("unavailable")
        with patch("time.sleep", side_effect=lambda _: ticket.unlink()):
            _wait(game, client, ticket, False)
        client.call.assert_called_once_with("observe")
        ticket.touch()
        with patch("time.sleep"), self.assertRaisesRegex(RelayError, "disconnected"):
            _wait(game, client, ticket, False)
        self.assertEqual(client.call.call_count, 2)

    def test_running_launcher_allows_short_reattachment_but_not_endless_loss(self):
        from playrelay.projects.run import _wait
        from playrelay.wire import RelayError

        game, client = Mock(), Mock()
        game.returncode = 0
        game.poll.side_effect = [None, None, None, None, None, 0]
        client.call.side_effect = [RelayError("no_game"), RelayError("busy"), {"tick": 1}]
        with patch("time.sleep"):
            _wait(game, client, self.root, False)
        self.assertEqual(client.call.call_count, 3)
        game.poll.side_effect = None
        game.poll.return_value = None
        client.call.side_effect = RelayError("no_game")
        with patch("time.sleep"), patch("time.monotonic", side_effect=[0, 1, 6, 12]):
            with self.assertRaisesRegex(RelayError, "disconnected"):
                _wait(game, client, self.root, False)
        self.assertGreater(client.call.call_count, 4)

    def test_godot_preserves_user_autoload_comments_and_line_endings(self):
        original = b'config_version=5\r\n\r\n[autoload]\r\n; keep\r\nClock="*res://clock.gd"\r\n[input]\r\n'
        self.godot.write_bytes(original)
        result = self.cli("init", self.root)
        self.assertEqual(result["engine"], "godot")
        self.assertNotIn(str(self.root), self.meta.read_text())
        self.assertTrue((self.root / "addons/playrelay/seat.gd").is_file())
        line = b'PlayRelayBridge="*res://addons/playrelay/bridge.gd"\r\n'
        self.assertEqual(self.godot.read_bytes().replace(line, b""), original)
        self.assertEqual(self.godot.read_bytes().count(line), 1)
        stamp = self.meta.stat().st_mtime_ns
        self.assertEqual(self.cli("init", self.godot)["changes"], [])
        self.assertEqual(self.meta.stat().st_mtime_ns, stamp)
        self.cli("init", self.godot, "--undo")
        self.assertEqual(self.godot.read_bytes(), original)
        self.assertFalse(self.meta.exists())
        self.assertFalse((self.root / "addons/playrelay/seat.gd").exists())

    def test_unreal_adds_guarded_plugin_and_preserves_existing_entries(self):
        original = b'{"FileVersion":3,"Plugins":[{"Name":"Physics","Enabled":true}]}\n'
        self.ue.write_bytes(original)
        self.cli("init", self.root)
        first, second = json.loads(self.ue.read_bytes())["Plugins"]
        self.assertEqual(first, {"Name": "Physics", "Enabled": True})
        self.assertEqual(second["Name"], "PlayRelay")
        self.assertTrue(second["Enabled"])
        self.assertEqual(set(second["TargetConfigurationDenyList"]), {"Shipping", "Test"})
        self.assertTrue((self.root / "Plugins/PlayRelay/Source/PlayRelay/Public/PlayRelay.h").exists())
        self.cli("init", self.root, "--undo")
        self.assertEqual(self.ue.read_bytes(), original)

    def test_existing_adapter_requires_explicit_custom_and_is_never_replaced(self):
        self.ue.write_text('{"FileVersion":3,"Plugins":[{"Name":"PlayRelay","Enabled":true}]}')
        self.cli("init", self.root, error="conflict")
        self.assertFalse(self.meta.exists())
        info = self.cli("init", self.root, "--custom")
        self.assertEqual(info["mode"], "custom")
        self.assertEqual(info["changes"], [".playrelay/project.json"])
        self.assertFalse((self.root / "Plugins").exists())

    def test_rejects_non_games_and_conflicting_links_before_writes(self):
        self.cargo.write_text('[package]\nname="other"\n')
        self.cli("init", self.root, error="no_project")
        self.godot.write_text("config_version=5\n")
        for name in ("addons", ".playrelay"):
            link = self.root / name
            link.symlink_to(self.root.parent, target_is_directory=True)
            self.cli("init", self.root, error="conflict")
            link.unlink()
            self.assertEqual(list(self.root.parent.iterdir()), [self.root])
        self.assertFalse(self.meta.exists())
        self.assertEqual(self.godot.read_text(), "config_version=5\n")

    def test_edited_asset_is_never_overwritten_or_removed(self):
        self.godot.write_text("config_version=5\n")
        self.cli("init", self.root)
        code = self.root / "addons/playrelay/seat.gd"
        code.write_text("my changes")
        for args in ((), ("--undo",)):
            self.cli("init", self.root, *args, error="modified")
            self.assertEqual(code.read_text(), "my changes")
            self.assertTrue(self.meta.exists())

    def test_bevy_uses_a_separate_crate_not_a_retail_dependency(self):
        original = '[package]\nname="ferry-game"\n[dependencies]\nbevy_app="0.20.1"\n'
        self.cargo.write_text(original)
        self.cli("init", self.root)
        self.assertEqual(self.cargo.read_text(), original)
        runner = (self.root / ".playrelay/runner/Cargo.toml").read_text()
        self.assertIn("ferry-game", runner)
        self.assertNotIn("__GAME_PACKAGE__", runner)
        self.assertTrue((self.root / ".playrelay/adapter/src/lib.rs").exists())

    def test_invalid_input_never_leaves_a_partial_install(self):
        self.ue.write_text('{"FileVersion":3,"Plugins":[],"Plugins":[]}')
        self.cli("init", self.root, error="invalid_project")
        self.godot.write_text('config_version=5\n[autoload]\nPlayRelayBridge="*res://other.gd"\n')
        self.cli("init", self.godot, error="conflict")
        self.assertFalse(self.meta.parent.exists())

    def test_rollback_on_descriptor_write_failure(self):
        from playrelay.projects import initialize

        self.godot.write_text("config_version=5\n")
        with patch("os.replace", side_effect=OSError("disk failure")), self.assertRaises(OSError):
            initialize(self.root)
        self.assertEqual(list(self.root.rglob("*")), [self.godot])

    def test_bad_launch_requests_do_not_start_a_game(self):
        self.godot.write_text("config_version=5\n")
        self.cli("init", self.root, "--custom")
        self.cli("run", self.root, "--ticket", self.root / "unrelated", error="invalid_ticket")
        self.cli("run", self.root, "--runtime", self.root / "missing", error="missing_runtime")
        self.cli("run", self.root, "--startup", "0", error="invalid_arguments")
        self.cli("run", self.root, "--render", error="unsupported")

    def test_a_zero_exit_engine_is_not_a_successful_connection(self):
        self.godot.write_text("config_version=5\n")
        self.cli("init", self.root, "--custom")
        self.cli("run", self.root, "--runtime", "/usr/bin/true", "--check", error="early_exit")

    def test_init_does_not_remove_existing_directories_or_ignore_later_changes(self):
        self.ue.write_text('{"FileVersion":3}')
        existing = self.root / "Plugins"
        existing.mkdir()
        self.cli("init", self.root)
        content = self.ue.read_bytes()
        self.ue.write_bytes(content + b"\n")
        self.cli("init", self.root, "--undo", error="modified")
        self.assertEqual(self.ue.read_bytes(), content + b"\n")
        self.ue.write_bytes(content)
        self.cli("init", self.root, "--undo")
        self.assertTrue(existing.is_dir())

    def test_disabled_unreal_reference_fails_before_build(self):
        self.ue.write_text('{"FileVersion":3}')
        self.cli("init", self.root)
        data = json.loads(self.ue.read_text())
        data["Plugins"][0]["Enabled"] = False
        self.ue.write_text(json.dumps(data))
        self.cli("run", self.root, error="modified")

    def test_existing_unowned_plugin_directory_is_not_merged(self):
        self.ue.write_text('{"FileVersion":3}')
        owned = self.root / "Plugins/PlayRelay"
        owned.mkdir(parents=True)
        (owned / "keep").touch()
        self.cli("init", self.root, error="conflict")
        self.assertFalse(self.meta.exists())

    def test_custom_run_rejects_an_existing_log_without_overwriting(self):
        self.godot.write_text("config_version=5\n")
        self.cli("init", self.root, "--custom")
        self.cli("run", self.root, "--runtime", "/usr/bin/true", "--log", self.godot, error="log_exists")
        self.assertEqual(self.godot.read_text(), "config_version=5\n")

    def test_backup_is_private_and_ignored_in_an_existing_repository(self):
        self.ue.write_text('{"FileVersion":3}')
        self.cli("init", self.root)
        backup = self.meta.with_name("original")
        self.assertEqual(backup.stat().st_mode & 0o077, 0)
        self.assertIn("/original", self.meta.with_name(".gitignore").read_text().splitlines())

    def test_unreal_run_disables_unrelated_server_only_for_the_process(self):
        from argparse import Namespace

        from playrelay.projects import detect
        from playrelay.projects.launch import plan

        self.ue.write_text('{"FileVersion":3}')
        opts = Namespace(runtime=self.root, no_build=True, render=False, window=False)
        with patch("playrelay.projects.launch._executable", side_effect=lambda path: path):
            flags = plan(detect(self.ue), {"mode": "auto"}, opts, "adapter.json").game
        self.assertIn("-PlayRelayAuto", flags)
        self.assertTrue(any(str(flag).endswith(":bAutoStartServer=False") for flag in flags))
        self.assertFalse((self.root / "Config").exists())

    def test_bad_backup_cannot_trigger_a_traceback_or_overwrite_a_project(self):
        self.ue.write_text('{"FileVersion":3}')
        self.cli("init", self.root)
        before = self.ue.read_bytes()
        self.meta.with_name("original").write_bytes(b"not a descriptor")
        self.cli("init", self.root, "--undo", error="invalid_project")
        self.assertEqual(self.ue.read_bytes(), before)

    def test_parallel_unreal_builds_wait_for_the_shared_engine_mutex(self):
        from playrelay.projects import detect
        from playrelay.projects.launch import _editor

        self.ue.write_text('{"FileVersion":3}')
        (self.root / "Source").mkdir()
        (self.root / "Source/FlightEditor.Target.cs").touch()
        with patch("playrelay.projects.launch._executable", side_effect=lambda path: path):
            _, command = _editor(detect(self.ue), self.root, False)
        self.assertIn("-WaitMutex", command)

    def test_explicit_audio_and_first_person_do_not_install_a_second_controller(self):
        from argparse import Namespace

        from playrelay.projects import detect
        from playrelay.projects.launch import plan
        from playrelay.wire import RelayError

        self.ue.write_text('{"FileVersion":3}')
        opts = Namespace(
            runtime=self.root,
            no_build=True,
            render=True,
            window=False,
            audio=True,
            first_person=True,
            capture_fps=24,
        )
        with patch("playrelay.projects.launch._executable", side_effect=lambda path: path):
            flags = plan(detect(self.ue), {"mode": "extension"}, opts, "adapter.json").game
            self.assertNotIn("-PlayRelayAuto", flags)
            self.assertIn("-PlayRelayFirstPerson", flags)
            self.assertIn("-PlayRelayCaptureFPS=24", flags)
            opts.capture_fps = 0
            with self.assertRaises(RelayError):
                plan(detect(self.ue), {"mode": "extension"}, opts, "adapter.json")
            opts.capture_fps = None
            self.assertIn("-ResX=1280", flags)
            opts.size = "1920x1080"
            sized = plan(detect(self.ue), {"mode": "extension"}, opts, "adapter.json").game
            self.assertIn("-ResX=1920", sized)
            self.assertIn("-ResY=1080", sized)
            for wrong in ("1920", "1920x1080 -exec", "0x0", "99999x99999", "100x100"):
                opts.size = wrong
                with self.assertRaises(RelayError):
                    plan(detect(self.ue), {"mode": "extension"}, opts, "adapter.json")
            opts.size = None
            self.assertIn("-PlayRelayAudio", flags)
            self.assertIn("-RenderOffscreen", flags)
            self.assertNotIn("-nosound", flags)
            opts.audio = False
            ordinary = plan(detect(self.ue), {"mode": "auto"}, opts, "adapter.json").game
            self.assertIn("-nosound", ordinary)
            self.assertNotIn("-PlayRelayAudio", ordinary)
            self.godot.write_text("config_version=5\n")
            opts.render = opts.no_build = False
            with self.assertRaises(RelayError):
                plan(detect(self.godot), {"mode": "auto"}, opts, "adapter.json")
