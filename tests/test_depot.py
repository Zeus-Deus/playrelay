import tempfile
import unittest
from pathlib import Path

import integration


class Depot(unittest.TestCase):
    def setUp(self):
        self.assertTrue((Path(integration.__file__).parent / "depot.py").is_file(), "no depot boundary")
        from integration import depot

        self.depot = depot
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name) / "Linux"
        self.out = self.root.parent / "bundle"
        for entry in depot.FILES:
            path = self.root / entry
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"sample")
        self.binary = self.root / depot.BINARY
        self.binary.write_bytes(b"\x7fELFsample")
        self.binary.chmod(0o755)

    def test_only_reviewed_shipping_paths_and_preview_mode(self):
        (self.root / "Manifest_UFSFiles_Linux.txt").write_text("private")
        self.depot.prepare(self.root, self.out, 1000, 1001)
        script = (self.out / "app.vdf").read_text()
        self.assertIn('"Preview" "1"', script)
        self.assertNotIn("SetLive", script)
        self.assertNotIn("*", script)
        self.assertNotIn(str(self.root), script)
        self.assertNotIn("Manifest_", script)
        for entry in self.depot.FILES:
            self.assertIn(f'"LocalPath" "{entry}"', script)
            self.assertEqual((self.out / "content" / entry).read_bytes(), (self.root / entry).read_bytes())
        with self.assertRaises(FileExistsError):
            self.depot.prepare(self.root, self.out, 1000, 1001)

    def test_unreviewed_content_links_and_runtime_debug_code_fail_closed(self):
        for name in ("adapter.json", "game.log", "SignalGarden/Content/Paks/surprise.pak"):
            path = self.root / name
            path.write_bytes(b"extra")
            with self.assertRaises(ValueError):
                self.depot.prepare(self.root, self.out, 1000, 1001)
            path.unlink()
        for marker in (b"PlayRelay", "ModelContextProtocol".encode("utf-16le"), b"RelayCourse"):
            self.binary.write_bytes(b"\x7fELF" + marker)
            with self.assertRaises(ValueError):
                self.depot.prepare(self.root, self.out, 1000, 1001)
        self.binary.unlink()
        self.binary.symlink_to(self.root / "NOTICES.txt")
        with self.assertRaises(ValueError):
            self.depot.prepare(self.root, self.out, 1000, 1001)
        self.assertFalse(self.out.exists())

    def test_ids_are_positive_integers_not_script_fragments(self):
        for value in (0, -1, True, 2**32, '42"'):
            with self.assertRaises(ValueError):
                self.depot.prepare(self.root, self.out, value, 1001)
            self.assertFalse(self.out.exists())
