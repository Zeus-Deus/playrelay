import importlib.util
import unittest


class Operations(unittest.TestCase):
    def test_player_discovers_only_semantic_seat_tools(self):
        self.assertIsNotNone(importlib.util.find_spec("protocol.operations"), "No catalog for clients")
        from protocol.operations import tools_for

        reads = {"describe", "observe", "events", "wait"}
        self.assertEqual(
            set(tools_for("player")),
            reads
            | {"act", "cancel", "plan", "progress", "explore", "discover", "pursue", "steer", "frame"},
        )
        self.assertEqual(set(tools_for("spectator")), reads | {"frame", "audio", "presence"})
        self.assertEqual(tools_for("unknown"), {})
        self.assertTrue(all(tool["readOnly"] for tool in tools_for("inspector").values()))
        self.assertNotIn("act", tools_for("developer"))
        self.assertNotIn("takeover", tools_for("developer"))
        self.assertIn("branch", tools_for("developer"))
        self.assertIn("input", tools_for("human"))

    def test_published_schemas_cannot_alter_the_authority(self):
        from protocol.operations import tools_for

        tools_for("player")["act"]["inputSchema"]["required"].clear()
        self.assertIn("lease", tools_for("player")["act"]["inputSchema"]["required"])

    def test_validate_at_every_boundary_not_only_when_listing_tools(self):
        from protocol import operations as ops

        self.assertTrue(hasattr(ops, "denial"), "No enforcement for raw calls")
        self.assertIsNone(
            ops.denial("player", "act", {"action": "approach", "target": "gate", "lease": "a"})
        )
        self.assertEqual(ops.denial("spectator", "act", {}), "forbidden")
        self.assertEqual(ops.denial("player", "inspect", {}), "forbidden")
        for role, name, args in [
            ("player", "observe", {"role": "developer"}),
            ("player", "act", {"action": "menu"}),
            ("player", "act", {"action": "menu\n", "lease": "a"}),
            ("player", "act", {"action": "mēnu", "lease": "a"}),
            ("human", "input", {"keys": ["up", "up"], "lease": "human"}),
            ("human", "input", {"keys": ["teleport"], "lease": "human"}),
            ("developer", "branch", {"name": "a", "steps": [{"action": "foo", "ticks": -1}]}),
            ("player", "wait", {"after": False}),
            ("player", "wait", {"after": 1.0}),
            ("player", "wait", {"after": 0, "timeout_ms": 30001}),
            ("player", "events", {"after": 2**53}),
        ]:
            with self.subTest(op=name, args=args):
                self.assertEqual(ops.denial(role, name, args), "invalid_arguments")
