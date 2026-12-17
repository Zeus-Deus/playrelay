"""An update may reconcile framework files only. The game always belongs to its owner."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from playrelay.version import RELEASE


class Sync(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "New Game"
        self.root.mkdir()
        self.game = self.root / "project.godot"
        self.game.write_bytes(b"config_version=5\n")
        self.meta = self.root / ".playrelay/project.json"
        self.seat = self.root / "addons/playrelay/seat.gd"

    def cli(self, op, *args, error=None):
        p = subprocess.run(
            [sys.executable, "-B", "-m", "playrelay", op, self.root, *args], capture_output=True, timeout=10
        )
        if error:
            self.assertEqual(p.returncode, 1, p.stderr)
            self.assertFalse(p.stdout)
            self.assertEqual(json.loads(p.stderr)["error"]["code"], error)
            return
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_fresh_install_records_owned_sources_and_protocol(self):
        self.cli("init")
        info = json.loads(self.meta.read_bytes())
        self.assertEqual(info["version"], 2)
        self.assertEqual(info["policy"], "follow")
        self.assertEqual(info["release"], RELEASE)
        self.assertEqual(info["protocol"], 1)
        self.assertIn("addons/playrelay/seat.gd", info["files"])
        self.assertNotIn(str(self.root), str(info))
        self.assertEqual(self.cli("sync", "--check")["changes"], [])

    def test_modified_managed_source_prevents_launch_without_mutating_the_game(self):
        self.cli("init")
        self.seat.write_text("personal edit")
        self.cli("run", "--runtime", "/usr/bin/true", "--check", error="modified")
        self.assertEqual(self.seat.read_text(), "personal edit")

    def test_custom_source_is_not_silently_adopted(self):
        self.cli("init", "--custom")
        before = self.meta.read_bytes()
        self.assertEqual(self.cli("sync", "--dry-run")["policy"], "manual")
        self.cli("sync", error="custom_binding")
        self.assertEqual(before, self.meta.read_bytes())
        self.assertFalse(self.seat.exists())

    def test_manifest_cannot_claim_an_unrelated_file(self):
        self.cli("init")
        info = json.loads(self.meta.read_bytes())
        info["files"] = {"../mine.txt": "0" * 64}
        self.meta.write_text(json.dumps(info))
        self.cli("sync", error="conflict")
        self.assertTrue(self.seat.exists())

    def previous(self):
        self.cli("init")
        seat = self.seat.read_bytes().replace(f'\t\t\tinfo.adapter_release = "{RELEASE}"\n'.encode(), b"")
        self.seat.write_bytes(seat)
        config = json.loads(self.meta.read_bytes())
        previous = {k: config[k] for k in ("version", "engine", "descriptor", "mode", "example")}
        previous["version"] = 1
        self.meta.write_text(json.dumps(previous, indent=2) + "\n")
        return self.meta.read_bytes(), seat

    def test_preview_pin_and_rollback_preserve_game_files(self):
        metadata, seat = self.previous()
        self.game.write_bytes(self.game.read_bytes() + b"; a later project edit\n")
        extra = self.seat.parent / "mine.gd"
        extra.write_bytes(b"my logic")
        self.cli("sync", "--check", error="sync_required")
        preview = self.cli("sync", "--dry-run")
        self.assertEqual(preview["previous"], "0.2.0")
        self.assertEqual(self.meta.read_bytes(), metadata)
        self.assertFalse((self.meta.parent / ".sync").exists())
        self.assertEqual(self.cli("sync", "--pin")["release"], "0.2.0")
        self.assertEqual(self.cli("sync")["changes"], [])
        self.assertEqual(self.seat.read_bytes(), seat)
        self.assertEqual(self.cli("sync", "--follow")["changes"], preview["changes"])
        self.assertNotEqual(self.seat.read_bytes(), seat)
        back = self.cli("sync", "--rollback")
        self.assertEqual((back["release"], back["policy"]), ("0.2.0", "pinned"))
        self.assertEqual(self.seat.read_bytes(), seat)
        self.assertEqual(extra.read_bytes(), b"my logic")
        self.assertTrue(self.game.read_bytes().endswith(b"; a later project edit\n"))

    def test_existing_stock_adapter_requires_explicit_adoption(self):
        _, seat = self.previous()
        self.meta.unlink()
        descriptor = self.game.read_bytes()
        self.assertEqual(self.cli("sync", "--dry-run")["policy"], "unmanaged")
        self.assertEqual(self.cli("init", "--adopt", "--dry-run")["release"], "0.2.0")
        self.assertFalse(self.meta.exists())
        self.cli("init", "--adopt")
        self.assertEqual(self.seat.read_bytes(), seat)
        self.cli("sync")
        self.assertNotEqual(self.seat.read_bytes(), seat)
        self.cli("init", "--undo", error="rollback_required")
        self.cli("sync", "--rollback")
        self.cli("init", "--undo")
        self.assertEqual(self.seat.read_bytes(), seat)
        self.assertEqual(self.game.read_bytes(), descriptor)
        self.assertTrue(self.seat.is_file())

    def test_unmanaged_bridge_is_disclosed_and_never_edited(self):
        broker = self.root / "Bridge/playrelay/broker.py"
        broker.parent.mkdir(parents=True)
        broker.write_text("local changes")
        report = self.cli("sync", "--dry-run")
        self.assertTrue(report["local_broker"])
        self.assertEqual(report["changes"], [])
        self.assertFalse(self.meta.exists())
        self.cli("init", "--custom")
        self.assertTrue(self.cli("sync", "--dry-run")["local_broker"])
        self.assertEqual(broker.read_text(), "local changes")

    def test_no_downgrade_and_no_untrusted_policy(self):
        self.cli("init")
        config = json.loads(self.meta.read_bytes())
        for fields, code in [
            ({"release": "999.0.0"}, "unsupported_release"),
            ({"protocol": 2}, "incompatible_version"),
            ({"policy": "whatever"}, "conflict"),
        ]:
            self.meta.write_text(json.dumps({**config, **fields}))
            self.cli("sync", error=code)
        self.assertFalse((self.meta.parent / ".sync").exists())

    def test_reformatted_lock_does_not_leave_a_poisoned_journal(self):
        _, seat = self.previous()
        self.meta.write_text(json.dumps(json.loads(self.meta.read_bytes()), sort_keys=True))
        self.cli("sync")
        self.assertNotEqual(self.seat.read_bytes(), seat)
        self.assertFalse((self.meta.parent / ".sync/pending.json").exists())

    def test_failed_launch_restores_source_and_legacy_metadata(self):
        meta, seat = self.previous()
        self.cli("run", "--runtime", "/usr/bin/true", "--check", error="early_exit")
        self.assertEqual((self.meta.read_bytes(), self.seat.read_bytes()), (meta, seat))
        self.assertFalse((self.meta.parent / ".sync/pending.json").exists())

    def test_existing_edits_and_replacement_links_are_not_overwritten(self):
        meta, seat = self.previous()
        custom = self.root / "personal.gd"
        self.seat.rename(custom)
        self.seat.symlink_to(custom)
        self.cli("sync", error="conflict")
        self.assertEqual(custom.read_bytes(), seat)
        self.assertEqual(meta, self.meta.read_bytes())

    def test_game_binding_in_runner_is_never_an_update_target(self):
        self.game.unlink()
        (self.root / "Cargo.toml").write_text(
            '[package]\nname="another-game"\n[dependencies]\nbevy_app="0.20.1"\n'
        )
        self.cli("init")
        binding = self.meta.parent / "runner/src/binding.rs"
        binding.write_bytes(b"// game-owned\n")
        self.cli("sync", "--pin")
        self.cli("sync", "--follow")
        self.assertEqual(binding.read_bytes(), b"// game-owned\n")
        self.cli("init", "--undo", error="modified")

    def test_project_lease_blocks_updates(self):
        from playrelay.projects.engines import detect
        from playrelay.projects.files import exclusive

        meta, seat = self.previous()
        with exclusive(detect(self.root)):
            self.cli("sync", error="busy")
            self.cli("init", "--undo", error="busy")
        self.assertEqual((self.meta.read_bytes(), self.seat.read_bytes()), (meta, seat))

    def interrupt(self, boundary):
        code = """
import os,sys
from playrelay.projects import updates,synchronize
real=updates._write
def cut(project,name,*args):
    real(project,name,*args)
    if name.name==sys.argv[2]:
        os._exit(47)
updates._write=cut
synchronize(sys.argv[1])
"""
        result = subprocess.run([sys.executable, "-B", "-c", code, self.root, boundary], timeout=10)
        self.assertEqual(result.returncode, 47)

    def test_crash_recovery_does_not_replay_a_half_written_transaction(self):
        _, seat = self.previous()
        for cut in ("pending.json", "seat.gd", "project.json"):
            with self.subTest(cut=cut):
                self.interrupt(cut)
                self.cli("sync", "--dry-run", error="recovery_required")
                self.assertEqual(self.cli("sync", "--pin")["release"], "0.2.0")
                self.assertEqual(self.seat.read_bytes(), seat)
                self.cli("sync", "--follow")
                self.cli("sync", "--rollback")
                # Restore follow on the *old* release for the next interrupted upgrade.
                lock = json.loads(self.meta.read_bytes())
                lock["policy"] = "follow"
                self.meta.write_text(json.dumps(lock, indent=2) + "\n")

    def test_recovery_refuses_a_later_edit(self):
        self.previous()
        self.interrupt("seat.gd")
        self.seat.write_bytes(b"unrelated later edit")
        self.cli("sync", error="recovery_conflict")
        self.assertEqual(self.seat.read_bytes(), b"unrelated later edit")

    def test_rollback_cannot_write_from_a_tampered_snapshot(self):
        self.previous()
        self.cli("sync")
        previous = self.meta.parent / ".sync/previous.json"
        history = json.loads(previous.read_bytes())
        history["before"]["files"]["addons/playrelay/seat.gd"] = "tampered source"
        previous.write_text(json.dumps(history))
        prior = self.seat.read_bytes()
        self.cli("sync", "--rollback", error="modified")
        self.assertEqual(prior, self.seat.read_bytes())

    def test_plugin_directory_cli_uses_current_install_not_the_game_or_pythonpath(self):
        import os

        _, seat = self.previous()
        shadow = self.root / "playrelay"
        shadow.mkdir()
        (shadow / "__init__.py").write_text('raise RuntimeError("imported a game-local broker")')
        plugin = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "-IB", plugin, "sync"],
            cwd=self.root,
            capture_output=True,
            env={**os.environ, "PYTHONPATH": str(self.root)},
            timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(seat, self.seat.read_bytes())

    def test_lease_survives_launcher_loss_while_direct_child_runs(self):
        self.previous()
        code = """
import os,subprocess,sys
from playrelay.projects.engines import detect
from playrelay.projects.files import exclusive
with exclusive(detect(sys.argv[1])) as fd:
    subprocess.Popen([sys.executable,"-I","-c","import sys; sys.stdin.read()"],pass_fds=(fd,))
    os._exit(47)
"""
        with subprocess.Popen(
            [sys.executable, "-B", "-c", code, self.root], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        ) as owner:
            self.assertEqual(owner.wait(timeout=5), 47)
            self.cli("sync", error="busy")
            owner.stdin.close()
            self.assertEqual(owner.stdout.read(), b"")
        self.cli("sync")

    def test_rollback_of_failed_build(self):
        self.game.unlink()
        (self.root / "Cargo.toml").write_text(
            '[package]\nname="another-game"\n[dependencies]\nbevy_app="0.20.1"\n'
        )
        self.cli("init")
        config = json.loads(self.meta.read_bytes())
        old = {k: config[k] for k in ("version", "engine", "descriptor", "mode", "example")}
        old["version"] = 1
        self.meta.write_text(json.dumps(old))
        ops = self.meta.parent / "adapter/src/operations.rs"
        source = ops.read_bytes().replace(f'        "adapter_release": "{RELEASE}",\n'.encode(), b"")
        ops.write_bytes(source)
        self.cli("run", "--runtime", "/usr/bin/false", "--check", error="build_failed")
        self.assertEqual(ops.read_bytes(), source)
        self.assertEqual(self.meta.read_text(), json.dumps(old))

    def test_interruption_before_ready_is_not_a_successful_launch(self):
        import signal
        from unittest.mock import patch

        from playrelay.projects.run import run

        with patch(
            "playrelay.projects.run.launch",
            side_effect=lambda *a, **kw: signal.raise_signal(signal.SIGTERM),
        ):
            self.assertEqual(run(None), 143)
        with patch("playrelay.projects.run.launch", side_effect=KeyboardInterrupt):
            self.assertEqual(run(None), 130)

    def test_fresh_broker_refuses_an_old_managed_parent(self):
        for flags in ([], ["--host-release", "0.2.0"]):
            result = subprocess.run(
                [sys.executable, "-B", "-m", "playrelay", "broker", self.root / "seat", "--parent", *flags],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=5,
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(json.loads(result.stderr)["error"]["code"], "host_stale")
            self.assertFalse((self.root / "seat").exists())

    def test_damaged_advisory_history_cannot_block_follow(self):
        self.previous()
        self.cli("sync")
        self.cli("sync", "--rollback")
        previous = self.meta.parent / ".sync/previous.json"
        previous.write_bytes(b"not a snapshot")
        self.cli("sync", "--rollback", error="invalid_project")
        self.assertEqual(self.cli("sync", "--follow")["release"], RELEASE)
        self.assertIn(b"not a snapshot", [p.read_bytes() for p in previous.parent.glob("saved-*")])

    def test_no_hard_link_crash_window(self):
        from unittest.mock import patch

        from playrelay.projects import synchronize

        self.previous()
        with patch("os.link", side_effect=AssertionError("temporary hardlink")):
            synchronize(self.root)

    def test_utf8_bom_and_crlf_rollback_exactly(self):
        _, seat = self.previous()
        before = b"\xef\xbb\xbf" + self.meta.read_bytes().replace(b"\n", b"\r\n")
        self.meta.write_bytes(before)
        self.cli("run", "--runtime", "/usr/bin/true", "--check", error="early_exit")
        self.assertEqual(self.meta.read_bytes(), before)
        self.assertEqual(self.seat.read_bytes(), seat)

    def test_normal_exit_does_not_leave_lease_in_engine_helpers(self):
        from playrelay.projects.engines import detect
        from playrelay.projects.files import exclusive

        self.previous()
        with exclusive(detect(self.root)) as fd:
            helper = subprocess.Popen(
                [sys.executable, "-I", "-c", "import sys; sys.stdin.read()"],
                stdin=subprocess.PIPE,
                pass_fds=(fd,),
            )
            self.cli("sync", error="busy")
        with helper:
            self.cli("sync")

    def test_undo_after_update_cleans_empty_metadata_directory(self):
        self.previous()
        self.cli("sync")
        self.cli("init", "--undo")
        self.assertFalse(self.meta.parent.exists())
