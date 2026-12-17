"""Migration only reports; init and run remain the write boundaries."""

import argparse
import io
import json
import shlex
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from playrelay.projects import initialize, synchronize
from playrelay.projects.files import META
from playrelay.version import RELEASE


class Migration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "A team's game; $(no)"
        self.root.mkdir()
        self.game = self.root / "project.godot"
        self.game.write_text("config_version=5\n")
        self.meta = self.root / META
        self.seat = self.root / "addons/playrelay/seat.gd"

    def snapshot(self):
        return {
            p: (p.lstat().st_mtime_ns, p.read_bytes() if not p.is_symlink() and p.is_file() else None)
            for p in self.root.rglob("*")
        }

    def report(self, *args, code=0):
        self.assertIsNotNone(find_spec("playrelay.projects.migration"))
        from playrelay.projects import migration

        parser = argparse.ArgumentParser()
        migration.register(parser.add_subparsers(dest="command"))
        options = parser.parse_args(["migrate", str(self.root), *args])
        before = self.snapshot()
        with redirect_stdout(io.StringIO()) as output:
            status = migration.run(options)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(status, code, output.getvalue())
        return json.loads(output.getvalue())

    def test_from_unmanaged_to_stock_adoption_and_pinned(self):
        info = self.report()
        self.assertEqual(info["status"], "unmanaged")
        self.assertEqual(info["changes"], initialize(self.root, dry_run=True)["changes"])
        self.assertEqual(
            shlex.split(info["options"][0]["preview"]), ["playrelay", "init", str(self.root), "--dry-run"]
        )
        initialize(self.root)
        self.meta.unlink()
        info = self.report()
        self.assertEqual(info["status"], "adoptable")
        self.assertEqual(info["release"], RELEASE)
        self.assertEqual(info["changes"], [str(META)])
        self.assertEqual(
            shlex.split(info["options"][0]["apply"]), ["playrelay", "init", str(self.root), "--adopt"]
        )
        initialize(self.root, adopt=True)
        synchronize(self.root, action="pin")
        managed = self.report()
        self.assertEqual(managed["status"], "managed")
        self.assertEqual(managed["policy"], "pinned")
        self.assertEqual(managed["mode"], "adopted")
        self.assertEqual(managed["changes"], [])
        self.assertNotIn("--follow", str(managed))
        self.assertIn("--check", managed["options"][0]["apply"])

    def test_stock_unreal_requires_owner_choice_even_with_custom_lock(self):
        self.game.unlink()
        descriptor = self.root / "Game.uproject"
        descriptor.write_text('{"FileVersion": 3}')
        initialize(self.root)
        self.meta.unlink()
        initialize(self.root, custom=True)
        info = self.report()
        self.assertEqual(info["status"], "adoptable")
        self.assertEqual(info["policy"], "manual")
        self.assertEqual({o["apply"].split()[-1] for o in info["options"]}, {"--extension", "--adopt"})
        plugin = self.root / "Plugins/PlayRelay"
        extra = plugin / "Source/PlayRelay/Private/Fork.cpp"
        extra.write_text("private")
        fork = self.report(code=1)
        self.assertEqual(fork["status"], "diverged")
        self.assertEqual(fork["diff"]["extra"], [str(extra.relative_to(self.root))])
        self.assertEqual(fork["options"], [])
        self.assertNotIn("--adopt", str(fork))
        extra.unlink()
        initialize(self.root, extension=True)
        self.assertEqual(self.report()["mode"], "extension")

    def test_diverged_sources_and_mixed_tree_have_relative_differences_not_contents(self):
        initialize(self.root)
        self.seat.write_text("sensitive local edit")
        self.seat.with_name("link.gd").unlink()
        for managed in (True, False):
            if not managed:
                self.meta.unlink()
            info = self.report(code=1)
            self.assertEqual(info["status"], "diverged")
            self.assertEqual(info["diff"]["modified"], ["addons/playrelay/seat.gd"])
            self.assertEqual(info["diff"]["missing"], ["addons/playrelay/link.gd"])
            self.assertEqual(info["diff"]["against"], RELEASE)
            self.assertEqual(info["options"], [])
            self.assertNotIn("sensitive", str(info))

    def test_custom_external_binding_is_manual_not_a_fresh_install(self):
        initialize(self.root, custom=True)
        self.assertEqual(self.report()["status"], "manual")

    def test_invalid_lock_links_and_recovery_never_lead_to_adoption(self):
        initialize(self.root)
        previous = self.meta.read_bytes()
        self.meta.write_text('{"version":2,"protocol":1,"release":"999.0.0"}')
        self.assertEqual(self.report(code=1)["status"], "blocked")
        self.meta.write_bytes(previous)
        pending = self.meta.parent / ".sync/pending.json"
        pending.parent.mkdir()
        pending.write_text("{}")
        self.assertEqual(self.report(code=1)["reason"], "recovery_required")
        pending.unlink()
        self.seat.unlink()
        self.seat.symlink_to(self.game)
        self.assertEqual(self.report(code=1)["options"], [])

    def live(self, *actions, code=0):
        with patch("playrelay.projects.migration.Client") as client:
            client.return_value.role = "player"
            client.return_value.call.return_value = {"actions": list(actions)}
            info = self.report("--player", "private-path", "--draft", code=code)
        client.return_value.call.assert_called_once_with("describe")
        self.assertNotIn("private-path", str(info))
        return info

    def test_compare_every_declared_action_and_never_redraft_existing_contract(self):
        manifest = self.meta.parent / "extensions/lift.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(
            json.dumps(
                {
                    "id": "lift",
                    "version": 2,
                    "actions": [
                        {"name": "pick", "target_kind": "choice", "choices": ["a", "b"]},
                        {"name": "ride", "target_kind": "route", "completion": "docked"},
                        {"name": "stop", "target_kind": "none"},
                    ],
                }
            )
        )
        self.assertEqual(self.report()["extensions"]["live"], "not_checked")
        base = dict(mechanic="lift", version=2, permission="player", target=True)
        pick = dict(base, name="pick", target_kind="choice", choices=["a", "b"])
        ride = dict(base, name="ride", target_kind="route", completion="docked")
        stop = dict(base, name="stop", target=False)
        ok = self.live(pick, ride, stop)
        self.assertEqual(ok["extensions"]["live"], "compatible")
        self.assertEqual(ok["drafts"], [])
        bad = self.live(
            dict(pick, choices=["b", "a"]),
            dict(ride, version=True, completion="other"),
            dict(stop, permission="inspector"),
            code=1,
        )
        self.assertEqual(bad["extensions"]["live"], "mismatch")
        self.assertEqual(
            bad["extensions"]["differences"],
            {"pick": ["choices"], "ride": ["version", "completion"], "stop": ["missing_player_action"]},
        )
        self.assertEqual(bad["drafts"], [])

    def test_only_complete_player_mechanics_become_review_drafts(self):
        ride = dict(
            name="ride",
            mechanic="lift",
            version=2,
            permission="player",
            target=True,
            target_kind="route",
            completion="docked",
            precondition="private detail",
        )
        info = self.live(ride, dict(ride, name="private", permission="developer"))
        self.assertTrue(info["review_required"])
        self.assertEqual(
            info["drafts"],
            [
                {
                    "id": "lift",
                    "version": 2,
                    "actions": [{"name": "ride", "target_kind": "route", "completion": "docked"}],
                }
            ],
        )
        self.assertNotIn("private", str(info))
        for change in ({"mechanic": "../mine"}, {"version": True}, {"version": 2**31}, {"version": None}):
            self.assertEqual(self.live(dict(ride, **change))["drafts"], [])
        self.assertEqual(self.live(ride, dict(ride, name="stop", version=3))["drafts"], [])
        self.assertEqual(
            self.live({k: v for k, v in ride.items() if k not in ("target", "target_kind")})["drafts"], []
        )
        for malformed in (None, {}, dict(ride, target=False)):
            self.assertEqual(self.live(malformed, code=1)["reason"], "invalid_contract")

    def test_stricter_preview_for_unrecognized_vendor_files_and_real_broker_fork(self):
        broker = self.root / "Bridge/playrelay/broker.py"
        broker.parent.mkdir(parents=True)
        broker.write_text("never import this")
        initialize(self.root)
        self.seat.with_suffix(".gd.uid").touch()
        self.assertTrue(self.report()["local_broker"])
        self.seat.with_name("fork.gd").touch()
        for managed in (True, False):
            if not managed:
                self.meta.unlink()
            diff = self.report(code=1)
            self.assertTrue(diff["local_broker"])
            self.assertEqual(diff["diff"]["extra"], ["addons/playrelay/fork.gd"])
            self.assertEqual(shlex.split(diff["retry"]), ["playrelay", "migrate", str(self.root)])

    def test_blocked_disabled_adapter_is_not_a_source_fork(self):
        initialize(self.root)
        self.game.write_text("config_version=5\n")
        self.assertEqual(self.report(code=1)["status"], "blocked")

    def test_legacy_managed_delta_is_the_sync_preview(self):
        initialize(self.root)
        legacy = self.seat.read_bytes().replace(f'\t\t\tinfo.adapter_release = "{RELEASE}"\n'.encode(), b"")
        self.seat.write_bytes(legacy)
        config = json.loads(self.meta.read_bytes())
        self.meta.write_text(
            json.dumps(
                {"version": 1, **{k: config[k] for k in ("mode", "engine", "example", "descriptor")}}
            )
        )
        info = self.report()
        self.assertEqual((info["release"], info["target"]), ("0.2.0", RELEASE))
        self.assertEqual(info["changes"], synchronize(self.root, dry_run=True)["changes"])
        synchronize(self.root, action="pin")
        self.seat.write_bytes(legacy + b"#local")
        self.assertEqual(self.report(code=1)["diff"]["against"], "0.2.0")

    def test_draft_requires_player_and_rejects_non_player_before_describe(self):
        self.assertEqual(self.report("--draft", code=1)["reason"], "invalid_arguments")
        with patch("playrelay.projects.migration.Client") as client:
            client.return_value.role = "inspector"
            self.assertEqual(self.report("--player", "private-path", code=1)["reason"], "forbidden")
        client.return_value.call.assert_not_called()

    def test_bad_contract_change_disallows_stale_draft(self):
        with (
            patch("playrelay.projects.migration.Client") as client,
            patch("playrelay.projects.migration.read_extensions", side_effect=[[], [{"id": "new"}]]),
        ):
            client.return_value.role = "player"
            client.return_value.call.return_value = {"actions": []}
            result = self.report("--player", "private-path", "--draft", code=1)
        self.assertNotIn("drafts", result)
        self.assertEqual(result["reason"], "extension_changed")
        self.assertNotIn("extensions", result)

    @unittest.skipIf(sys.version_info < (3, 11), "Bevy detection requires tomllib")
    def test_bevy_game_binding_is_not_a_vendor_edit_and_unlocked_fork_is_not_adoptable(self):
        self.game.unlink()
        (self.root / "Cargo.toml").write_text('[package]\nname="game"\n[dependencies]\nbevy="*"\n')
        self.assertEqual(self.report()["status"], "unmanaged")
        initialize(self.root)
        runner = self.meta.parent / "runner"
        (runner / "src/binding.rs").write_text("game-specific code")
        (runner / "Cargo.lock").touch()
        (runner / "target").mkdir()
        self.assertEqual(self.report()["status"], "managed")
        self.meta.unlink()
        self.assertEqual(self.report()["status"], "manual")
        (runner / "src/main.rs").write_text("my fork")
        info = self.report(code=1)
        self.assertEqual(info["diff"]["modified"], [".playrelay/runner/src/main.rs"])
        self.assertFalse(info["options"])

    def test_local_broker_is_disclosed_on_a_managed_fork_too(self):
        initialize(self.root)
        broker = self.root / "playrelay/broker.py"
        broker.parent.mkdir()
        broker.touch()
        self.seat.write_bytes(b"my edits")
        self.assertTrue(self.report(code=1).get("local_broker"))

    def test_unavailable_session_and_invalid_declarations_do_not_leak_details(self):
        from playrelay.wire import RelayError

        with patch("playrelay.projects.migration.Client") as client:
            client.return_value.role = "player"
            client.return_value.call.side_effect = RelayError("no_game", "private", {"detail": "private"})
            info = self.report("--player", "private-path", code=1)
            self.assertNotIn("private", str(info))
            self.assertEqual(info["reason"], "no_game")
        ext = self.meta.parent / "extensions"
        ext.mkdir(parents=True)
        (ext / "bad.json").write_text('{"private":"never import me"}')
        info = self.report(code=1)
        self.assertEqual(info["reason"], "invalid_extension")
        self.assertNotIn("private", str(info))
