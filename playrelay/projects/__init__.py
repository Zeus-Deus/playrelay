"""Trusted CLI-only project setup. No game code is executed during initialization."""

import re
from pathlib import Path

from playrelay.projects.catalog import BINDING, encoded, identify, installed, record, validate
from playrelay.projects.engines import Project, assets, bind, detect, document
from playrelay.projects.extensions import read_extensions
from playrelay.projects.files import META, ORIGINAL, _apply, _checked, exclusive
from playrelay.projects.updates import recover, remove_history, transition
from playrelay.version import RELEASE
from playrelay.wire import RelayError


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
    if config.get("version") == 2:
        validate(project, config)
    elif type(config.get("version")) is not int or config != _record(
        project, config.get("mode"), config.get("example")
    ):
        raise RelayError("conflict", "This configuration belongs to a different project or version.")
    if config["mode"] != "custom" and not _enabled(project, project.file.read_bytes()):
        raise RelayError("modified", "The development adapter was disabled or removed.")
    return config


def synchronize(path, *, action="sync", dry_run=False):
    project = detect(path)
    preview = dry_run or action == "check"
    with exclusive(project):
        recover(project, preview)
        read_extensions(project)
        local = any((project.root / folder / "playrelay/broker.py").is_file() for folder in ("Bridge", "."))
        if dry_run and not _checked(project.root, META).exists():
            return {
                "policy": "unmanaged",
                "local_broker": local,
                "changes": [],
                "dry_run": True,
                "framework": RELEASE,
            }
        config = configuration(project)
        if config["mode"] == "custom" and not preview:
            raise RelayError("custom_binding", "Game-owned binding. Review it before explicit adoption.")
        with transition(project, config, action=action, dry_run=preview) as report:
            if action == "check" and report["changes"]:
                raise RelayError("sync_required", "Use playrelay sync or launch normally.", report)
            return {**report, "dry_run": preview, "local_broker": local}


def _adopt(project, present, dry_run, mode="adopted"):
    if project.engine == "bevy" or not _enabled(project, project.file.read_bytes()):
        raise RelayError(
            "custom_binding", "Adoption requires an enabled stock development plugin or autoload."
        )
    path = _checked(project.root, META)
    original = path.read_bytes() if present else None
    if present and configuration(project)["mode"] != "custom":
        raise RelayError("conflict", "Project already managed.")
    release, _ = identify(project, {"mode": mode})
    config = record(project, mode, release, "follow", release)
    if not dry_run:
        if present:
            _apply(project.root, {}, _checked(project.root, META), original, encoded(config), False)
        else:
            _apply(project.root, {META: encoded(config)}, project.file, None, None, False)
    return {**config, "changes": [str(META)], "dry_run": dry_run}


def initialize(
    path,
    *,
    custom=False,
    example=None,
    dry_run=False,
    undo=False,
    upgrade=False,
    adopt=False,
    extension=False,
):
    if extension and (custom or example is not None or undo or upgrade or adopt):
        raise RelayError("invalid_arguments", "Use --extension on its own or with --dry-run.")
    if upgrade:
        if custom or example or undo or adopt:
            raise RelayError("custom_binding")
        report = synchronize(path, dry_run=dry_run)
        return {**report, "upgrade": bool(report["changes"])}
    project = detect(path)
    if extension and project.engine != "unreal":
        raise RelayError("unsupported", "Game-owned session mode requires an Unreal project.")
    root = project.root
    with exclusive(project):
        recover(project, dry_run)
        if not undo:
            read_extensions(project)
        meta = _checked(root, META)
        present = meta.is_file()
        if adopt:
            if custom or example or undo:
                raise RelayError("invalid_arguments")
            return _adopt(project, present, dry_run)
        if extension and not present and (root / "Plugins/PlayRelay").exists():
            return _adopt(project, False, dry_run, "extension")
        if present or undo:
            config = configuration(project)
            if extension and config["mode"] == "custom":
                return _adopt(project, True, dry_run, "extension")
            if (
                (custom and config["mode"] != "custom")
                or (extension and config["mode"] != "extension")
                or (example and config["example"] != example)
            ):
                raise RelayError("conflict", "Undo the previous installation before switching modes.")
        else:
            config = _record(project, "custom" if custom else "auto", example)
            if not custom:
                config = record(project, "extension" if extension else "auto", RELEASE, "follow")
        additions = {}
        before = project.file.read_bytes()
        after = before
        if config["mode"] in ("auto", "extension") and "adopted_from" not in config:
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
                # A teammate's clone has no private pre-install descriptor. Never reconstruct it.
                if undo and not backup.is_file():
                    raise RelayError(
                        "modified", "Missing original descriptor. Restore through version control."
                    )
                additions[Path(".playrelay/.gitignore")] = b"/original\n"
                if not present:
                    after = bind(project, before)
                    additions[ORIGINAL] = before
                elif backup.is_file():
                    original = backup.read_bytes()
                    expected = bind(project, original)
                    if undo and before != expected:
                        raise RelayError(
                            "modified", "Descriptor changed. Review the binding before continuing."
                        )
                    if undo:
                        after = original
                        additions[ORIGINAL] = original
            additions.update(identify(project, config)[1] if present else installed(project))
            if project.engine == "bevy" and (not present or undo):
                additions[BINDING] = assets(project)[BINDING]
        if "adopted_from" in config:
            identify(project, config)
            if undo and config["release"] != config["adopted_from"]:
                raise RelayError(
                    "rollback_required",
                    "Restore the adopted adapter with sync --rollback before removing its lock.",
                )
        additions[META] = meta.read_bytes() if present else encoded(config)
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
                if undo and config["mode"] != "custom":
                    remove_history(project)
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
        and sum(isinstance(p, dict) and str(p.get("Name")).casefold() == "playrelay" for p in plugins) == 1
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
