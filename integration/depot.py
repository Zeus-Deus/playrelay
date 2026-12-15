"""Prepare an offline SteamPipe preview of a trusted Signal Garden Linux Shipping archive."""

import argparse
import hashlib
import mmap
import os
import shutil
from pathlib import Path, PurePosixPath

BINARY = "SignalGarden/Binaries/Linux/SignalGarden-Linux-Shipping"
ORT = "Engine/Plugins/NNE/NNERuntimeORT/Binaries/ThirdParty/Onnxruntime/Linux"
FILES = (
    BINARY,
    "SignalGarden.sh",
    "NOTICES.txt",
    "Engine/Config/StagedBuild_SignalGarden.ini",
    "Engine/Content/Renderer/TessellationTable.bin",
    "Engine/Binaries/ThirdParty/MsQuic/v220/linux/libmsquic.so",
    "Engine/Binaries/ThirdParty/MsQuic/v220/linux/libmsquic.so.2",
    "Engine/Binaries/ThirdParty/Vulkan/Linux/libvulkan.so",
    f"{ORT}/libonnxruntime.so",
    f"{ORT}/libonnxruntime.so.1.24",
    "SignalGarden/Content/Paks/SignalGarden-Linux.pak",
    "SignalGarden/Content/Paks/SignalGarden-Linux.ucas",
    "SignalGarden/Content/Paks/SignalGarden-Linux.utoc",
    "SignalGarden/Content/Paks/global.ucas",
    "SignalGarden/Content/Paks/global.utoc",
)
EXCLUDED = {"Manifest_UFSFiles_Linux.txt", "Manifest_NonUFSFiles_Linux.txt"}


def check(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Expected the Linux archive directory")
    actual = set()
    for path in root.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("Links and special files are not allowed")
        if path.is_file():
            actual.add(path.relative_to(root).as_posix())
    if actual - EXCLUDED != set(FILES):
        raise ValueError("Unreviewed or missing files; inspect the archive and its packaging rules")
    binary = root / BINARY
    with binary.open("rb") as file:
        if file.read(4) != b"\x7fELF" or not os.access(binary, os.X_OK):
            raise ValueError("Not an executable ELF")
        with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
            for marker in ("PlayRelay", "RelayCourse", "ModelContextProtocol"):
                for encoding in ("ascii", "utf-16le", "utf-32le"):
                    if data.find(marker.encode(encoding)) >= 0:
                        raise ValueError("Development marker in executable")


def prepare(root, out, app, depot):
    if not all(type(value) is int and 0 < value < 2**32 for value in (app, depot)):
        raise ValueError("Expected positive 32-bit AppID and DepotID")
    check(root)
    out.mkdir(mode=0o700, exist_ok=False)
    content = out / "content"
    (out / "output").mkdir()
    mappings = []
    hashes = []
    for name in FILES:
        target = content / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(root / name, target)
        digest = hashlib.sha256()
        with target.open("rb") as file:
            for block in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(block)
        hashes.append(f"{digest.hexdigest()}  content/{name}")
        mappings.append(
            f'      "FileMapping" {{ "LocalPath" "{name}" "DepotPath" "{PurePosixPath(name).parent}" }}'
        )
    check(content)
    (out / "SHA256SUMS").write_text("\n".join(hashes) + "\n")
    script = f'''"AppBuild"
{{
  "AppID" "{app}"
  "Desc" "Signal Garden Linux Shipping preview"
  "Preview" "1"
  "ContentRoot" "content"
  "BuildOutput" "output"
  "Depots"
  {{
    "{depot}"
    {{
{chr(10).join(mappings)}
    }}
  }}
}}
'''
    (out / "app.vdf").write_text(script)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--app", type=int, required=True)
    parser.add_argument("--depot", type=int, required=True)
    args = parser.parse_args()
    prepare(args.archive, args.out, args.app, args.depot)
