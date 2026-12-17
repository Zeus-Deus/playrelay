"""Share a game-owned Unreal binding through a clean local Git clone; optionally build it."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from integration.seat import require
from playrelay.projects import configuration, detect, initialize, read_extensions, synchronize
from playrelay.projects.files import META, ORIGINAL, exclusive
from playrelay.projects.updates import transition
from playrelay.version import RELEASE
from playrelay.wire import RelayError

ROOT = Path(__file__).resolve().parents[1]
GARDEN = {
    "id": "garden",
    "version": 1,
    "actions": [
        {"name": "interact", "target_kind": "entity"},
        {"name": "menu", "target_kind": "none"},
        {"name": "restart", "target_kind": "none"},
    ],
}
CONTRACT = META.parent / "extensions/garden.json"


def _git(cwd, *args):
    # Don't inherit a developer's identity, hooks, remote, index, signing or credential configuration.
    process = subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        cwd=cwd,
        env={
            "PATH": os.defpath,
            "HOME": str(cwd.parent),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ALLOW_PROTOCOL": "file",
            "GIT_TERMINAL_PROMPT": "0",
        },
        capture_output=True,
        check=True,
        timeout=30,
    )
    return process.stdout


def _share(game, clone, expected):
    _git(game, "init", "--template=", "-q")
    _git(game, "add", "--", ".")
    tracked = {Path(path.decode()) for path in _git(game, "ls-files", "-z").split(b"\0") if path}
    require(tracked == expected, "Git omitted a team asset or included private state")
    _git(game, "commit", "-qm", "Share game and adapter contract")
    _git(game.parent, "clone", "--template=", "--no-local", "-q", game.name, clone.name)
    require(_git(game, "rev-parse", "HEAD") == _git(clone, "rev-parse", "HEAD"), "wrong commit")
    require(
        not (clone / ORIGINAL).exists() and not (clone / META.parent / ".sync").exists(), "private files"
    )
    require(not _git(clone, "status", "--porcelain"), "clone was not clean")
    for path in tracked:
        require((game / path).read_bytes() == (clone / path).read_bytes(), "clone changed shared files")


def _prepare(game, previous):
    sample = ROOT / "examples/SignalGarden"
    for source in (sample / "Source").rglob("*"):
        if source.is_file() and source.suffix in (".h", ".cpp", ".cs"):
            target = game / source.relative_to(sample)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    (game / "Config").mkdir()
    for name in ("DefaultGame.ini", "DefaultEngine.ini"):
        shutil.copyfile(sample / "Config" / name, game / "Config" / name)
    descriptor = game / "SignalGarden.uproject"
    manifest = json.loads((sample / descriptor.name).read_bytes())
    del manifest["AdditionalPluginDirectories"]
    if not previous:
        manifest["Plugins"] = [p for p in manifest["Plugins"] if p["Name"] != "PlayRelay"]
    descriptor.write_text(json.dumps(manifest, indent=2) + "\n")
    if previous:
        # Obtain a real catalogued plugin; do not generate or edit any framework source.
        older = game.parent / "previous"
        older.mkdir()
        (older / descriptor.name).write_text('{"FileVersion":3}')
        subprocess.run(
            [sys.executable, "-EsB", "-m", "playrelay", "init", older],
            check=True,
            stdout=subprocess.DEVNULL,
            cwd=previous.resolve(),
            timeout=30,
        )
        shutil.copytree(older / "Plugins", game / "Plugins")
        initialize(game, custom=True)
    (game / CONTRACT).parent.mkdir(parents=True, exist_ok=True)
    (game / CONTRACT).write_text(json.dumps(GARDEN, indent=2) + "\n")
    result = initialize(game, extension=True)
    require((result["release"] != RELEASE) == bool(previous), "expected a different previous adapter")
    if not previous:
        synchronize(game, action="pin")
        synchronize(game, action="follow")
        (game / META.parent / ".sync/local-only").write_text("excluded from Git")
    return result


def _abort_upgrade(clone):
    project = detect(clone)
    with exclusive(project):
        try:
            with transition(project, configuration(project)) as report:
                require(report["changes"] and configuration(project)["release"] == RELEASE, "no update")
                raise RelayError("test_abort")
        except RelayError as exc:
            require(exc.code == "test_abort", "unexpected abort")
    require(not _git(clone, "status", "--porcelain"), "failed upgrade left changes")


def exercise(previous=None, runtime=None):
    with tempfile.TemporaryDirectory() as work:
        game, clone = Path(work) / "author", Path(work) / "teammate"
        lock = _prepare(game, previous)
        owned = {Path("SignalGarden.uproject"), CONTRACT}
        for folder in ("Source", "Config"):
            owned.update(path.relative_to(game) for path in (game / folder).rglob("*") if path.is_file())
        expected = owned | {META} | set(map(Path, lock["files"]))
        if not previous:
            expected.add(META.parent / ".gitignore")
        _share(game, clone, expected)
        stamps = {path: (clone / path).stat().st_mtime_ns for path in owned}
        for path in (META, CONTRACT):
            require(str(game.parent) not in (clone / path).read_text(), "absolute path in metadata")
        require(read_extensions(detect(clone)) == [GARDEN], "lost the game contract")
        require(not initialize(clone, extension=True)["changes"], "clone requires author state")
        try:
            synchronize(clone, action="rollback")
        except RelayError as exc:
            require(exc.code == "no_rollback", "unexpected clone error")
        else:
            raise AssertionError("shared a local rollback snapshot")
        preview = synchronize(clone, dry_run=True)
        require(bool(preview["changes"]) == bool(previous), "wrong upgrade preview")
        if previous:
            _abort_upgrade(clone)
        if runtime:
            command = [sys.executable, "-IB", ROOT, "run", clone, "--runtime", runtime.resolve(), "--check"]
            info = json.loads(subprocess.check_output(command, cwd=clone))
            require(
                info["ready"] and info["ticks"] > 0 and info["adapter_release"] == RELEASE, "stale game"
            )
            report = info["sync"]
        else:
            report = initialize(clone, upgrade=True)
        require(report["changes"] == preview["changes"] and report["release"] == RELEASE, "wrong upgrade")
        require(not synchronize(clone, action="check")["changes"], "update was not idempotent")
        if previous:
            try:
                initialize(clone, undo=True)
            except RelayError as exc:
                require(exc.code == "rollback_required", "incorrect undo refusal")
            else:
                raise AssertionError("removed upgraded adoption without rollback")
            back = synchronize(clone, action="rollback")
            require(back["policy"] == "pinned" and back["release"] == lock["release"], "rollback failed")
            require(initialize(clone, undo=True)["changes"] == [str(META)], "removed pre-existing plugin")
            for path in lock["files"]:
                require((game / path).read_bytes() == (clone / path).read_bytes(), "plugin not restored")
        for path, stamp in stamps.items():
            require((game / path).read_bytes() == (clone / path).read_bytes(), "changed game file")
            require((clone / path).stat().st_mtime_ns == stamp, "rewrote game file")
        return {
            "previous": lock["release"],
            "release": RELEASE,
            "shared": len(expected),
            "live": bool(runtime),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, help="trusted earlier PlayRelay checkout")
    parser.add_argument("--runtime", type=Path, help="Unreal root; build and check the cloned game")
    print(json.dumps(exercise(**vars(parser.parse_args()))))
