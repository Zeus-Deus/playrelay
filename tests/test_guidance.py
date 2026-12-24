"""A refusal says which field to fix. Status says what to do next."""

import argparse
import os
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playrelay import gpu
from playrelay.client import Client, RelayError
from playrelay.managed import LIFECYCLE, ManagedPlayer
from protocol import operations as ops


class Refusals(unittest.TestCase):
    def test_names_the_field_and_the_rule(self):
        step = {"action": "approach", "target": "gate"}
        for op, args, expected in [
            ("events", {"after": 11, "limit": 40}, ("limit", "after")),
            ("plan", {"lease": "a", "steps": [step, {**step, "until": "arrived"}]}, ("steps[1]", "until")),
            ("plan", {"lease": "a", "steps": [{"action": "approach"}]}, ("steps[0]", "target")),
            ("plan", {"lease": "a", "steps": [step] * 33}, ("steps", "32")),
            ("plan", {"lease": "a", "steps": [step], "timeout_ms": 90000}, ("timeout_ms", "60000")),
            ("plan", {"lease": "a", "steps": [step], "append": "b"}, ("append", "offset")),
            ("explore", {"lease": "a", "limit": 1, "route_action": "sail"}, ("route_limit",)),
            ("act", {"action": "use"}, ("lease",)),
            ("act", {"action": 3, "lease": "a"}, ("action",)),
            ("wait", {"after": True}, ("after", "integer")),
            ("discover", {"detail": "all"}, ("detail", "spatial")),
        ]:
            with self.subTest(op=op, args=args):
                self.assertEqual(ops.denial("player", op, args), "invalid_arguments")
                message = ops.explain(op, args)
                for word in expected:
                    self.assertIn(word, message)

    def test_valid_calls_have_nothing_to_explain_and_values_are_not_echoed(self):
        self.assertEqual(ops.explain("events", {"after": 1}), "")
        for args in ({"after": "private value"}, {"after": 1, "private value\n": 1}):
            self.assertNotIn("private value", ops.explain("events", args))
        self.assertLess(len(ops.explain("events", {"after": 1, "x" * 64: 1})), 300)

    def test_client_refusal_carries_the_explanation(self):
        with TemporaryDirectory() as tmp:
            ticket = Path(tmp) / "player.json"
            ticket.write_text('{"v":1,"role":"player","port":1,"token":"%s"}' % ("0" * 64))
            with self.assertRaises(RelayError) as error:
                Client(ticket).call("events", after=1, limit=4)
        self.assertIn("limit", error.exception.message)

    def test_plan_description_does_not_invite_the_rejected_shape(self):
        self.assertIn("Never add until to approach", ops.tools_for("player")["plan"]["description"])


class NextStep(unittest.TestCase):
    def test_status_leads_from_idle_to_a_played_game(self):
        with TemporaryDirectory() as home, patch.dict(os.environ, HOME=home):
            owner = ManagedPlayer()
            self.addCleanup(owner.close)
            idle = owner.call("status")
            self.assertIn("relay_start", idle["next"])
            self.assertRegex(idle["build"], "^[0-9a-f]{12}$")
            started = owner.call("start")
            self.assertIn("--ticket", started["next"])
            self.assertNotIn("idle_s", started)
            owner.close()

    def test_play_testing_is_the_first_thing_a_tool_list_says(self):
        for op in ("status", "start"):
            self.assertRegex(LIFECYCLE[op]["description"][:60], "(?i)play-test")

    def test_project_instructions_define_when_and_what_counts(self):
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text()
        section = re.search(r"```md\n## PlayRelay\n(.*?)```", readme, re.S)[1]
        for phrase in (
            "before you report it as working",
            "as a player",
            "don't replace playing",
            "Never stop, wait or ask the user",
        ):
            self.assertIn(phrase, " ".join(section.split()))


class Build(unittest.TestCase):
    def test_unreadable_source_cannot_stop_the_host(self):
        from playrelay import managed

        with patch.object(Path, "read_bytes", side_effect=PermissionError):
            self.assertEqual(managed._build(), "unknown")


class Memory(unittest.TestCase):
    def setUp(self):
        # Another program using this computer's RAM must not change these cases.
        ram = patch("playrelay.gpu._ram", return_value=(64000, 64000))
        ram.start()
        self.addCleanup(ram.stop)

    def options(self, *argv, prefix="gpu-"):
        parser = argparse.ArgumentParser()
        gpu.options(parser, prefix)
        return parser.parse_args(argv)

    def admit(self, reading, *argv, prefix="gpu-"):
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, PLAYRELAY_GPU_DIR=tmp),
            patch.object(gpu, "_memory", side_effect=[reading]) as probe,
        ):
            with gpu.reserve(self.options(f"--{prefix}wait", "0", *argv, prefix=prefix)):
                return probe.call_count

    @unittest.skipUnless(gpu.sys.platform == "linux", "Linux render admission")
    def test_rendered_launch_checks_memory_without_being_asked(self):
        self.assertEqual(self.admit((9000, 16000)), 1)
        with self.assertRaises(RelayError) as error:
            self.admit((1500, 16000))
        self.assertEqual(error.exception.details["reason"], "memory")
        self.assertIn("--gpu-min-free-mib", error.exception.message)

    @unittest.skipUnless(gpu.sys.platform == "linux", "Linux render admission")
    def test_launch_still_starting_is_reported_as_that_not_as_missing_memory(self):
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, PLAYRELAY_GPU_DIR=tmp),
            patch.object(gpu, "_memory", return_value=(7900, 8188)),
        ):
            options = self.options("--gpu-wait", "0")
            with gpu.reserve(options), self.assertRaises(RelayError) as error:
                with gpu.reserve(options):
                    self.fail("admitted beside a launch that has not allocated yet")
        self.assertEqual(error.exception.details["reason"], "settling")
        self.assertIn("still starting", error.exception.message)

    @unittest.skipUnless(gpu.sys.platform == "linux", "Linux render admission")
    def test_automatic_check_yields_to_small_unknown_and_opted_out_hosts(self):
        self.assertEqual(self.admit((2100, 4000)), 1)
        self.assertEqual(self.admit(None), 1)
        self.assertEqual(self.admit((0, 16000), "--gpu-min-free-mib", "0"), 0)
        self.assertEqual(self.admit((0, 16000), prefix=""), 0)
        with self.assertRaises(RelayError) as error:
            self.admit(None, "--gpu-min-free-mib", "100")
        self.assertEqual(error.exception.code, "gpu_unknown")
