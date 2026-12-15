import importlib.util
import unittest


class Regression(unittest.TestCase):
    def test_extract_latest_failure_without_replaying_untrusted_operations(self):
        self.assertIsNotNone(
            importlib.util.find_spec("integration.regression"), "No fresh-process verifier"
        )
        from integration.regression import scenario

        case = {
            "target": "aurora",
            "trials": [{"arrival": 88, "outcome": "out_of_range"}],
            "steps": [
                {"action": "approach", "target": "aurora", "ticks": 400},
                {"action": "interact", "target": "aurora", "ticks": 1},
            ],
            "correction": [{"key": "arrival", "value": 84}],
        }
        self.assertEqual(scenario(case), (case["steps"], 88, 84))
        for invalid in [
            {"correction": [{"key": "other", "value": 84}]},
            {"correction": [{"key": "arrival", "value": 88}]},
            {"trials": []},
            {"trials": [{"arrival": True, "outcome": "out_of_range"}]},
            {"steps": [{"action": "restart", "ticks": 2}]},
            {"steps": [*case["steps"], {"action": "menu", "ticks": 1}]},
        ]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                scenario({**case, **invalid})
