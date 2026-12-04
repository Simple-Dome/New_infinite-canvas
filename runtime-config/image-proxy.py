#!/usr/bin/env python3
"""由管理员配置生成固定目标转发；在宿主机运行，不需要向 Nginx 镜像安装 Python。"""

import argparse
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit


TOKENS = {"year": "[0-9]{4}", "month": "[0-9]{2}", "day": "[0-9]{2}", "file": "[A-Za-z0-9_-]+", "token": "[A-Za-z0-9_-][A-Za-z0-9_.-]*"}
FILES = ("http.conf", "server.conf", "image-proxy.js", "image-sources.json")
MOUNT = "/etc/infinite-canvas/image-proxy/current"


def load_config(path):
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("配置含重复字段")
            result[key] = value
        return result

    config = json.loads(Path(path).read_text(), object_pairs_hook=unique_keys)
    if not isinstance(config, dict) or set(config) != {"sources"} or not isinstance(config["sources"], list):
        raise ValueError("配置必须只包含 sources 数组")
    sources, ids, matches = [], set(), set()
    for source in config["sources"]:
        if not isinstance(source, dict) or set(source) != {"id", "enabled", "origin", "path", "preview"}:
            raise ValueError("每项必须包含 id、enabled、origin、path、preview")
        name, origin, path = (source[key] for key in ("id", "origin", "path"))
        if not isinstance(name, str) or not re.fullmatch("[a-z][a-z0-9-]*", name) or name in ids:
            raise ValueError("来源 id 必须唯一，且只含小写字母、数字、连字符")
        if type(source["enabled"]) is not bool or type(source["preview"]) is not bool:
            raise ValueError("enabled、preview 必须是布尔值")
        if not isinstance(origin, str) or not re.fullmatch(r"https?://[A-Za-z0-9.-]+(?::[0-9]+)?", origin):
            raise ValueError("origin 必须是无路径、凭据、查询串的 HTTP(S) 地址")
        url = urlsplit(origin)
        host, port = url.hostname, url.port
        if not host or origin != f"{url.scheme}://{host}" + (f":{port}" if port is not None else ""):
            raise ValueError("origin 必须使用规范的小写主机名和端口")
        if port is not None and (not port or port == (443 if url.scheme == "https" else 80)):
            raise ValueError("默认端口请省略；其他端口必须有效")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r"(?=.+[A-Za-z])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z](?:[a-z0-9-]*[a-z0-9])?", host) or host.endswith((".localhost", ".local", ".internal")):
                raise ValueError("只允许明确的公网域名或公网 IPv4")
        else:
            if address.version != 4 or not address.is_global:
                raise ValueError("不允许回环、内网或特殊用途 IP")
        pattern = path_pattern(path)
        if (origin, path) in matches:
            raise ValueError("来源地址和路径重复")
        ids.add(name)
        matches.add((origin, path))
        sources.append({**source, "pattern": pattern})
    return sources


def path_pattern(path):
    if not isinstance(path, str) or not path.startswith("/") or "//" in path:
        raise ValueError("path 必须是绝对图片路径模板")
    parts = re.split(r"(\{[a-z]+\})", path)
    pattern = ""
    for part in parts:
        if part.startswith("{") and part.endswith("}"):
            if part[1:-1] not in TOKENS:
                raise ValueError("未知路径占位符")
            pattern += TOKENS[part[1:-1]]
        elif not re.fullmatch(r"[A-Za-z0-9_./-]*", part):
            raise ValueError("路径只允许普通字符和已定义占位符")
        else:
            pattern += re.escape(part)
    if any(segment in (".", "..") for segment in path.split("/")) or path.endswith("/"):
        raise ValueError("路径不能包含点目录或以斜杠结束")
    return pattern


def render(sources):
    revision = hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()
    rules, maps, locations = [], [], []
    for index, source in enumerate(sources):
        if not source["enabled"]:
            continue
        name, origin, pattern = (source[key] for key in ("id", "origin", "pattern"))
        route = f"_image/{revision}/{name}"
        variable = f"image_proxy_{index}_uri"
        capture = f"image_proxy_{index}_content"
        maps.append(f'''map $request_uri ${variable} {{
    default "";
    "~^/(?:canvas/)?{route}(?<{capture}>{pattern}(?:[?].*)?)$" ${capture};
}}
''')
        host = urlsplit(origin).hostname
        tls = f'''    proxy_ssl_server_name on;
    proxy_ssl_name {host};
    proxy_ssl_verify on;
    proxy_ssl_verify_depth 4;
    proxy_ssl_trusted_certificate /etc/ssl/certs/ca-certificates.crt;
''' if origin.startswith("https:") else ""
        locations.append(f'''location ~ ^/(?:canvas/)?{route}/ {{
    if (${variable} = "") {{ return 404; }}
    limit_except GET {{ deny all; }}
    resolver 127.0.0.11;
    proxy_pass {origin}${variable};
{tls}    proxy_set_header Host {urlsplit(origin).netloc};
    proxy_pass_request_headers off;
    proxy_pass_request_body off;
    proxy_set_header Content-Length "";
    proxy_buffering off;
    proxy_hide_header Access-Control-Allow-Origin;
    proxy_hide_header Access-Control-Allow-Credentials;
    proxy_hide_header Access-Control-Allow-Headers;
    proxy_hide_header Access-Control-Allow-Methods;
    proxy_hide_header Access-Control-Expose-Headers;
    proxy_hide_header Access-Control-Max-Age;
    proxy_hide_header Set-Cookie;
    proxy_ignore_headers X-Accel-Redirect;
    proxy_redirect off;
    proxy_intercept_errors on;
    error_page 301 302 303 307 308 =502 @image_proxy_redirect_rejected;
    add_header Content-Disposition attachment always;
    add_header Content-Security-Policy "default-src 'none'; sandbox" always;
    add_header X-Content-Type-Options nosniff always;
    access_log off;
    error_log /dev/null;
}}
''')
        rules.append({"origin": origin, "pattern": f"^{pattern}$", "route": route, "preview": source["preview"]})
    javascript = "window.__IMAGE_PROXY_CONFIG__ = " + json.dumps({"revision": revision, "rules": rules}, separators=(",", ":")).replace("$", "\\u0024") + ";\n"
    # Nginx 单引号字符串中的反斜杠需要额外转义，返回值与静态脚本保持一致。
    literal = javascript.rstrip().replace("\\", "\\\\").replace("'", "\\'")
    for path in ("/image-proxy.js", "/canvas/image-proxy.js"):
        locations.append(f'''location = {path} {{
    default_type application/javascript;
    add_header Cache-Control "no-store";
    return 200 '{literal}';
}}
''')
    locations.append('''location ~ ^/(?:canvas/)?_image/ {
    access_log off;
    error_log /dev/null;
    return 404;
}
location @image_proxy_redirect_rejected {
    access_log off;
    return 502;
}
''')
    header = "# Generated by image-proxy.py; edit image-sources.json instead.\n"
    snapshot = {"sources": [{key: value for key, value in source.items() if key != "pattern"} for source in sources]}
    return revision, {"http.conf": header + "\n".join(maps), "server.conf": header + "\n".join(locations), "image-proxy.js": javascript, "image-sources.json": json.dumps(snapshot, indent=2) + "\n"}


def write_files(directory, files):
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (directory / name).write_text(content)


def switch_link(current, target):
    temporary = current.with_name("current.next")
    if temporary.exists() or temporary.is_symlink():
        raise ValueError("存在未处理的 current.next，请先检查")
    temporary.symlink_to(target)
    os.replace(temporary, current)


def docker(container, *args):
    return subprocess.check_output(["docker", "exec", container, *args], stderr=subprocess.STDOUT, text=True)


def activate(config, directory, containers):
    revision, files = render(load_config(config))
    base = directory.resolve() / "image-proxy"
    base.mkdir(parents=True, exist_ok=True)
    with (base / ".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = base / "current"
        if current.exists() and not current.is_symlink():
            raise ValueError("current 必须是工具管理的符号链接")
        previous = os.readlink(current) if current.is_symlink() else None
        if previous and (not re.fullmatch(r"revisions/[0-9a-f]{64}", previous) or not all((current / name).is_file() for name in FILES)):
            raise ValueError("活动配置损坏或不属于本工具，拒绝覆盖")
        if previous:
            old_revision, old_files = render(load_config(current / "image-sources.json"))
            if previous != "revisions/" + old_revision or any((current / name).read_text() != value for name, value in old_files.items()):
                raise ValueError("活动配置内容异常，拒绝覆盖")
        if not containers and previous:
            raise ValueError("已有配置请使用 apply，并明确列出需要 reload 的容器")
        if containers and not previous:
            raise ValueError("首次使用请先 prepare，再挂载目录启动支持配置的新镜像")
        candidate = base / "revisions" / revision
        if candidate.exists():
            if any(not (candidate / name).is_file() or (candidate / name).read_text() != content for name, content in files.items()):
                raise ValueError("已存在的配置版本内容异常，拒绝覆盖")
        else:
            candidate.parent.mkdir(exist_ok=True)
            temporary = Path(tempfile.mkdtemp(prefix="candidate-", dir=candidate.parent))
            write_files(temporary, files)
            temporary.chmod(0o755)
            os.replace(temporary, candidate)
        for container in containers:
            if docker(container, "readlink", "/etc/nginx/image-proxy").strip() != MOUNT:
                raise ValueError("容器未使用挂载的图片配置，拒绝应用")
        switch_link(current, str(candidate.relative_to(base)))
        reloading = False
        try:
            for container in containers:
                if docker(container, "cat", MOUNT + "/image-proxy.js") != files["image-proxy.js"]:
                    raise ValueError("容器挂载与目标配置目录不一致")
                docker(container, "nginx", "-t")
            reloading = True
            for container in containers:
                docker(container, "nginx", "-s", "reload")
        except Exception:
            if previous:
                switch_link(current, previous)
            else:
                current.unlink()
            if reloading:
                failures = []
                for container in containers:
                    try:
                        docker(container, "nginx", "-t")
                        docker(container, "nginx", "-s", "reload")
                    except Exception:
                        failures.append(container)
                if failures:
                    raise RuntimeError("旧配置已恢复，但部分容器回滚 reload 失败，请人工检查") from None
            raise
    return revision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("check", "render", "prepare", "apply"):
        command = commands.add_parser(name)
        command.add_argument("config", type=Path)
        if name == "render":
            command.add_argument("output", type=Path)
        if name in ("prepare", "apply"):
            command.add_argument("--directory", required=True, type=Path, help="挂载到 /etc/infinite-canvas 的宿主机目录")
        if name == "apply":
            command.add_argument("--container", action="append", required=True, help="重复列出本次需要校验和 reload 的 Canvas 容器")
    args = parser.parse_args()
    sources = load_config(args.config)
    if args.action == "check":
        print(f"配置有效，启用 {sum(source['enabled'] for source in sources)} 个图片来源")
    elif args.action == "render":
        _, files = render(sources)
        write_files(args.output, files)
        print("已生成浏览器和 Nginx 配置")
    else:
        containers = list(dict.fromkeys(args.container)) if args.action == "apply" else []
        revision = activate(args.config, args.directory, containers)
        print("配置已准备" if not containers else "配置已校验并发出平滑 reload，请检查 /image-proxy.js 后刷新网页")
        print("revision=" + revision)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        # 不打印 Nginx 完整诊断，避免 signed URL、其他站点配置等落入命令输出。
        print("配置操作失败：" + (str(error) if isinstance(error, (ValueError, RuntimeError)) else "请检查配置、Docker 和目标容器状态"), file=sys.stderr)
        sys.exit(1)
