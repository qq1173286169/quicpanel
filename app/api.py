"""HTTP API：面板前端唯一的数据入口。"""
from __future__ import annotations

import asyncio
import os
import re
import json
import shutil
import subprocess
import time
from pathlib import Path

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field

from . import (appbuild, cert_mgr, config_mgr, core, cron_mgr, files_mgr, mysql_mgr, nginx_mgr, optimize,
               panelcfg, php_mgr, qrlogin, redis_mgr, report, security, stats, store, sysinfo,
               tasks, updater, versions, waf)
from .core import PANEL_DIR, WWWROOT, sh

router = APIRouter(prefix="/api")
auth = Depends(security.require_login)


# ================================================================== 模型
class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class PasswordBody(BaseModel):
    old: str
    new: str = Field(min_length=8, max_length=128)


class SiteBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    domains: str = ""
    kind: str = "php"                     # php | static | proxy
    php_version: str | None = None
    proxy_pass: str | None = None
    root: str | None = None
    ssl: bool = False
    http3: bool = True
    force_https: bool = False
    rewrite: str = "none"
    index_files: str = "index.php index.html"
    tls_versions: str = "1.1,1.2,1.3"     # 允许的 TLS 版本，逗号分隔（1.0/1.1/1.2/1.3 可任选）
    remark: str = ""


class SitePatch(BaseModel):
    domains: str | None = None
    kind: str | None = None
    php_version: str | None = None
    proxy_pass: str | None = None
    ssl: bool | None = None
    http3: bool | None = None
    force_https: bool | None = None
    rewrite: str | None = None
    index_files: str | None = None
    tls_versions: str | None = None
    remark: str | None = None
    enabled: bool | None = None


class DBBody(BaseModel):
    name: str = Field(min_length=2, max_length=48, pattern=r"^[a-zA-Z0-9_]+$")
    db_user: str = Field(min_length=2, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")
    password: str = Field(min_length=8, max_length=64)
    charset: str = "utf8mb4"
    remark: str = ""


# ================================================================== 认证
@router.post("/login")
async def login(body: LoginBody, request: Request, response: Response):
    ip = security.client_ip(request)
    security.check_rate_limit(ip, body.username)
    row = await store.one("SELECT * FROM users WHERE username=?", (body.username,))
    if not row or not security.verify_password(body.password, row["pass_hash"]):
        security.note_failure(ip, body.username)
        await store.audit("login-failed", body.username, body.username, ip)
        raise HTTPException(401, "用户名或口令不对")
    security.clear_failures(ip, body.username)
    token = await security.create_session(body.username, ip, request.headers.get("user-agent", ""))
    response.set_cookie(security.SESSION_COOKIE, token, httponly=True, samesite="strict",
                        max_age=security.SESSION_TTL, path="/")
    await store.execute("UPDATE users SET last_login=? WHERE id=?", (int(time.time()), row["id"]))
    await store.audit("login", "", body.username, ip)
    return {"ok": True, "user": body.username}


@router.post("/logout")
async def logout(request: Request, response: Response):
    token = request.cookies.get(security.SESSION_COOKIE)
    if token:
        await security.revoke_session(token)
    response.delete_cookie(security.SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
async def me(request: Request, user: str = Depends(security.current_user)):
    row = await store.one("SELECT last_login FROM users WHERE username=?", (user,))
    return {"user": user, "version": updater.local_version(), "demo": core.DEMO,
            "last_login": row["last_login"] if row else None,
            "pending_updates": int(await store.get_setting("update_pending", "0") or 0)}


@router.post("/password")
async def change_password(body: PasswordBody, user: str = auth):
    row = await store.one("SELECT * FROM users WHERE username=?", (user,))
    if not row or not security.verify_password(body.old, row["pass_hash"]):
        raise HTTPException(400, "原口令不对")
    await store.execute("UPDATE users SET pass_hash=? WHERE username=?",
                        (security.hash_password(body.new), user))
    await store.execute("DELETE FROM sessions WHERE username=?", (user,))
    await store.audit("password-change", "", user)
    return {"ok": True, "note": "口令已更新，请重新登录"}


# ================================================================== 概览
@router.get("/overview")
async def overview(user: str = auth):
    nginx_sites = await store.list_sites()
    nginx_mgr.set_sites(nginx_sites)
    # psutil / 子进程这些同步活儿扔进线程池，免得一个页面把整个事件循环卡住
    data = await asyncio.to_thread(sysinfo.overview)
    data["version"] = updater.local_version()
    data["services"] = await asyncio.to_thread(sysinfo.services)
    data["http3"] = await asyncio.to_thread(sysinfo.http3_status)
    data["top"] = await asyncio.to_thread(sysinfo.top_processes)
    data["sites"] = {"total": len(nginx_sites),
                     "http3": len([s for s in nginx_sites if s["http3"] and s["ssl"] and s["enabled"]])}
    data["dbs"] = len(await store.list_dbs())
    data["pending_updates"] = int(await store.get_setting("update_pending", "0") or 0)
    data["tasks"] = await store.list_tasks(5)
    return data


@router.get("/metrics")
async def metrics(user: str = auth):
    vm = __import__("psutil").virtual_memory()
    du = __import__("psutil").disk_usage("/")
    return {"cpu": __import__("psutil").cpu_percent(interval=0.1),
            "mem": round((vm.total - vm.available) / vm.total * 100, 1),
            "disk": du.percent, "load": list(os.getloadavg())}


# ================================================================== 站点
async def _apply_nginx() -> dict:
    sites = await store.list_sites()
    nginx_mgr.set_sites(sites)
    try:
        await waf.apply(sites=sites, reload=False)   # 先生成 WAF 片段，vhost 才 include 得到
    except Exception:  # noqa: BLE001 —— WAF 出问题不能拖垮建站
        pass
    res = nginx_mgr.reload_with(sites)
    return {"ok": res.ok, "output": res.text[-1200:], "nginx_test": res.code}


def _tls_versions(raw: str | None) -> str:
    """把用户勾的 TLS 版本规整成 "1.1,1.2,1.3"（去重、按版本排序、校验非法值）。"""
    if raw is None or str(raw).strip() == "":
        raise HTTPException(400, "至少要允许一个 TLS 版本")
    picked = [re.sub(r"^(?i:tls)", "", x.strip()).lstrip("vV") for x in str(raw).split(",") if x.strip()]
    bad = [x for x in picked if x not in nginx_mgr.TLS_ALL]
    if bad:
        raise HTTPException(400, f"不支持的 TLS 版本：{','.join(bad)}（只能是 1.0 / 1.1 / 1.2 / 1.3）")
    vers = [v for v in nginx_mgr.TLS_ALL if v in set(picked)]
    if not vers:
        raise HTTPException(400, "至少要允许一个 TLS 版本")
    return ",".join(vers)


def _prepare_site(body: SiteBody) -> dict:
    name = nginx_mgr.slug(body.name)
    if body.root:
        root = Path(body.root)
        if WWWROOT.resolve() not in root.resolve().parents and root.resolve() != WWWROOT.resolve():
            raise HTTPException(400, "站点目录必须在 /www/wwwroot 下")
    else:
        root = WWWROOT / name
    domains = body.domains.strip() or name
    if body.kind not in ("php", "static", "proxy"):
        raise HTTPException(400, "站点类型只能是 php / static / proxy")
    if body.kind == "proxy" and not body.proxy_pass:
        raise HTTPException(400, "反代站点必须填目标地址，例如 http://127.0.0.1:3000")
    if body.http3 and not body.ssl:
        raise HTTPException(400, "HTTP/3 需要证书：请先开启 SSL（或让面板自签）")
    if body.rewrite and not nginx_mgr.preset_allowed(body.kind, body.rewrite):
        raise HTTPException(400, "伪静态预设和站点类型不匹配：静态站选「不使用 / 单页应用 SPA」，反代站只能选「不使用」")
    return {"name": body.name, "slug": name, "root": str(root), "domains": domains,
            "tls_versions": _tls_versions(body.tls_versions)}


@router.get("/sites")
async def sites_list(user: str = auth):
    data = await store.list_sites()
    nginx_info = versions.nginx_info()
    for s in data:
        s["h3_live"] = bool(s["http3"] and s["ssl"] and nginx_info.get("http_v3"))
        s["log"] = str(core.WWWLOGS / f"{nginx_mgr.slug(s['name'])}.log")
        s["conf"] = str(nginx_mgr.conf_path(s["name"]))
    return {"sites": data, "nginx": nginx_info,
            "rewrites": list(nginx_mgr.REWRITES),
            "rewrite_presets": [{"key": k, "title": v["title"],
                                 "kinds": list(nginx_mgr.preset_kinds(k))}
                                for k, v in nginx_mgr.REWRITE_PRESETS.items()]}


@router.post("/sites")
async def sites_create(body: SiteBody, user: str = auth):
    prep = _prepare_site(body)
    if await store.get_site_by_name(prep["name"]):
        raise HTTPException(400, "同名站点已存在")
    root = Path(prep["root"])
    created = not root.exists()
    root.mkdir(parents=True, exist_ok=True)

    if created:
        (root / "index.html").write_text(
            f"<!doctype html><meta charset='utf-8'><title>{prep['name']}</title>"
            f"<h1>{prep['name']} 已就绪</h1><p>由 QuicPanel 创建 · HTTP/3 已启用</p>",
            encoding="utf-8")
        if body.kind == "php":
            (root / "index.php").write_text(
                "<?php\nheader('Content-Type: text/html; charset=utf-8');\n"
                f"echo '<h1>{prep['name']} 运行中</h1>';\n"
                "echo '<p>PHP ' . PHP_VERSION . ' · ' . ($_SERVER['SERVER_PROTOCOL'] ?? '') . '</p>';\n",
                encoding="utf-8")
    sh(["chown", "-R", "www:www", str(root)], timeout=60)

    site = {"name": prep["name"], "domains": prep["domains"], "root": str(root),
            "kind": body.kind, "php_version": body.php_version or (versions.php_installed()[0]["version"]
                                                                  if body.kind == "php" else None),
            "proxy_pass": body.proxy_pass, "ssl": int(body.ssl), "http3": int(body.http3),
            "force_https": int(body.force_https), "rewrite": body.rewrite,
            "index_files": body.index_files, "enabled": 1, "remark": body.remark,
            "tls_versions": prep["tls_versions"],
            "cert_path": None, "key_path": None}

    if body.ssl:
        signed = cert_mgr.self_signed(prep["name"], prep["domains"].split())
        site["cert_path"], site["key_path"] = signed["cert"], signed["key"]

    if site["kind"] == "php":
        try:
            php_mgr.ensure_pool(site)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(400, f"PHP 进程池创建失败：{exc}") from exc

    site_id = await store.create_site(**site)
    apply = await _apply_nginx()
    await store.audit("site-create", prep["name"], user)
    return {"ok": apply["ok"], "id": site_id, "apply": apply}


@router.patch("/sites/{site_id}")
async def sites_patch(site_id: int, body: SitePatch, user: str = auth):
    site = await store.get_site(site_id)
    if not site:
        raise HTTPException(404, "站点不存在")
    patch = {k: (int(v) if isinstance(v, bool) else v)
             for k, v in body.model_dump(exclude_none=True).items()}
    if patch.get("http3") and patch.get("ssl") is None and not site["ssl"]:
        raise HTTPException(400, "开启 HTTP/3 前请先开启 SSL")
    if "tls_versions" in patch:
        patch["tls_versions"] = _tls_versions(patch["tls_versions"])
    if patch.get("rewrite") and not nginx_mgr.preset_allowed(patch.get("kind") or site["kind"], patch["rewrite"]):
        raise HTTPException(400, "伪静态预设和站点类型不匹配，换个预设或改站点类型")
    await store.update_site(site_id, **patch)
    site = await store.get_site(site_id)
    if site["kind"] == "php":
        php_mgr.ensure_pool(site)
    apply = await _apply_nginx()
    await store.audit("site-update", site["name"], user)
    return {"ok": apply["ok"], "site": site, "apply": apply}


@router.delete("/sites/{site_id}")
async def sites_delete(site_id: int, drop_files: bool = Query(False), user: str = auth):
    site = await store.get_site(site_id)
    if not site:
        raise HTTPException(404, "站点不存在")
    nginx_mgr.remove_conf(site["name"])
    if site["kind"] == "php":
        try:
            php_mgr.remove_pool(site)
        except Exception:  # noqa: BLE001
            pass
    await store.delete_site(site_id)
    if drop_files:
        shutil.rmtree(site["root"], ignore_errors=True)
    apply = await _apply_nginx()
    await store.audit("site-delete", site["name"], user)
    return {"ok": apply["ok"], "apply": apply, "files_removed": drop_files}


@router.get("/sites/{site_id}/conf")
async def site_conf(site_id: int, user: str = auth):
    site = await store.get_site(site_id)
    if not site:
        raise HTTPException(404, "站点不存在")
    all_sites = sorted([s for s in await store.list_sites() if s["enabled"]],
                       key=lambda s: nginx_mgr.slug(s["name"]))
    owner = next((s for s in all_sites if s["http3"] and s["ssl"]), None)
    text = nginx_mgr.render(site, owner is not None and owner["id"] == site_id)
    return {"conf": text, "path": str(nginx_mgr.conf_path(site["name"]))}


@router.get("/sites/{site_id}/logs")
async def site_logs(site_id: int, kind: str = Query("access"), lines: int = Query(200, le=2000),
                    user: str = auth):
    site = await store.get_site(site_id)
    if not site:
        raise HTTPException(404, "站点不存在")
    return {"path": str(core.WWWLOGS / f"{nginx_mgr.slug(site['name'])}.log"),
            "kind": kind, "content": nginx_mgr.tail_log(site["name"], kind, lines)}


@router.post("/sites/{site_id}/ssl")
async def site_ssl(site_id: int, mode: str = Body("acme", embed=True),
                   ca: str = Body("letsencrypt", embed=True), user: str = auth):
    site = await store.get_site(site_id)
    if not site:
        raise HTTPException(404, "站点不存在")
    domains = site["domains"].split()
    if not domains:
        raise HTTPException(400, "站点没有填域名")
    if mode == "selfsigned":
        res = cert_mgr.self_signed(site["name"], domains)
    else:
        webroot = str(core.BASE / "wwwacme")
        Path(webroot).mkdir(parents=True, exist_ok=True)
        res = cert_mgr.issue(site["name"], domains, webroot, ca)
    if not res.get("ok"):
        raise HTTPException(400, f"证书签发失败：{res.get('output', '')[-600:]}")
    await store.update_site(site_id, ssl=1, cert_path=res["cert"], key_path=res["key"])
    apply = await _apply_nginx()
    await store.audit("site-ssl", f"{site['name']} {mode}", user)
    meta = cert_mgr.cert_meta(res["cert"])
    return {"ok": apply["ok"], "cert": res["cert"], "meta": meta, "apply": apply}


@router.post("/nginx/reload")
async def nginx_reload(user: str = auth):
    apply = await _apply_nginx()
    await store.audit("nginx-reload", "", user)
    return apply


@router.post("/nginx/test")
async def nginx_test(user: str = auth):
    res = sh(["nginx", "-t"], timeout=30)
    return {"ok": res.ok, "output": res.text}


@router.get("/nginx")
async def nginx_info(user: str = auth):
    nginx_mgr.set_sites(await store.list_sites())
    return {**nginx_mgr.info(), "http3": sysinfo.http3_status()}


# ================================================================== PHP
@router.get("/php")
async def php_list(user: str = auth):
    latest = await versions.latest_php()
    def _collect() -> list[dict]:
        rows = php_mgr.list_versions()
        for row in rows:
            row["ini_values"] = versions.php_ini_values(row["version"])
        return rows

    items = await asyncio.to_thread(_collect)
    return {"versions": items, "latest": latest, "ini_keys": list(php_mgr.INI_DEFAULTS),
            "ini_defaults": dict(php_mgr.INI_DEFAULTS)}


@router.post("/php/install")
async def php_install(version: str = Body(..., embed=True), user: str = auth):
    if not version.replace(".", "").isdigit():
        raise HTTPException(400, "版本号不合法")
    task_id = await php_mgr.install(version)
    await store.audit("php-install", version, user)
    return {"ok": True, "task_id": task_id}


@router.post("/php/{version}/restart")
async def php_restart(version: str, user: str = auth):
    res = php_mgr.restart(version)
    return {"ok": res.ok, "output": res.text}


@router.get("/php/{version}/ini")
async def php_ini_get(version: str, user: str = auth):
    return {"version": version, "values": versions.php_ini_values(version),
            "path": str(core.PHP_PREFIX / version / "lib" / "php.ini")}


@router.post("/php/{version}/ini")
async def php_ini_set(version: str, values: dict[str, str] = Body(...), user: str = auth):
    res = php_mgr.ini_set(version, values)
    await store.audit("php-ini", f"{version} {values}", user)
    return res


@router.get("/php/{version}/extensions")
async def php_ext(version: str, user: str = auth):
    return {"version": version, "extensions": php_mgr.extensions(version)}


@router.get("/php/{version}/extensions/catalog")
async def php_ext_catalog(version: str, refresh: bool = False, user: str = auth):
    # 走线程池：里面要访问 pecl.php.net，绝不能占着事件循环
    cat = await asyncio.to_thread(php_mgr.ext_catalog, version, refresh)
    return {"version": version, "catalog": cat}


@router.post("/php/{version}/extensions/install")
async def php_ext_install(version: str, name: str = Body(..., embed=True), user: str = auth):
    try:
        task_id = await php_mgr.ext_install(version, name)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    await store.audit("php-ext-install", f"{version} {name}", user)
    return {"ok": True, "task_id": task_id}


@router.post("/php/{version}/extensions/toggle")
async def php_ext_toggle(version: str, name: str = Body(..., embed=True),
                         enabled: bool = Body(True, embed=True), user: str = auth):
    res = php_mgr.ext_toggle(version, name, enabled)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "操作失败"))
    return res


# ================================================================== MySQL
@router.get("/mysql")
async def mysql_view(user: str = auth):
    return {"info": mysql_mgr.info(), "latest": await versions.latest_mysql(),
            "databases": await store.list_dbs(), "server_dbs": mysql_mgr.list_databases()}


@router.post("/mysql/install")
async def mysql_install(version: str = Body(..., embed=True), user: str = auth):
    task_id = await mysql_mgr.install(version)
    await store.audit("mysql-install", version, user)
    return {"ok": True, "task_id": task_id}


@router.post("/mysql/root-password")
async def mysql_root_pwd(password: str = Body(..., embed=True), user: str = auth):
    res = mysql_mgr.set_root_password(password)
    return {"ok": res.ok, "output": res.text[-600:]}


@router.post("/mysql/databases")
async def mysql_create(body: DBBody, user: str = auth):
    exist = [d for d in await store.list_dbs() if d["name"] == body.name]
    if exist:
        raise HTTPException(400, f"同名数据库已存在：{body.name}")
    res = mysql_mgr.create(body.name, body.db_user, body.password, body.charset)
    if not res["ok"]:
        raise HTTPException(400, res["output"])
    db_id = await store.add_db_record(body.name, body.db_user, body.password,
                                      body.charset, body.remark)
    await store.audit("db-create", body.name, user)
    return {"ok": True, "id": db_id}


@router.delete("/mysql/databases/{db_id}")
async def mysql_drop(db_id: int, drop_server: bool = Query(True), user: str = auth):
    row = await store.get_db_record(db_id)
    if not row:
        raise HTTPException(404, "记录不存在")
    if drop_server:
        res = mysql_mgr.drop(row["name"], row["db_user"])
        if not res["ok"]:
            raise HTTPException(400, res["output"])
    await store.delete_db_record(db_id)
    await store.audit("db-drop", row["name"], user)
    return {"ok": True}


@router.post("/mysql/databases/{db_id}/password")
async def mysql_reset(db_id: int, password: str = Body(..., embed=True), user: str = auth):
    row = await store.get_db_record(db_id)
    if not row:
        raise HTTPException(404, "记录不存在")
    res = mysql_mgr.reset_password(row["db_user"], password)
    if not res["ok"]:
        raise HTTPException(400, res["output"])
    await store.execute("UPDATE databases SET db_pass=? WHERE id=?", (password, db_id))
    return {"ok": True}


@router.post("/mysql/query")
async def mysql_query(sql: str = Body(..., embed=True), database: str | None = Body(None, embed=True),
                      user: str = auth):
    res = mysql_mgr.sql(sql, database)
    await store.audit("db-query", sql[:200], user)
    return {"ok": res.ok, "output": (res.out or res.err)[:20000]}


@router.post("/mysql/databases/{db_id}/backup")
async def mysql_backup(db_id: int, user: str = auth):
    row = await store.get_db_record(db_id)
    if not row:
        raise HTTPException(404, "记录不存在")
    return mysql_mgr.dump(row["name"])


# ================================================================== 伪静态
@router.get("/sites/{site_id}/rewrite")
async def site_rewrite_get(site_id: int, user: str = auth):
    site = await store.get_site(site_id)
    if not site:
        raise HTTPException(404, "站点不存在")
    nginx_mgr.ensure_site_rewrite(site)
    data = nginx_mgr.get_rewrite(site["name"])
    return {**data, "preset": site.get("rewrite") or "none",
            "presets": [{"key": k, "title": v["title"]} for k, v in nginx_mgr.REWRITE_PRESETS.items()]}


@router.post("/sites/{site_id}/rewrite")
async def site_rewrite_save(site_id: int, content: str = Body(..., embed=True), user: str = auth):
    site = await store.get_site(site_id)
    if not site:
        raise HTTPException(404, "站点不存在")
    res = nginx_mgr.save_rewrite(site["name"], content)
    await store.audit("site-rewrite", site["name"], user)
    return res


@router.post("/sites/{site_id}/rewrite/preset")
async def site_rewrite_preset(site_id: int, preset: str = Body(..., embed=True), user: str = auth):
    site = await store.get_site(site_id)
    if not site:
        raise HTTPException(404, "站点不存在")
    if not nginx_mgr.preset_allowed(site["kind"], preset):
        raise HTTPException(400, "这个伪静态预设只给 PHP 站用；静态站选「不使用」或「单页应用 SPA」")
    res = nginx_mgr.apply_preset(site["name"], preset)
    if not res.get("ok"):
        raise HTTPException(400, res.get("output") or "伪静态校验失败")
    await store.update_site(site_id, rewrite=preset)
    await store.audit("site-rewrite-preset", f"{site['name']} {preset}", user)
    return res


# ================================================================== 优化
@router.get("/optimize")
async def optimize_get(user: str = auth):
    data = await optimize.load()
    return {**data, "applied_at": await store.get_setting("optimize_applied_at")}


@router.post("/optimize")
async def optimize_save(values: dict[str, str] = Body(...), preset: str | None = Body(None),
                        user: str = auth):
    payload = values.get("values") if "values" in values else values
    res = await optimize.save(payload, preset)
    return res


@router.post("/optimize/apply")
async def optimize_apply(user: str = auth):
    res = await optimize.apply()
    await store.audit("optimize-apply", "", user)
    return res


@router.post("/optimize/preset")
async def optimize_preset(name: str = Body(..., embed=True), user: str = auth):
    preset = optimize.PRESETS.get(name)
    if not preset:
        raise HTTPException(400, "未知预设")
    res = await optimize.save(preset["values"], name)
    await store.audit("optimize-preset", name, user)
    return res


# ================================================================== 证书
@router.get("/certs")
async def certs_list(user: str = auth):
    sites = await store.list_sites()
    items = cert_mgr.list_certs()
    by_site = {s["name"]: s for s in sites}
    for item in items:
        site = by_site.get(item.get("site") or "")
        item["domains"] = site["domains"] if site else ""
        item["http3"] = bool(site and site["http3"] and site["ssl"])
    return {"certs": items, "acme": str(cert_mgr.ACME_SH), "acme_ready": cert_mgr.ACME_SH.exists()}


@router.post("/certs/renew")
async def certs_renew(user: str = auth):
    res = cert_mgr.renew_all()
    await store.audit("cert-renew", "", user)
    return {"ok": res.ok, "output": res.text[-1500:]}


# ================================================================== 文件
@router.get("/files")
async def files_list(path: str = Query(""), user: str = auth):
    try:
        return files_mgr.ls(path)
    except files_mgr.PathError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/files/content")
async def files_content(path: str = Query(...), user: str = auth):
    try:
        return files_mgr.read(path)
    except files_mgr.PathError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/files/save")
async def files_save(path: str = Body(...), content: str = Body(...), user: str = auth):
    try:
        res = files_mgr.save(path, content)
        await store.audit("file-save", path, user)
        return res
    except files_mgr.PathError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/files/mkdir")
async def files_mkdir(path: str = Body(...), user: str = auth):
    try:
        return files_mgr.mkdir(path)
    except files_mgr.PathError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/files/delete")
async def files_delete(path: str = Body(...), user: str = auth):
    try:
        res = files_mgr.remove(path)
        await store.audit("file-delete", path, user)
        return res
    except files_mgr.PathError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/files/rename")
async def files_rename(old: str = Body(...), new: str = Body(...), user: str = auth):
    try:
        return files_mgr.rename(old, new)
    except files_mgr.PathError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/files/chmod")
async def files_chmod(path: str = Body(...), mode: str = Body(...),
                      recursive: bool = Body(False), user: str = auth):
    try:
        return files_mgr.chmod(path, mode, recursive)
    except (files_mgr.PathError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/files/upload")
async def files_upload(path: str = Body(""), file: UploadFile = File(...), user: str = auth):
    base = files_mgr.safe(path)
    base.mkdir(parents=True, exist_ok=True)
    target = base / Path(file.filename or "upload.bin").name
    with target.open("wb") as fh:
        while chunk := await file.read(1 << 20):
            fh.write(chunk)
    sh(["chown", "www:www", str(target)], timeout=30)
    await store.audit("file-upload", str(target), user)
    return {"ok": True, "path": str(target), "size": target.stat().st_size}


@router.post("/files/unzip")
async def files_unzip(path: str = Body(...), user: str = auth):
    try:
        return files_mgr.unzip(path)
    except files_mgr.PathError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/files/compress")
async def files_compress(path: str = Body(...), user: str = auth):
    try:
        return files_mgr.compress(path)
    except files_mgr.PathError as exc:
        raise HTTPException(400, str(exc)) from exc


# ================================================================== 计划任务
@router.get("/cron")
async def cron_list(user: str = auth):
    return {"jobs": await store.list_crons(), "presets": cron_mgr.PRESETS,
            "file": str(cron_mgr.CRON_FILE)}


@router.post("/cron")
async def cron_add(name: str = Body(...), expr: str = Body(...), command: str = Body(...),
                   user: str = auth):
    res = await cron_mgr.add(name, expr, command)
    if not res["ok"]:
        raise HTTPException(400, res.get("error") or res.get("output"))
    await store.audit("cron-add", f"{name} {expr}", user)
    return res


@router.delete("/cron/{cron_id}")
async def cron_delete(cron_id: int, user: str = auth):
    return await cron_mgr.remove(cron_id)


@router.post("/cron/{cron_id}/toggle")
async def cron_toggle(cron_id: int, enabled: bool = Body(..., embed=True), user: str = auth):
    return await cron_mgr.toggle(cron_id, enabled)


@router.post("/cron/run")
async def cron_run(command: str = Body(..., embed=True), user: str = auth):
    return cron_mgr.run_now(command)


# ================================================================== 系统
@router.get("/system")
async def system_view(user: str = auth):
    return {"firewall": sysinfo.firewall(), "ports": sysinfo.ports(),
            "http3": sysinfo.http3_status(), "nginx": versions.nginx_info()}


@router.post("/system/port")
async def system_port(port: int = Body(...), proto: str = Body("tcp"),
                      action: str = Body("open"), user: str = auth):
    res = sysinfo.open_port(port, proto) if action == "open" else sysinfo.close_port(port, proto)
    await store.audit(f"firewall-{action}", f"{port}/{proto}", user)
    return {"ok": res.ok, "output": res.text}


@router.get("/audit")
async def audit(user: str = auth):
    return {"items": await store.list_audit(150)}


@router.get("/logs")
async def logs(source: str = Query("panel"), lines: int = Query(200, le=2000), user: str = auth):
    mapping = {
        "panel": core.LOG_DIR / "panel.log",
        "exec": core.LOG_DIR / "exec.log",
        "nginx-error": Path("/var/log/nginx/error.log"),
        "mysql": Path("/var/log/mysql/error.log"),
    }
    path = mapping.get(source)
    if not path:
        raise HTTPException(400, "未知日志源")
    return {"path": str(path), "content": core.read_tail(path, lines)}


# ================================================================== 任务
@router.get("/tasks")
async def task_list(user: str = auth):
    return {"tasks": await store.list_tasks(24)}


@router.get("/tasks/{task_id}")
async def task_detail(task_id: int, user: str = auth):
    task = await store.get_task(task_id)
    if not task:
        raise HTTPException(404, "任务不存在")
    return {**task, "log": await tasks.tail(task_id, 120)}


@router.post("/tasks/{task_id}/cancel")
async def task_cancel(task_id: int, user: str = auth):
    await tasks.cancel(task_id)
    return {"ok": True}


# ================================================================== 更新
@router.get("/updates")
async def updates_check(force: bool = Query(False), user: str = auth):
    import json as _json
    from . import __version__ as _ver
    cache_key = f"update_payload_{_ver}"          # 面板升级后旧缓存自动失效
    if not force:
        cached = await store.get_setting(cache_key)
        last = await store.get_setting("update_last_check")
        if cached and last:
            try:
                payload = _json.loads(cached)
                # 兜底校验：绝不把「降级」当成更新推给用户
                payload["updates"] = [u for u in payload.get("updates", [])
                                      if updater.compare(u.get("latest"), u.get("current")) > 0]
                return {**payload, "cached": True}
            except ValueError:
                pass
    data = await updater.check()
    await store.set_setting("update_last_check", str(int(time.time())))
    await store.set_setting("update_pending", str(len(data["updates"])))
    await store.set_setting(cache_key, _json.dumps(data, ensure_ascii=False))
    return {**data, "cached": False}


@router.post("/updates/panel")
async def updates_panel(user: str = auth):
    data = await updater.fetch_manifest()
    panel = data.get("panel") or {}
    if not panel.get("url"):
        raise HTTPException(400, "manifest 里没有面板安装包地址")
    res = await updater.update_panel(panel["url"], panel.get("sha256"))
    await store.audit("panel-update", panel.get("version", ""), user)
    return res


def _php_alt(versions: list, top: str | None) -> str:
    """PHP 主推版之外，另列两条不同小版本的线（如 8.5.14 / 8.4.29）。"""
    seen = {top.split(".")[1] if top and "." in top else ""}
    out = []
    for v in versions:
        minor = v.split(".")[1] if "." in v else v
        if minor not in seen:
            seen.add(minor); out.append(v)
    return "可选 " + " / ".join(out[:2]) if out else ""


def _sys_openssl() -> str:
    out = sh(["openssl", "version"], timeout=8).text
    for tok in out.split():
        if tok[:1].isdigit():
            return tok
    return "3.0.2" if core.DEMO else "?"


@router.get("/components")
async def components_list(user: str = auth):
    """所有组件的「已装 / 官网最新」一览，页面用它显示清单。"""
    def _installed() -> tuple[dict, list[str], dict, dict]:
        return (versions.nginx_info(),
                sorted({p["version"] for p in versions.php_installed()}),
                mysql_mgr.info(),
                versions.redis_info())

    ng, php_local, my, rd = await asyncio.to_thread(_installed)

    ng_latest = await versions.latest_nginx()
    php_latest = await versions.latest_php()
    my_latest = await versions.latest_mysql()
    rd_latest = await versions.latest_redis()
    ssl_latest = await versions.latest_openssl()
    pcre_latest = await versions.latest_pcre2()

    def installed(prefix):
        cur = prefix / "current"
        try:
            return cur.resolve().name if cur.exists() else ""
        except Exception:  # noqa: BLE001
            return ""

    php_top = (php_latest.get("versions") or [None])[0]
    # 演示模式没有真实编译目录，按"已装最新"展示，避免清单全是未安装
    demo_ssl = demo_pcre = ""
    if core.DEMO:
        demo_ssl, demo_pcre = "3.5.10", "10.50"

    # ver 是参与比对的纯版本号（空串=没装），installed 是给人看的文案
    def item(key, name, ver, latest, note, extra="", display=None):
        ver = (ver or "").strip()
        m = re.match(r"^\d+(?:\.\d+)+", ver)
        v = m.group(0) if m else ""
        return {"key": key, "name": name, "version": v,
                "installed": display or (v or "未安装"),
                "latest": latest, "note": note, "extra": extra}

    items = [
        item("nginx", "Nginx", ng.get("version"), ng_latest.get("mainline"),
             "含 HTTP/3（quic）", f"OpenSSL {ng.get('openssl') or '?'} 编译"),
        item("openssl", "OpenSSL", installed(core.SERVER / "openssl") or demo_ssl,
             ssl_latest.get("version"), "3.5 稳定线，0-RTT 依赖它",
             "系统版 " + _sys_openssl()),
        item("pcre2", "PCRE2", installed(core.SERVER / "pcre2") or demo_pcre,
             pcre_latest.get("version"), "nginx 正则引擎，带 JIT"),
        item("php", "PHP", php_local[0] if php_local else "", php_top, "多版本共存",
             _php_alt(php_latest.get("versions") or [], php_top),
             display=", ".join(php_local) or None),
        item("mysql", "MySQL", my.get("version"), my_latest.get("lts"), "LTS 8.4 线",
             "创新版 " + str((my_latest.get("versions") or [""])[0])),
        item("redis", "Redis", rd.get("version"), rd_latest.get("version"), "缓存 / 会话 / 队列"),
    ]
    for it in items:
        it["missing"] = not it["version"]
        it["upgradable"] = bool(it["version"] and it["latest"]
                                and updater.compare(it["latest"], it["version"]) > 0)
    return {"items": items, "checked_at": int(time.time())}


@router.post("/updates/component")
async def updates_component(kind: str = Body(...), version: str = Body(None),
                            user: str = auth):
    if kind == "nginx":
        task_id = await updater.update_nginx(version)
    elif kind == "php":
        if not version:
            raise HTTPException(400, "请指定 PHP 版本")
        task_id = updater.update_php(version)
    elif kind == "mysql":
        if not version:
            raise HTTPException(400, "请指定 MySQL 版本")
        task_id = updater.update_mysql(version)
    elif kind == "redis":
        if not version:
            latest = await versions.latest_redis()
            version = latest.get("version")
        if not version:
            raise HTTPException(400, "拿不到 Redis 版本号")
        task_id = await redis_mgr.install(version)
    elif kind in ("openssl", "pcre2", "toolchain"):
        # 三个入口都走同一条龙：OpenSSL + PCRE2 + 重编 nginx
        task_id = await tasks.run_script(
            "toolchain", "升级编译底座（OpenSSL / PCRE2 / nginx）",
            ["bash", str(Path(__file__).resolve().parent.parent / "scripts" / "install_toolchain.sh")],
            timeout=3600)
    else:
        raise HTTPException(400, "不支持的组件")
    await store.audit(f"component-{kind}", str(version), user)
    return {"ok": True, "task_id": task_id}


# ================================================================== Redis
@router.get("/redis")
async def redis_info(user: str = auth):
    data = redis_mgr.info()
    latest = await versions.latest_redis()
    data["latest"] = latest
    data["upgrade_available"] = bool(
        latest.get("version") and data.get("version")
        and updater.compare(latest["version"], data["version"]) > 0)
    if data.get("installed"):
        try:
            data["stats"] = redis_mgr.stats()
        except Exception:  # noqa: BLE001
            data["stats"] = {}
    return data


@router.post("/redis/install")
async def redis_install(payload: dict = Body(default={}), user: str = auth):
    version = str(payload.get("version") or "").strip()
    if not version:
        latest = await versions.latest_redis()
        version = latest.get("version") or ""
    if not version:
        raise HTTPException(400, "拿不到 Redis 版本号，请手动指定")
    task_id = await redis_mgr.install(version)
    await store.audit("redis-install", version, user)
    return {"ok": True, "task_id": task_id, "version": version}


# ------------------------------------------------------------ 离线安装包
@router.get("/offline")
async def offline_state(user: str = auth):
    d = Path(os.environ.get("QP_SRC_CACHE") or (core.BASE / "qp-offline"))
    man = d / "manifest.json"
    if not man.exists():
        return {"present": False, "dir": str(d),
                "hint": "把离线包解压到这里（或设 QP_SRC_CACHE 指向它），装组件时就不走公网；生成：bash scripts/offline_pack.sh"}
    try:
        data = json.loads(man.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"present": False, "dir": str(d), "hint": f"清单读不出来：{exc}"}
    pkgs = []
    for x in data.get("packages", []):
        f = d / "pool" / x.get("file", "")
        pkgs.append({**x, "exists": f.exists(), "actual_bytes": f.stat().st_size if f.exists() else 0})
    ready = sum(1 for x in pkgs if x["exists"] and x["actual_bytes"] == x.get("bytes"))
    return {"present": True, "dir": str(d), "files": len(pkgs), "ready": ready,
            "total_human": data.get("total_human", ""), "generated_at": data.get("generated_at", ""),
            "usage": data.get("usage", ""), "packages": pkgs}


# ------------------------------------------------------------ 配置文件中心
@router.get("/configs")
async def configs_list(comp: str = Query("nginx"), user: str = auth):
    return {"comp": comp, "files": config_mgr.files(comp)}


@router.get("/config")
async def config_read(comp: str = Query(...), file: str = Query(...), user: str = auth):
    try:
        return config_mgr.read(comp, file)
    except FileNotFoundError as exc:
        raise HTTPException(404, f"配置文件不存在：{exc}") from exc


@router.post("/config")
async def config_write(payload: dict = Body(...), user: str = auth):
    comp = (payload.get("comp") or "").strip()
    file_id = (payload.get("file") or "").strip()
    content = payload.get("content")
    if not comp or not file_id or not isinstance(content, str):
        raise HTTPException(400, "要传 comp / file / content")
    if len(content) > 1024 * 1024:
        raise HTTPException(400, "内容超过 1MB，配置文件不该这么大")
    try:
        res = config_mgr.write(comp, file_id, content, payload.get("version"))
    except FileNotFoundError as exc:
        raise HTTPException(404, f"配置文件不存在：{exc}") from exc
    await store.audit("config-write", f"{comp}/{file_id}", user)
    if not res.get("ok") and not res.get("rolled_back"):
        raise HTTPException(400, res.get("output") or "写入后重载失败（配置本身是合法的）")
    return res


@router.get("/redis/config")
async def redis_config(user: str = auth):
    data = redis_mgr.info()
    return {"values": data["values"], "conf_keys": data["conf_keys"],
            "conf": data["conf"], "password_set": data["password_set"]}


@router.post("/redis/config")
async def redis_config_save(payload: dict = Body(...), user: str = auth):
    values = payload.get("values") if isinstance(payload.get("values"), dict) else payload
    res = redis_mgr.save_config({k: str(v) for k, v in values.items() if v is not None})
    if not res.get("ok"):
        raise HTTPException(400, res.get("output") or "保存失败，可能是配置项不合法")
    await store.audit("redis-config", str(res.get("applied")), user)
    return res


@router.get("/redis/password/suggest")
async def redis_password_suggest(user: str = auth):
    return {"password": redis_mgr.rand_password(), "length": 24}


@router.post("/redis/password")
async def redis_password(payload: dict = Body(...), user: str = auth):
    pwd = (payload.get("password") or "").strip()
    if not pwd:
        pwd = redis_mgr.rand_password()
    res = redis_mgr.set_password(pwd)
    if not res.get("ok"):
        raise HTTPException(400, res.get("output") or "设置密码失败")
    await store.audit("redis-password", "已更新访问密码", user)
    return {"ok": True, "password": pwd, "output": res.get("output")}


@router.post("/redis/restart")
async def redis_restart(user: str = auth):
    res = redis_mgr.restart()
    await store.audit("redis-restart", "", user)
    return {"ok": res.ok, "output": res.text[-600:]}


# ================================================================== 打包 App
@router.get("/app")
async def app_status(user: str = auth):
    """打包环境探测 + 已有产物 + 签名证书，页面一次拿全。"""
    sites = await store.list_sites()
    return {
        "tools": appbuild.tools(),
        "apps": appbuild.apps(),
        "keystore": appbuild.keystore_info(),
        "sites": [{"id": s["id"], "name": s["name"], "domains": s["domains"],
                   "ssl": s["ssl"]} for s in sites],
        "sdk": str(appbuild.SDK_DIR),
    }


@router.post("/app/tools")
async def app_tools_install(user: str = auth):
    """缺什么补什么：一次性把 JDK / build-tools / platform / zip 补到可用。"""
    if appbuild.tools()["ok"] and not core.DEMO:
        return {"ok": True, "task_id": 0, "message": "环境已经齐了，无需安装"}
    task_id = await appbuild.install_tools()
    await store.audit("app-tools-install", "补装 Android 打包工具链", user)
    return {"ok": True, "task_id": task_id}


@router.post("/app/icon")
async def app_icon_upload(file: UploadFile = File(...), user: str = auth):
    content = await file.read()
    try:
        path = appbuild.save_icon(file.filename or "icon.png", content)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "path": path, "size": len(content)}


@router.post("/app/build")
async def app_build(payload: dict = Body(...), user: str = auth):
    payload = dict(payload)
    site_id = payload.pop("site_id", None)
    if site_id and not payload.get("url"):
        site = await store.get_site(int(site_id)) if hasattr(store, "get_site") else None
        if site:
            domain = (site["domains"] or site["name"]).split()[0]
            payload["url"] = ("https://" if site["ssl"] else "http://") + domain
    try:
        task_id, data = await appbuild.build(payload, icon_path=payload.get("icon_path"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc
    await store.audit("app-build", f"{data['pkg']} {data['version']}", user)
    return {"ok": True, "task_id": task_id, **data}


@router.get("/app/download/{file}")
async def app_download(file: str, user: str = auth):
    apk = appbuild.APPS_DIR / Path(file).name
    if not apk.is_file() or not apk.name.endswith(".apk"):
        raise HTTPException(404, "文件不存在")
    await store.audit("app-download", apk.name, user)
    from fastapi.responses import FileResponse
    return FileResponse(str(apk), media_type="application/vnd.android.package-archive",
                        filename=apk.name)


@router.delete("/app/{file}")
async def app_delete(file: str, user: str = auth):
    if not appbuild.delete(file):
        raise HTTPException(404, "文件不存在")
    await store.audit("app-delete", file, user)
    return {"ok": True}


# ================================================================== 设置
# ---------------------------------------------------------------- 面板自身 HTTP/3
@router.get("/panel/h3")
async def panel_h3_get(user: str = auth):
    cfg = panelcfg.load()
    st = nginx_mgr.panel_h3_state(cfg["port"])
    st["panel_https"] = bool(cfg.get("https"))
    st["available"] = bool(cfg.get("https"))
    st["url"] = f"https://<服务器IP>:{st['port']}/" if st["on"] else ""
    st["note"] = ("" if st["available"] else "面板还没开 HTTPS：先在上面的「登录地址与加密」里开启面板 HTTPS，之后才能选是否走 H3") or ("面板 H3 用独立端口，443 留给站点；首次访问回退 h2/h1，拿到 Alt-Svc 后浏览器自动切到 h3"
                  if st["on"] else "开启后可用 https://<服务器IP>:8443 访问面板，浏览器会自动优先走 HTTP/3")
    return st


@router.post("/panel/h3")
async def panel_h3_set(payload: dict = Body(...), user: str = auth):
    on = bool(payload.get("on"))
    port = int(payload.get("port") or nginx_mgr.PANEL_H3_DEFAULT_PORT)
    cfg = panelcfg.load()
    if on and not cfg.get("https"):
        raise HTTPException(400, "面板还没开启 HTTPS：H3 只在 HTTPS 之上提供，请先开启面板 HTTPS")
    res = nginx_mgr.panel_h3_apply(on, cfg["port"], port, bool(cfg.get("https")))
    if not res.get("ok"):
        raise HTTPException(400, res.get("output") or "应用失败")
    await store.set_setting("panel_h3_port", str(port) if on else "")
    await store.audit("panel-h3", f"{'开' if on else '关'} {port}", user)
    st = nginx_mgr.panel_h3_state(cfg["port"])
    st["url"] = f"https://<服务器IP>:{st['port']}/" if st["on"] else ""
    return {"ok": True, **st}


@router.get("/settings")
async def settings_get(user: str = auth):
    keys = ("update_manifest_url", "auto_update_check")
    out = {}
    for k in keys:
        out[k] = await store.get_setting(k)
    cfg = panelcfg.load()
    out["update_manifest_url"] = out["update_manifest_url"] or updater.DEFAULT_MANIFEST
    out["panel"] = {
        "port": cfg["port"],
        "entry": cfg.get("entry") or "",
        "https": bool(cfg.get("https")),
        "https_ready": panelcfg.https_ready(),
        "access_path": f"/{cfg['entry']}" if cfg.get("entry") else "/",
        "demo": core.DEMO,
    }
    out["panel_port"] = cfg["port"]          # 兼容旧前端字段
    out["username"] = user
    return out


@router.post("/settings/panel")
async def settings_panel(payload: dict = Body(...), user: str = auth):
    """改面板端口 / 安全入口 / 是否 HTTPS。改完需要重启面板进程才生效。"""
    cfg = panelcfg.load()
    port = payload.get("port")
    entry = payload.get("entry")
    https = payload.get("https")
    changed: list[str] = []

    if port is not None and str(port).strip():
        try:
            port = int(str(port).strip())
        except ValueError:
            raise HTTPException(400, "端口必须是数字")
        if not (1 <= port <= 65535):
            raise HTTPException(400, "端口范围 1-65535")
        if port != cfg["port"]:
            cfg["port"] = port
            changed.append(f"端口 {port}")

    if entry is not None:
        entry = str(entry).strip().strip("/")
        if not panelcfg.valid_entry(entry):
            raise HTTPException(400, "安全入口只能用 3-32 位字母、数字、下划线或减号，且不能是 api/static")
        if entry != (cfg.get("entry") or ""):
            cfg["entry"] = entry
            changed.append(f"安全入口 /{entry}" if entry else "安全入口关闭")

    if https is not None:
        want = bool(https)
        if want and not cfg.get("https"):
            if not core.DEMO:
                if not (cfg.get("cert") and cfg.get("key")):
                    res = cert_mgr.self_signed("panel", ["localhost", "127.0.0.1"])
                    if not res.get("ok"):
                        raise HTTPException(400, "生成自签证书失败：" + (res.get("output") or ""))
                    cfg["cert"], cfg["key"] = res["cert"], res["key"]
            cfg["https"] = True
            changed.append("HTTPS 开启")
        elif not want and cfg.get("https"):
            cfg["https"] = False
            changed.append("HTTPS 关闭")
            # H3 建立在 HTTPS 之上：面板 HTTPS 关掉，H3 入口一起撤，避免留个半开的坑
            if nginx_mgr.PANEL_H3_CONF.exists():
                nginx_mgr.PANEL_H3_CONF.unlink()
                sh(["nginx", "-s", "reload"], timeout=15)
                changed.append("面板 H3 已随之关闭")

    if not changed:
        return {"ok": True, "changed": [], "restart_required": False, "panel": panelcfg.load()}

    panelcfg.save(cfg)
    await store.audit("panel-settings", ", ".join(changed), user)
    out = panelcfg.load()
    return {
        "ok": True,
        "changed": changed,
        "restart_required": True,
        "panel": {
            "port": out["port"],
            "entry": out.get("entry") or "",
            "https": bool(out.get("https")),
            "https_ready": panelcfg.https_ready(),
            "access_path": f"/{out['entry']}" if out.get("entry") else "/",
            "demo": core.DEMO,
        },
        "note": "演示模式只记录配置，不会真的重启" if core.DEMO else "重启面板后生效",
    }


@router.post("/settings/account")
async def settings_account(payload: dict = Body(...), user: str = auth):
    """改登录用户名 / 口令（相当于宝塔的 bt 菜单 6）。"""
    new_user = (payload.get("username") or "").strip()
    new_pass = (payload.get("password") or "").strip()
    if not new_user and not new_pass:
        raise HTTPException(400, "用户名和新口令至少填一项")
    if new_user and not re.fullmatch(r"[A-Za-z0-9_@.\-]{3,32}", new_user):
        raise HTTPException(400, "用户名 3-32 位，仅字母数字与 _ @ . -")
    if new_pass and len(new_pass) < 8:
        raise HTTPException(400, "新口令至少 8 位")

    if new_user and new_user != user:
        exists = await store.one("SELECT 1 AS x FROM users WHERE username=?", (new_user,))
        if exists:
            raise HTTPException(400, "用户名已存在")
        await store.execute("UPDATE users SET username=? WHERE username=?", (new_user, user))
        await store.execute("UPDATE sessions SET username=? WHERE username=?", (new_user, user))
        user = new_user
    if new_pass:
        await store.execute("UPDATE users SET pass_hash=? WHERE username=?",
                            (security.hash_password(new_pass), user))
        await store.execute("DELETE FROM sessions WHERE username=?", (user,))
    await store.audit("account-update", f"user={user} pwd={'yes' if new_pass else 'no'}", user)
    return {"ok": True, "username": user, "relogin": bool(new_pass)}


@router.post("/system/restart")
async def system_restart(user: str = auth):
    """重启面板进程（延迟 1 秒，让响应先发出去）。"""
    if core.DEMO:
        return {"ok": True, "demo": True, "note": "演示模式不会重启"}
    await store.audit("panel-restart", "", user)
    subprocess.Popen(["bash", "-c", "sleep 1; systemctl restart quicpanel"],
                     start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"ok": True, "note": "面板正在重启，约 3 秒后自动恢复"}


@router.post("/settings")
async def settings_set(payload: dict[str, str] = Body(...), user: str = auth):
    # 只收真会被读的键：避免前端传了没人用的设置，看着保存成功其实不生效
    allow = ("update_manifest_url", "auto_update_check")
    unknown = [k for k in payload if k not in allow]
    if unknown:
        raise HTTPException(400, f"不支持的设置项：{', '.join(unknown)}")
    for key, value in payload.items():
        value = str(value).strip()
        if key == "auto_update_check" and value not in ("0", "1"):
            raise HTTPException(400, "auto_update_check 只能是 0 或 1")
        if key == "update_manifest_url" and value and not value.startswith(("http://", "https://")):
            raise HTTPException(400, "更新源地址必须是 http(s) 链接")
        await store.set_setting(key, value)
    await store.audit("settings", str(payload), user)
    return {"ok": True}


@router.post("/backup")
async def panel_backup(user: str = auth):
    """把面板数据（sqlite + 配置 + 站点 conf）打成一个包，方便迁移。"""
    out_dir = core.BASE / "backup"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    stage = out_dir / f"quicpanel-{stamp}"
    stage.mkdir(exist_ok=True)
    shutil.copy2(core.DB_FILE, stage / "panel.db")
    if (PANEL_DIR / "mysql_root.cnf").exists():
        shutil.copy2(PANEL_DIR / "mysql_root.cnf", stage / "mysql_root.cnf")
    shutil.copytree(core.NGINX_CONF / "conf.d", stage / "conf.d", dirs_exist_ok=True)
    archive = shutil.make_archive(str(stage), "gztar", root_dir=stage)
    shutil.rmtree(stage, ignore_errors=True)
    return {"ok": True, "file": archive}


# ================================================================== WAF
class WafSettings(BaseModel):
    enabled: bool | None = None
    preset: str | None = None      # core | wp | strict
    mode: str | None = None        # block | log


class WafSiteBody(BaseModel):
    name: str
    on: bool = True
    wp: bool = False


class WafRuleBody(BaseModel):
    id: str
    on: bool = True


class WafRuleAdd(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    target: str = "uri"            # uri | args | ua | method | all
    action: str = "block"          # block | challenge
    pattern: str = Field(min_length=3, max_length=300)


class WafWhitelist(BaseModel):
    ips: list[str] = []
    urls: list[str] = []


class WafShield(BaseModel):
    on: bool
    hours: float = 0               # 0 = 一直开到手动关；1 / 6 / 24 = 定时自动关


class WafAutoban(BaseModel):
    on: bool = True
    threshold: int = 20            # 窗口期内被拦几次就封
    window_min: int = 10
    ban_min: int = 30


class WafBlacklist(BaseModel):
    action: str = "unban"          # unban | clear | add
    ip: str = ""


def _waf_guard(pattern: str) -> str:
    """自定义规则的安全阀：nginx 配置里的雷都先排掉。"""
    bad = [ch for ch in ('"', "{", "}", "$", ";", "#") if ch in pattern]
    if bad:
        raise HTTPException(400, f"正则里不能出现 {''.join(bad)}（nginx 会当变量/块边界）")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise HTTPException(400, f"正则写错：{exc}") from exc
    return pattern


@router.get("/waf")
async def waf_status(user: str = auth):
    cfg = await waf.load()
    items = await waf.rules(cfg)
    sites = await store.list_sites()
    site_rows = []
    for s in sites:
        slug = waf.slug(s["name"])
        conf = (cfg.get("sites") or {}).get(slug) or {}
        logs = waf.parse_log(s["name"], 400)
        site_rows.append({
            "name": s["name"], "slug": slug,
            "on": bool(conf.get("on")), "wp": bool(conf.get("wp")),
            "status": s.get("status") or "",
            "blocked": sum(1 for x in logs if x["status"] in (403, 429)),
            "last": logs[0] if logs else None,
        })
    now = time.time()
    bans = [{"ip": b["ip"], "until": int(b.get("until") or 0), "hits": b.get("hits") or 0,
             "reason": b.get("reason") or "",
             "left_min": max(0, round((int(b.get("until") or 0) - now) / 60))}
            for b in (cfg.get("blacklist") or []) if int(b.get("until") or 0) > now]
    bans.sort(key=lambda x: -x["left_min"])
    shield = cfg.get("shield") or {}
    return {
        "enabled": cfg.get("enabled"), "preset": cfg.get("preset"), "mode": cfg.get("mode"),
        "presets": [{"key": k, **v} for k, v in waf.PRESETS.items()],
        "rules": items, "sites": site_rows,
        "whitelist": cfg.get("whitelist"),
        "shield": {"on": waf.shield_active(cfg), "until": int(shield.get("until") or 0),
                   "left_min": (max(0, round((int(shield.get("until") or 0) - now) / 60))
                                if waf.shield_active(cfg) and int(shield.get("until") or 0) else 0)},
        "autoban": cfg.get("autoban"),
        "blacklist": bans,
        "stats": {
            "rules_on": sum(1 for r in items if r.get("on")),
            "sites_on": sum(1 for r in site_rows if r["on"]),
            "blocked": sum(r["blocked"] for r in site_rows),
            "banned": len(bans),
        },
        "conf": {"http": str(waf.HTTP_CONF), "dir": str(waf.WAF_DIR),
                 "pages": str(waf.PAGES_DIR)},
    }


@router.post("/waf/settings")
async def waf_save_settings(body: WafSettings, user: str = auth):
    cfg = await waf.load()
    if body.preset and body.preset not in waf.PRESETS:
        raise HTTPException(400, "预设只能是 core / wp / strict")
    if body.mode and body.mode not in ("block", "log"):
        raise HTTPException(400, "模式只能是 block / log")
    for k in ("enabled", "preset", "mode"):
        v = getattr(body, k)
        if v is not None:
            cfg[k] = v
    await waf.save(cfg)
    sites = await store.list_sites()
    res = await waf.apply(cfg, sites)
    await store.audit("waf-settings", f"enabled={cfg['enabled']} preset={cfg['preset']} "
                                     f"mode={cfg['mode']}", user)
    return {"ok": res.get("ok"), **res}


@router.post("/waf/site")
async def waf_site_toggle(body: WafSiteBody, user: str = auth):
    cfg = await waf.load()
    slug = waf.slug(body.name)
    cfg.setdefault("sites", {})[slug] = {"on": body.on, "wp": body.wp}
    await waf.save(cfg)
    sites = await store.list_sites()
    res = await waf.apply(cfg, sites)
    await store.audit("waf-site", f"{slug} on={body.on} wp={body.wp}", user)
    return {"ok": res.get("ok"), **res}


@router.post("/waf/rule")
async def waf_rule_toggle(body: WafRuleBody, user: str = auth):
    cfg = await waf.load()
    off = set(cfg.get("rules_off") or [])
    on = set(cfg.get("rules_on") or [])
    known = {r["id"] for r in waf.RULES} | {c["id"] for c in (cfg.get("custom") or [])}
    if body.id not in known:
        raise HTTPException(404, "没有这条规则")
    if body.on:
        off.discard(body.id)
        on.add(body.id)
    else:
        on.discard(body.id)
        off.add(body.id)
    cfg["rules_off"] = sorted(off)
    cfg["rules_on"] = sorted(on)
    await waf.save(cfg)
    sites = await store.list_sites()
    res = await waf.apply(cfg, sites)
    return {"ok": res.get("ok"), **res}


@router.post("/waf/rule/add")
async def waf_rule_add(body: WafRuleAdd, user: str = auth):
    if body.target not in ("uri", "args", "ua", "method", "all"):
        raise HTTPException(400, "target 只能是 uri / args / ua / method / all")
    pattern = _waf_guard(body.pattern.strip())
    cfg = await waf.load()
    rid = "custom_" + str(int(time.time()))[-6:]
    cfg.setdefault("custom", []).append({
        "id": rid, "group": "core", "name": body.name.strip(), "target": body.target,
        "pattern": pattern, "on": True, "custom": True,
        "action": "challenge" if body.action == "challenge" else "block",
    })
    await waf.save(cfg)
    sites = await store.list_sites()
    res = await waf.apply(cfg, sites)
    await store.audit("waf-rule-add", f"{body.name} {body.target} {pattern}", user)
    return {"ok": res.get("ok"), "id": rid, **res}


@router.post("/waf/rule/delete")
async def waf_rule_delete(body: WafRuleBody, user: str = auth):
    cfg = await waf.load()
    before = len(cfg.get("custom") or [])
    cfg["custom"] = [c for c in (cfg.get("custom") or []) if c["id"] != body.id]
    if len(cfg["custom"]) == before:
        raise HTTPException(404, "自定义规则里没有这条")
    await waf.save(cfg)
    sites = await store.list_sites()
    res = await waf.apply(cfg, sites)
    return {"ok": res.get("ok"), **res}


@router.post("/waf/whitelist")
async def waf_whitelist(body: WafWhitelist, user: str = auth):
    ips = [x.strip() for x in body.ips if x.strip()][:200]
    urls = [x.strip() for x in body.urls if x.strip()][:200]
    for u in urls:
        _waf_guard(u)
    cfg = await waf.load()
    cfg["whitelist"] = {"ips": ips, "urls": urls}
    await waf.save(cfg)
    sites = await store.list_sites()
    res = await waf.apply(cfg, sites)
    await store.audit("waf-whitelist", f"ips={len(ips)} urls={len(urls)}", user)
    return {"ok": res.get("ok"), **res}


@router.post("/waf/shield")
async def waf_shield(body: WafShield, user: str = auth):
    """盾：类 Cloudflare 的 Under Attack 模式，临时把防护拉到最紧。"""
    cfg = await waf.load()
    hours = max(0.0, min(float(body.hours or 0), 168.0))
    until = int(time.time() + hours * 3600) if (body.on and hours) else 0
    cfg["shield"] = {"on": bool(body.on), "until": until}
    await waf.save(cfg)
    sites = await store.list_sites()
    res = await waf.apply(cfg, sites)
    await store.audit("waf-shield", f"on={body.on} hours={hours}", user)
    return {"ok": res.get("ok"), "shield": cfg["shield"], **res}


@router.post("/waf/autoban")
async def waf_autoban_save(body: WafAutoban, user: str = auth):
    cfg = await waf.load()
    cfg["autoban"] = {
        "on": bool(body.on),
        "threshold": max(3, min(int(body.threshold or 20), 500)),
        "window_min": max(1, min(int(body.window_min or 10), 1440)),
        "ban_min": max(1, min(int(body.ban_min or 30), 43200)),
    }
    await waf.save(cfg)
    await store.audit("waf-autoban", str(cfg["autoban"]), user)
    return {"ok": True, "autoban": cfg["autoban"]}


@router.post("/waf/autoban/run")
async def waf_autoban_run(user: str = auth):
    """立刻按日志跑一次统计（面板上的「立即扫描」）。"""
    res = await waf.autoban()
    await store.audit("waf-autoban-run", str(res.get("added")), user)
    return res


@router.post("/waf/blacklist")
async def waf_blacklist(body: WafBlacklist, user: str = auth):
    cfg = await waf.load()
    now = time.time()
    live = [b for b in (cfg.get("blacklist") or []) if int(b.get("until") or 0) > now]
    if body.action == "clear":
        n = len(live)
        cfg["blacklist"] = []
    elif body.action == "add":
        ip = (body.ip or "").strip()
        if not re.match(r"^[0-9a-fA-F:.]{3,45}$", ip):
            raise HTTPException(400, "IP 格式不对")
        if any(b["ip"] == ip for b in live):
            return {"ok": True, "note": "已在黑名单里"}
        live.append({"ip": ip, "until": int(now + 3600), "hits": 0, "reason": "手动封禁 1 小时"})
        cfg["blacklist"] = live
        n = 1
    else:
        ip = (body.ip or "").strip()
        before = len(live)
        cfg["blacklist"] = [b for b in live if b["ip"] != ip]
        n = before - len(cfg["blacklist"])
        if not n:
            raise HTTPException(404, "黑名单里没有这个 IP")
    await waf.save(cfg)
    sites = await store.list_sites()
    res = await waf.apply(cfg, sites)
    await store.audit("waf-blacklist", f"{body.action} {body.ip} n={n}", user)
    return {"ok": res.get("ok"), "removed": n, **res}


@router.get("/waf/preview")
async def waf_preview(kind: str = Query("403", pattern="^(403|429|challenge)$"),
                      user: str = auth):
    """在面板里预览拦截页（服务端把 SSI 占位符换成示例值，不经过 nginx）。"""
    return Response(content=waf.render_preview(kind), media_type="text/html; charset=utf-8")


@router.get("/waf/logs")
async def waf_logs(site: str = Query(...), lines: int = Query(100, ge=1, le=1000),
                   user: str = auth):
    return {"site": site, "path": str(waf.log_path(site)),
            "items": waf.parse_log(site, lines),
            "raw": core.read_tail(waf.log_path(site), min(lines, 100))}


@router.post("/waf/logs/clear")
async def waf_logs_clear(body: WafSiteBody, user: str = auth):
    res = waf.clear_log(body.name)
    await store.audit("waf-log-clear", body.name, user)
    return res


@router.post("/waf/test")
async def waf_test(body: WafSiteBody, user: str = auth):
    """规则自测（纯 Python 正则，任何环境都能跑）+ 真机探测（有 nginx 才发请求）。"""
    cfg = await waf.load()
    slug = waf.slug(body.name)
    wp_mode = cfg.get("preset") in ("wp", "strict") or bool(body.wp)
    results = waf.self_test(cfg, wp_mode)

    live = []
    if not core.DEMO:
        hosts = ""
        for s in await store.list_sites():
            if waf.slug(s["name"]) == slug:
                hosts = (s.get("domains") or s["name"]).split()[0]
                break
        if hosts:
            for sample in waf.SAMPLES[:4]:
                url = f"http://127.0.0.1{sample['value']}" if sample["target"] == "uri" else \
                      f"http://127.0.0.1/?{sample['value']}"
                args = ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-m", "6",
                        "-H", f"Host: {hosts}", url]
                if sample["target"] == "ua":
                    args += ["-A", sample["value"]]
                code = sh(args, timeout=10).out.strip()
                live.append({"name": sample["name"], "status": code})
    return {"results": results, "live": live,
            "note": "演示模式只做正则匹配，不发真实请求" if core.DEMO else "已对 127.0.0.1 按 Host 头实测"}


# ================================================================== 监控报表 / 探针
class ReportGeoBody(BaseModel):
    enabled: bool | None = None
    provider: str | None = None
    custom_url: str | None = None
    ttl_hours: int | None = None


class StatCfgBody(BaseModel):
    enabled: bool | None = None
    site: str | None = None
    on: bool | None = None


@router.post("/stat/hit")
async def stat_hit(request: Request):
    """探针上报入口：免登录（站点前端匿名上报），按 IP 限流 + 2 秒去重。

    nginx 反代时会把 ?site=<slug> 固定带上，所以前端不用自己知道站点名。
    """
    ip = security.client_ip(request)
    if stats.too_fast(ip, limit=300, window=60):
        return {"ok": False, "skip": "rate"}
    site = (request.query_params.get("site") or "").strip()[:64]
    if not site:
        return {"ok": False, "skip": "no-site"}
    raw = await request.body()
    try:
        payload = json.loads(raw or b"{}")
        if not isinstance(payload, dict):
            payload = {}
    except Exception:  # noqa: BLE001
        payload = {}
    return await stats.collect(payload, site, ip, request.headers.get("user-agent", ""))


@router.get("/report")
async def report_view(site: str = Query(...), hours: int = Query(24), user: str = auth):
    """站点监控报表：探针数据（准） + 日志数据（兜底/安全侧）。"""
    if not await store.one("SELECT name FROM sites WHERE name=?", (site,)):
        raise HTTPException(404, "站点不存在")
    return await report.build(site, hours)


@router.get("/report/geo")
async def report_geo_get(user: str = auth):
    cfg = await report.geo_cfg()
    return {"conf": cfg, "cache": await report.cache_stats(),
            "probe": await report.geo_probe(cfg)}


@router.post("/report/geo")
async def report_geo_set(body: ReportGeoBody, user: str = auth):
    cfg = await report.save_geo_cfg(body.model_dump(exclude_none=True))
    return {"ok": True, "conf": cfg, "probe": await report.geo_probe(cfg)}


@router.post("/report/geo/purge")
async def report_geo_purge(user: str = auth):
    return {"ok": True, "removed": await report.purge_cache()}


@router.get("/stats")
async def stats_get(user: str = auth):
    """探针开关状态 + 各站探针数据量。"""
    cfg = nginx_mgr.stat_cfg()
    sites = await store.list_sites()
    out = []
    for s in sites:
        slug = nginx_mgr.slug(s["name"])
        on = bool((cfg.get("sites") or {}).get(slug, {}).get("on", True))
        cnt = await stats.count(slug)
        out.append({"name": s["name"], "slug": slug, "on": on, "enabled": bool(s.get("enabled")),
                    "hits": cnt["hits"], "last": cnt["last"]})
    return {"conf": {"enabled": cfg.get("enabled", True)}, "sites": out,
            "script": "/__qp_stat.js", "endpoint": "/__qp_stat/hit"}


@router.post("/stats")
async def stats_set(body: StatCfgBody, user: str = auth):
    cfg = nginx_mgr.stat_cfg()
    if body.enabled is not None:
        cfg["enabled"] = bool(body.enabled)
    if body.site is not None and body.on is not None:
        sites = dict(cfg.get("sites") or {})
        sites[nginx_mgr.slug(body.site)] = {"on": bool(body.on)}
        cfg["sites"] = sites
    await store.set_setting("stats", json.dumps(cfg, ensure_ascii=False))
    nginx_mgr.stat_cfg(force=True)
    res = nginx_mgr.apply_all()
    return {"ok": res.ok, "output": res.text[-600:]}


@router.post("/stats/purge")
async def stats_purge(body: dict = Body(default={}), user: str = auth):
    return {"ok": True, "removed": await stats.purge(body.get("site"))}


# ================================================================== 扫码登录 / API 令牌
class QrConfirmBody(BaseModel):
    id: str
    k: str
    api: bool = False
    username: str | None = None
    password: str | None = None


def _panel_base(request: Request) -> str:
    cfg = panelcfg.load()
    scheme = "https" if cfg.get("https") else request.url.scheme
    entry = (cfg.get("entry") or "").strip("/")
    port = cfg.get("port") or 8888
    host = request.headers.get("host") or f"127.0.0.1:{port}"
    base = f"{scheme}://{host}"
    return f"{base}/{entry}" if entry else base


@router.get("/qr/new")
async def qr_new(request: Request):
    """公开接口：登录页要拿二维码，所以不要求登录；按 IP 限流。"""
    ip = security.client_ip(request)
    if stats.too_fast("qr:" + ip, limit=30, window=60):
        raise HTTPException(429, "请求太频繁，稍后再试")
    return await qrlogin.new(_panel_base(request))


@router.get("/qr/poll")
async def qr_poll(response: Response, id: str = Query(...), k: str = Query(...)):
    info = await qrlogin.poll(id, k)
    if info.get("status") == "approved":
        token = await security.create_session(info["user"], "qr-login", "扫码登录")
        response.set_cookie(security.SESSION_COOKIE, token, httponly=True, samesite="strict",
                            max_age=security.SESSION_TTL, path="/")
        await store.audit("login-qr", "", info["user"])
        return {"status": "approved", "user": info["user"]}
    return info


@router.post("/qr/confirm")
async def qr_confirm(body: QrConfirmBody, request: Request):
    """手机端确认：带账号口令可直接确认；不带的话必须是已登录的浏览器。"""
    ip = security.client_ip(request)
    user = None
    if body.username and body.password:
        security.check_rate_limit(ip, body.username)
        row = await store.one("SELECT * FROM users WHERE username=?", (body.username,))
        if row and security.verify_password(body.password, row["pass_hash"]):
            security.clear_failures(ip, body.username)
            user = row["username"]
        else:
            security.note_failure(ip, body.username)
            raise HTTPException(401, "用户名或口令不对")
    else:
        try:
            user = await security.current_user(
                request.cookies.get(security.SESSION_COOKIE), request.headers.get("authorization"))
        except HTTPException:
            raise HTTPException(401, "请先登录，或带上账号口令确认")
    res = await qrlogin.confirm(body.id, body.k, user, ip, request.headers.get("user-agent", ""),
                                api=bool(body.api))
    if res.get("ok"):
        await store.audit("qr-confirm", "", user, ip)
    return res


@router.get("/tokens")
async def tokens_list(user: str = auth):
    return {"items": await qrlogin.list_tokens()}


@router.post("/tokens/revoke")
async def tokens_revoke(body: dict = Body(default={}), user: str = auth):
    if body.get("all"):
        return {"ok": True, "removed": await qrlogin.revoke_all()}
    return {"ok": await qrlogin.revoke_token(str(body.get("token") or ""))}
