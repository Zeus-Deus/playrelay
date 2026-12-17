"""Read-only project migration advice. Never install, launch, or recover here."""

import json
import shlex
from pathlib import Path

from playrelay.client import Client
from playrelay.contracts import actions, verify_extensions
from playrelay.projects import configuration, detect, initialize, read_extensions, synchronize
from playrelay.projects.catalog import BINDING, digest, identify, manifest, read_file
from playrelay.projects.files import _checked
from playrelay.version import RELEASE
from playrelay.wire import RelayError
from protocol.operations import valid_name


def register(commands):
    parser = commands.add_parser(
        "migrate", help="compare a project and preview migration options without writing"
    )
    parser.add_argument("project", type=Path, nargs="?", default=Path("."))
    parser.add_argument("--player", type=Path, help="compare contracts only, using this live player ticket")
    parser.add_argument(
        "--draft", action="store_true", help="with --player, print new contracts for review"
    )


def _argument(path):
    name = str(path)
    return "./" + name if name.startswith("-") else name


def _option(path, when, *flags, managed=False):
    name = _argument(path)
    if managed:
        preview = ["sync", name, "--dry-run"]
        apply = ["run", name, "--check"]
    else:
        apply = ["init", name, *flags]
        preview = [*apply, "--dry-run"]
    return {
        "when": when,
        "preview": shlex.join(["playrelay", *preview]),
        "apply": shlex.join(["playrelay", *apply]),
    }


def _roots(project):
    return {
        "unreal": [Path("Plugins/PlayRelay")],
        "godot": [Path("addons/playrelay")],
        "bevy": [Path(".playrelay/adapter"), Path(".playrelay/runner")],
    }[project.engine]


def _difference(project, release):
    # Compare only catalog paths. List the first unknown component, never walk a fork.
    expected = manifest(project, release)
    files = {Path(p) for p in expected}
    if project.engine == "bevy":
        files.add(BINDING)
    modified, missing, extra = [], [], []
    for name in sorted(files):
        if name == BINDING:
            if not _checked(project.root, name).exists():
                missing.append(str(name))
            continue
        try:
            data = read_file(project, name)
            if data is None:
                missing.append(str(name))
            elif digest(project, name, data) != expected[str(name)]:
                modified.append(str(name))
        except RelayError as exc:
            if exc.code != "modified":
                raise
            modified.append(str(name))
    roots = _roots(project)
    directories = {d for f in files for d in f.parents if any(d.is_relative_to(r) for r in roots)}
    for directory in directories:
        folder = project.root / directory
        if not folder.exists():
            continue
        for path in folder.iterdir():
            name = path.relative_to(project.root)
            if name in files or name in directories:
                continue
            if directory in roots and not path.is_symlink():
                if (
                    project.engine == "unreal"
                    and path.name in ("Binaries", "Intermediate")
                    and path.is_dir()
                ):
                    continue
                if (
                    project.engine == "godot"
                    and name.suffix == ".uid"
                    and name.with_suffix("") in files
                    and path.is_file()
                ):
                    continue
                if project.engine == "bevy" and (
                    path.name == "target" and path.is_dir() or path.name == "Cargo.lock" and path.is_file()
                ):
                    continue
            extra.append(str(name))
    if modified or missing or extra:
        return {"against": release, "modified": modified, "missing": missing, "extra": sorted(extra)}
    return None


def _preview(project, path, sync):
    if sync["policy"] in ("follow", "pinned"):
        return {
            "status": "managed",
            "mode": configuration(project)["mode"],
            "release": sync["previous"],
            "target": sync["release"],
            "changes": sync["changes"],
            "options": [_option(path, "Keep the current policy and test in a trusted copy.", managed=True)],
        }
    vendor = any((project.root / root).exists() for root in _roots(project))
    if vendor and project.engine == "bevy":
        release, _ = identify(project, {})
        return {
            "status": "manual",
            "release": release,
            "options": [],
            "advice": "Bevy adoption is not supported. Review the existing runner manually.",
        }
    if not vendor and sync["policy"] == "manual":
        return {
            "status": "manual",
            "options": [],
            "advice": "Keep the game-owned integration and update it manually.",
        }
    init = initialize(project.file, adopt=vendor, dry_run=True)
    if vendor:
        options = [_option(path, "Only if the automatic binding owns the session.", "--adopt")]
    else:
        options = [_option(path, "Install only if there is no existing controller.")]
    if project.engine == "unreal":
        initialize(project.file, extension=True, dry_run=True)
        options.append(_option(path, "Only if game code creates and ticks the session.", "--extension"))
    return {
        "status": "adoptable" if vendor else "unmanaged",
        **({"release": init["release"]} if vendor else {}),
        "changes": init["changes"],
        "options": options,
    }


def _plan(project, path):
    context = {}
    try:
        sync = synchronize(project.file, dry_run=True)
        context.update(policy=sync["policy"], local_broker=sync["local_broker"])
        preview = _preview(project, path, sync)
    except RelayError as exc:
        if exc.code not in ("modified", "custom_binding"):
            raise
        if not context:
            context["local_broker"] = any(
                (project.root / p / "playrelay/broker.py").is_file() for p in ("Bridge", ".")
            )
            try:
                config = configuration(project)
            except RelayError as disabled:
                if disabled.code != "modified":
                    raise
            else:
                context.update(mode=config["mode"], policy=config.get("policy", "follow"))
                if "release" in config:
                    context["release"] = config["release"]
        diff = _difference(project, context.get("release", RELEASE))
        if not diff:
            raise
    else:
        diff = _difference(project, preview["release"]) if "release" in preview else None
        if not diff:
            return {**context, **preview}
    return {
        **context,
        "status": "diverged",
        "diff": diff,
        "advice": "Keep the fork. Port game changes in a separate copy and compare with a reviewed stock release before retrying.",
        "retry": shlex.join(["playrelay", "migrate", _argument(path)]),
        "options": [],
    }


def _kind(spec):
    # The same legacy boolean contract as verify_extensions. Absence is not false.
    if "target" not in spec:
        return None
    return spec.get("target_kind", "entity" if spec["target"] else "none")


def _mismatches(declarations, legal):
    differences = {}
    for mechanic in declarations:
        for action in mechanic["actions"]:
            name = action["name"]
            if name not in legal:
                differences[name] = ["missing_player_action"]
                continue
            spec = legal[name]
            expected = {"mechanic": mechanic["id"], "version": mechanic["version"], **action}
            actual = {**spec, "target_kind": _kind(spec)}
            if type(actual.get("version")) is not int:
                actual.pop("version", None)
            fields = [
                field
                for field in ("mechanic", "version", "target_kind", "choices", "completion")
                if actual.get(field) != expected.get(field)
            ]
            if fields:
                differences[name] = fields
    return differences


def _drafts(legal, declared):
    groups = {}
    for spec in legal.values():
        key = spec.get("mechanic")
        if valid_name(key) and key not in declared:
            groups.setdefault(key, []).append(spec)
    drafts = []
    for key, specs in sorted(groups.items()):
        version = specs[0].get("version")
        if (
            len(specs) > 64
            or type(version) is not int
            or not 1 <= version < 2**31
            or any(
                type(s.get("version")) is not int or s["version"] != version or not _kind(s) for s in specs
            )
        ):
            continue
        items = []
        for spec in specs:
            item = {field: spec[field] for field in ("name", "choices", "completion") if field in spec}
            items.append({**item, "target_kind": _kind(spec)})
        manifest = {"id": key, "version": version, "actions": items}
        if len(json.dumps(manifest, indent=2)) < 65536:
            drafts.append(manifest)
    return drafts if len(drafts) + len(declared) <= 32 else []


def _compare(project, args, declarations, report):
    client = Client(args.player)
    if client.role != "player":
        raise RelayError("forbidden", "Use a player ticket for describe.")
    try:
        description = client.call("describe")
    except RelayError as exc:
        code = exc.code if exc.code in ("no_game", "busy", "timeout", "disconnected") else "unavailable"
        raise RelayError(code, "Check the player ticket and running game.") from None
    specs = description.get("actions")
    if not isinstance(specs, list) or not all(
        isinstance(s, dict) and "permission" in s and "name" in s for s in specs
    ):
        raise RelayError("invalid_contract")
    legal = actions(description)
    extensions = report["extensions"]
    expected = {a["name"] for m in declarations for a in m["actions"]}
    extensions["undeclared"] = sorted(legal.keys() - expected)
    report.update(
        status="contracts",
        advice="Confirm the ticket belongs to this project. A match does not prove gameplay.",
    )
    try:
        verify_extensions(declarations, description)
        extensions["live"] = "compatible" if declarations else "undeclared"
    except RelayError as exc:
        if exc.code != "extension_mismatch":
            raise
        extensions.update(live="mismatch", differences=_mismatches(declarations, legal))
        report.update(status="blocked", reason=exc.code, advice=exc.message)
    if args.draft:
        report["review_required"] = True
        report["review"] = (
            "Verify the game and mechanic versions. Save only reviewed objects as new files in .playrelay/extensions/."
        )
        report["drafts"] = [] if report["status"] == "blocked" else _drafts(legal, extensions["declared"])
    if read_extensions(project) != declarations:
        raise RelayError("extension_changed", "Declarations changed. Retry the comparison.")


def run(args):
    project = detect(args.project)
    try:
        declarations = read_extensions(project)
        report = {"extensions": {"declared": [m["id"] for m in declarations], "live": "not_checked"}}
        if args.player:
            _compare(project, args, declarations, report)
        elif args.draft:
            raise RelayError("invalid_arguments", "--draft requires --player.")
        else:
            report.update(_plan(project, args.project))
    except RelayError as exc:
        report = {"status": "blocked", "reason": exc.code, "advice": exc.message, "options": []}
    print(json.dumps({"engine": project.engine, "framework": RELEASE, "dry_run": True, **report}, indent=2))
    return int(report["status"] in ("diverged", "blocked"))
