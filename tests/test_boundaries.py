import ast
import unittest
from pathlib import Path

PROTOCOL = Path(__file__).resolve().parents[1] / "protocol"
MODEL_IMPORTS = {"__future__", "dataclasses", "enum", "typing"}


class ProtocolBoundary(unittest.TestCase):
    def test_models_do_not_depend_on_engines_transports_or_clocks(self):
        sources = sorted(PROTOCOL.rglob("*.py"))
        self.assertTrue(sources, "Expected an executable model under protocol/")
        for path in sources:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    modules = ["." * node.level + (node.module or "")]
                else:
                    continue
                for module in modules:
                    with self.subTest(file=path.name, line=node.lineno, module=module):
                        self.assertIn(
                            module,
                            MODEL_IMPORTS,
                            "Pass observations and ticks as data. Keep engine calls, "
                            "transport and timekeeping outside the protocol model.",
                        )
