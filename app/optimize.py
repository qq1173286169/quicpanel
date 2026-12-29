"""全局优化参数：面板里能直接调 Nginx / PHP / MySQL / 内核默认值。

三档预设 + 逐项可调，落盘位置：
  Nginx —— /etc/nginx/conf.d/00-quicpanel-global.conf
  PHP   —— /www/server/php/<ver>/lib/php.ini
  MySQL —— /etc/my.cnf.d/quicpanel.cnf
  内核  —— /etc/sysctl.d/99-quicpanel.conf
每一项都写清"改它有什么用"，不做黑盒开关。
"""
from __future__ import annotations

from pathlib import Path

from . import core, nginx_mgr, php_mgr, store, versions
from .core import NGINX_CONF, sh, write_file

MYSQL_DIR = (core.BASE / "my.cnf.d") if core.DEMO else Path("/etc/my.cnf.d")
SYSCTL_FILE = (core.BASE / "sysctl.d" / "99-quicpanel.conf") if core.DEMO else Path(
    "/etc/sysctl.d/99-quicpanel.conf")
MY_CNF = (core.BASE / "my.cnf") if core.DEMO else Path("/etc/my.cnf")

NGINX_KEYS = {
    "worker_connections": ("单个 worker 的并发连接数", "8192"),
    "client_max_body_size": ("上传/请求体上限", "100m"),
    "keepalive_timeout": ("长连接保持秒数", "65"),
    "gzip_comp_level": ("gzip 压缩级别 1-9（5 最均衡）", "5"),
    "static_cache_days": ("静态资源浏览器缓存天数", "30"),
    "ssl_session_cache": ("TLS 会话缓存大小（省握手）", "20m"),
    "http3_early_data": ("HTTP/3 0-RTT（需 OpenSSL 3.5.1+）", "on"),
    "quic_retry": ("QUIC 地址校验，抗放大攻击", "on"),
    "quic_gso": ("QUIC GSO 分段卸载，提升吞吐", "on"),
    "fastcgi_buffer": ("FastCGI 缓冲区（大响应不落盘）", "128k"),
}

PHP_KEYS = {
    "memory_limit": ("单请求内存上限", "256M"),
    "upload_max_filesize": ("上传文件大小上限", "50M"),
    "post_max_size": ("POST 体积上限（要不小于上传上限）", "50M"),
    "max_execution_time": ("脚本最长执行秒数", "300"),
    "opcache.enable": ("OPcache 字节码缓存（必开）", "1"),
    "opcache.memory_consumption": ("OPcache 内存 MB", "128"),
    "opcache.jit": ("JIT 模式（tracing 加速计算密集）", "tracing"),
    "opcache.jit_buffer_size": ("JIT 缓冲区", "64M"),
    "realpath_cache_size": ("路径缓存（框架类项目提速明显）", "4096k"),
}

MYSQL_KEYS = {
    "innodb_buffer_pool_size": ("InnoDB 缓冲池（一般给内存的 50-60%）", "256M"),
    "max_connections": ("最大连接数", "300"),
    "slow_query_log": ("慢查询日志开关", "1"),
    "long_query_time": ("慢查询阈值秒", "2"),
    "table_open_cache": ("打开表缓存", "2000"),
}

SYS_KEYS = {
    "net.core.somaxconn": ("全连接队列长度", "32768"),
    "net.ipv4.tcp_fastopen": ("TCP Fast Open（首包提速）", "3"),
    "net.ipv4.tcp_tw_reuse": ("TIME_WAIT 复用", "1"),
    "fs.file-max": ("系统文件句柄上限", "1000000"),
    "vm.swappiness": ("换页倾向，服务器一般调低", "10"),
}

PRESETS = {
    "balanced": {"title": "均衡（默认）", "desc": "4-8G 内存的常规站点", "values": {
        "worker_connections": "8192", "client_max_body_size": "100m", "keepalive_timeout": "65",
        "gzip_comp_level": "5", "static_cache_days": "30", "ssl_session_cache": "20m",
        "memory_limit": "256M", "upload_max_filesize": "50M", "post_max_size": "50M",
        "max_execution_time": "300", "opcache.enable": "1", "opcache.memory_consumption": "128",
        "opcache.jit": "tracing", "opcache.jit_buffer_size": "64M", "realpath_cache_size": "4096k",
        "innodb_buffer_pool_size": "256M", "max_connections": "300",
        "slow_query_log": "1", "long_query_time": "2", "table_open_cache": "2000",
        "net.core.somaxconn": "32768", "net.ipv4.tcp_fastopen": "3",
        "net.ipv4.tcp_tw_reuse": "1", "fs.file-max": "1000000", "vm.swappiness": "10",
    }},
    "high": {"title": "高并发", "desc": "8G+ 内存、流量型站点 / API", "values": {
        "worker_connections": "16384", "client_max_body_size": "200m", "keepalive_timeout": "75",
        "gzip_comp_level": "4", "static_cache_days": "60", "ssl_session_cache": "50m",
        "memory_limit": "512M", "upload_max_filesize": "100M", "post_max_size": "100M",
        "max_execution_time": "600", "opcache.enable": "1", "opcache.memory_consumption": "256",
        "opcache.jit": "tracing", "opcache.jit_buffer_size": "128M", "realpath_cache_size": "8192k",
        "innodb_buffer_pool_size": "1G", "max_connections": "800",
        "slow_query_log": "1", "long_query_time": "1", "table_open_cache": "4000",
        "net.core.somaxconn": "65535", "net.ipv4.tcp_fastopen": "3",
        "net.ipv4.tcp_tw_reuse": "1", "fs.file-max": "2000000", "vm.swappiness": "10",
    }},
    "low": {"title": "省内存", "desc": "1-2G 小机器 / 跑静态站", "values": {
        "worker_connections": "4096", "client_max_body_size": "50m", "keepalive_timeout": "60",
        "gzip_comp_level": "5", "static_cache_days": "30", "ssl_session_cache": "10m",
        "memory_limit": "128M", "upload_max_filesize": "20M", "post_max_size": "20M",
        "max_execution_time": "120", "opcache.enable": "1", "opcache.memory_consumption": "64",
        "opcache.jit": "off", "opcache.jit_buffer_size": "0", "realpath_cache_size": "2048k",
        "innodb_buffer_pool_size": "128M", "max_connections": "100",
        "slow_query_log": "1", "long_query_time": "3", "table_open_cache": "800",
        "net.core.somaxconn": "16384", "net.ipv4.tcp_fastopen": "3",
        "net.ipv4.tcp_tw_reuse": "1", "fs.file-max": "500000", "vm.swappiness": "30",
    }},
}

DEFAULTS = {**{k: v[1] for k, v in NGINX_KEYS.items()},
            **{k: v[1] for k, v in PHP_KEYS.items()},
            **{k: v[1] for k, v in MYSQL_KEYS.items()},
            **{k: v[1] for k, v in SYS_KEYS.items()}}

SECTIONS = [
    {"id": "nginx", "title": "Nginx", "keys": NGINX_KEYS,
     "hint": "影响所有站点的连接、压缩、缓存与 QUIC 行为"},
    {"id": "php", "title": "PHP", "keys": PHP_KEYS, "hint": "写入每个已安装版本的 php.ini"},
    {"id": "mysql", "title": "MySQL", "keys": MYSQL_KEYS, "hint": "写入 /etc/my.cnf.d/quicpanel.cnf"},
    {"id": "system", "title": "内核", "keys": SYS_KEYS, "hint": "写入 /etc/sysctl.d/99-quicpanel.conf"},
]


async def load() -> dict:
    """读当前值：优先读库里保存的，其次读文件里真实生效的。"""
    saved_raw = await store.get_setting("optimize_values")
    saved = {}
    if saved_raw:
        import json
        try:
            saved = json.loads(saved_raw)
        except ValueError:
            saved = {}
    values = dict(DEFAULTS)
    values.update({k: v for k, v in saved.items() if k in DEFAULTS})

    # 真实生效值校正（例如别人手改过 php.ini）
    for ver in [p["version"] for p in versions.php_installed()]:
        ini = versions.php_ini_values(ver)
        for k in PHP_KEYS:
            if k in ini:
                values.setdefault(k, ini[k])
                values[k] = ini[k] if k not in saved else saved[k]
        break
    return {"values": values, "saved": saved, "sections": SECTIONS, "presets": PRESETS,
            "current_preset": await store.get_setting("optimize_preset", "balanced")}


async def save(values: dict[str, str], preset: str | None = None) -> dict:
    clean = {k: str(v) for k, v in values.items() if k in DEFAULTS}
    current = {k: DEFAULTS[k] for k in DEFAULTS}
    raw = await store.get_setting("optimize_values")
    if raw:
        import json
        try:
            current.update(json.loads(raw))
        except ValueError:
            pass
    current.update(clean)
    import json
    await store.set_setting("optimize_values", json.dumps(current))
    if preset:
        await store.set_setting("optimize_preset", preset)
    await store.audit("optimize-save", str(clean)[:400])
    return await apply(current)


def render_nginx_global(v: dict) -> str:
    early = "on" if str(v.get("http3_early_data", "on")) == "on" else "off"
    return f"""# QuicPanel 全局片段（放在 http{{}} 内）—— 参数来自面板「优化」页
map $http_upgrade $connection_upgrade {{
    default upgrade;
    ''      close;
}}

# ---- HTTP/3 / QUIC ----
quic_retry {v['quic_retry']};
quic_gso   {v['quic_gso']};
http3_max_concurrent_streams 256;

# ---- 连接与请求 ----
keepalive_timeout       {v['keepalive_timeout']};
client_max_body_size    {v['client_max_body_size']};
client_body_buffer_size 256k;
client_header_timeout   30s;
client_body_timeout     60s;
send_timeout            60s;
server_tokens           off;

# ---- TLS ----
ssl_session_cache   shared:QP_SSL:{v['ssl_session_cache']};
ssl_session_timeout 1d;
ssl_buffer_size     4k;

# ---- 压缩 ----
gzip              on;
gzip_vary         on;
gzip_comp_level   {v['gzip_comp_level']};
gzip_min_length   1024;
gzip_proxied      any;
gzip_types        text/plain text/css text/xml application/json application/javascript
                  application/xml application/rss+xml image/svg+xml;

# ---- 静态资源 ----
map $sent_http_content_type $qp_static_ctype {{
    default                    "";
    text/css                   "css";
    application/javascript     "js";
    image/png                  "img";
    image/jpeg                 "img";
    image/webp                 "img";
    image/svg+xml              "img";
    font/woff2                 "font";
}}

# ---- 安全头 ----
add_header X-Content-Type-Options nosniff always;
add_header X-Frame-Options SAMEORIGIN always;
add_header Referrer-Policy strict-origin-when-cross-origin always;
"""


def render_sysctl(v: dict) -> str:
    lines = ["# QuicPanel 内核优化"]
    for key in SYS_KEYS:
        lines.append(f"{key} = {v[key]}")
    return "\n".join(lines) + "\n"


def render_mysql(v: dict) -> str:
    lines = ["# QuicPanel MySQL 优化（/etc/my.cnf.d/quicpanel.cnf）", "[mysqld]"]
    for key in MYSQL_KEYS:
        lines.append(f"{key} = {v[key]}")
    return "\n".join(lines) + "\n" + "[client]\ndefault-character-set = utf8mb4\n"


async def apply(v: dict | None = None) -> dict:
    v = v or (await load())["values"]
    results: list[dict] = []

    # ---- Nginx ----
    try:
        write_file(nginx_mgr.GLOBAL_CONF, render_nginx_global(v))
        ev = nginx_mgr.set_worker_connections(int(str(v.get("worker_connections") or 8192)))
        results.append({"target": "nginx events",
                        "ok": bool(ev.get("ok")) or bool(ev.get("skipped")),
                        "detail": ev.get("detail", "")})
        test = sh(["nginx", "-t"], timeout=30)
        if test.ok:
            sh(["systemctl", "reload", "nginx"], timeout=30)
        results.append({"target": "nginx", "ok": test.ok, "detail": test.text[-400:] or "已 reload"})
    except Exception as exc:  # noqa: BLE001
        results.append({"target": "nginx", "ok": False, "detail": str(exc)})

    # ---- PHP 所有版本 ----
    php_vals = {k: v[k] for k in PHP_KEYS if k in ("memory_limit", "upload_max_filesize",
                                                   "post_max_size", "max_execution_time")}
    opcache_vals = {k: v[k] for k in PHP_KEYS if k.startswith("opcache") or k == "realpath_cache_size"}
    for item in versions.php_installed():
        ver = item["version"]
        try:
            php_mgr.ini_set(ver, {**php_vals, **opcache_vals})
            results.append({"target": f"php {ver}", "ok": True, "detail": "php.ini 已更新并重启 FPM"})
        except Exception as exc:  # noqa: BLE001
            results.append({"target": f"php {ver}", "ok": False, "detail": str(exc)})

    # ---- MySQL ----
    try:
        MYSQL_DIR.mkdir(parents=True, exist_ok=True)
        write_file(MYSQL_DIR / "quicpanel.cnf", render_mysql(v))
        my = MY_CNF
        if my.exists() and "my.cnf.d" not in my.read_text():
            text = my.read_text()
            if not text.startswith("!include"):
                my.write_text("!include /etc/my.cnf.d/*.cnf\n" + text)
        restarted = sh(["systemctl", "restart", "mysqld"], timeout=120)
        results.append({"target": "mysql", "ok": restarted.ok,
                        "detail": restarted.text[-300:] or "已重启 mysqld 生效"})
    except Exception as exc:  # noqa: BLE001
        results.append({"target": "mysql", "ok": False, "detail": str(exc)})

    # ---- 内核 ----
    try:
        write_file(SYSCTL_FILE, render_sysctl(v))
        sysctl = sh(["sysctl", "--system"], timeout=60)
        results.append({"target": "kernel", "ok": sysctl.ok, "detail": sysctl.text[-300:] or "已应用"})
    except Exception as exc:  # noqa: BLE001
        results.append({"target": "kernel", "ok": False, "detail": str(exc)})

    await store.set_setting("optimize_applied_at", str(int(__import__("time").time())))
    return {"ok": all(r["ok"] for r in results), "results": results, "values": v}


async def ensure_defaults() -> None:
    """启动时保证全局片段存在，且是面板托管的样子。"""
    values = (await load())["values"]
    write_file(nginx_mgr.GLOBAL_CONF, render_nginx_global(values))
