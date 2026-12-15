import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from integration import host


class Isolation(unittest.TestCase):
    def test_headless_workers_use_distinct_save_locations(self):
        with tempfile.TemporaryDirectory() as root:
            for i in range(2):
                out = Path(root) / str(i)
                args = SimpleNamespace(engine=Path(root), out=out, course=False, render=False, window=False)
                argv = host.launch_command(args)
                self.assertIn("-nullrhi", argv)
                self.assertIn(f"-UserDir={out.resolve() / 'user'}", argv)
