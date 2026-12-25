import json
import locale
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from tools import control_server


def sample_config():
    return {
        "sources": [{"id": "a", "label": "Airport", "prefix": "A", "url": "https://sub.example/token=synthetic-source-secret", "custom": "preserve"}],
        "exits": [{"id": "x", "label": "Exit", "prefix": "EX", "protocol": "socks5",
                   "username": "synthetic-user", "password": "synthetic-password",
                   "servers": [{"server": "proxy.example.com", "port": 1080}], "default_index": 1}],
        "route": {"direct_enabled": True, "direct_domains": ["direct.example"],
                  "private_direct_enabled": True, "geosite_cn_direct_enabled": True,
                  "geoip_cn_direct_enabled": True,
                  "front_only_enabled": False, "front_only_domains": [],
                  "exit_only_enabled": False, "exit_only_domains": []},
        "tun": {"enabled": True, "mtu": 1400},
        "custom_root_field": {"preserve": True},
    }


def form_payload(config, revision):
    return {
        "revision": revision,
        "sources": [{"id": "a", "label": "Airport renamed", "prefix": "A", "enabled": True, "url": ""},
                    {"id": "b", "label": "Second", "prefix": "B", "enabled": False,
                     "url": "https://new.example/subscription"}],
        "exits": [{"id": "x", "label": "Exit", "prefix": "EX", "protocol": "socks5",
                   "detour": "front", "default_index": 1, "username": "", "password": "",
                   "clear_credentials": False, "servers": [{"server": "proxy.example.com", "port": 1080}]}],
        "route": {"direct_enabled": True, "direct_domains": ["direct.example", "new.example"],
                  "private_direct_enabled": False, "geosite_cn_direct_enabled": True,
                  "geoip_cn_direct_enabled": False,
                  "front_only_enabled": False, "front_only_domains": [],
                  "exit_only_enabled": True, "exit_only_domains": ["api.example.com"]},
        "tun": {"enabled": False},
    }


class ConfigSaveTests(unittest.TestCase):
    def test_save_preserves_unknown_fields_and_masks_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sources.json"
            path.write_text(json.dumps(sample_config()), encoding="utf-8")
            original, revision = control_server.read_config(path)
            result = control_server.save_config(form_payload(original, revision), path)
            saved, _ = control_server.read_config(path)
        self.assertEqual(saved["sources"][0]["url"], original["sources"][0]["url"])
        self.assertEqual(saved["sources"][0]["custom"], "preserve")
        self.assertEqual(saved["sources"][1]["url"], "https://new.example/subscription")
        self.assertEqual(saved["exits"][0]["password"], "synthetic-password")
        self.assertTrue(saved["custom_root_field"]["preserve"])
        self.assertFalse(saved["tun"]["enabled"])
        self.assertFalse(saved["route"]["private_direct_enabled"])
        self.assertTrue(saved["route"]["geosite_cn_direct_enabled"])
        self.assertFalse(saved["route"]["geoip_cn_direct_enabled"])
        projection = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("synthetic-source-secret", projection)
        self.assertNotIn("synthetic-password", projection)
        self.assertNotIn("synthetic-user", projection)

    def test_conflict_does_not_overwrite_external_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sources.json"
            path.write_text(json.dumps(sample_config()), encoding="utf-8")
            config, revision = control_server.read_config(path)
            changed = json.loads(path.read_text(encoding="utf-8"))
            changed["custom_root_field"]["preserve"] = False
            path.write_text(json.dumps(changed), encoding="utf-8")
            before = path.read_bytes()
            with self.assertRaises(control_server.ConfigConflict):
                control_server.save_config(form_payload(config, revision), path)
            self.assertEqual(path.read_bytes(), before)

    def test_invalid_fields_are_rejected_before_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sources.json"
            path.write_text(json.dumps(sample_config()), encoding="utf-8")
            config, revision = control_server.read_config(path)
            payload = form_payload(config, revision)
            payload["route"]["exit_only_domains"] = ["https://not-a-domain.example"]
            before = path.read_bytes()
            with self.assertRaises(control_server.RequestError):
                control_server.save_config(payload, path)
            self.assertEqual(path.read_bytes(), before)


class ControlApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "control-ui").mkdir()
        (self.root / "control-ui" / "index.html").write_text("<h1>Control</h1>", encoding="utf-8")
        (self.root / "config").mkdir()
        (self.root / "config" / "sources.json").write_text(json.dumps(sample_config()), encoding="utf-8")
        self.server = control_server.ControlServer(("127.0.0.1", 0), control_server.Handler, self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)
        self.origin = self.server.origin
        self.token = json.loads(urlopen(self.origin + "/api/session", timeout=3).read())["token"]

    def call(self, path, method="GET", headers=None, body=None):
        return urlopen(Request(self.origin + path, data=body, method=method, headers=headers or {}), timeout=3)

    def test_top_level_navigation_is_allowed_but_cross_site_is_rejected(self):
        response = self.call("/", headers={"Sec-Fetch-Site": "none"})
        self.assertEqual(response.status, 200)
        self.assertIn(b"<!doctype html>", response.read().lower())
        with self.assertRaises(HTTPError) as error:
            self.call("/", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(error.exception.code, 403)

    def test_operation_finishes_when_script_returns_success(self):
        operation_id = "test-operation-finishes"
        old_active = control_server.ACTIVE_OPERATION
        control_server.OPERATIONS[operation_id] = {"id": operation_id, "action": "start_mixed", "status": "queued"}
        control_server.ACTIVE_OPERATION = operation_id
        try:
            with patch.object(control_server, "runtime_status", return_value={"config_pending": False}) as status, \
                    patch.object(control_server, "_operation_args", return_value=["pwsh"]), \
                    patch.object(control_server, "_redact", side_effect=lambda value: value), \
                    patch.object(control_server.subprocess, "run",
                                 return_value=control_server.subprocess.CompletedProcess(["pwsh"], 0, "started", "")):
                control_server._run_operation(operation_id, "start_mixed")
            self.assertEqual(control_server.OPERATIONS[operation_id]["status"], "succeeded")
            self.assertIsNone(control_server.ACTIVE_OPERATION)
            status.assert_called_once()
        finally:
            control_server.OPERATIONS.pop(operation_id, None)
            control_server.ACTIVE_OPERATION = old_active

    def test_operation_command_does_not_hang_on_background_child_process(self):
        shell = control_server.powershell_executable()
        with tempfile.TemporaryDirectory() as tmp:
            out_log = Path(tmp) / "child.out.log"
            err_log = Path(tmp) / "child.err.log"
            ps_cmd = (
                f'$p = Start-Process -FilePath "{shell}" '
                f'-ArgumentList @("-NoProfile","-Command","Start-Sleep -Seconds 20") '
                f'-WindowStyle Hidden -PassThru '
                f'-RedirectStandardOutput "{out_log}" -RedirectStandardError "{err_log}"; '
                'Write-Output "started:$($p.Id)"'
            )
            started_at = time.monotonic()
            proc = control_server._run_operation_command([shell, "-NoProfile", "-Command", ps_cmd], timeout=5)
            elapsed = time.monotonic() - started_at
            self.assertEqual(proc.returncode, 0)
            self.assertLess(elapsed, 4.0)
            self.assertIn("started:", proc.stdout)
            child_pid = int(proc.stdout.strip().split("started:", 1)[1].splitlines()[0])
            subprocess.run(["taskkill", "/F", "/PID", str(child_pid)], capture_output=True)

    def test_stop_and_restart_commands_are_noninteractive(self):
        stop_args = control_server._operation_args("stop")
        self.assertIn("-NoPause", stop_args)
        restart_script = (control_server.ROOT / "tools" / "restart_singbox.ps1").read_text(encoding="utf-8")
        self.assertEqual(restart_script.count("& $stopScript -Elevated -NoPause | Out-Null"), 2)
        self.assertIn("& $stopScript -NoPause | Out-Null", restart_script)
        self.assertIn("$startScript -NoControlPage -NoPause", restart_script)
        for script_path, content in (
            (control_server.ROOT / "tools" / "restart_singbox.ps1", restart_script),
            (control_server.ROOT / "sing-box" / "start.ps1",
             (control_server.ROOT / "sing-box" / "start.ps1").read_text(encoding="utf-8")),
            (control_server.ROOT / "sing-box" / "stop.ps1",
             (control_server.ROOT / "sing-box" / "stop.ps1").read_text(encoding="utf-8")),
        ):
            with self.subTest(script=script_path.name):
                self.assertIn("-WindowStyle Hidden", content)
                self.assertIn("-NonInteractive", content)

    def test_server_binds_only_loopback_and_requires_token_for_config(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        with self.assertRaises(HTTPError) as error:
            self.call("/api/config")
        self.assertEqual(error.exception.code, 403)
        response = self.call("/api/config", headers={"X-Control-Token": self.token})
        data = json.loads(response.read())
        encoded = json.dumps(data)
        self.assertIn("has_url", encoded)
        self.assertNotIn("synthetic-source-secret", encoded)
        self.assertNotIn("synthetic-password", encoded)

    def test_cross_origin_mutations_and_unknown_actions_are_rejected(self):
        headers = {"Origin": "http://evil.example", "X-Control-Token": self.token,
                   "Content-Type": "application/json"}
        with self.assertRaises(HTTPError) as error:
            self.call("/api/operations", "POST", headers, json.dumps({"action": "proxy_off"}).encode())
        self.assertEqual(error.exception.code, 403)
        headers["Origin"] = self.origin
        with patch.object(control_server, "_operation_args") as operation_args:
            with self.assertRaises(HTTPError) as error:
                self.call("/api/operations", "POST", headers, json.dumps({"action": "run arbitrary command"}).encode())
        self.assertEqual(error.exception.code, 400)
        operation_args.assert_not_called()


class OutputDecodingTests(unittest.TestCase):
    def test_mixed_utf8_and_local_encoding_lines(self):
        fallback = locale.getpreferredencoding(False)
        local = b"local-\xff\n"
        raw = "中文输出\n".encode("utf-8") + local + "结束\n".encode("utf-8")
        expected = "中文输出\n" + local.decode(fallback, errors="replace") + "结束\n"
        self.assertEqual(control_server._decode_output(raw), expected)


if __name__ == "__main__":
    unittest.main()
