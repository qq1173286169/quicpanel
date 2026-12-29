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

import json
import re
import shutil
import sqlite3
import time
from pathlib import Path

from . import core, panelcfg, store, versions
from .core import DB_FILE, NGINX_CONF, WWWLOGS, sh, write_file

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

# 伪静态预设本身会写一个 location /，站点 body 里也有一个 —— 同时出现 nginx 会报
# duplicate location "/"（编译不过、reload 失败）。所以按站点类型限制可用预设，
# 渲染时再做一层兜底：真撞上就丢掉 body 自带的 location /，让伪静态接管。
PRESET_KINDS: dict[str, tuple[str, ...]] = {
    "none": ("php", "static", "proxy"),
    "spa": ("php", "static"),
    "wordpress": ("php",), "laravel": ("php",), "thinkphp": ("php",),
    "nextcloud": ("php",), "discuz": ("php",), "dedecms": ("php",), "typecho": ("php",),
}
ROOT_LOC_PRESETS = {"wordpress", "laravel", "thinkphp", "nextcloud", "spa"}


def preset_kinds(preset: str) -> tuple[str, ...]:
    return PRESET_KINDS.get(preset, ("php",))


def preset_allowed(kind: str, preset: str) -> bool:
    return (kind or "php") in preset_kinds(preset)


def _strip_root_loc(body: str) -> str:
    """把 body 里顶层 `location / { ... }` 整段去掉（缩进 4 空格，嵌套按花括号配对）。"""
    lines = body.splitlines()
    out, skip, depth = [], False, 0
    for ln in lines:
        if not skip and ln.strip() == "location / {":
            skip, depth = True, 0
        if skip:
            depth += ln.count("{") - ln.count("}")
            if depth <= 0 and "}" in ln:
                skip = False
            continue
        out.append(ln)
    return "\n".join(out)

# ------------------------------------------------------------------ 统计探针
_STAT_CACHE: dict = {"ts": 0.0, "cfg": {}}


def stat_cfg(force: bool = False) -> dict:
    """探针配置（settings.stats）。nginx_mgr 是同步渲染，这里直接短查询一下，带 5 秒缓存。"""
    now = time.time()
    if not force and now - _STAT_CACHE["ts"] < 5 and _STAT_CACHE["cfg"]:
        return _STAT_CACHE["cfg"]
    cfg: dict = {"enabled": True, "sites": {}}
    try:
        with sqlite3.connect(DB_FILE) as db:
            row = db.execute("SELECT value FROM settings WHERE key='stats'").fetchone()
        if row and row[0]:
            data = json.loads(row[0]) or {}
            cfg.update({k: v for k, v in data.items() if k in ("enabled", "sites", "inject")})
    except Exception:  # noqa: BLE001
        pass
    _STAT_CACHE.update(ts=now, cfg=cfg)
    return cfg


def stat_enabled(site: dict) -> bool:
    cfg = stat_cfg()
    if not cfg.get("enabled", True):
        return False
    return bool((cfg.get("sites") or {}).get(slug(site["name"]), {}).get("on", True))


def _panel_base() -> str:
    cfg = panelcfg.load()
    scheme = "https" if cfg.get("https") else "http"
    return f"{scheme}://127.0.0.1:{int(cfg.get('port') or 8888)}"


def _stat_locs(site: dict) -> str:
    """探针的两个入口：同源、免登录，走站点自己的域名，不受面板安全入口影响。"""
    if not stat_enabled(site):
        return ""
    base = _panel_base()
    ssl_extra = "        proxy_ssl_verify off;\n" if base.startswith("https") else ""
    return f"""    # ---- 访问统计探针（QuicPanel 前端上报，比日志准）----
    location = /__qp_stat.js {{
        proxy_pass {base}/__qp_stat.js;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
{ssl_extra}        expires 10m;
        access_log off;
    }}
    location = /__qp_stat/hit {{
        proxy_pass {base}/api/stat/hit?site={slug(site['name'])};
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
{ssl_extra}        access_log off;
    }}
"""


STAT_SUB = """        # 探针注入：HTML 不能 gzip，否则 sub_filter 不生效
        gzip off;
        # 只往 </head> 前插一次，避免同一页被注入两遍（脚本会执行两次、PV 翻倍）
        sub_filter '</head>' '<script src="/__qp_stat.js" defer></script></head>';
        sub_filter_once on;"""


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
{tls_block}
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

{stat_locs}{body}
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


def set_worker_connections(n: int) -> dict:
    """把优化页调的 worker_connections 真正写进 nginx.conf 的 events 块。

    这是「设置到底有没有生效」里最容易漏的一处：参数在库里改了、nginx 也 reload 了，
    但如果只写 conf.d 片段，events{} 里的老值并不会变，面板看着改了、实际没改。
    """
    n = int(n)
    conf = NGINX_CONF / "nginx.conf"
    if not conf.exists():
        return {"ok": False, "skipped": True, "detail": "nginx.conf 不存在，跳过 events 调整"}
    text = conf.read_text(errors="replace")
    if re.search(r"worker_connections\s+\d+\s*;", text):
        new = re.sub(r"(worker_connections\s+)\d+(\s*;)", rf"\g<1>{n}\g<2>", text, count=1)
    elif re.search(r"events\s*\{", text):
        new = re.sub(r"(events\s*\{)", rf"\1\n    worker_connections {n};", text, count=1)
    else:
        return {"ok": False, "skipped": True, "detail": "nginx.conf 里没有 events 块"}
    if new != text:
        shutil.copy2(conf, conf.with_suffix(".conf.qpbak"))
        write_file(conf, new)
    return {"ok": True, "detail": f"events.worker_connections = {n}"}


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
def _php_body(site: dict, stat: bool = False) -> str:
    ver = site.get("php_version") or "8.6"
    sock = f"/run/php/qp-{slug(site['name'])}-{ver}.sock"
    stat_block = ("\n" + STAT_SUB + "\n") if stat else ""
    stat_html = f"""    # 纯 HTML 页面也注入探针（PHP 站里 .html 不走 FPM）
    location ~* \\.html?$ {{
        @@WAF_CHAIN@@
{STAT_SUB}
        try_files $uri =404;
    }}
""" if stat else ""
    return stat_html + f"""    # ---- PHP-FPM（站点独立进程池，互不影响）----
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
        fastcgi_buffers 8 128k;{stat_block}
    }}
"""


def _proxy_body(site: dict, stat: bool = False) -> str:
    target = (site.get("proxy_pass") or "http://127.0.0.1:3000").rstrip("/")
    stat_block = ("\n" + STAT_SUB + "\n") if stat else ""
    enc = '        proxy_set_header Accept-Encoding "";   # 上游别压缩，sub_filter 才能注入\n' if stat else ""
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
{enc}{stat_block}
    }}
"""


def _static_body(site: dict, stat: bool = False) -> str:
    html_loc = "" if not stat else f"""    # HTML 走这里：关 gzip 才能注入探针
    location ~* \\.html?$ {{
        @@WAF_CHAIN@@
{STAT_SUB}
        try_files $uri =404;
    }}
"""
    return html_loc + """    location / {
        @@WAF_CHAIN@@
        try_files $uri $uri/ /index.html;
    }
"""


PANEL_H3_CONF = CONF_D / "00-quicpanel-panel.conf"
PANEL_H3_DEFAULT_PORT = 8443


def panel_h3_conf(panel_port: int, port: int = PANEL_H3_DEFAULT_PORT,
                  panel_tls: bool = False) -> str:
    """面板自己也走 HTTP/3：Nginx 在独立端口收 TLS/H3，再反代回本机面板端口。

    独立端口的理由：443 已经被站点占用，且 `reuseport` 同一端口只能出现一次，
    面板另起一个端口最稳，也不会和站点抢 server_name。
    """
    crt, key = core.SSL_DIR / "panel.crt", core.SSL_DIR / "panel" / "selfsigned.key"
    return f"""# 面板 HTTP/3 入口（由 QuicPanel 生成，改这行以上的内容会被覆盖）
# 浏览器首次访问会拿到 Alt-Svc，之后自动升级到 h3；不支持 UDP 的环境自动回退 h2。
server {{
    listen {port} ssl;
    listen [::]:{port} ssl;
    listen {port} quic reuseport;
    listen [::]:{port} quic reuseport;
    http2 on;
    http3 on;
    quic_retry on;
    quic_gso on;
    http3_max_concurrent_streams 256;
    ssl_early_data on;

    server_name _;

    ssl_certificate     {crt};
    ssl_certificate_key {key};
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_session_cache shared:QP_PANEL:10m;
    ssl_session_timeout 1d;

    add_header Alt-Svc 'h3=":{port}"; ma=86400; persist=1' always;
    add_header Strict-Transport-Security "max-age=15552000" always;
    add_header X-Frame-Options SAMEORIGIN always;

    location / {{
        proxy_pass {"https" if panel_tls else "http"}://127.0.0.1:{panel_port};
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_ssl_verify off;          # 面板自签证书，回源不校验证书链
        proxy_set_header Early-Data $ssl_early_data;
        proxy_buffering off;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }}
}}
"""


def panel_h3_apply(on: bool, panel_port: int, port: int = PANEL_H3_DEFAULT_PORT,
                   panel_tls: bool = False) -> dict:
    """开/关面板 H3 入口，改完做 nginx -t + reload。"""
    if on:
        if not (1 <= int(port) <= 65535):
            return {"ok": False, "output": "端口不合法"}
        if int(port) == 443:
            return {"ok": False, "output": "443 留给站点，面板 H3 请用别的端口（默认 8443）"}
        try:
            from . import cert_mgr
            cert_mgr.write_selfsigned_default()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "output": f"证书准备失败：{exc}"}
        write_file(PANEL_H3_CONF, panel_h3_conf(panel_port, int(port), panel_tls))
        txt = panel_h3_conf(panel_port, int(port), panel_tls)
    else:
        txt = ""
        if PANEL_H3_CONF.exists():
            PANEL_H3_CONF.unlink()
    test = sh(["nginx", "-t"], timeout=30)
    if not test.ok:
        # 语法不过就回滚，别把线上 nginx 弄挂
        if on:
            if PANEL_H3_CONF.exists():
                PANEL_H3_CONF.unlink()
        elif txt:
            write_file(PANEL_H3_CONF, txt)
        return {"ok": False, "output": (test.stderr or test.stdout or "")[-600:]}
    sh(["nginx", "-s", "reload"], timeout=30)
    return {"ok": True, "output": "已生效" if on else "已关闭", "port": int(port) if on else 0}


def panel_h3_state(panel_port: int) -> dict:
    txt = PANEL_H3_CONF.read_text(errors="replace") if PANEL_H3_CONF.exists() else ""
    port = PANEL_H3_DEFAULT_PORT
    m = re.search(r"listen (\d+) quic", txt)
    if m:
        port = int(m.group(1))
    return {"on": bool(txt), "port": port if txt else 0, "panel_port": panel_port,
            "conf": str(PANEL_H3_CONF), "cert": str(core.SSL_DIR / "panel.crt")}


# ------------------------------------------------------------- 站点 TLS 版本
TLS_ALL = ("1.0", "1.1", "1.2", "1.3")
TLS_DEFAULT = "1.1,1.2,1.3"

# 现代套件：只给 TLS1.2 / 1.3 用的 AEAD 套件
MODERN_CIPHERS = ("ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:"
                  "ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305")
# 老设备套件：TLS1.0/1.1 也要能协商（含 CBC-SHA1，仅这些版本会用到）
LEGACY_CIPHERS = ("ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:"
                  "ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384:"
                  "ECDHE-RSA-AES128-SHA256:ECDHE-RSA-AES256-SHA384:"
                  "ECDHE-RSA-AES128-SHA:ECDHE-RSA-AES256-SHA:"
                  "AES128-GCM-SHA256:AES256-GCM-SHA384:AES128-SHA:AES256-SHA:AES128-SHA256")


def tls_versions(site: dict) -> list[str]:
    """站点允许的 TLS 版本（按 1.0→1.3 排序，至少保证有一个）。"""
    raw = (site.get("tls_versions") or TLS_DEFAULT)
    picked = {x.strip() for x in str(raw).split(",")}
    out = [v for v in TLS_ALL if v in picked]
    return out or ["1.2", "1.3"]


def tls_block(site: dict) -> str:
    """生成 vhost 里的 ssl_protocols / ssl_ciphers 段。

    TLS1.0/1.1 需要老套件 + 放宽 OpenSSL 安全等级（3.x 默认 @SECLEVEL=2 会直接拒掉
    这两档），所以按版本组合出对应套件；1.0 要 SECLEVEL=0，1.1 用 1 即可。
    HTTP/3 走 QUIC，协议规定只能用 TLS1.3，与这里的开关互不影响。
    """
    vers = tls_versions(site)
    # TLS1.0 在 nginx/OpenSSL 里的关键字是 TLSv1（没有 ".0"），其余按 TLSv1.x
    proto = " ".join(("TLSv1" if v == "1.0" else "TLSv" + v) for v in vers)
    legacy = any(v in ("1.0", "1.1") for v in vers)
    lines = ["    # ---- TLS（面板可逐版本开关）----",
             f"    # 允许：TLS {' / '.join(vers)}"
             + ("；HTTP/3(QUIC) 固定 TLS1.3" if site.get("http3") and site.get("ssl") else "")]
    lines.append(f"    ssl_protocols {proto};")
    if legacy:
        seclevel = "0" if "1.0" in vers else "1"
        lines.append(f"    ssl_ciphers {LEGACY_CIPHERS}@SECLEVEL={seclevel};")
        lines.append("    # 老版本客户端优先用服务端决定的套件")
        lines.append("    ssl_prefer_server_ciphers on;")
    else:
        lines.append(f"    ssl_ciphers {MODERN_CIPHERS};")
        lines.append("    ssl_prefer_server_ciphers off;")
    return "\n".join(lines) + "\n"


def render(site: dict, quic_owner: bool = False) -> str:
    http3 = bool(site.get("http3")) and bool(site.get("ssl"))
    listen = ""
    head = ""
    if http3:
        reuse = " reuseport" if quic_owner else ""
        listen = (f"    listen 443 quic{reuse};\n"
                  f"    listen [::]:443 quic{reuse};\n"
                  f"    http3 on;\n"
                  # 0-RTT：回访直接带数据，省一个往返
                  f"    ssl_early_data on;\n"
                  # 抗放大攻击，QUIC 握手要求客户端先证明地址可达
                  f"    quic_retry on;\n"
                  # UDP GSO 批量发包，吞吐更高
                  f"    quic_gso on;\n"
                  # 单连接并发流上限（默认 100 偏保守，HTTP/3 站点吃多资源容易排队）
                  f"    http3_max_concurrent_streams 256;\n")
        head = ("    # ---- HTTP/3（优先使用，浏览器首次回退 h2，之后自动走 h3）----\n"
                "    add_header Alt-Svc 'h3=\":443\"; ma=86400; persist=1' always;\n"
                '    add_header Alt-Used "h3" always;\n'
                "    # 告诉后端这是 0-RTT 重放风险请求（PHP 侧可据此拒绝非幂等请求）\n"
                "    add_header Early-Data $ssl_early_data always;\n")

    force = (f"    # 强制 HTTPS（.well-known 留给证书校验）\n"
             f"    location /.well-known/acme-challenge/ {{ root {core.BASE / 'wwwacme'}; }}\n"
             f"    location / {{ return 301 https://$host$request_uri; }}\n") \
        if site.get("force_https") else ""

    rw_path = str(rewrite_path(site["name"]))
    rewrite_80 = ("    # 强制 HTTPS 时 80 端口只做跳转，伪静态只在 443 生效"
                  if site.get("force_https")
                  else f"    # 伪静态（独立文件，可在面板里编辑）\n    include {rw_path};")

    rw_file = rewrite_path(site["name"])
    rw_text = rw_file.read_text(errors="replace") if rw_file.exists() else ""
    if (site.get("kind") or "php") != "php" and "location / {" in rw_text:
        pass  # 下面 body 生成完再统一处理

    stat_on = stat_enabled(site)
    body = {"php": _php_body, "proxy": _proxy_body, "static": _static_body}.get(
        site.get("kind") or "php", _php_body)(site, stat_on)
    # WAF 判定链必须放在 location 里：放在 server 层时，nginx 的 if + error_page
    # 不会渲染自定义错误页（内部跳转会再次进入 if 判定），实测只有 location 层才稳。
    chain = str(NGINX_CONF / "conf.d" / "waf" / f"chain-{slug(site['name'])}.conf")
    chain_inc = f"include {chain};"
    if (site.get("kind") or "php") != "php" and "location / {" in rw_text and "location / {" in body:
        body = _strip_root_loc(body)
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
        stat_locs=_stat_locs(site),
        rewrite_80=rewrite_80,
        quic_listen=listen,
        http3_head=head,
        http3_badge="+ HTTP/3 (QUIC)" if http3 else "",
        tls_block=tls_block(site),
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
