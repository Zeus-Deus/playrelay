"""Game bindings and their player contracts stay outside the framework lock."""

import json
import unittest
from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory

from playrelay import projects
from playrelay.projects import configuration, detect, initialize, synchronize
from playrelay.projects.files import META, ORIGINAL
from playrelay.projects.launch import plan
from playrelay.wire import RelayError

MECHANIC = {
    "id": "tram",
    "version": 2,
    "actions": [
        {"name": "board", "target_kind": "entity"},
        {"name": "select", "target_kind": "choice", "choices": ["express", "local"]},
        {"name": "ride", "target_kind": "route", "completion": "docked"},
        {"name": "leave", "target_kind": "none"},
    ],
}


class Extensions(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.game = self.root / "Tram.uproject"
        self.game.write_bytes(b'{"FileVersion":3}\r\n')
        self.project = detect(self.root)
        self.meta = self.root / META
        self.manifest = self.meta.parent / "extensions/tram.json"
        self.manifest.parent.mkdir(parents=True)
        self.manifest.write_text(json.dumps(MECHANIC))

    def test_bad_manifest_blocks_even_automatic_setup_without_copying_private_values(self):
        self.manifest.write_text(json.dumps({**MECHANIC, "ticket": str(self.root)}))
        with self.assertRaises(RelayError) as failure:
            initialize(self.root)
        self.assertEqual(failure.exception.code, "invalid_extension")
        self.assertNotIn(str(self.root), str(failure.exception))
        self.assertFalse(self.meta.exists())
        self.assertFalse((self.root / "Plugins").exists())

    def test_auto_and_adopted_projects_can_opt_in_without_switching_bindings(self):
        self.assertEqual(projects.read_extensions(self.project), [MECHANIC])
        auto = initialize(self.root)
        self.assertEqual(auto["mode"], "auto")
        self.assertNotIn(".playrelay/extensions/tram.json", auto["files"])
        self.meta.unlink()
        self.assertEqual(initialize(self.root, adopt=True)["mode"], "adopted")
        self.assertEqual(synchronize(self.root, action="check")["changes"], [])
        initialize(self.root, undo=True)
        self.assertEqual(projects.read_extensions(self.project), [MECHANIC])
        self.manifest.unlink()
        self.assertEqual(projects.read_extensions(self.project), [])

    def test_invalid_or_ambiguous_contract_fails_before_updates(self):
        initialize(self.root)
        before = self.meta.read_bytes()
        action = MECHANIC["actions"][1]
        for fields in [
            {"version": True},
            {"version": 0},
            {"version": 2**31},
            {"version": 1.0},
            {"id": "../other"},
            {"id": []},
            {"actions": []},
            {"actions": None},
            {"actions": [action, action]},
            {"actions": [action] * 65},
            *(
                {"actions": [{**action, **change}]}
                for change in [
                    {"name": "*"},
                    {"name": "a" * 65},
                    {"target_kind": "any"},
                    {"permission": "inspector"},
                    {"handler": "file.py"},
                    {"completion": ""},
                    {"completion": None},
                    {"target_kind": "none"},
                    {"choices": []},
                    {"choices": ["a", "a"]},
                    {"choices": [{}]},
                    {"choices": [str(i) for i in range(33)]},
                    {"choices": ["a\n"]},
                ]
            ),
            {"actions": [{"name": "walk", "target_kind": "choice"}]},
        ]:
            with self.subTest(fields=fields):
                self.manifest.write_text(json.dumps({**MECHANIC, **fields}))
                with self.assertRaises(RelayError) as err:
                    synchronize(self.root, action="pin")
                self.assertEqual(err.exception.code, "invalid_extension")
        self.manifest.write_text(json.dumps(MECHANIC))
        other = self.manifest.with_name("other.json")
        for fields in [{"id": "different"}, {"actions": [{"name": "go", "target_kind": "none"}]}]:
            other.write_text(json.dumps({**MECHANIC, **fields}))
            with self.assertRaises(RelayError):
                projects.read_extensions(self.project)
        self.assertEqual(self.meta.read_bytes(), before)

    def test_links_duplicate_keys_and_large_or_executable_files_are_not_manifests(self):
        valid = json.dumps(MECHANIC).encode()
        for raw in [b'{"id":"other",' + valid[1:], b" " * 65536 + valid]:
            self.manifest.write_bytes(raw)
            with self.assertRaises(RelayError):
                projects.read_extensions(self.project)
        self.manifest.unlink()
        other = self.root / "not-a-manifest"
        other.write_text(json.dumps(MECHANIC))
        self.manifest.symlink_to(other)
        with self.assertRaises(RelayError):
            projects.read_extensions(self.project)
        self.manifest.unlink()
        self.manifest.hardlink_to(other)
        with self.assertRaises(RelayError):
            projects.read_extensions(self.project)
        self.manifest.unlink()
        self.manifest.with_suffix(".py").touch()
        with self.assertRaises(RelayError):
            projects.read_extensions(self.project)
        self.manifest.parent.rename(self.root / "moved")
        self.manifest.parent.symlink_to(self.root / "moved", target_is_directory=True)
        with self.assertRaises(RelayError):
            projects.read_extensions(self.project)

    def test_extension_installs_pristine_sources_but_leaves_the_session_to_the_game(self):
        import inspect

        self.assertIn("extension", inspect.signature(initialize).parameters)
        original = self.game.read_bytes()
        planned = initialize(self.root, extension=True, dry_run=True)
        self.assertEqual(planned["mode"], "extension")
        self.assertEqual(self.game.read_bytes(), original)
        self.assertFalse(self.meta.exists())
        installed = initialize(self.root, extension=True)
        self.assertEqual(installed["changes"], planned["changes"])
        self.assertNotIn("adopted_from", installed)
        self.assertEqual((self.root / ORIGINAL).read_bytes(), original)
        self.assertEqual(initialize(self.root, extension=True)["changes"], [])
        self.assertEqual(synchronize(self.root, action="pin")["policy"], "pinned")
        self.assertEqual(synchronize(self.root, action="follow")["policy"], "follow")
        config = configuration(self.project)
        self.assertEqual(config["mode"], "extension")
        editor = self.root / "Engine/Binaries/Linux/UnrealEditor"
        editor.parent.mkdir(parents=True)
        editor.touch(mode=0o700)
        opts = Namespace(
            runtime=self.root, no_build=True, render=False, window=False, first_person=False, audio=False
        )
        flags = plan(self.project, config, opts, "adapter.json").game
        self.assertNotIn("-PlayRelayAuto", flags)
        self.assertIn("-PlayRelay=adapter.json", flags)
        self.assertIn("-PlayRelayExitOnDisconnect", flags)
        self.assertTrue((self.root / "Plugins/PlayRelay/PlayRelay.uplugin").exists())
        initialize(self.root, undo=True)
        self.assertEqual(self.game.read_bytes(), original)
        self.assertFalse((self.root / "Plugins/PlayRelay/PlayRelay.uplugin").exists())
        self.assertEqual(projects.read_extensions(self.project), [MECHANIC])

    def test_extension_never_reinterprets_other_modes_or_engines(self):
        for option in ("custom", "undo", "adopt", "upgrade", "example"):
            with self.assertRaises(RelayError):
                initialize(self.root, extension=True, **{option: True})
        godot = self.root / "project.godot"
        godot.write_text("config_version=5")
        with self.assertRaises(RelayError):
            initialize(godot, extension=True)
        self.assertFalse(self.meta.exists())
        initialize(self.game)
        with self.assertRaises(RelayError):
            initialize(self.game, extension=True)
        self.assertEqual(configuration(self.project)["mode"], "auto")

    def legacy(self):
        from playrelay.projects.catalog import installed
        from playrelay.projects.engines import bind

        self.game.write_bytes(bind(self.project, self.game.read_bytes()))
        for name, data in installed(self.project).items():
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        initialize(self.root, custom=True)
        return self.root / "Plugins/PlayRelay"

    def test_existing_stock_requires_explicit_migration_and_undo_keeps_the_plugin(self):
        plugin = self.legacy()
        descriptor = self.game.read_bytes()
        old = self.meta.read_bytes()
        generated = plugin / "Intermediate/generated.cpp"
        generated.parent.mkdir()
        generated.touch()
        with self.assertRaises(RelayError):
            initialize(self.root, upgrade=True)
        self.assertEqual(synchronize(self.root, dry_run=True)["policy"], "manual")
        self.assertEqual(self.meta.read_bytes(), old)
        for custom in (True, False):
            with self.subTest(custom=custom):
                try:
                    preview = initialize(self.root, extension=True, dry_run=True)
                except RelayError as exc:
                    self.fail(f"Pristine stock migration was refused: {exc.code}")
                self.assertEqual(preview["changes"], [str(META)])
                self.assertEqual(preview["mode"], "extension")
                self.assertEqual(preview["adopted_from"], preview["release"])
                self.assertEqual(self.meta.exists(), custom)
                if custom:
                    self.assertEqual(self.meta.read_bytes(), old)
                initialize(self.root, extension=True)
                self.assertEqual(initialize(self.root, extension=True)["changes"], [])
                self.assertEqual(synchronize(self.root, action="pin")["policy"], "pinned")
                config = configuration(self.project)
                self.assertEqual(config["adopted_from"], preview["release"])
                self.assertEqual(config["mode"], "extension")
                self.assertFalse((self.root / ORIGINAL).exists())
                self.assertEqual(initialize(self.root, undo=True)["changes"], [str(META)])
                self.assertFalse(self.meta.exists())
                self.assertEqual(self.game.read_bytes(), descriptor)
                self.assertTrue((plugin / "PlayRelay.uplugin").exists())
                self.assertTrue(generated.exists())
                self.assertEqual(projects.read_extensions(self.project), [MECHANIC])

    def test_migration_refuses_forks_including_extra_sources_and_unsafe_references(self):
        plugin = self.legacy()
        old = self.meta.read_bytes()
        source = plugin / "Source/PlayRelay/Public/PlayRelay.h"
        header = source.read_bytes()
        extra = source.with_name("Game.cpp")
        for target in (source, extra):
            target.write_bytes(b"my work")
            with self.assertRaises(RelayError) as failure:
                initialize(self.root, extension=True)
            self.assertEqual(failure.exception.code, "modified")
            self.assertEqual(target.read_bytes(), b"my work")
            self.assertEqual(self.meta.read_bytes(), old)
            target.unlink()
            source.write_bytes(header)
        descriptor = json.loads(self.game.read_bytes())
        descriptor["Plugins"].append({"Name": "playrelay", "Enabled": True})
        self.game.write_text(json.dumps(descriptor))
        with self.assertRaises(RelayError):
            initialize(self.root, extension=True)
        self.assertEqual(self.meta.read_bytes(), old)

    def test_git_clone_needs_neither_private_backup_nor_history_to_use_the_binding(self):
        from integration.team import exercise

        try:
            report = exercise()
        except RelayError as exc:
            self.fail(f"Clean Git clone was refused: {exc.code}")
        self.assertEqual(report["previous"], report["release"])
        self.assertFalse(report["live"])

    def test_journal_and_rollback_cannot_switch_extension_ownership(self):
        from playrelay.projects.updates import PENDING, PREVIOUS, transition

        initialize(self.root, extension=True)
        before = self.meta.read_bytes()
        pending = self.root / PENDING
        with self.assertRaisesRegex(RuntimeError, "aborted"):
            with transition(self.project, configuration(self.project), action="pin"):
                journal = json.loads(pending.read_bytes())
                raise RuntimeError("aborted")
        self.assertFalse(pending.exists())
        self.assertEqual(self.meta.read_bytes(), before)
        journal["after"]["config"]["adopted_from"] = journal["after"]["release"]
        pending.write_text(json.dumps(journal))
        with self.assertRaises(RelayError) as failure:
            synchronize(self.root)
        self.assertEqual(failure.exception.code, "invalid_history")
        self.assertTrue(pending.exists())
        pending.unlink()
        journal["before"]["config"]["adopted_from"] = journal["before"]["release"]
        journal["original"] = json.dumps(journal["before"]["config"])
        (self.root / PREVIOUS).write_text(json.dumps(journal))
        with self.assertRaises(RelayError) as failure:
            synchronize(self.root, action="rollback")
        self.assertEqual(failure.exception.code, "invalid_history")
        self.assertEqual(self.meta.read_bytes(), before)

    def test_clone_refuses_destructive_undo_without_original_descriptor(self):
        initialize(self.root, extension=True)
        (self.root / ORIGINAL).unlink()
        before = self.game.read_bytes()
        install = self.meta.read_bytes()
        with self.assertRaises(RelayError) as failure:
            initialize(self.root, undo=True)
        self.assertEqual(failure.exception.code, "modified")
        self.assertEqual(self.meta.read_bytes(), install)
        self.assertEqual(self.game.read_bytes(), before)
        self.assertEqual(synchronize(self.root, action="check")["changes"], [])

    def test_migration_does_not_replace_an_edit_made_during_plugin_verification(self):
        from unittest.mock import patch

        self.legacy()
        original = projects.identify
        changed = self.meta.read_bytes() + b"\n"

        def edit(project, config):
            result = original(project, config)
            self.meta.write_bytes(changed)
            return result

        with patch.object(projects, "identify", edit), self.assertRaises(RelayError) as failure:
            initialize(self.root, extension=True)
        self.assertEqual(failure.exception.code, "conflict")
        self.assertEqual(self.meta.read_bytes(), changed)

    def test_multiple_mechanics_have_stable_order_and_bounded_directory_size(self):
        self.manifest.unlink()
        for index in reversed(range(32)):
            name = f"control{index:02}"
            entry = {"id": name, "version": 1, "actions": [{"name": name, "target_kind": "none"}]}
            self.manifest.with_name(f"{index}.json").write_text(json.dumps(entry))
        manifests = projects.read_extensions(self.project)
        self.assertEqual([m["id"] for m in manifests], [f"control{i:02}" for i in range(32)])
        self.manifest.write_text(json.dumps(MECHANIC))
        with self.assertRaises(RelayError) as failure:
            projects.read_extensions(self.project)
        self.assertEqual(failure.exception.code, "invalid_extension")
