"""Run with python3; needs Docker and openssl, uses no real provider requests or keys."""

import base64
import http.client
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
import uuid


ROOT = Path(__file__).resolve().parents[2]
IMAGE = os.environ.get("NGINX_TEST_IMAGE", "nginx:1.27-alpine")
HOST = "multimodal.vibelearning.top"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a+XcAAAAASUVORK5CYII=")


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
    access_log off;
    add_header Access-Control-Allow-Origin * always;
    add_header Set-Cookie supplier=private always;
    add_header X-Test-Uri $request_uri always;
    add_header X-Test-Host $http_host always;
    add_header X-Test-Authorization $http_authorization always;
    add_header X-Test-Cookie $http_cookie always;
    location = /images/2026/12/04/redirect.png {{ return 302 http://blocked.invalid/; }}
    location = /images/2026/12/04/missing.png {{ return 404; }}
    location /images/ {{
        types {{ }}
        default_type image/png;
        root /fixture;
        try_files /image.png =404;
    }}
}}
""")
        proxy_config = cls.folder / "proxy.conf"
        proxy_config.write_text((ROOT / "nginx.conf").read_text().replace("proxy_pass http://70.39.183.98:8088", "resolver 127.0.0.11;\n        proxy_pass http://http-supplier:8088"))
        cls.start("--network-alias", HOST, "--network-alias", "http-supplier", "-v", f"{cls.folder}:/fixture:ro",
                  "-v", f"{cls.folder / 'upstream.conf'}:/etc/nginx/conf.d/default.conf:ro")
        cls.proxy = cls.start("-p", "127.0.0.1::3000", "-v", f"{proxy_config}:/etc/nginx/conf.d/default.conf:ro",
                             "-v", f"{cls.folder / 'static'}:/usr/share/nginx/html:ro",
                             "-v", f"{cls.folder / 'cert.pem'}:/etc/ssl/certs/ca-certificates.crt:ro")
        cls.port = int(run("docker", "port", cls.proxy, "3000/tcp").rsplit(":", 1)[1])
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
    def start(cls, *args):
        container = run("docker", "run", "-d", "--network", cls.network, *args, "--entrypoint", "nginx", IMAGE, "-g", "daemon off;")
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
            path = base + "_image/vibelearning/v1/images/content/signed.token?signature=a%2Fb%2B%3D&part=1&part=2"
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
            prefix = base + "_image/vibelearning/"
            for path in ("https://evil.test/image", "v1/models", "v1/images/content/", "v1/images/content/token/extra",
                         "v1/images/content/../models", "v1/images/content/token%2F..%2Fmodels", "v1/images/content/%252e%252e%252fmodels"):
                self.assertEqual(self.request(prefix + path)[0], 404, path)
            for method in ("POST", "PUT", "DELETE", "OPTIONS"):
                self.assertEqual(self.request(prefix + "v1/images/content/token", method)[0], 403)

    def test_redirects_errors_and_internal_redirect_headers(self):
        prefix = "/_image/vibelearning/v1/images/content/"
        status, headers, _ = self.request(prefix + "redirect?signature=synthetic-secret")
        self.assertEqual(status, 502)
        self.assertIsNone(headers.get("Location"))
        self.assertEqual(self.request(prefix + "missing")[0], 404)
        self.assertEqual(self.request(prefix + "accel")[2], PNG)
        self.assertNotIn("synthetic-secret", run("docker", "logs", self.proxy))

    def test_http_supplier_bytes_query_and_credentials(self):
        for base in ("/", "/canvas/"):
            path = base + "_image/mo/images/2026/12/04/original-image.png?signature=a%2Fb%3D&part=1&part=2"
            status, headers, body = self.request(path, headers={"Authorization": "Bearer synthetic", "Cookie": "canvas=synthetic"})
            self.assertEqual(status, 200)
            self.assertEqual(body, PNG)
            self.assertEqual(headers["X-Test-Uri"], path.split("/mo", 1)[1])
            self.assertEqual(headers["X-Test-Host"], "70.39.183.98:8088")
            for name in ("Access-Control-Allow-Origin", "Set-Cookie", "X-Test-Authorization", "X-Test-Cookie"):
                self.assertIsNone(headers.get(name))
            self.assertIn("sandbox", headers["Content-Security-Policy"])
            self.assertEqual(self.request(path, "HEAD")[2], b"")

    def test_http_supplier_rejects_other_paths_methods_and_redirects(self):
        for base in ("/", "/canvas/"):
            prefix = base + "_image/mo/"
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

    def test_existing_spa_routes_remain_available(self):
        for path in ("/", "/canvas/", "/canvas/project-id", "/canvas/canvas/project-id", "/config.js", "/canvas/config.js"):
            self.assertEqual(self.request(path)[0], 200, path)


if __name__ == "__main__":
    unittest.main()
