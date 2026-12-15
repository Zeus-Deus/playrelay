import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "adapters/unreal/PlayRelay"
PROJECT = ROOT / "examples/SignalGarden"


class UnrealContract(unittest.TestCase):
    def test_project_uses_a_stock_external_plugin_excluded_from_retail(self):
        manifest = PLUGIN / "PlayRelay.uplugin"
        self.assertTrue(manifest.is_file(), "No reusable stock Unreal project plugin")
        plugin = json.loads(manifest.read_text())
        self.assertFalse(plugin["EnabledByDefault"])
        self.assertTrue(plugin["Modules"])
        for module in plugin["Modules"]:
            self.assertTrue({"Shipping", "Test"} <= set(module["TargetConfigurationDenyList"]))
        project = json.loads((PROJECT / "SignalGarden.uproject").read_text())
        self.assertEqual(project["EngineAssociation"], "5.9")
        plugin_dirs = {(PROJECT / p).resolve() for p in project["AdditionalPluginDirectories"]}
        self.assertIn(PLUGIN.parent, plugin_dirs)
        reference = next(plugin for plugin in project["Plugins"] if plugin["Name"] == "PlayRelay")
        self.assertTrue({"Shipping", "Test"} <= set(reference["TargetConfigurationDenyList"]))
