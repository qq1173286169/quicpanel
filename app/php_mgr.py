"""PHP 管理：多版本共存、站点独立 FPM 进程池、php.ini 常用参数、扩展查看。"""
from __future__ import annotations

import re
from pathlib import Path

from . import core, nginx_mgr, tasks, versions
from .core import PANEL_DIR, PHP_PREFIX, SERVER, sh, write_file

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
WWW_USER = "www"

POOL_TEMPLATE = """; 站点 {name} 的独立进程池（QuicPanel 生成）
[{pool}]
user = {user}
group = {user}
listen = {sock}
listen.owner = {user}
listen.group = {user}
listen.mode = 0660
pm = dynamic
pm.max_children = {max_children}
pm.start_servers = 2
pm.min_spare_servers = 1
pm.max_spare_servers = 4
pm.max_requests = 800
request_terminate_timeout = 300s
chdir = {root}
catch_workers_output = yes
php_admin_value[open_basedir] = {root}:/tmp
php_admin_value[upload_tmp_dir] = /tmp
php_value[upload_max_filesize] = 50M
php_value[post_max_size] = 50M
"""

INI_DEFAULTS = {
    "memory_limit": "256M",
    "upload_max_filesize": "50M",
    "post_max_size": "50M",
    "max_execution_time": "300",
    "date.timezone": "Asia/Shanghai",
    "opcache.enable": "1",
    "opcache.memory_consumption": "128",
    "display_errors": "Off",
    "error_reporting": "E_ALL & ~E_DEPRECATED & ~E_STRICT",
}


def service_name(version: str) -> str:
    return f"qp-php{version}"


def php_bin(version: str) -> Path:
    return PHP_PREFIX / version / "bin" / "php"


async def install(version: str) -> int:
    """后台编译安装一个 PHP 版本（脚本里用官网 tar.xz，带 sha256 校验）。"""
    args = ["bash", str(SCRIPTS / "install_php.sh"), version]
    return await tasks.run_script("php-install", f"安装 PHP {version}", args,
                                  post=lambda: _restart(version))


async def _restart(version: str) -> None:
    sh(["systemctl", "daemon-reload"], timeout=30)
    sh(["systemctl", "restart", service_name(version)], timeout=60)


def restart(version: str) -> core.Result:
    return sh(["systemctl", "restart", service_name(version)], timeout=60)


def status(version: str) -> str:
    return sh(["systemctl", "is-active", service_name(version)], timeout=10).out.strip() or "inactive"


def list_versions() -> list[dict]:
    out = []
    for item in versions.php_installed():
        ver = item["version"]
        out.append({**item, "active": status(ver) == "active",
                    "ini": str(PHP_PREFIX / ver / "lib" / "php.ini")})
    return out


# ------------------------------------------------------------------ 站点进程池
def pool_dir(version: str) -> Path:
    d = PHP_PREFIX / version / "etc" / "php-fpm.d"
    if not d.exists():
        (PHP_PREFIX / version / "etc").mkdir(parents=True, exist_ok=True)
    return d


def ensure_pool(site: dict) -> None:
    version = site.get("php_version") or "8.6"
    root = site["root"]
    data = POOL_TEMPLATE.format(
        name=site["name"], pool=nginx_mgr.slug(site["name"]), user=WWW_USER,
        sock=f"/run/php/qp-{nginx_mgr.slug(site['name'])}-{version}.sock",
        root=root, max_children=10,
    )
    if core.DEMO:
        write_file(core.BASE / "server" / "php" / version / "etc" / "php-fpm.d"
                   / f"qp-{nginx_mgr.slug(site['name'])}.conf", data)
        return
    write_file(pool_dir(version) / f"qp-{nginx_mgr.slug(site['name'])}.conf", data)
    sh(["systemctl", "reload", service_name(version)], timeout=30)


def remove_pool(site: dict) -> None:
    version = site.get("php_version") or "8.6"
    path = pool_dir(version) / f"qp-{nginx_mgr.slug(site['name'])}.conf"
    if path.exists():
        path.unlink()
        sh(["systemctl", "reload", service_name(version)], timeout=30)


# ------------------------------------------------------------------ php.ini
def ini_values(version: str) -> dict:
    return versions.php_ini_values(version)


def ini_set(version: str, values: dict[str, str]) -> dict:
    path = PHP_PREFIX / version / "lib" / "php.ini"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("; QuicPanel generated\n", encoding="utf-8")
    lines = path.read_text(errors="replace").splitlines()
    for key, val in values.items():
        if key not in INI_DEFAULTS:
            continue
        pat = re.compile(rf"^\s*{re.escape(key)}\s*=")
        for i, line in enumerate(lines):
            if pat.match(line):
                lines[i] = f"{key} = {val}"
                break
        else:
            lines.append(f"{key} = {val}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    restart(version)
    return {"ok": True, "path": str(path), "values": values}


def extensions(version: str) -> list[str]:
    res = sh([str(php_bin(version)), "-m"], timeout=15)
    mods = [line.strip() for line in res.out.splitlines() if line.strip()]
    skip = {"[PHP Modules]", "[Zend Modules]"}
    return [m for m in mods if m not in skip]


# ------------------------------------------------------------------ 扩展管理
# 只写 PECL 渠道名，版本一律现取自 pecl.php.net 的 REST 接口，保证"装的是最新版"。
EXT_CATALOG = {
    "redis": ("Redis 客户端", "缓存/队列，站点跑 Redis 必装"),
    "imagick": ("ImageMagick 图像处理", "比 GD 更强的图片处理"),
    "igbinary": ("igbinary 序列化", "Redis/Session 序列化提速"),
    "apcu": ("APCu 本地缓存", "单机对象缓存，轻量"),
    "memcached": ("Memcached 客户端", "分布式缓存"),
    "mongodb": ("MongoDB 驱动", "新版 driver，替代 mongo"),
    "swoole": ("Swoole 协程", "常驻内存/协程服务"),
    "xdebug": ("Xdebug 调试器", "开发环境断点调试"),
    "msgpack": ("MessagePack", "二进制序列化"),
    "yaml": ("YAML 解析", "读配置比 json 顺手"),
    "uuid": ("uuid 生成", "订单号/请求 id"),
    "amqp": ("RabbitMQ 客户端", "消息队列"),
    "ssh2": ("SSH2", "远程执行/SFTP"),
    "event": ("libevent 事件", "异步 IO"),
    "seaslog": ("SeasLog 日志", "高性能日志"),
    "grpc": ("gRPC", "微服务调用"),
}


_CAT_CACHE = PANEL_DIR / "ext_catalog.json"
_CAT_TTL = 12 * 3600          # 12 小时内复用，别每次打开 PHP 页都去问 PECL


def ext_latest(name: str, client=None, budget: float = 3.0) -> dict:
    """查 PECL 官方最新稳定版；拿不到就返回空版本，前端显示"未知"。"""
    import httpx
    try:
        cli = client or httpx.Client(timeout=budget, follow_redirects=True)
        try:
            ver = cli.get(f"https://pecl.php.net/rest/r/{name}/latest.txt").text.strip()
            st = cli.get(f"https://pecl.php.net/rest/r/{name}/stable.txt").text.strip()
        finally:
            if client is None:
                cli.close()
        # stable 通道优先：避免把 RC 版当"最新版"装到生产
        return {"name": name, "latest": (st or ver) or None, "raw_latest": ver or None,
                "stable": st or None, "source": "pecl.php.net"}
    except Exception:  # noqa: BLE001
        return {"name": name, "latest": None, "stable": None, "source": "offline"}


def ext_catalog(version: str, force: bool = False) -> list[dict]:
    """扩展目录 + PECL 最新版。带 12 小时缓存和总预算，离线也不会把面板拖住。"""
    import json
    import time as _t
    cached = {}
    if not force and _CAT_CACHE.exists():
        try:
            blob = json.loads(_CAT_CACHE.read_text())
            if _t.time() - blob.get("ts", 0) < _CAT_TTL:
                cached = blob.get("versions") or {}
        except Exception:  # noqa: BLE001
            cached = {}

    installed = set(extensions(version))
    out = []
    import httpx
    deadline = _t.time() + 6.0        # 整轮最多 6 秒，超了剩下的先按"未知"展示
    pending = [n for n in EXT_CATALOG if n not in cached]
    if pending:
        try:
            with httpx.Client(timeout=2.5, follow_redirects=True) as cli:
                for name in pending:
                    if _t.time() > deadline:
                        break
                    info = ext_latest(name, client=cli, budget=2.5)
                    cached[name] = {"latest": info.get("latest"), "stable": info.get("stable"),
                                    "source": info.get("source")}
        except Exception:  # noqa: BLE001
            pass
        try:
            _CAT_CACHE.parent.mkdir(parents=True, exist_ok=True)
            _CAT_CACHE.write_text(json.dumps({"ts": _t.time(), "versions": cached}, ensure_ascii=False))
        except Exception:  # noqa: BLE001
            pass

    for name, (title, desc) in EXT_CATALOG.items():
        info = cached.get(name) or {"latest": None, "stable": None, "source": "offline"}
        out.append({"name": name, "title": title, "desc": desc,
                    "installed": name in installed or name.lower() in {i.lower() for i in installed},
                    "latest": info.get("latest"), "stable": info.get("stable"),
                    "source": info.get("source")})
    return out


def ext_ini_dir(version: str) -> Path:
    return PHP_PREFIX / version / "etc" / "php.d"


async def ext_install(version: str, name: str, ext_version: str | None = None) -> int:
    if name not in EXT_CATALOG:
        raise ValueError("不在支持列表里的扩展")
    args = ["bash", str(SCRIPTS / "install_php_ext.sh"), version, name]
    if ext_version:
        args.append(ext_version)
    return await tasks.run_script("php-ext", f"安装扩展 {name}（最新版）", args,
                                  post=lambda: _restart(version))


def ext_toggle(version: str, name: str, enabled: bool) -> dict:
    d = ext_ini_dir(version)
    d.mkdir(parents=True, exist_ok=True)
    ini = d / f"{name}.ini"
    off = d / f"{name}.ini.disabled"
    if enabled and off.exists():
        off.rename(ini)
    elif not enabled and ini.exists():
        ini.rename(off)
    else:
        return {"ok": False, "error": "没有找到该扩展的 ini"}
    restart(version)
    return {"ok": True, "enabled": enabled}
