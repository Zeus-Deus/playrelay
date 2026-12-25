"""Check a freshly built Python sdist and wheel before distribution."""

import argparse
import json
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

from integration.seat import require


def verify(dist):
    (source,) = dist.glob("*.tar.gz")
    (wheel,) = dist.glob("*.whl")
    with tarfile.open(source) as archive:
        names = set()
        for entry in archive:
            path = PurePosixPath(entry.name)
            require(not path.is_absolute() and ".." not in path.parts, "invalid path")
            require(entry.isfile() or entry.isdir(), "unexpected archive member")
            require(
                entry.uid == entry.gid == 0 and entry.uname in ("", "root") and entry.gname in ("", "root"),
                "archive includes build user or group",
            )
            names.add("/".join(path.parts[1:]))
        require(
            {
                "integration/continuity.py",
                "integration/web.py",
                "examples/three/package-lock.json",
                "adapters/web/test.mjs",
                "integration/team.py",
                "integration/pursuit.py",
                "integration/station.py",
                "integration/diagnostics_live.py",
                "tests/fixtures/unreal/extension.py",
                "docs/extensions.md",
                "integration/upgrade.py",
                "__main__.py",
                "playrelay/projects/releases.json",
                "integration/lookahead.py",
                "docs/continuous-play.md",
                "tests/test_director.py",
                "integration/seat.py",
                "plugin.json",
                "mcp.json",
                "skills/game-footage/SKILL.md",
                "skills/let-the-user-play/SKILL.md",
                "docs/play.md",
                "playrelay/compose.yaml",
                "tests/garden/GardenTest.cpp",
                "adapters/unreal/PlayRelay/PlayRelay.uplugin",
                "adapters/godot/project.godot",
                "adapters/bevy/Cargo.toml",
                "examples/browser/browser.cpp",
                "examples/SignalGarden/SignalGarden.uproject",
            }
            <= names,
            "incomplete source archive",
        )
        version = json.load(archive.extractfile(f"{source.name.removesuffix('.tar.gz')}/plugin.json"))[
            "version"
        ]
    with zipfile.ZipFile(wheel) as package:
        require(wheel.name.startswith(f"playrelay-{version}-"), "Hermes and Python versions disagree")
        files = set(package.namelist())
        expected = {f"playrelay/viewer/station.{ext}" for ext in ("html", "js", "css")}
        expected.add("playrelay/compose.yaml")
        expected.add("playrelay/projects/releases.json")
        expected.update(
            {
                "playrelay/projects/extensions.py",
                "playrelay/projects/migration.py",
                "playrelay/gpu.py",
                "playrelay/record.py",
                "playrelay/play.py",
                "playrelay/opener.py",
                "playrelay/web.py",
                "playrelay/tailnet.py",
                "playrelay/child.py",
                "playrelay/_assets/web/package.json",
                "playrelay/_assets/web/relay.mjs",
                "playrelay/_assets/web/relay.d.mts",
                "playrelay/contracts.py",
                "playrelay/diagnostics.py",
                "playrelay/host.py",
            }
        )
        expected.update({"playrelay/director.py", "playrelay/sessions.py", "playrelay/scenarios.py"})
        prefixes = ("unreal/PlayRelay/Source/", "bevy/runner/src/", "bevy/src/", "godot/addons/playrelay/")
        sources = {"unreal/PlayRelay/PlayRelay.uplugin", "bevy/Cargo.toml", "bevy/runner/Cargo.toml"}
        sources.update(
            name.removeprefix("adapters/")
            for name in names
            if name.startswith("adapters/")
            and name.removeprefix("adapters/").startswith(prefixes)
            and name.endswith((".cs", ".cpp", ".h", ".gd", ".rs"))
        )
        expected.update("playrelay/_assets/" + name for name in sources)
        require("playrelay/_assets/godot/addons/playrelay/bridge.gd" in files, "missing Godot autoload")
        require(expected <= files, "missing runtime assets")
        for name in files:
            path = PurePosixPath(name)
            require(not path.is_absolute() and ".." not in path.parts, "invalid wheel path")
            if path.parts[0].endswith(".dist-info") or name in expected:
                continue
            require(
                path.parts[0] in ("protocol", "playrelay") and path.suffix == ".py", "unexpected wheel file"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    verify(parser.parse_args().dist)
