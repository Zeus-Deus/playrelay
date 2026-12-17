"""Optional, data-only expectations for player mechanics registered by the game."""

import re

from playrelay.projects.engines import Project, document
from playrelay.projects.files import META, _checked
from playrelay.wire import RelayError


def _name(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", value)


def _action(action):
    if (
        not isinstance(action, dict)
        or action.keys() - {"name", "target_kind", "completion", "choices"}
        or not _name(action.get("name"))
        or action.get("target_kind") not in ("none", "entity", "route", "choice")
        or ("completion" in action and not _name(action["completion"]))
    ):
        return False
    if action["target_kind"] != "choice":
        return "choices" not in action
    choices = action.get("choices")
    return (
        isinstance(choices, list)
        and 1 <= len(choices) <= 32
        and all(map(_name, choices))
        and len(set(choices)) == len(choices)
    )


def read_extensions(project: Project) -> list[dict]:
    directory = META.parent / "extensions"
    _checked(project.root, META)
    folder = project.root / directory
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise RelayError("conflict", "Expected a local extensions directory.")
    if not folder.exists():
        return []
    manifests = {}
    names = set()
    for path in folder.iterdir():
        if len(manifests) >= 32 or path.suffix != ".json":
            raise RelayError("invalid_extension", "Expected at most 32 JSON manifests.")
        source = _checked(project.root, directory / path.name)
        with source.open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise RelayError("invalid_extension", "Manifest exceeds 64 KiB.")
        try:
            manifest = document(raw)
        except RelayError as exc:
            raise RelayError("invalid_extension", exc.message) from None
        if manifest.keys() != {"id", "version", "actions"}:
            raise RelayError("invalid_extension", "Expected only id, version and actions.")
        key, version, actions = manifest["id"], manifest["version"], manifest["actions"]
        if not _name(key) or key in manifests or type(version) is not int or not 1 <= version < 2**31:
            raise RelayError(
                "invalid_extension", "Expected a unique mechanic ID and positive int32 version."
            )
        if not isinstance(actions, list) or not 1 <= len(actions) <= 64:
            raise RelayError("invalid_extension", "Expected 1–64 actions per mechanic.")
        for action in actions:
            if not _action(action) or action["name"] in names:
                raise RelayError("invalid_extension", "Invalid or duplicate player action.")
            names.add(action["name"])
        manifests[key] = manifest
    return [manifests[key] for key in sorted(manifests)]
