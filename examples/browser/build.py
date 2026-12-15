"""Compile Garden.cpp to WebAssembly and embed the entire game in one HTML file."""

import argparse
import base64
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parent / "SignalGarden" / "Source" / "SignalGarden"


def build(output):
    with tempfile.TemporaryDirectory() as tmp:
        wasm = Path(tmp) / "garden.wasm"
        subprocess.run(
            [
                "clang++",
                "--target=wasm32",
                "-nostdlib",
                "-ffreestanding",
                "-std=c++17",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-Wl,--no-entry,--strip-all",
                "-I",
                CORE,
                CORE / "Garden/Garden.cpp",
                HERE / "browser.cpp",
                "-o",
                wasm,
            ],
            check=True,
        )
        module = base64.b64encode(wasm.read_bytes()).decode("ascii")

    page = (HERE / "index.html").read_text(encoding="utf-8")
    for name in ("style.css", "art.js", "courtyard.js", "sprites.js", "game.js"):
        page = page.replace("{{" + name + "}}", (HERE / name).read_text(encoding="utf-8"))
    output.write_text(page.replace("{{wasm}}", module), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="destination HTML file")
    build(parser.parse_args().output)
