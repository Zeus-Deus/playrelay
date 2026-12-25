import json
import socket
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from playrelay.projects import detect, unreal_cache
from playrelay.projects.launch import plan

SERVER = """#!{python}
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

class Ready(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/health/ready" else 404)
        self.end_headers()
    def log_message(self, *_): pass

args = sys.argv[1:]
Path(__file__).with_name("started").write_text("\\n".join(args))
HTTPServer(("127.0.0.1", int(args[args.index("--port") + 1])), Ready).handle_request()
"""


class UnrealCacheTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.install = self.home / ".config/Epic/UnrealEngine/Common/Zen/Install"
        for target, value in (("Path.home", self.home), ("_has_ipv6", False)):
            patcher = patch(f"playrelay.projects.unreal_cache.{target}", return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def installed(self, program=SERVER, encoding="utf-8", **extra):
        with socket.create_server(("127.0.0.1", 0)) as probe:
            port = probe.getsockname()[1]
        self.install.mkdir(parents=True)
        server = self.install / "zenserver"
        server.write_text(program.format(python=sys.executable))
        server.chmod(0o700)
        context = {
            "Executable": str(server),
            "CommandlineArguments": f'--port {port} --data-dir "{self.home}/My Data" --quiet',
            **extra,
        }
        (self.install / "zenserver.runcontext").write_text(json.dumps(context), encoding)
        return port

    def test_a_computer_with_ipv6_is_left_alone(self):
        self.installed()
        with patch("playrelay.projects.unreal_cache._has_ipv6", return_value=True):
            self.assertEqual(unreal_cache.flags(1), [])
        self.assertFalse((self.install / "started").exists())

    def test_without_ipv6_the_game_shares_the_same_cache_over_ipv4(self):
        port = self.installed(LimitProcessLifetime=True)
        self.assertEqual(unreal_cache.flags(4321), [f"-NoZenAutoLaunch=127.0.0.1:{port}"])
        started = (self.install / "started").read_text().splitlines()
        self.assertIn(f"{self.home}/My Data", started)
        self.assertEqual(started[-2:], ["--owner-pid", "4321"])

    def test_a_server_without_owners_does_not_get_one(self):
        # Unreal writes UTF-16 when a path needs it.
        port = self.installed(encoding="utf-16", LimitProcessLifetime=False)
        self.assertEqual(unreal_cache.flags(4321), [f"-NoZenAutoLaunch=127.0.0.1:{port}"])
        self.assertNotIn("--owner-pid", (self.install / "started").read_text())

    def test_a_queued_job_passes_the_switches_on_to_unreal(self):
        with patch("playrelay.projects.unreal_cache.flags", return_value=["-One", "-Two"]):
            with patch.dict("os.environ", UE_CmdLineArgs="-Mine"):
                self.assertEqual(unreal_cache.environment(1), {"UE_CmdLineArgs": "-Mine -One -Two"})
        with patch("playrelay.projects.unreal_cache.flags", return_value=[]):
            self.assertEqual(unreal_cache.environment(1), {})

    def test_another_cache_setup_can_be_kept(self):
        with patch.dict("os.environ", PLAYRELAY_UNREAL_CACHE="unchanged"):
            self.assertEqual(unreal_cache.flags(1), [])

    def test_a_missing_or_broken_cache_never_stops_the_game(self):
        memory = ["-DDC-ForceMemoryCache"]
        self.assertEqual(unreal_cache.flags(1), memory)
        self.installed(program="#!{python}\nraise SystemExit(1)\n")
        self.assertEqual(unreal_cache.flags(1, patience=0.5), memory)
        context = self.install / "zenserver.runcontext"
        for broken in ("", "[]", '{"CommandlineArguments": 3}', '{"CommandlineArguments": "--port x"}'):
            context.write_text(broken)
            with self.subTest(context=broken):
                self.assertEqual(unreal_cache.flags(1, patience=0.5), memory)

    def test_only_unreal_asks_and_only_when_the_game_starts(self):
        project = self.home / "Flight.uproject"
        project.write_text('{"FileVersion":3}')
        options = Namespace(runtime=self.home, no_build=True, render=False, window=False)
        with patch("playrelay.projects.launch._executable", side_effect=lambda path: path):
            recipe = plan(detect(project), {"mode": "auto"}, options, "adapter.json")
        self.assertNotIn("-DDC-ForceMemoryCache", recipe.game)
        self.assertEqual(recipe.command(1), [*recipe.game, "-DDC-ForceMemoryCache"])


if __name__ == "__main__":
    unittest.main()
