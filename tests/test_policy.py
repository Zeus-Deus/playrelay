import importlib.util
import unittest


class Policy(unittest.TestCase):
    def test_human_and_existing_goals_take_precedence(self):
        self.assertIsNotNone(
            importlib.util.find_spec("integration.policy"), "No autonomous scenario driver"
        )
        from integration.policy import decide

        game = {
            "driver": "agent",
            "goal": "",
            "ui": {"menu": False},
            "entities": [
                {"id": "gate", "kind": "gate", "in_range": True},
                {"id": "west", "kind": "beacon", "in_range": False, "active": False},
            ],
        }
        self.assertIsNone(decide({**game, "driver": "human"}))
        self.assertIsNone(decide({**game, "goal": "gate"}))
        self.assertEqual(decide(game), {"action": "approach", "target": "west"})
        game["entities"][1]["in_range"] = True
        self.assertEqual(decide(game), {"action": "interact", "target": "west"})
        game["entities"][1]["active"] = True
        self.assertEqual(decide(game), {"action": "interact", "target": "gate"})
        game["ui"]["menu"] = True
        self.assertEqual(decide(game), {"action": "menu"})
