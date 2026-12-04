"""Run with python3; needs Docker and openssl, uses no real provider requests or keys."""

import base64
import http.client
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
IMAGE = os.environ.get("NGINX_TEST_IMAGE", "nginx:1.27-alpine")
HOST = "multimodal.vibelearning.top"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a+XcAAAAASUVORK5CYII=")
SPEC = importlib.util.spec_from_file_location("image_proxy", ROOT / "runtime-config/image-proxy.py")
PROXY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROXY)



def run(*args):
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    return result.stdout.strip()


class ImageProxyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="canvas-image-proxy-")
        cls.folder = Path(cls.temp.name)
        (cls.folder / "static").mkdir()
        (cls.folder / "static/index.html").write_text("<!doctype html><title>Canvas fixture</title>")
        (cls.folder / "static/config.js").write_text("window.__APP_CONFIG__ = {};")
        cls.network = "canvas-image-test-" + uuid.uuid4().hex[:8]
        cls.containers = []
        cls.addClassCleanup(cls.cleanup)
        run("docker", "network", "create", cls.network)
        config = cls.folder / "certificate.conf"
        config.write_text(f"[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\nCN={HOST}\n[ext]\nsubjectAltName=DNS:{HOST}\n")
        run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-config", str(config), "-keyout", str(cls.folder / "key.pem"), "-out", str(cls.folder / "cert.pem"))
        (cls.folder / "image.png").write_bytes(PNG)
        (cls.folder / "upstream.conf").write_text(f"""
server {{
    listen 443 ssl;
    ssl_certificate /fixture/cert.pem;
    ssl_certificate_key /fixture/key.pem;
    access_log off;
    add_header Access-Control-Allow-Origin * always;
    add_header Access-Control-Allow-Origin * always;
    add_header Set-Cookie supplier=private always;
    add_header X-Test-Uri $request_uri always;
    add_header X-Test-Host $host always;
    add_header X-Test-Sni $ssl_server_name always;
    add_header X-Test-Authorization $http_authorization always;
    add_header X-Test-Cookie $http_cookie always;
    add_header X-Test-Origin $http_origin always;
    location = /v1/images/content/redirect {{ return 302 https://blocked.invalid/; }}
    location = /v1/images/content/missing {{ return 404; }}
    location = /v1/images/content/accel {{
        add_header X-Accel-Redirect /internal-probe;
        alias /fixture/image.png;
    }}
    location /v1/images/content/ {{
        types {{ }}
        default_type image/png;
        root /fixture;
        try_files /image.png =404;
    }}
}}
server {{
    listen 8088;
    listen 8089;
    access_log off;
    add_header Access-Control-Allow-Origin * always;
    add_header Set-Cookie supplier=private always;
    add_header X-Test-Uri $request_uri always;
    add_header X-Test-Host $http_host always;
    add_header X-Test-Authorization $http_authorization always;
    add_header X-Test-Cookie $http_cookie always;
    location = /images/2026/12/04/redirect.png {{ return 302 http://blocked.invalid/; }}
    location = /images/2026/12/04/missing.png {{ return 404; }}
    location / {{
        types {{ }}
        default_type image/png;
        root /fixture;
        try_files /image.png =404;
    }}
}}
""")
        cls.runtime = cls.folder / "runtime"
        cls.runtime.mkdir()
        cls.source = cls.runtime / "image-sources.json"
        cls.config = json.loads((ROOT / "runtime-config/image-sources.json").read_text())
        cls.config["sources"][1]["origin"] = "http://http-supplier.test:8088"
        cls.source.write_text(json.dumps(cls.config))
        PROXY.activate(cls.source, cls.runtime, [])
        cls.rules = json.loads((cls.runtime / "image-proxy/current/image-proxy.js").read_text().removeprefix("window.__IMAGE_PROXY_CONFIG__ = ").strip().removesuffix(";"))["rules"]
        proxy_config = cls.folder / "proxy.conf"
        proxy_config.write_text((ROOT / "nginx.conf").read_text() + "\ninclude /etc/nginx/test-validation/*.conf;\n")
        cls.start("--network-alias", HOST, "--network-alias", "http-supplier.test", "--network-alias", "changed-supplier.test", "-v", f"{cls.folder}:/fixture:ro",
                  "-v", f"{cls.folder / 'upstream.conf'}:/etc/nginx/conf.d/default.conf:ro")
        cls.validation = cls.folder / "validation"
        cls.validation.mkdir()
        cls.proxy = cls.start_proxy(proxy_config, cls.validation)
        cls.backup_validation = cls.folder / "backup-validation"
        cls.backup_validation.mkdir()
        cls.backup = cls.start_proxy(proxy_config, cls.backup_validation)
        try:
            cls.port = int(run("docker", "port", cls.proxy, "3000/tcp").rsplit(":", 1)[1])
        except Exception:
            raise RuntimeError(run("docker", "logs", cls.proxy)) from None
        for _ in range(50):
            try:
                if cls.request("/config.js")[0] == 200:
                    break
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(0.1)
        else:
            raise RuntimeError(run("docker", "logs", cls.proxy))

    @classmethod
    def start_proxy(cls, config, validation):
        return cls.start("-p", "127.0.0.1::3000", "-v", f"{config}:/etc/nginx/conf.d/default.conf:ro",
                         "-v", f"{cls.runtime}:/etc/infinite-canvas:ro",
                         "-v", f"{validation}:/etc/nginx/test-validation:ro",
                         "-v", f"{ROOT / 'web/docker-entrypoint.sh'}:/docker-entrypoint.d/40-runtime-config.sh:ro",
                         "-v", f"{cls.folder / 'static'}:/usr/share/nginx/html",
                         "-v", f"{cls.folder / 'cert.pem'}:/etc/ssl/certs/ca-certificates.crt:ro")

    @classmethod
    def prefix(cls, name):
        return "/" + next(rule["route"] for rule in cls.rules if rule["route"].endswith("/" + name)) + "/"

    @classmethod
    def start(cls, *args):
        container = run("docker", "run", "-d", "--network", cls.network, *args, IMAGE, "nginx", "-g", "daemon off;")
        cls.containers.append(container)
        return container

    @classmethod
    def cleanup(cls):
        for container in reversed(cls.containers):
            run("docker", "rm", "-f", container)
        run("docker", "network", "rm", cls.network)
        cls.temp.cleanup()

    @classmethod
    def request(cls, path, method="GET", headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=5)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def test_image_bytes_signatures_cors_and_credentials(self):
        for base in ("/", "/canvas/"):
            path = base.rstrip("/") + self.prefix("vibelearning") + "v1/images/content/signed.token?signature=a%2Fb%2B%3D&part=1&part=2"
            status, headers, body = self.request(path, headers={"Authorization": "Bearer synthetic", "Cookie": "canvas=synthetic", "Origin": "https://canvas.test"})
            self.assertEqual(status, 200)
            self.assertEqual(body, PNG)
            self.assertEqual(headers["X-Test-Uri"], path.split("/vibelearning", 1)[1])
            self.assertEqual(headers["X-Test-Host"], HOST)
            self.assertEqual(headers["X-Test-Sni"], HOST)
            self.assertEqual(headers["Content-Type"], "image/png")
            for name in ("Access-Control-Allow-Origin", "Set-Cookie", "X-Test-Authorization", "X-Test-Cookie", "X-Test-Origin"):
                self.assertIsNone(headers.get(name))
            self.assertIn("sandbox", headers["Content-Security-Policy"])
            self.assertEqual(headers["Content-Disposition"], "attachment")
            self.assertEqual(self.request(path, "HEAD")[2], b"")

    def test_paths_and_methods_cannot_expand_the_proxy(self):
        for base in ("/", "/canvas/"):
            prefix = base.rstrip("/") + self.prefix("vibelearning")
            for path in ("https://evil.test/image", "v1/models", "v1/images/content/", "v1/images/content/token/extra",
                         "v1/images/content/../models", "v1/images/content/token%2F..%2Fmodels", "v1/images/content/%252e%252e%252fmodels"):
                self.assertEqual(self.request(prefix + path)[0], 404, path)
            for method in ("POST", "PUT", "DELETE", "OPTIONS"):
                self.assertEqual(self.request(prefix + "v1/images/content/token", method)[0], 403)

    def test_redirects_errors_and_internal_redirect_headers(self):
        prefix = self.prefix("vibelearning") + "v1/images/content/"
        status, headers, _ = self.request(prefix + "redirect?signature=synthetic-secret")
        self.assertEqual(status, 502)
        self.assertIsNone(headers.get("Location"))
        self.assertEqual(self.request(prefix + "missing")[0], 404)
        self.assertEqual(self.request(prefix + "accel")[2], PNG)
        self.assertNotIn("synthetic-secret", run("docker", "logs", self.proxy))

    def test_http_supplier_bytes_query_and_credentials(self):
        for base in ("/", "/canvas/"):
            path = base.rstrip("/") + self.prefix("mo") + "images/2026/12/04/original-image.png?signature=a%2Fb%3D&part=1&part=2"
            status, headers, body = self.request(path, headers={"Authorization": "Bearer synthetic", "Cookie": "canvas=synthetic"})
            self.assertEqual(status, 200)
            self.assertEqual(body, PNG)
            self.assertEqual(headers["X-Test-Uri"], path.split("/mo", 1)[1])
            self.assertEqual(headers["X-Test-Host"], "http-supplier.test:8088")
            for name in ("Access-Control-Allow-Origin", "Set-Cookie", "X-Test-Authorization", "X-Test-Cookie"):
                self.assertIsNone(headers.get(name))
            self.assertIn("sandbox", headers["Content-Security-Policy"])
            self.assertEqual(self.request(path, "HEAD")[2], b"")

    def test_http_supplier_rejects_other_paths_methods_and_redirects(self):
        for base in ("/", "/canvas/"):
            prefix = base.rstrip("/") + self.prefix("mo")
            for path in ("https://evil.test/image", "v1/models", "images/image.png", "images/2026/12/04/",
                         "images/2026/12/04/image.html", "images/2026/12/04/image.png/extra",
                         "images/2026/12/04/image%2F..%2Fprivate.png"):
                self.assertEqual(self.request(prefix + path)[0], 404, path)
            for method in ("POST", "PUT", "DELETE", "OPTIONS"):
                self.assertEqual(self.request(prefix + "images/2026/12/04/image.png", method)[0], 403)
            status, headers, _ = self.request(prefix + "images/2026/12/04/redirect.png?signature=synthetic-http-secret")
            self.assertEqual(status, 502)
            self.assertIsNone(headers.get("Location"))
            self.assertEqual(self.request(prefix + "images/2026/12/04/missing.png")[0], 404)
        self.assertNotIn("synthetic-http-secret", run("docker", "logs", self.proxy))

    def test_active_browser_rules_match_generated_defaults(self):
        expected = (self.runtime / "image-proxy/current/image-proxy.js").read_bytes().strip()
        for path in ("/image-proxy.js", "/canvas/image-proxy.js"):
            status, headers, body = self.request(path)
            self.assertEqual(status, 200)
            self.assertEqual(body, expected)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertIn("javascript", headers["Content-Type"])

    def test_default_startup_and_unprepared_mount(self):
        empty = self.folder / "empty-runtime"
        empty.mkdir()
        arguments = ("-v", f"{ROOT / 'nginx.conf'}:/etc/nginx/conf.d/default.conf:ro",
                     "-v", f"{ROOT / 'runtime-config/image-proxy-defaults'}:/opt/infinite-canvas/image-proxy:ro",
                     "-v", f"{ROOT / 'web/docker-entrypoint.sh'}:/docker-entrypoint.d/40-runtime-config.sh:ro",
                     "-v", f"{empty}:/etc/infinite-canvas:ro")
        container = self.start(*arguments)
        for _ in range(50):
            result = subprocess.run(["docker", "exec", container, "wget", "-qO-", "http://127.0.0.1:3000/image-proxy.js"], capture_output=True, text=True)
            if result.returncode == 0:
                break
            time.sleep(0.1)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), (ROOT / "runtime-config/image-proxy-defaults/image-proxy.js").read_text().strip())
        # 仅有待应用 JSON、未生成配置时，不得静默加载默认来源。
        (empty / "image-sources.json").write_text('{"sources":[]}')
        broken = self.start(*arguments)
        for _ in range(50):
            if run("docker", "inspect", "--format", "{{.State.Running}}", broken) == "false":
                break
            time.sleep(0.1)
        self.assertEqual(run("docker", "inspect", "--format", "{{.State.ExitCode}}", broken), "1")

    def test_z_runtime_update_disable_and_validation_rollback(self):
        # Docker Desktop 的文件共享会短暂缓存宿主机 symlink；测试等待可见后再继续事务。
        # 生产 apply 在 Linux Docker 宿主机执行，挂载不一致时直接失败，不静默重试。
        switch = PROXY.switch_link

        def visible_switch(current, target):
            switch(current, target)
            if os.uname().sysname == "Darwin":
                for _ in range(50):
                    observed = []
                    for container in (self.proxy, self.backup):
                        run("docker", "exec", container, "ls", "-l", "/etc/infinite-canvas/image-proxy")
                        observed.append(run("docker", "exec", container, "readlink", PROXY.MOUNT) == target)
                    if all(observed):
                        break
                    time.sleep(0.1)
                else:
                    raise AssertionError("Docker Desktop 未观察到 symlink 更新")

        with patch.object(PROXY, "switch_link", visible_switch):
            self.check_runtime_transaction()

    def check_runtime_transaction(self):
        containers = [self.proxy, self.backup]
        baseline = (self.runtime / "image-proxy/current/image-proxy.js").read_text()
        before = os.readlink(self.runtime / "image-proxy/current")
        changed = json.loads(json.dumps(self.config))
        changed["sources"][1]["origin"] = "http://changed-supplier.test:8089"
        changed["sources"][1]["path"] = "/changed/{file}.png"
        self.source.write_text(json.dumps(changed))
        bad = self.backup_validation / "bad.conf"
        bad.write_text("invalid_test_directive;\n")
        try:
            with self.assertRaises(subprocess.CalledProcessError):
                PROXY.activate(self.source, self.runtime, containers)
            self.assertEqual(os.readlink(self.runtime / "image-proxy/current"), before)
            self.assertEqual(self.request("/image-proxy.js")[2].decode(), baseline.strip())
        finally:
            bad.unlink()
        try:
            PROXY.activate(self.source, self.runtime, containers)
            updated = (self.runtime / "image-proxy/current/image-proxy.js").read_text().strip()
            self.wait_for_script(updated)
            rules = json.loads(updated.removeprefix("window.__IMAGE_PROXY_CONFIG__ = ").removesuffix(";"))["rules"]
            route = "/" + next(rule["route"] for rule in rules if rule["origin"].startswith("http:"))
            # 新路径即时启用，旧页面的旧版本路径拒绝回源，不能误发给新目标。
            self.assertEqual(self.request(self.prefix("mo") + "images/2026/12/04/original.png")[0], 404)
            status, headers, body = self.request(route + "/changed/original.png")
            self.assertEqual(status, 200)
            self.assertEqual(headers["X-Test-Host"], "changed-supplier.test:8089")
            self.assertEqual(body, PNG)
            for source in changed["sources"]:
                source["enabled"] = False
            self.source.write_text(json.dumps(changed))
            PROXY.activate(self.source, self.runtime, containers)
            disabled = (self.runtime / "image-proxy/current/image-proxy.js").read_text().strip()
            self.wait_for_script(disabled)
            self.assertEqual(self.request(route + "/changed/original.png")[0], 404)
            self.assertEqual(json.loads(disabled.removeprefix("window.__IMAGE_PROXY_CONFIG__ = ").removesuffix(";"))["rules"], [])
            for container in containers:
                served = run("docker", "exec", container, "wget", "-qO-", "http://127.0.0.1:3000/image-proxy.js")
                self.assertEqual(served, disabled)
        finally:
            self.source.write_text(json.dumps(self.config))
            PROXY.activate(self.source, self.runtime, containers)
            self.wait_for_script(baseline.strip())

    @classmethod
    def wait_for_script(cls, expected):
        for _ in range(50):
            if cls.request("/image-proxy.js")[2].decode() == expected:
                return
            time.sleep(0.1)
        raise AssertionError("reload 后未观察到新配置脚本")

    def test_existing_spa_routes_remain_available(self):
        for path in ("/", "/canvas/", "/canvas/project-id", "/canvas/canvas/project-id", "/config.js", "/canvas/config.js"):
            self.assertEqual(self.request(path)[0], 200, path)


if __name__ == "__main__":
    unittest.main()
