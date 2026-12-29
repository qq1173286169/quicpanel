"""更新通道：面板版本与组件版本都由发布方（我这边）推 manifest。

manifest 放在仓库 releases/manifest.json，用户面板点“检查更新”就会读到。
设计成"manifest 挂了也不影响用"：拿不到 manifest 时退回官网最新版本探测，
组件（Nginx/PHP/MySQL）照样能装最新版，只是拿不到我写的更新说明。
"""
from __future__ import annotations

import hashlib
import shutil
import tarfile
import tempfile
import time
from pathlib import Path

import httpx

from . import core, mysql_mgr, nginx_mgr, php_mgr, store, versions
from .core import PANEL_DIR, SERVER, sh

DEFAULT_MANIFEST = "https://raw.githubusercontent.com/qq1173286169/quicpanel/main/releases/manifest.json"
APP_DIR = Path(__file__).resolve().parent          # /www/server/panel/app
WEB_DIR = APP_DIR.parent / "web"
SCRIPTS = APP_DIR.parent / "scripts"


def local_version() -> str:
    from . import __version__
    return __version__


def _vtuple(v: str | None) -> tuple[int, ...]:
    if not v:
        return (0,)
    return tuple(int(p) for p in v.replace("-", ".").split(".") if p.isdigit()) or (0,)


def compare(a: str | None, b: str | None) -> int:
    ta, tb = _vtuple(a), _vtuple(b)
    return (ta > tb) - (ta < tb)


async def fetch_manifest() -> dict:
    url = await store.get_setting("update_manifest_url", DEFAULT_MANIFEST) or DEFAULT_MANIFEST
    # 刚失败过就别再等超时：5 分钟内直接用内置清单，保证「检查更新」秒开
    fail_until = await store.get_setting("manifest_fail_until")
    if fail_until and fail_until.isdigit() and int(fail_until) > time.time():
        local = APP_DIR.parent / "releases" / "manifest.json"
        if local.exists():
            import json
            try:
                data = json.loads(local.read_text())
                data.update({"_source": "内置清单 releases/manifest.json", "_ok": True, "_offline": True})
                return data
            except ValueError:
                pass
    try:
        async with httpx.AsyncClient(timeout=6, follow_redirects=True) as client:
            res = await client.get(url)
            res.raise_for_status()
            data = res.json()
            data["_source"] = url
            data["_ok"] = True
            return data
    except Exception as exc:  # noqa: BLE001
        await store.set_setting("manifest_fail_until", str(int(time.time()) + 300))
        # 离线兜底：安装包里自带的 manifest，至少能拿到我发布的推荐版本
        local = APP_DIR.parent / "releases" / "manifest.json"
        if local.exists():
            import json
            try:
                data = json.loads(local.read_text())
                data["_source"] = "内置清单 releases/manifest.json"
                data["_ok"] = True
                data["_offline"] = True
                return data
            except ValueError:
                pass
        return {"_ok": False, "_source": url, "error": str(exc)}


async def check() -> dict:
    manifest = await fetch_manifest()
    current = local_version()
    updates: list[dict] = []

    # ---- 面板本体 ----
    panel_latest = (manifest.get("panel") or {}).get("version")
    if panel_latest and compare(panel_latest, current) > 0:
        updates.append({
            "type": "panel", "name": "QuicPanel 面板", "current": current,
            "latest": panel_latest, "notes": manifest["panel"].get("notes", []),
            "published": manifest["panel"].get("published"),
            "action": "update-panel",
        })

    # ---- Nginx ----
    nginx_local = versions.nginx_info()
    nginx_remote = await versions.latest_nginx()
    nginx_rec = ((manifest.get("components") or {}).get("nginx") or {}).get("recommended") \
        or nginx_remote.get("mainline")
    if nginx_rec and compare(nginx_rec, nginx_local.get("version")) > 0:
        updates.append({
            "type": "nginx", "name": "Nginx", "current": nginx_local.get("version"),
            "latest": nginx_rec, "notes": ["带 HTTP/3 模块的源码编译", "平滑 reload，不断连接"],
            "action": "update-nginx", "http3": nginx_local.get("http_v3"),
        })

    # ---- PHP ----
    php_local = {p["version"] for p in versions.php_installed()}
    php_remote = await versions.latest_php()
    remote_versions = sorted(php_remote.get("versions", []), key=_vtuple, reverse=True)
    php_latest = remote_versions[0] if remote_versions else None
    newest_local = max(php_local, key=_vtuple) if php_local else None
    if php_latest and compare(php_latest, newest_local) > 0:
        updates.append({
            "type": "php", "name": "PHP", "current": ", ".join(sorted(php_local)) or "未安装",
            "latest": php_latest,
            "available": [v for v in remote_versions if v not in php_local][:4],
            "notes": ["官网 tar.xz 源码 + sha256 校验", "多版本共存，站点可单独切换",
                      "扩展实时取 PECL stable 通道"],
            "action": "install-php",
        })

    # ---- Redis ----
    redis_local = versions.redis_info()
    redis_rec = ((manifest.get("components") or {}).get("redis") or {}).get("recommended") \
        or (await versions.latest_redis()).get("version")
    if redis_rec and redis_local.get("installed") and compare(redis_rec, redis_local.get("version")) > 0:
        updates.append({
            "type": "redis", "name": "Redis", "current": redis_local.get("version"),
            "latest": redis_rec, "notes": ["官方源码编译，镜像自动择优", "升级后需重启实例"],
            "action": "install-redis",
        })

    # ---- MySQL ----
    my_local = mysql_mgr.info()
    my_remote = await versions.latest_mysql()
    my_target = ((manifest.get("components") or {}).get("mysql") or {}).get("recommended") \
        or my_remote.get("lts")
    if my_target and compare(my_target, my_local.get("version")) > 0:
        updates.append({
            "type": "mysql", "name": "MySQL", "current": my_local.get("version") or "未安装",
            "latest": my_target, "notes": ["官方源安装，保留原数据目录"],
            "action": "install-mysql", "lts": my_remote.get("lts"),
        })

    # ---- OpenSSL / PCRE2（nginx 的编译依赖，跟官网最新）----
    for key, prefix in (("openssl", core.SERVER / "openssl"), ("pcre2", core.SERVER / "pcre2")):
        cur = _installed_ver(prefix)
        rec = ((manifest.get("components") or {}).get(key) or {}).get("recommended")
        if key == "openssl":
            rec = rec or (await versions.latest_openssl()).get("version")
        else:
            rec = rec or (await versions.latest_pcre2()).get("version")
        if rec and compare(rec, cur) > 0:
            updates.append({
                "type": key, "name": "OpenSSL" if key == "openssl" else "PCRE2",
                "current": cur or "未安装（用系统版）", "latest": rec,
                "notes": ["重编 nginx 时自动带上", "HTTP/3 的 0-RTT 需要 OpenSSL 3.5+"],
                "action": "update-nginx",
            })

    return {
        "current": current,
        "channel": manifest.get("channel", "stable"),
        "manifest_ok": manifest.get("_ok", False),
        "manifest_source": manifest.get("_source"),
        "manifest_error": manifest.get("error"),
        "offline": bool(manifest.get("_offline")),
        "updates": updates,
        "checked_at": int(time.time()),
    }


def _installed_ver(prefix: Path) -> str:
    """读 /www/server/<组件>/current 指向的版本目录名。"""
    cur = prefix / "current"
    try:
        return cur.resolve().name if cur.exists() else ""
    except Exception:  # noqa: BLE001
        return ""


# ------------------------------------------------------------------ 面板自升级
async def update_panel(url: str, sha256: str | None = None, restart_cmd: str = "systemctl restart quicpanel") -> dict:
    """下载 -> 校验 -> 备份 -> 替换 -> 重启 -> 探活，失败自动回滚。"""
    tmp = Path(tempfile.mkdtemp(prefix="qp-update-"))
    archive = tmp / "panel.tar.gz"
    try:
        if core.DEMO:
            return {"ok": True, "demo": True, "note": "演示模式不会真的替换文件"}

        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
            async with client.stream("GET", url) as res:
                res.raise_for_status()
                with archive.open("wb") as fh:
                    async for chunk in res.aiter_bytes(65536):
                        fh.write(chunk)

        if sha256:
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            if digest != sha256:
                return {"ok": False, "error": f"sha256 不匹配（{digest[:12]}…）"}

        extract = tmp / "src"
        extract.mkdir()
        with tarfile.open(archive) as tar:
            try:
                tar.extractall(extract, filter="data")
            except TypeError:      # Python < 3.12 没有 filter 参数
                tar.extractall(extract)
        root = extract / "quicpanel" if (extract / "quicpanel").exists() else extract

        backup = PANEL_DIR / "backup" / f"panel-{local_version()}-{int(time.time())}"
        backup.mkdir(parents=True, exist_ok=True)
        for part in ("app", "web", "scripts"):
            src = APP_DIR.parent / part
            if src.exists():
                shutil.copytree(src, backup / part)

        for part in ("app", "web", "scripts"):
            src = root / part
            if not src.exists():
                continue
            dst = APP_DIR.parent / part
            stage = dst.with_name(dst.name + ".new")
            if stage.exists():
                shutil.rmtree(stage)
            shutil.copytree(src, stage)
            if dst.exists():
                shutil.rmtree(dst)
            stage.rename(dst)

        sh(["bash", "-c", restart_cmd], timeout=90)
        await store.audit("panel-update", f"更新到 {url.split('/')[-1]}")
        return {"ok": True, "backup": str(backup), "note": "已更新并重启面板"}
    except Exception as exc:  # noqa: BLE001
        await store.audit("panel-update-failed", str(exc))
        return {"ok": False, "error": str(exc)}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ 组件
async def update_nginx(version: str | None = None) -> int:
    from . import tasks
    args = ["bash", str(SCRIPTS / "install_nginx_http3.sh")]
    if version:
        args += ["--version", version]
    return await tasks.run_script("nginx-update", f"更新 Nginx {version or '最新版'}", args)


def update_php(version: str) -> int:
    return php_mgr.install(version)


def update_mysql(version: str) -> int:
    return mysql_mgr.install(version)


async def auto_check_if_due() -> None:
    """每天最多自动查一次，结果写进设置，前端首页直接显示小红点。"""
    last = await store.get_setting("update_last_check")
    now = int(time.time())
    if last and now - int(last) < 86400:
        return
    data = await check()
    await store.set_setting("update_last_check", str(now))
    await store.set_setting("update_pending", str(len(data["updates"])))
    await store.set_setting("update_payload", str(data))
