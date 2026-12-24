import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PWSH = shutil.which("pwsh")


@unittest.skipUnless(PWSH, "PowerShell 7 unavailable")
class ConfigGuiTests(unittest.TestCase):
    def test_window_save_and_external_conflict(self):
        config = {
            "route": {
                "direct_domains": ["direct.example"],
                "front_only_enabled": False,
                "front_only_domains": ["retained.example"],
                "exit_only_enabled": True,
                "exit_only_domains": [],
                "other": {"nested": [1, 2]},
            },
            "sources": [{"url": "synthetic-token", "unknown": ["keep"]}],
            "exits": [{"password": "synthetic-secret"}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            result = subprocess.run(
                [PWSH, "-NoProfile", "-File", str(ROOT / "config-gui.ps1"),
                 "-ConfigPath", str(path), "-SelfTest"],
                capture_output=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            result_config = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(result_config["sources"], config["sources"])
        self.assertEqual(result_config["exits"], config["exits"])
        self.assertEqual(result_config["route"]["other"], config["route"]["other"])
        self.assertFalse(result_config["route"]["direct_enabled"])
        self.assertFalse(result_config["route"]["front_only_enabled"])
        self.assertEqual(result_config["route"]["front_only_domains"], ["first.example", "second.example"])
        self.assertTrue(result_config["route"]["exit_only_enabled"])
        self.assertEqual(result_config["route"]["exit_only_domains"], [])

    def test_rejects_legacy_and_invalid_configuration(self):
        for route in ({"exit_mode": "whitelist"},
                      {"exit_only_domains": ["example.com"]},
                      {"direct_enabled": "false"}):
            with self.subTest(route=route), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "config.json"
                original = json.dumps({"route": route, "secret": "test-only"})
                path.write_text(original, encoding="utf-8")
                result = subprocess.run(
                    [PWSH, "-NoProfile", "-File", str(ROOT / "config-gui.ps1"),
                     "-ConfigPath", str(path), "-SelfTest"],
                    capture_output=True, timeout=15,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_self_test_requires_isolated_path(self):
        result = subprocess.run(
            [PWSH, "-NoProfile", "-File", str(ROOT / "config-gui.ps1"), "-SelfTest"],
            capture_output=True, timeout=15,
        )
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
