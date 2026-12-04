"""Configuration validation and rollback; python3, no network or production state."""

import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("image_proxy", ROOT / "runtime-config/image-proxy.py")
PROXY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROXY)


class ImageProxyConfigTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.source = self.directory / "image-sources.json"
        self.config = json.loads((ROOT / "runtime-config/image-sources.json").read_text())
        self.write(self.config)

    def write(self, config):
        self.source.write_text(json.dumps(config))

    def test_committed_defaults_are_generated_from_single_source(self):
        _, files = PROXY.render(PROXY.load_config(self.source))
        for name, value in files.items():
            self.assertEqual(value, (ROOT / "runtime-config/image-proxy-defaults" / name).read_text())

    def test_rejects_unscoped_or_injectable_configuration_before_writing(self):
        for origin in ("http://127.0.0.1", "http://10.0.0.1", "http://169.254.169.254", "http://2130706433",
                       "http://localhost", "http://host.internal", "http://0x7f000001", "ftp://images.example", "https://user:pass@images.example",
                       "https://images.example/path", "https://images.example?secret=1", "https://images.example;", "https://images.example:99999"):
            config = copy.deepcopy(self.config)
            config["sources"][0]["origin"] = origin
            self.write(config)
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                PROXY.activate(self.source, self.directory, [])
        for path in ("/", "//host/image.png", "/images/../private", "/images/{unknown}", "/images/.*", "/images/%2fprivate", "/images/\";return 200;"):
            config = copy.deepcopy(self.config)
            config["sources"][0]["path"] = path
            self.write(config)
            with self.subTest(path=path), self.assertRaises(ValueError):
                PROXY.load_config(self.source)
        self.assertFalse((self.directory / "image-proxy/current").exists())

    def test_unknown_fields_duplicate_ids_and_duplicate_json_fields_are_rejected(self):
        for update in ({"id": "mo"}, {"headers": {"Authorization": "secret"}}, {"enabled": "true"}):
            config = copy.deepcopy(self.config)
            config["sources"][0].update(update)
            self.write(config)
            with self.assertRaises(ValueError):
                PROXY.load_config(self.source)
        self.source.write_text('{"sources":[],"sources":[]}')
        with self.assertRaises(ValueError):
            PROXY.load_config(self.source)

    def test_domain_ip_port_and_path_changes_only_generate_new_fixed_targets(self):
        for origin, path in (("https://new-images.example", "/content/{token}"), ("http://8.8.8.8:8081", "/results/{year}/{file}.webp")):
            config = copy.deepcopy(self.config)
            config["sources"][1].update(origin=origin, path=path)
            self.write(config)
            _, files = PROXY.render(PROXY.load_config(self.source))
            self.assertIn("proxy_pass " + origin + "$image_proxy_1_uri;", files["server.conf"])
            self.assertNotIn("70.39.183.98", files["server.conf"])
            self.assertNotIn("$arg_url", files["server.conf"])

    def test_failed_validation_keeps_old_link_and_never_reloads(self):
        PROXY.activate(self.source, self.directory, [])
        before = os.readlink(self.directory / "image-proxy/current")
        self.config["sources"][1]["enabled"] = False
        self.write(self.config)
        calls = []

        def docker(container, *args):
            calls.append((container, args))
            if args[0] == "readlink":
                return PROXY.MOUNT + "\n"
            if args[0] == "cat":
                return (self.directory / "image-proxy/current/image-proxy.js").read_text()
            if container == "green" and args == ("nginx", "-t"):
                raise subprocess.CalledProcessError(1, args)
            return ""

        with patch.object(PROXY, "docker", docker), self.assertRaises(subprocess.CalledProcessError):
            PROXY.activate(self.source, self.directory, ["blue", "green"])
        self.assertEqual(os.readlink(self.directory / "image-proxy/current"), before)
        self.assertFalse(any(args == ("nginx", "-s", "reload") for _, args in calls))

    def test_partial_reload_failure_rolls_both_colors_back(self):
        PROXY.activate(self.source, self.directory, [])
        before = os.readlink(self.directory / "image-proxy/current")
        self.config["sources"][1]["enabled"] = False
        self.write(self.config)
        reloads = []

        def docker(container, *args):
            if args[0] == "readlink":
                return PROXY.MOUNT + "\n"
            if args[0] == "cat":
                return (self.directory / "image-proxy/current/image-proxy.js").read_text()
            if args == ("nginx", "-s", "reload"):
                reloads.append((container, os.readlink(self.directory / "image-proxy/current")))
                if container == "green" and len(reloads) == 2:
                    raise subprocess.CalledProcessError(1, args)
            return ""

        with patch.object(PROXY, "docker", docker), self.assertRaises(subprocess.CalledProcessError):
            PROXY.activate(self.source, self.directory, ["blue", "green"])
        self.assertEqual(os.readlink(self.directory / "image-proxy/current"), before)
        self.assertEqual(reloads[-2:], [("blue", before), ("green", before)])

    def test_prepare_and_corrupt_existing_revision_do_not_overwrite_active_state(self):
        PROXY.activate(self.source, self.directory, [])
        current = self.directory / "image-proxy/current"
        before = os.readlink(current)
        with self.assertRaises(ValueError):
            PROXY.activate(self.source, self.directory, [])
        (current / "http.conf").write_text("corrupt")
        with self.assertRaises(ValueError):
            PROXY.activate(self.source, self.directory, ["blue"])
        self.assertEqual(os.readlink(current), before)


if __name__ == "__main__":
    unittest.main()
