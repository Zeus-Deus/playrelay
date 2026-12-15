import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GARDEN = ROOT / "examples/SignalGarden/Source/SignalGarden/Garden"


class GardenTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("c++"), "requires a C++17 compiler")
    def test_native_rules(self):
        self.assertTrue((GARDEN / "Garden.h").is_file(), "missing game module")
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "garden"
            subprocess.run(
                [
                    "c++",
                    "-std=c++17",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-pedantic",
                    "-I",
                    GARDEN,
                    GARDEN / "Garden.cpp",
                    ROOT / "tests/garden/GardenTest.cpp",
                    "-o",
                    binary,
                ],
                timeout=60,
                check=True,
            )
            result = subprocess.run([binary], timeout=15, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
