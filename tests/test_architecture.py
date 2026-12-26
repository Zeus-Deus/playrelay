"""Executable dependency direction and ingress constraints."""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOW = {
    "__init__": set(),
    "wire": {"protocol"},
    "broker": {"protocol", "wire", "director", "media", "version"},
    "version": set(),
    "gpu": {"wire"},
    "child": set(),
    "tailnet": {"wire", "child"},
    "media": {"protocol", "wire"},
    "scenarios": {"client", "protocol"},
    "sessions": {"client", "wire", "viewer", "protocol", "gpu"},
    "contracts": {"protocol", "wire"},
    "director": {"protocol", "wire", "contracts"},
    "client": {"protocol", "wire"},
    "record": {"wire"},
    "opener": set(),
    "play": {"wire", "opener"},
    "viewer": {"protocol", "client", "viewer", "tailnet"},
    "managed": {"client", "protocol", "record", "sessions", "version", "viewer", "wire"},
    "web": {"protocol", "wire"},
    "seats": {"client", "managed", "protocol", "gpu"},
    "mcp_server": {"seats", "protocol", "client", "managed", "version"},
    "host": {"client", "version", "managed", "protocol", "viewer"},
    "diagnostics": {"client", "wire", "protocol"},
    "projects": {
        "gpu",
        "sessions",
        "child",
        "projects",
        "client",
        "managed",
        "wire",
        "version",
        "protocol",
        "contracts",
        "diagnostics",
    },
    "__main__": {
        "record",
        "play",
        "seats",
        "web",
        "tailnet",
        "gpu",
        "diagnostics",
        "host",
        "version",
        "protocol",
        "client",
        "broker",
        "mcp_server",
        "viewer",
        "managed",
        "projects",
        "sessions",
        "scenarios",
    },
}


def dependencies(source):
    for node in ast.walk(ast.parse(source)):
        names = []
        if isinstance(node, ast.Import):
            names = [name.name for name in node.names]
        if isinstance(node, ast.ImportFrom):
            if node.level:
                yield "relative"
            elif node.module == "playrelay":
                yield from (name.name for name in node.names)
            else:
                names = [node.module or ""]
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in {"eval", "exec", "__import__"}
        ):
            yield "dynamic-code"
        for name in names:
            top, _, sub = name.partition(".")
            if top == "playrelay":
                yield sub.split(".")[0]
            elif top in {"adapters", "examples", "integration", "protocol", "importlib"}:
                yield top


class Architecture(unittest.TestCase):
    def test_compose_contains_transitive_broker_dependencies(self):
        from playrelay.managed import BROKER_MODULES

        needed = {"__init__", "__main__", "broker", "client"}
        while added := set().union(*(ALLOW[k] for k in needed - {"__main__"})) - needed - {"protocol"}:
            needed.update(added)
        self.assertEqual(set(BROKER_MODULES), needed)

    def test_graph_detector_rejects_bypasses(self):
        for invalid in [
            "import playrelay.broker as b",
            "from playrelay import broker",
            "from .broker import Broker",
            "import adapters.unreal",
            "from importlib import import_module",
            '__import__("adapters")',
        ]:
            with self.subTest(source=invalid):
                self.assertTrue(set(dependencies(invalid)) - ALLOW["client"])

    def test_components_only_depend_downstream(self):
        package = ROOT / "playrelay"
        for path in package.rglob("*.py"):
            name = path.relative_to(package).with_suffix("").parts[0]
            with self.subTest(module=path.name):
                self.assertIn(name, ALLOW, "Choose a boundary for this new component")
                self.assertFalse(set(dependencies(path.read_text())) - ALLOW[name])

    def test_client_layers_are_free_of_engine_and_game_specifics(self):
        for component in (ROOT / "playrelay", ROOT / "protocol"):
            for path in component.rglob("*.py"):
                if path == ROOT / "playrelay/projects/launch.py":
                    continue
                with self.subTest(module=path.name):
                    self.assertNotRegex(
                        path.read_text(), r"(?i)unrealeditor|signalgarden|unityengine|godotengine"
                    )

    def test_broker_cannot_start_processes_or_import_client_sdks(self):
        tree = ast.parse((ROOT / "playrelay/broker.py").read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertNotIn(node.module.split(".")[0], {"subprocess", "mcp", "ctypes"})
            if isinstance(node, ast.Import):
                self.assertFalse(
                    {a.name.split(".")[0] for a in node.names} & {"subprocess", "mcp", "ctypes"}
                )
            if isinstance(node, ast.Attribute):
                self.assertNotIn(
                    node.attr, {"system", "popen", "create_subprocess_exec", "create_subprocess_shell"}
                )
