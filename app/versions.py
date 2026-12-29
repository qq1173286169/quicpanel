"""版本探测：只认官网数据，装的一定是最新的。

Nginx  —— https://nginx.org/en/download.html
PHP    —— https://www.php.net/releases/index.php?json=1
MySQL  —— https://dev.mysql.com/downloads/mysql/
拿不到网络时回退到内置的兜底版本号，并在界面上标注“离线兜底”。
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import httpx

from . import core
from .core import PHP_PREFIX, sh

CACHE_TTL = 6 * 3600
_cache: dict[str, tuple[float, object]] = {}

FALLBACK = {
    "nginx": {"mainline": "1.31.11", "stable": "1.30.9", "source": "fallback"},
    "php": {"versions": ["8.6.1", "8.5.14", "8.4.29"], "source": "fallback"},
    "mysql": {"versions": ["26.10.0", "8.4.13"], "lts": "8.4.13", "source": "fallback"},
    "redis": {"version": "8.12.2", "all": ["8.12.2"], "source": "fallback"},
    "openssl": {"version": "3.5.10", "series": "3.5", "source": "fallback"},
    "pcre2": {"version": "10.50", "source": "fallback"},
}


def _cached(key: str):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    return None


def _put(key: str, value):
    _cache[key] = (time.time(), value)
    return value


def _vkey(v: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", v)[:3])


async def latest_nginx() -> dict:
    if (c := _cached("nginx")):
        return c  # type: ignore[return-value]
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            html = (await client.get("https://nginx.org/en/download.html")).text
        found = set(re.findall(r"nginx-(\d+\.\d+\.\d+)\.tar\.gz", html))
        if not found:
            raise ValueError("no version on page")
        mainline = max(found, key=_vkey)
        stable_pool = [v for v in found if _vkey(v)[1] % 2 == 0]
        stable = max(stable_pool, key=_vkey) if stable_pool else mainline
        return _put("nginx", {"mainline": mainline, "stable": stable, "source": "nginx.org"})
    except Exception:  # noqa: BLE001 - 网络问题不该让面板挂掉
        return {**FALLBACK["nginx"], "error": "无法访问 nginx.org，使用兜底版本"}


async def latest_php() -> dict:
    if (c := _cached("php")):
        return c  # type: ignore[return-value]
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            data = (await client.get("https://www.php.net/releases/index.php",
                                     params={"json": "1", "version": "8", "max": "10"})).json()
        versions = sorted({k for k in data.keys() if re.fullmatch(r"\d+\.\d+\.\d+", k)},
                          key=_vkey, reverse=True)[:5]
        if not versions:
            raise ValueError("empty")
        return _put("php", {"versions": versions, "source": "php.net"})
    except Exception:  # noqa: BLE001
        return {**FALLBACK["php"], "error": "无法访问 php.net，使用兜底版本"}


async def latest_mysql() -> dict:
    if (c := _cached("mysql")):
        return c  # type: ignore[return-value]
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            html = (await client.get("https://dev.mysql.com/downloads/mysql/")).text
            found = sorted(set(re.findall(r"MySQL Community Server (\d+\.\d+\.\d+)", html)),
                           key=_vkey, reverse=True)
            # 创新版主页只挂一条 8.4+，LTS 线的具体小版本要读 8.4 专属页
            lts = next((v for v in found if _vkey(v)[0] == 8 and _vkey(v)[1] == 4), None)
            try:
                page84 = (await client.get("https://dev.mysql.com/downloads/mysql/8.4.html")).text
                cand84 = sorted(set(re.findall(r"(8\.4\.\d+)", page84)), key=_vkey, reverse=True)
                if cand84:
                    lts = cand84[0]
                    found = sorted(set(found) | {cand84[0]}, key=_vkey, reverse=True)
            except Exception:  # noqa: BLE001
                pass
        if not found:
            raise ValueError("no version on page")
        return _put("mysql", {"versions": found[:4], "lts": lts or found[-1],
                              "source": "dev.mysql.com"})
    except Exception:  # noqa: BLE001
        return {**FALLBACK["mysql"], "error": "无法访问 dev.mysql.com，使用兜底版本"}


async def latest_redis() -> dict:
    """Redis 只有一条主线，取 releases 目录里最高的 8.x。"""
    if (c := _cached("redis")):
        return c  # type: ignore[return-value]
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            html = (await client.get("https://download.redis.io/releases/")).text
        found = sorted(set(re.findall(r"redis-(\d+\.\d+\.\d+)\.tar\.gz", html)),
                       key=_vkey, reverse=True)
        if not found:
            raise ValueError("no version in listing")
        return _put("redis", {"version": found[0], "all": found[:5], "source": "download.redis.io"})
    except Exception:  # noqa: BLE001
        return {**FALLBACK["redis"], "error": "无法访问 download.redis.io，使用兜底版本"}


async def latest_openssl() -> dict:
    """只跟 3.5 稳定线：4.x 目前 nginx 还没适配。"""
    if (c := _cached("openssl")):
        return c  # type: ignore[return-value]
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            html = (await client.get("https://www.openssl.org/source/")).text
        found = sorted(set(re.findall(r"openssl-(3\.5\.\d+)\.tar\.gz", html)),
                       key=_vkey, reverse=True)
        if not found:
            raise ValueError("no version in listing")
        return _put("openssl", {"version": found[0], "series": "3.5", "all": found[:3],
                                "source": "openssl.org"})
    except Exception:  # noqa: BLE001
        return {**FALLBACK["openssl"], "error": "无法访问 openssl.org，使用兜底版本"}


async def latest_pcre2() -> dict:
    if (c := _cached("pcre2")):
        return c  # type: ignore[return-value]
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            res = await client.get("https://github.com/PCRE2Project/pcre2/releases/latest")
            tag = str(res.url).rstrip("/").split("/")[-1]
        ver = (re.search(r"pcre2-([0-9.]+)$", tag) or [None, None])[1]
        if not ver:
            raise ValueError("no tag")
        return _put("pcre2", {"version": ver, "source": "github releases"})
    except Exception:  # noqa: BLE001
        return {**FALLBACK["pcre2"], "error": "无法访问 GitHub，使用兜底版本"}


# ------------------------------------------------------------------ 已安装清单
def redis_info() -> dict:
    """已安装的 Redis：版本、是否运行、端口、使用的配置文件。"""
    res = sh([str(core.SERVER / "redis" / "bin" / "redis-server"), "--version"], timeout=10)
    blob = res.out or res.err
    if not blob:
        res = sh(["redis-server", "--version"], timeout=10)
        blob = res.out or res.err
    if not blob:
        return {"installed": False, "version": None}
    version = (re.search(r"v=(\d+\.\d+\.\d+)", blob) or [None, "?"])[1]
    run = sh(["systemctl", "is-active", "qp-redis"], timeout=8)
    ping = sh(["redis-cli", "-p", str(core.REDIS_PORT), "ping"], timeout=6)
    return {
        "installed": True,
        "version": version,
        "active": run.text.strip() == "active" or ping.text.strip().upper() == "PONG",
        "port": core.REDIS_PORT,
        "prefix": str(core.SERVER / "redis"),
        "raw": blob.strip().splitlines()[0] if blob else "",
    }


def nginx_info() -> dict:
    res = sh(["nginx", "-V"], timeout=15)
    blob = res.out + res.err
    if not blob:
        return {"installed": False, "version": None, "http_v3": False, "openssl": None,
                "prefix": str(core.NGINX_PREFIX)}
    version = (re.search(r"nginx/(\d+\.\d+\.\d+)", blob) or [None, "?"])[1]
    openssl = (re.search(r"built with OpenSSL (\d+\.\d+\.\d+)", blob) or [None, None])[1]
    return {
        "installed": True,
        "version": version,
        "http_v3": "--with-http_v3_module" in blob,
        "http_v2": "--with-http_v2_module" in blob,
        "openssl": openssl,
        "openssl_built": openssl,
        "prefix": (re.search(r"--prefix=(\S+)", blob) or [None, str(core.NGINX_PREFIX)])[1],
        "configure": (re.search(r"configure arguments: (.*)", blob) or [None, ""])[1],
    }


def php_installed() -> list[dict]:
    items: list[dict] = []
    if PHP_PREFIX.exists():
        for d in sorted(PHP_PREFIX.iterdir()):
            binary = d / "bin" / "php"
            if not binary.exists():
                continue
            out = sh([binary, "-v"], timeout=10).out
            ver = (re.search(r"PHP (\d+\.\d+\.\d+)", out) or [None, d.name])[1]
            items.append({"version": ver, "prefix": str(d),
                          "fpm": (d / "sbin" / "php-fpm").exists()})
    if not items:  # 演示 / 系统自带
        items = [{"version": "8.6.1", "prefix": str(PHP_PREFIX / "8.6"), "fpm": True, "demo": True}]
    return items


def php_ini_values(version: str) -> dict:
    ini = PHP_PREFIX / version / "lib" / "php.ini"
    values = {"memory_limit": "256M", "upload_max_filesize": "50M", "post_max_size": "50M",
              "max_execution_time": "300", "date.timezone": "Asia/Shanghai", "opcache.enable": "1"}
    if ini.exists():
        for line in ini.read_text(errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith(";"):
                continue
            for k in values:
                if line.startswith(k + " =") or line.startswith(k + "="):
                    values[k] = line.split("=", 1)[1].strip()
    return values


def mysql_info() -> dict:
    ver = sh(["mysql", "--version"], timeout=10)
    active = sh(["systemctl", "is-active", "mysqld"], timeout=10).out.strip() or "inactive"
    if not ver.ok and not ver.out:
        return {"installed": False, "version": None, "active": False}
    version = (re.search(r"Ver (\d+\.\d+\.\d+)", ver.out) or [None, "?"])[1]
    return {"installed": ver.ok, "version": version, "active": active == "active"}


def php_version_dir(version: str) -> Path:
    return PHP_PREFIX / version
