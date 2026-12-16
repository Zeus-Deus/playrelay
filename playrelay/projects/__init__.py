"""Trusted CLI-only project setup. No game code is executed during initialization."""

import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager, suppress
from pathlib import Path

from playrelay.projects.engines import Project, assets, bind, detect, document
from playrelay.wire import RelayError

META = Path(".playrelay/project.json")
ORIGINAL = Path(".playrelay/original")


def _checked(root, name):
    path = root
    for part in name.parts:
        path = path / part
        if path.is_symlink() or (
            path.exists() and not (path.is_file() if path == root / name else path.is_dir())
        ):
            raise RelayError("conflict", "A project path is linked or has the wrong type.")
    return path


@contextmanager
def exclusive(project):
    import fcntl

    handle = os.open(project.root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RelayError("busy", "This project is already in use by PlayRelay.") from None
        yield
    finally:
        os.close(handle)


def _record(project, mode, example):
    if mode not in ("auto", "custom") or (
        example is not None
        and (
            project.engine != "bevy"
            or mode != "custom"
            or not isinstance(example, str)
            or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*", example)
        )
    ):
        raise RelayError("invalid_project", "--example requires a named Bevy example and --custom.")
    return {
        "version": 1,
        "engine": project.engine,
        "descriptor": project.file.name,
        "mode": mode,
        "example": example,
    }


def configuration(project: Project):
    meta = _checked(project.root, META)
    if not meta.exists():
        raise RelayError("not_initialized", "Run playrelay init for this project first.")
    config = document(meta.read_bytes())
    if config != _record(project, config.get("mode"), config.get("example")):
        raise RelayError("conflict", "This configuration belongs to a different project or version.")
    if config["mode"] == "auto" and not _enabled(project, project.file.read_bytes()):
        raise RelayError("modified", "The development adapter was disabled or removed.")
    return config


def _replace(path, before, after):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(after)
            out.close()
            if path.is_symlink() or path.read_bytes() != before:
                raise RelayError("conflict", "Descriptor changed during setup.")
            tmp.chmod(stat.S_IMODE(path.stat().st_mode) & 0o777)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _apply(root, additions, descriptor, before, after, undo):
    # The descriptor is the last commit point on install. Undo never deletes a whole tree.
    created = []
    directories = set()
    try:
        if not undo:
            for name, data in additions.items():
                path = _checked(root, name)
                for parent in reversed(path.relative_to(root).parents):
                    folder = root / parent
                    if not folder.exists():
                        folder.mkdir()
                        directories.add(folder)
                with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
                    created.append(path)
                    stream.write(data)
        if before != after:
            _replace(descriptor, before, after)
    except BaseException:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise
    finally:
        for path in sorted(directories, key=lambda p: len(p.parts), reverse=True):
            with suppress(OSError):
                path.rmdir()
    if undo:
        for name in additions:
            path = _checked(root, name)
            path.unlink()
            for parent in path.parents:
                if parent == root or parent in (root / "Plugins", root / "addons"):
                    break
                with suppress(OSError):
                    parent.rmdir()


def initialize(path, *, custom=False, example=None, dry_run=False, undo=False):
    project = detect(path)
    root = project.root
    with exclusive(project):
        meta = _checked(root, META)
        present = meta.is_file()
        if present or undo:
            config = configuration(project)
            if (custom and config["mode"] != "custom") or (example and config["example"] != example):
                raise RelayError("conflict", "Undo the previous installation before switching modes.")
        else:
            config = _record(project, "custom" if custom else "auto", example)
        additions = {}
        before = project.file.read_bytes()
        after = before
        if config["mode"] == "auto":
            if not present:
                destinations = {
                    "unreal": ["Plugins/PlayRelay"],
                    "godot": ["addons/playrelay"],
                    "bevy": [".playrelay/adapter", ".playrelay/runner"],
                }
                for name in destinations[project.engine]:
                    path = root / name
                    if path.exists() or path.is_symlink():
                        raise RelayError(
                            "conflict",
                            f"Refusing to merge into {name}. Use --custom for an existing binding.",
                        )
            if project.engine != "bevy":
                backup = _checked(root, ORIGINAL)
                if present and not backup.is_file():
                    raise RelayError("modified", "Missing original descriptor.")
                original = backup.read_bytes() if present else before
                expected = bind(project, original)
                if undo and before != expected:
                    raise RelayError(
                        "modified", "Descriptor changed. Review the binding before continuing."
                    )
                after = original if undo else (before if present else expected)
                additions[Path(".playrelay/.gitignore")] = b"/original\n"
                additions[ORIGINAL] = original
            additions.update(assets(project))
        additions[META] = (json.dumps(config, indent=2) + "\n").encode()
        for name, data in additions.items():
            target = _checked(root, name)
            if present and (not target.is_file() or target.read_bytes() != data):
                raise RelayError("modified", f"Review the changed or missing file: {name}")
            if not present and target.exists():
                raise RelayError("conflict", f"Refusing to overwrite {name}.")
        changes = []
        if undo or not present:
            changes = list(map(str, additions))
            if before != after:
                changes.append(project.file.name)
            if not dry_run:
                _apply(root, additions, project.file, before, after, undo)
        return {**config, "changes": changes, "dry_run": dry_run, "undo": undo}


def _enabled(project, data):
    if project.engine == "bevy":
        return _checked(project.root, Path(".playrelay/runner/Cargo.toml")).is_file()
    if project.engine == "godot":
        section = False
        for line in data.splitlines():
            if line.strip().startswith(b"["):
                section = line.strip() == b"[autoload]"
            if section and line.strip() == b'PlayRelayBridge="*res://addons/playrelay/bridge.gd"':
                return _checked(project.root, Path("addons/playrelay/bridge.gd")).is_file()
        return False
    plugins = document(data).get("Plugins")
    return (
        isinstance(plugins, list)
        and any(
            isinstance(p, dict)
            and p.get("Name") == "PlayRelay"
            and p.get("Enabled") is True
            and isinstance(p.get("TargetConfigurationDenyList"), list)
            and all(k in p.get("TargetConfigurationDenyList", []) for k in ("Shipping", "Test"))
            for p in plugins
        )
        and _checked(project.root, Path("Plugins/PlayRelay/PlayRelay.uplugin")).is_file()
    )
