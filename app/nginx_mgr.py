"""Nginx 管理：站点配置渲染（含 HTTP/3）、校验、reload、日志。

HTTP/3 要点（nginx 1.25.0+ 官方文档）
------------------------------------
* 必须编译进 --with-http_v3_module
* listen 443 quic 开启 QUIC 监听，UDP 端口与 HTTPS 端口保持一致
* reuseport 只能在同一个 端口 上出现一次 —— 面板自动挑一个站点持有
* HTTP/3 强制 TLS 1.3，所以必须配证书（没有真实证书就自签）
* 需要 Alt-Svc 响应头，浏览器才会在第二次访问时切到 h3
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from . import core, store, versions
from .core import NGINX_CONF, WWWLOGS, sh, write_file

CONF_D = NGINX_CONF / "conf.d"
GLOBAL_CONF = CONF_D / "00-quicpanel-global.conf"

GLOBAL_SNIPPET = """# QuicPanel 全局片段（放在 http{} 内）
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}

# HTTP/3 / QUIC 全局调优
quic_retry on;
quic_gso   on;
http3_max_concurrent_streams 256;

# 基础安全头
add_header X-Content-Type-Options nosniff always;
add_header X-Frame-Options SAMEORIGIN always;
add_header Referrer-Policy strict-origin-when-cross-origin always;
server_tokens off;
"""

REWRITE_PRESETS = {
    "none": {"title": "不使用", "rules": ""},
    "wordpress": {"title": "WordPress", "rules": """# WordPress 伪静态
location / {
    try_files $uri $uri/ /index.php?$args;
}
rewrite ^/wp-admin/$ /wp-admin/index.php last;"""},
    "laravel": {"title": "Laravel", "rules": """# Laravel 伪静态
location / {
    try_files $uri $uri/ /index.php?$query_string;
}"""},
    "thinkphp": {"title": "ThinkPHP", "rules": """# ThinkPHP 伪静态
location / {
    if (!-e $request_filename) {
        rewrite ^(.*)$ /index.php?s=$1 last;
    }
}"""},
    "discuz": {"title": "Discuz!", "rules": r"""# Discuz 伪静态
rewrite ^([^.]*)/topic-(.+)\.html$ $1/portal.php?mod=topic&topic=$2 last;
rewrite ^([^.]*)/article-([0-9]+)-([0-9]+)\.html$ $1/portal.php?mod=view&aid=$2&page=$3 last;
rewrite ^([^.]*)/forum-(\w+)-([0-9]+)\.html$ $1/forum.php?mod=forumdisplay&fid=$2&page=$3 last;
rewrite ^([^.]*)/thread-([0-9]+)-([0-9]+)-([0-9]+)\.html$ $1/forum.php?mod=viewthread&tid=$2&extra=page%3D$4&page=$3 last;
rewrite ^([^.]*)/space-(username|uid)-(.+)\.html$ $1/home.php?mod=space&$2=$3 last;"""},
    "dedecms": {"title": "DedeCMS", "rules": r"""# DedeCMS 伪静态
rewrite ^/list-([0-9]+)-([0-9]+)\.html$ /plus/list.php?tid=$1&PageNo=$2 last;
rewrite ^/view-([0-9]+)-([0-9]+)\.html$ /plus/view.php?aid=$1&pageno=$2 last;"""},
    "typecho": {"title": "Typecho", "rules": """# Typecho 伪静态
if (!-e $request_filename) {
    rewrite ^(.*)$ /index.php$1 last;
}"""},
    "nextcloud": {"title": "Nextcloud", "rules": """# Nextcloud 伪静态
location = /robots.txt { allow all; log_not_found off; access_log off; }
location = /.well-known/carddav { return 301 /remote.php/dav/; }
location = /.well-known/caldav  { return 301 /remote.php/dav/; }
location / { try_files $uri $uri/ /index.php$request_uri; }"""},
    "spa": {"title": "单页应用 SPA", "rules": """# 前端路由回退到 index.html
location / {
    try_files $uri $uri/ /index.html;
}"""},
}

# 兼容旧引用
REWRITES = {k: v["rules"] for k, v in REWRITE_PRESETS.items()}

REWRITE_DIR = CONF_D / "rewrite"


def rewrite_path(name: str) -> Path:
    return REWRITE_DIR / f"{slug(name)}.conf"


def ensure_site_rewrite(site: dict) -> None:
    """每个站点一个独立伪静态文件，改了立刻生效，不用重渲染主配置。"""
    REWRITE_DIR.mkdir(parents=True, exist_ok=True)
    path = rewrite_path(site["name"])
    if path.exists():
        return
    preset = site.get("rewrite") or "none"
    rules = REWRITE_PRESETS.get(preset, {}).get("rules", "")
    write_file(path, f"# 伪静态 · {site['name']} · 预设 {preset}\n{rules}\n")


def get_rewrite(name: str) -> dict:
    path = rewrite_path(name)
    return {"path": str(path), "content": path.read_text() if path.exists() else ""}


def save_rewrite(name: str, content: str) -> dict:
    REWRITE_DIR.mkdir(parents=True, exist_ok=True)
    path = rewrite_path(name)
    backup = None
    if path.exists():
        backup = path.with_suffix(".conf.bak")
        shutil.copy2(path, backup)
    write_file(path, content if content.endswith("\n") else content + "\n")
    test = sh(["nginx", "-t"], timeout=30)
    if test.ok:
        sh(["systemctl", "reload", "nginx"], timeout=30)
    return {"ok": test.ok, "path": str(path), "backup": str(backup) if backup else None,
            "output": test.text[-800:]}


def apply_preset(name: str, preset: str) -> dict:
    if preset not in REWRITE_PRESETS:
        return {"ok": False, "output": "未知预设"}
    rules = REWRITE_PRESETS[preset]["rules"]
    res = save_rewrite(name, f"# 伪静态 · {name} · 预设 {preset}\n{rules}\n")
    return {**res, "preset": preset, "title": REWRITE_PRESETS[preset]["title"]}


TEMPLATE = """# ============================================================
# 站点 {name}   由 QuicPanel 生成，请勿手改（改动会在下次保存时覆盖）
# 协议栈：HTTP/1.1 + HTTP/2 {http3_badge}
# ============================================================
server {{
    listen 80;
    listen [::]:80;
    server_name {domains};

{force_https}    access_log  {access_log} main;
    error_log   {error_log} warn;
    root {root};
    index {index};

    # WAF（规则见 WAF 页；文件里是注释说明未开启）
    include {waf_include};

{rewrite_80}
}}

server {{
    listen 443 ssl;
    listen [::]:443 ssl;
    http2 on;
{quic_listen}
    server_name {domains};

    access_log  {access_log} main;
    error_log   {error_log} warn;
    root {root};
    index {index};

    # WAF（规则见 WAF 页；文件里是注释说明未开启）
    include {waf_include};

    # 伪静态（独立文件，可在面板里编辑）
    include {rewrite_include};

    # ---- TLS ----
    ssl_certificate     {cert};
    ssl_certificate_key {key};
    ssl_protocols       TLSv1.2 TLSv1.3;
    ssl_ciphers         ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305;
    ssl_prefer_server_ciphers off;
    ssl_session_cache   shared:QP_SSL:10m;
    ssl_session_timeout 1d;
    ssl_session_tickets off;
    add_header Strict-Transport-Security "max-age=31536000" always;
{http3_head}
    # ---- 压缩与静态 ----
    gzip on;
    gzip_vary on;
    gzip_comp_level 5;
    gzip_min_length 1024;
    gzip_types text/plain text/css application/json application/javascript application/xml
               application/rss+xml image/svg+xml application/vnd.ms-fontobject font/ttf font/otf;

    location ~* \\.(?:css|js|mjs|png|jpe?g|gif|webp|avif|svg|ico|woff2?|ttf|otf|mp4|webm)$ {{
        @@WAF_CHAIN@@
        expires 30d;
        access_log off;
        add_header Cache-Control "public, max-age=2592000, immutable";
        try_files $uri =404;
    }}

    location ~ /\\.(?!well-known) {{
        deny all;
    }}
{body}
}}
"""


# ------------------------------------------------------------------ 工具
def slug(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9._-]+", "-", name.strip()).strip("-").lower()
    return s or "site"


def conf_path(name: str) -> Path:
    return CONF_D / f"{slug(name)}.conf"


def info() -> dict:
    data = versions.nginx_info()
    data["active"] = sh(["systemctl", "is-active", "nginx"], timeout=10).out.strip() == "active"
    data["conf_dir"] = str(CONF_D)
    data["include_ok"] = _include_ok()
    return data


def _include_ok() -> bool:
    conf = NGINX_CONF / "nginx.conf"
    if not conf.exists():
        return True  # 演示模式不校验
    text = conf.read_text(errors="replace")
    return bool(re.search(r"include\s+.*conf\.d/\*\.conf", text))


def ensure_global() -> None:
    """全局片段由 optimize 模块按面板参数渲染，这里只兜底。"""
    try:
        from . import optimize
        values = None
        if not GLOBAL_CONF.exists():
            write_file(GLOBAL_CONF, optimize.render_nginx_global(optimize.DEFAULTS))
            return
        values = optimize.DEFAULTS
    except Exception:  # noqa: BLE001
        pass
    if not GLOBAL_CONF.exists():
        write_file(GLOBAL_CONF, GLOBAL_SNIPPET)


# ------------------------------------------------------------------ 站点渲染
def _php_body(site: dict) -> str:
    ver = site.get("php_version") or "8.6"
    sock = f"/run/php/qp-{slug(site['name'])}-{ver}.sock"
    return f"""    # ---- PHP-FPM（站点独立进程池，互不影响）----
    location ~ [^/]\\.php(/|$) {{
        @@WAF_CHAIN@@
        fastcgi_pass unix:{sock};
        fastcgi_index index.php;
        fastcgi_split_path_info ^(.+?\\.php)(/.*)$;
        include fastcgi_params;
        fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;
        fastcgi_param PATH_INFO       $fastcgi_path_info;
        fastcgi_param HTTPS           $https if_not_empty;
        fastcgi_read_timeout 300s;
        fastcgi_buffer_size 128k;
        fastcgi_buffers 8 128k;
    }}
"""


def _proxy_body(site: dict) -> str:
    target = (site.get("proxy_pass") or "http://127.0.0.1:3000").rstrip("/")
    return f"""    # ---- 反向代理 ----
    location / {{
        @@WAF_CHAIN@@
        proxy_pass {target};
        proxy_http_version 1.1;
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade           $http_upgrade;
        proxy_set_header Connection        $connection_upgrade;
        proxy_read_timeout 300s;
        proxy_buffering off;
    }}
"""


def _static_body(site: dict) -> str:
    return """    location / {
        @@WAF_CHAIN@@
        try_files $uri $uri/ /index.html;
    }
"""


def render(site: dict, quic_owner: bool = False) -> str:
    http3 = bool(site.get("http3")) and bool(site.get("ssl"))
    listen = ""
    head = ""
    if http3:
        reuse = " reuseport" if quic_owner else ""
        listen = (f"    listen 443 quic{reuse};\n"
                  f"    listen [::]:443 quic{reuse};\n"
                  f"    http3 on;\n"
                  f"    ssl_early_data on;\n")
        head = ("    # ---- HTTP/3 ----\n"
                "    add_header Alt-Svc 'h3=\":443\"; ma=86400' always;\n")

    force = (f"    # 强制 HTTPS（.well-known 留给证书校验）\n"
             f"    location /.well-known/acme-challenge/ {{ root {core.BASE / 'wwwacme'}; }}\n"
             f"    location / {{ return 301 https://$host$request_uri; }}\n") \
        if site.get("force_https") else ""

    rw_path = str(rewrite_path(site["name"]))
    rewrite_80 = ("    # 强制 HTTPS 时 80 端口只做跳转，伪静态只在 443 生效"
                  if site.get("force_https")
                  else f"    # 伪静态（独立文件，可在面板里编辑）\n    include {rw_path};")

    body = {"php": _php_body, "proxy": _proxy_body, "static": _static_body}.get(
        site.get("kind") or "php", _php_body)(site)
    # WAF 判定链必须放在 location 里：放在 server 层时，nginx 的 if + error_page
    # 不会渲染自定义错误页（内部跳转会再次进入 if 判定），实测只有 location 层才稳。
    chain = str(NGINX_CONF / "conf.d" / "waf" / f"chain-{slug(site['name'])}.conf")
    chain_inc = f"include {chain};"
    body = body.replace("@@WAF_CHAIN@@", chain_inc)


    return TEMPLATE.format(
        name=site["name"],
        domains=" ".join(site["domains"].split()),
        access_log=str(WWWLOGS / f"{slug(site['name'])}.log"),
        error_log=str(WWWLOGS / f"{slug(site['name'])}.error.log"),
        root=site["root"].rstrip("/"),
        index=(site.get("index_files") or "index.php index.html").replace(",", " "),
        force_https=force,
        rewrite_include=rw_path,
        waf_include=str(NGINX_CONF / "conf.d" / "waf" / f"site-{slug(site['name'])}.conf"),
        rewrite_80=rewrite_80,
        quic_listen=listen,
        http3_head=head,
        http3_badge="+ HTTP/3 (QUIC)" if http3 else "",
        cert=site.get("cert_path") or str(core.SSL_DIR / "selfsigned.crt"),
        key=site.get("key_path") or str(core.SSL_DIR / "selfsigned.key"),
        body=body,
    ).replace("@@WAF_CHAIN@@", chain_inc)


# ------------------------------------------------------------------ 生效
def apply_all() -> core.Result:
    """渲染全部站点并 reload。HTTP/3 的 reuseport 只给第一个站点持有。"""
    ensure_global()
    sites = [s for s in _sync_sites() if s.get("enabled")]
    sites.sort(key=lambda s: slug(s["name"]))
    owner_taken = False

    wanted: set[Path] = set()
    for site in sites:
        ensure_site_rewrite(site)
        owner = False
        if site.get("http3") and site.get("ssl") and not owner_taken:
            owner, owner_taken = True, True
        path = conf_path(site["name"])
        text = render(site, owner)
        if not path.exists() or path.read_text() != text:
            if path.exists():
                shutil.copy2(path, path.with_suffix(".conf.bak"))
            write_file(path, text)
        wanted.add(path)

    for stale in CONF_D.glob("*.conf"):
        if stale.name.startswith("00-"):
            continue
        if stale not in wanted:
            stale.rename(stale.with_suffix(".conf.disabled"))

    test = sh(["nginx", "-t"], timeout=30)
    if not test.ok:
        return test
    return sh(["systemctl", "reload", "nginx"], timeout=30)


_site_cache: list[dict] = []


def _sync_sites() -> list[dict]:
    """由 api 层调用 apply 前把数据库站点灌进来（避免循环导入）。"""
    return _site_cache


def set_sites(sites: list[dict]) -> None:
    global _site_cache
    _site_cache = sites


def reload_with(sites: list[dict]) -> core.Result:
    set_sites(sites)
    return apply_all()


def remove_conf(name: str) -> None:
    path = conf_path(name)
    if path.exists():
        path.unlink()
    rw = rewrite_path(name)
    if rw.exists():
        rw.unlink()


def tail_log(name: str, kind: str = "access", lines: int = 200) -> str:
    s = slug(name)
    path = WWWLOGS / (f"{s}.error.log" if kind == "error" else f"{s}.log")
    return core.read_tail(path, lines)


def h3_selfcheck() -> dict:
    """HTTP/3 自检：模块、证书、UDP 端口、Alt-Svc。"""
    nginx = versions.nginx_info()
    sites = _site_cache
    h3_sites = [s for s in sites if s.get("http3") and s.get("ssl") and s.get("enabled")]
    udp = sh(["ss", "-lunp"], timeout=10).out
    return {
        "module": nginx.get("http_v3", False),
        "openssl": nginx.get("openssl"),
        "quic_listening": "443" in udp,
        "udp_open": "443" in udp,
        "sites": len(h3_sites),
        "cert_ready": all(s.get("cert_path") for s in h3_sites) if h3_sites else False,
    }
