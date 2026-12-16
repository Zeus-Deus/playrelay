"""Release catalogs belong to the launcher. Project files never choose destinations or commands."""

import hashlib
import json
from pathlib import Path

from playrelay.projects.engines import assets, document
from playrelay.projects.files import _checked
from playrelay.version import RELEASE
from playrelay.wire import RelayError
from protocol.operations import VERSION

BINDING = Path(".playrelay/runner/src/binding.rs")
RUNNER = Path(".playrelay/runner/Cargo.toml")
RELEASES = document(Path(__file__).with_name("releases.json").read_bytes())
MAX_FILE = 2 * 1024 * 1024


def encoded(data):
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()


def manifest(project, release):
    if not isinstance(release, str) or project.engine not in RELEASES.get(release, {}):
        raise RelayError(
            "unsupported_release", "Unknown adapter release. Update the launcher's PlayRelay installation."
        )
    if RELEASES[release]["protocol"] != VERSION:
        raise RelayError("incompatible_version")
    return RELEASES[release][project.engine]


def record(project, mode, release, policy, adopted_from=None):
    if mode not in ("auto", "adopted") or policy not in ("follow", "pinned"):
        raise RelayError("conflict")
    if mode == "adopted":
        manifest(project, adopted_from)
    return {
        "version": 2,
        **({"adopted_from": adopted_from} if mode == "adopted" else {}),
        "engine": project.engine,
        "descriptor": project.file.name,
        "mode": mode,
        "example": None,
        "protocol": VERSION,
        "release": release,
        "policy": policy,
        "files": manifest(project, release),
    }


def validate(project, config):
    if (
        type(config.get("version")) is not int
        or config["version"] != 2
        or type(config.get("protocol")) is not int
    ):
        raise RelayError("conflict")
    if config["protocol"] != VERSION:
        raise RelayError("incompatible_version")
    if config != record(
        project, config.get("mode"), config.get("release"), config.get("policy"), config.get("adopted_from")
    ):
        raise RelayError("conflict", "Invalid project lock. Only framework-owned paths are supported.")


def digest(project, name, data):
    if name == RUNNER:
        # Only the game's package name varies in this release template.
        package = f'game = {{ package = "{project.package}",'.encode()
        if data.count(package) != 1:
            raise RelayError("modified", "Review the runner package binding.")
        data = data.replace(package, b'game = { package = "__GAME_PACKAGE__",')
    return hashlib.sha256(data).hexdigest()


def verify(project, release, files):
    if {str(name): digest(project, name, data) for name, data in files.items()} != manifest(
        project, release
    ):
        raise RelayError(
            "modified",
            "Adapter files differ from their release. Preserve local changes and merge manually.",
        )


def installed(project):
    files = assets(project)
    files.pop(BINDING, None)
    verify(project, RELEASE, files)
    return files


def read_file(project, name):
    path = _checked(project.root, name)
    if not path.exists():
        return None
    if path.stat().st_size > MAX_FILE:
        raise RelayError("modified", f"Oversized managed file: {name}")
    return path.read_bytes()


def identify(project, config):
    if project.engine == "bevy" and not _checked(project.root, BINDING).is_file():
        raise RelayError("modified", "Missing game binding.")
    versions = (
        [config["release"]]
        if config.get("version") == 2
        else [release for release, engines in reversed(RELEASES.items()) if project.engine in engines]
    )
    for release in versions:
        files = {}
        for path, expected in manifest(project, release).items():
            name = Path(path)
            data = read_file(project, name)
            if data is None or digest(project, name, data) != expected:
                break
            files[name] = data
        else:
            # Never mistake a mixed tree for a pristine release with fewer files.
            for other in RELEASES.values():
                for extra in other.get(project.engine, {}).keys() - manifest(project, release).keys():
                    if _checked(project.root, Path(extra)).exists():
                        raise RelayError("conflict", f"Unexpected managed path: {extra}")
            return release, files
    raise RelayError(
        "modified", "Managed adapter changed or incomplete. Keep local edits; review before migration."
    )
