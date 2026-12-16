"""Check a freshly built Python sdist and wheel before distribution."""

import argparse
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
                "integration/seat.py",
                "plugin.json",
                "mcp.json",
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
    with zipfile.ZipFile(wheel) as package:
        files = set(package.namelist())
        expected = {f"playrelay/viewer/station.{ext}" for ext in ("html", "js", "css")}
        expected.add("playrelay/compose.yaml")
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
