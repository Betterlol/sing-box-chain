import copy
import json
import socket
import subprocess
import time
import urllib.error
import urllib.request
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import build_config


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name)
        self.cache_patch = patch.object(build_config, "CACHE", self.cache)
        self.cache_patch.start()
        self.addCleanup(self.cache_patch.stop)
        self.src = {"id": "test", "url": "https://example.invalid/sub", "ua": "browser"}
        self.valid = b"vless://test-id@127.0.0.1:443#node"

    def forbidden(self):
        return urllib.error.HTTPError("https://example.invalid/", 403, "Forbidden", {}, None)

    def test_forbidden_is_not_retried_with_same_agent(self):
        with patch.object(build_config.urllib.request, "urlopen", side_effect=self.forbidden()) as open_url, \
             patch.object(build_config.time, "sleep") as sleep:
            with self.assertRaises(urllib.error.HTTPError):
                build_config.fetch(self.src["url"], self.src["ua"])
        self.assertEqual(open_url.call_count, 1)
        sleep.assert_not_called()

    def test_403_falls_back_and_saves_valid_subscription(self):
        with patch.object(build_config, "fetch", side_effect=[self.forbidden(), self.valid]) as fetch:
            nodes, _, origin = build_config.load_source(self.src, True, 60)
        self.assertEqual([call.args[1] for call in fetch.call_args_list], ["browser", "v2rayN"])
        self.assertEqual(len(nodes), 1)
        self.assertIn("v2rayN", origin)
        self.assertEqual((self.cache / "test.txt").read_bytes(), self.valid)

    def test_default_agents_are_automatic_and_ordered(self):
        src = {k: v for k, v in self.src.items() if k != "ua"}
        with patch.object(build_config, "fetch", side_effect=[self.forbidden(), self.forbidden(), self.valid]) as fetch:
            _, _, origin = build_config.load_source(src, True, 60)
        self.assertEqual([call.args[1] for call in fetch.call_args_list],
                         ["v2rayN", "sing-box", "Mozilla/5.0"])
        self.assertIn("Mozilla/5.0", origin)

    def test_custom_agent_is_not_tried_twice(self):
        src = {**self.src, "ua": "v2rayN"}
        with patch.object(build_config, "fetch", side_effect=[self.forbidden(), self.valid]) as fetch:
            build_config.load_source(src, True, 60)
        self.assertEqual([call.args[1] for call in fetch.call_args_list], ["v2rayN", "sing-box"])

    def test_invalid_responses_do_not_replace_cache(self):
        cache = self.cache / "test.txt"
        cache.write_bytes(self.valid)
        with patch.object(build_config, "fetch", return_value=b"not a subscription") as fetch:
            _, _, origin = build_config.load_source(self.src, True, 60)
        self.assertEqual(fetch.call_count, 4)
        self.assertIn("订阅未更新", origin)
        self.assertEqual(cache.read_bytes(), self.valid)

    def test_filtered_or_unsupported_nodes_trigger_fallback(self):
        with patch.object(build_config, "fetch", side_effect=[b"vless://id@127.0.0.1:443#traffic", self.valid]):
            _, _, origin = build_config.load_source(self.src, True, 60, ["traffic"])
        self.assertIn("v2rayN", origin)

    def test_failed_requests_without_cache_raise(self):
        with patch.object(build_config, "fetch", side_effect=self.forbidden()) as fetch:
            with self.assertRaises(urllib.error.HTTPError):
                build_config.load_source(self.src, True, 60)
        self.assertEqual(fetch.call_count, 4)
        self.assertFalse((self.cache / "test.txt").exists())

    def test_non_403_error_does_not_retry_other_agents(self):
        with patch.object(build_config, "fetch", side_effect=TimeoutError("timeout")) as fetch:
            with self.assertRaises(TimeoutError):
                build_config.load_source(self.src, True, 60)
        self.assertEqual(fetch.call_count, 1)

    def test_invalid_fresh_cache_is_replaced_only_after_validation(self):
        cache = self.cache / "test.txt"
        cache.write_bytes(b"invalid")
        with patch.object(build_config, "fetch", return_value=self.valid):
            build_config.load_source(self.src, False, 60)
        self.assertEqual(cache.read_bytes(), self.valid)


class RouteConfigTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {
            "sources": [{"id": "test", "prefix": "TEST"}],
            "exits": [{"id": "test", "servers": [{"server": "127.0.0.1", "port": 12345}]}],
            "route": {
                "direct_domains": ["direct.example"],
                "front_only_enabled": True,
                "front_only_domains": ["example.com"],
                "exit_only_enabled": True,
                "exit_only_domains": ["api.example.com"],
            },
            "tun": {"enabled": True},
        }

    def build(self, cfg=None):
        nodes = [("test", {"type": "socks", "server": "127.0.0.1", "server_port": 12346}, "socks")]
        with patch.object(build_config, "load_source", return_value=(nodes, "test", "mock")), \
             patch.object(build_config, "geo_lookup", return_value={}):
            return build_config.build(cfg or self.cfg, False)[0]

    def test_disabled_source_is_not_loaded_or_added_to_groups(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["sources"].append({"id": "cy", "prefix": "CY", "enabled": False})
        nodes = [("test", {"type": "socks", "server": "127.0.0.1", "server_port": 12346}, "socks")]
        with patch.object(build_config, "load_source", return_value=(nodes, "test", "mock")) as load, \
             patch.object(build_config, "geo_lookup", return_value={}):
            config = build_config.build(cfg, False)[0]
        load.assert_called_once()
        self.assertEqual(load.call_args.args[0]["id"], "test")
        tags = {outbound["tag"] for outbound in config["outbounds"]}
        self.assertNotIn("cy-auto", tags)
        self.assertFalse(any(tag.startswith("CY") for tag in tags))

    def test_source_enabled_must_be_boolean(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["sources"][0]["enabled"] = "false"
        with patch.object(build_config, "load_source") as load:
            with self.assertRaises(SystemExit):
                build_config.build(cfg, False)
        load.assert_not_called()

    def test_front_defaults_to_first_option_without_primary(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["sources"].append({"id": "other", "prefix": "OTHER"})
        nodes = [("test", {"type": "socks", "server": "127.0.0.1", "server_port": 12346}, "socks")]
        other_nodes = [("other", {"type": "socks", "server": "127.0.0.2", "server_port": 12346}, "socks")]
        with patch.object(build_config, "load_source", side_effect=[
            (nodes, "test", "mock"), (other_nodes, "test", "mock"),
        ]), patch.object(build_config, "geo_lookup", return_value={}):
            config = build_config.build(cfg, False)[0]
        front = next(o for o in config["outbounds"] if o["tag"] == "front")
        self.assertEqual(front["default"], front["outbounds"][0])
        self.assertEqual(front["default"], "front-all")

    def test_node_domains_use_local_resolver(self):
        cfg = copy.deepcopy(self.cfg)
        nodes = [("test", {"type": "socks", "server": "node.example.com", "server_port": 12346}, "socks")]
        with patch.object(build_config, "load_source", return_value=(nodes, "test", "mock")), \
             patch.object(build_config, "geo_lookup", return_value={}):
            config = build_config.build(cfg, False)[0]
        dns_tags = [server["tag"] for server in config["dns"]["servers"]]
        self.assertIn("dns-node", dns_tags)
        node = next(outbound for outbound in config["outbounds"] if outbound["tag"].startswith("TEST"))
        self.assertEqual(node["domain_resolver"], "dns-node")
        self.assertEqual(config["route"]["default_domain_resolver"], "dns-node")

    def test_builtin_direct_switches(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["route"].update({
            "private_direct_enabled": False,
            "geosite_cn_direct_enabled": False,
            "geoip_cn_direct_enabled": False,
        })
        rules = self.build(cfg)["route"]["rules"]
        self.assertFalse(any(rule.get("ip_is_private") for rule in rules))
        self.assertFalse(any("geosite-cn" in (rule.get("rule_set") or []) for rule in rules))
        self.assertFalse(any("geoip-cn" in (rule.get("rule_set") or []) for rule in rules))
        self.assertTrue(any(rule.get("outbound") == "udp-exit" for rule in rules))

    def test_rules_and_priority(self):
        config = self.build()
        rules = config["route"]["rules"]
        self.assertEqual(rules[:6], [
            {"action": "sniff"},
            {"protocol": "dns", "action": "hijack-dns"},
            {"ip_is_private": True, "outbound": "direct"},
            {"domain_suffix": ["direct.example"], "outbound": "direct"},
            {"domain_suffix": ["example.com"], "network": "tcp", "outbound": "front"},
            {"domain_suffix": ["api.example.com"], "network": "tcp", "outbound": "exit"},
        ])
        self.assertEqual(rules[-1], {"network": "udp", "outbound": "udp-exit"})
        self.assertEqual(config["route"]["final"], "proxy")
        proxy = next(o for o in config["outbounds"] if o["tag"] == "proxy")
        self.assertEqual(proxy["outbounds"], ["exit", "front", "direct"])

    def test_independent_switches_and_empty_lists(self):
        for front in (False, True):
            for exit_ in (False, True):
                with self.subTest(front=front, exit=exit_):
                    cfg = copy.deepcopy(self.cfg)
                    cfg["route"].update(front_only_enabled=front, exit_only_enabled=exit_)
                    rules = self.build(cfg)["route"]["rules"]
                    self.assertEqual(any(r.get("domain_suffix") == ["example.com"] for r in rules), front)
                    self.assertEqual(any(r.get("domain_suffix") == ["api.example.com"] for r in rules), exit_)
        cfg = copy.deepcopy(self.cfg)
        cfg["route"]["front_only_domains"] = []
        self.assertFalse(any(r.get("outbound") == "front" for r in self.build(cfg)["route"]["rules"]))

    def test_direct_switch(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["route"]["direct_enabled"] = False
        rules = self.build(cfg)["route"]["rules"]
        self.assertFalse(any(r.get("domain_suffix") == ["direct.example"] for r in rules))
        self.assertIn({"ip_is_private": True, "outbound": "direct"}, rules)
        cfg["route"]["direct_enabled"] = True
        self.assertIn({"domain_suffix": ["direct.example"], "outbound": "direct"},
                      self.build(cfg)["route"]["rules"])

    def test_old_or_ambiguous_configuration_stops_before_loading(self):
        for route in ({"exit_mode": "whitelist"}, {"exit_filter_domains": ["example.com"]},
                      {"exit_only_domains": ["example.com"]}, {"front_only_enabled": "false"},
                      {"direct_enabled": "false"}):
            with self.subTest(route=route), patch.object(build_config, "load_source") as load:
                with self.assertRaises(SystemExit):
                    build_config.build({**self.cfg, "route": route}, False)
                load.assert_not_called()

    def test_exit_defaults_to_first_channel_and_configured_index(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["exits"][0]["servers"].append({"server": "127.0.0.2", "port": 12345})
        cfg["exits"][0]["default_index"] = 2
        cfg["exits"].append({"id": "other", "prefix": "OTHER", "servers": [
            {"server": "127.0.0.3", "port": 12345},
        ]})
        outbounds = {o["tag"]: o for o in self.build(cfg)["outbounds"]}
        self.assertEqual(outbounds["exit"]["default"], "exit-test")
        self.assertEqual(outbounds["exit-test"]["default"], "WS02")

    def test_selector_cache_enabled(self):
        cache = self.build()["experimental"]["cache_file"]
        self.assertEqual(cache, {
            "enabled": True,
            "path": str(build_config.BUILD / "cache.db"),
        })

    def test_selector_selection_survives_restart(self):
        exe = build_config.SING_BOX
        if not exe.exists():
            self.skipTest("sing-box binary unavailable")
        build_config.BUILD.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=build_config.BUILD) as tmp:
            tmp = Path(tmp)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            api = f"http://127.0.0.1:{port}/proxies/proxy"
            config = {
                "outbounds": [
                    {"type": "direct", "tag": "first"},
                    {"type": "direct", "tag": "second"},
                    {"type": "selector", "tag": "proxy", "outbounds": ["first", "second"]},
                ],
                "experimental": {
                    "clash_api": {"external_controller": f"127.0.0.1:{port}"},
                    "cache_file": {"enabled": True, "path": str(tmp / "cache.db")},
                },
            }
            path = tmp / "config.json"
            path.write_text(json.dumps(config), encoding="utf-8")

            def start():
                process = subprocess.Popen([str(exe), "run", "-c", str(path)],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                for _ in range(100):
                    if process.poll() is not None:
                        self.fail("sing-box exited before its API was ready: " +
                                  process.communicate()[1].decode("utf-8", "replace"))
                    try:
                        with urllib.request.urlopen(api, timeout=1) as response:
                            return process, json.load(response)["now"]
                    except (urllib.error.URLError, TimeoutError):
                        time.sleep(0.1)
                process.terminate()
                process.communicate(timeout=5)
                self.fail("sing-box API did not become ready")

            process, selected = start()
            try:
                self.assertEqual(selected, "first")
                request = urllib.request.Request(api, data=b'{"name":"second"}', method="PUT",
                                                 headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(request, timeout=5):
                    pass
            finally:
                process.terminate()
                process.communicate(timeout=5)
            process, selected = start()
            try:
                self.assertEqual(selected, "second")
            finally:
                process.terminate()
                process.communicate(timeout=5)

    def test_failed_sing_box_check_preserves_previous_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text("previous-valid-config", encoding="utf-8")
            with patch.object(build_config, "run_check", return_value=1):
                result = build_config.write_config("invalid-candidate", path)
            self.assertEqual(result, 1)
            self.assertEqual(path.read_text(encoding="utf-8"), "previous-valid-config")
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

    def test_sing_box_check(self):
        exe = build_config.SING_BOX
        if not exe.exists():
            self.skipTest("sing-box binary unavailable")
        config = self.build()
        config["inbounds"] = [i for i in config["inbounds"] if i["type"] != "tun"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
            result = subprocess.run([str(exe), "check", "-c", str(path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
