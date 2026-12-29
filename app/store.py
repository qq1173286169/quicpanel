"""SQLite 存储层：用户、会话、站点、数据库记录、任务、审计、设置。"""
from __future__ import annotations

import json
import time
from typing import Any, Iterable

import aiosqlite

from .core import DB_FILE, ensure_dirs

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    pass_hash TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    last_login INTEGER
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    ip TEXT,
    ua TEXT,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    domains TEXT NOT NULL,
    root TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'php',          -- php | static | proxy
    php_version TEXT,
    proxy_pass TEXT,
    ssl INTEGER NOT NULL DEFAULT 0,
    cert_path TEXT,
    key_path TEXT,
    force_https INTEGER NOT NULL DEFAULT 0,
    http3 INTEGER NOT NULL DEFAULT 1,
    rewrite TEXT NOT NULL DEFAULT 'none',
    index_files TEXT NOT NULL DEFAULT 'index.php index.html',
    enabled INTEGER NOT NULL DEFAULT 1,
    tls_versions TEXT NOT NULL DEFAULT '1.1,1.2,1.3',  -- 允许的 TLS 版本，逗号分隔：1.0,1.1,1.2,1.3
    remark TEXT,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS databases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    db_user TEXT NOT NULL,
    db_pass TEXT NOT NULL,
    charset TEXT NOT NULL DEFAULT 'utf8mb4',
    remark TEXT,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',    -- running | done | failed
    progress INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    log_path TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    finished_at INTEGER
);

CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    username TEXT,
    action TEXT NOT NULL,
    detail TEXT,
    ip TEXT
);

CREATE TABLE IF NOT EXISTS cron_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    expr TEXT NOT NULL,
    command TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def _now() -> int:
    return int(time.time())


async def init() -> None:
    ensure_dirs()
    async with aiosqlite.connect(DB_FILE) as db:
        await db.executescript(SCHEMA)
        cur = await db.execute("PRAGMA table_info(sites)")
        cols = {r[1] for r in await cur.fetchall()}
        if "tls_versions" not in cols:  # 老库补列：默认 1.1/1.2/1.3 全开
            await db.execute(
                "ALTER TABLE sites ADD COLUMN tls_versions TEXT NOT NULL DEFAULT '1.1,1.2,1.3'")
        await db.commit()


async def rows(sql: str, params: Iterable[Any] = ()) -> list[dict]:
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(sql, tuple(params)) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def one(sql: str, params: Iterable[Any] = ()) -> dict | None:
    data = await rows(sql, params)
    return data[0] if data else None


async def execute(sql: str, params: Iterable[Any] = ()) -> int:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(sql, tuple(params))
        await db.commit()
        return cur.lastrowid or 0


async def scalar(sql: str, params: Iterable[Any] = ()) -> Any:
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute(sql, tuple(params)) as cur:
            row = await cur.fetchone()
            return row[0] if row else None


# ------------------------------------------------------------------ settings
async def get_setting(key: str, default: str | None = None) -> str | None:
    val = await scalar("SELECT value FROM settings WHERE key=?", (key,))
    return val if val is not None else default


async def set_setting(key: str, value: str) -> None:
    await execute("INSERT INTO settings(key,value) VALUES(?,?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


async def audit(action: str, detail: str = "", username: str = "admin", ip: str = "") -> None:
    await execute("INSERT INTO audit(ts,username,action,detail,ip) VALUES(?,?,?,?,?)",
                  (_now(), username, action, detail[:500], ip))


# ------------------------------------------------------------------ sites
async def list_sites() -> list[dict]:
    return await rows("SELECT * FROM sites ORDER BY id DESC")


async def get_site(site_id: int) -> dict | None:
    return await one("SELECT * FROM sites WHERE id=?", (site_id,))


async def get_site_by_name(name: str) -> dict | None:
    return await one("SELECT * FROM sites WHERE name=?", (name,))


async def create_site(**kw: Any) -> int:
    fields = ["name", "domains", "root", "kind", "php_version", "proxy_pass", "ssl",
              "cert_path", "key_path", "force_https", "http3", "rewrite", "index_files",
              "enabled", "remark", "created_at"]
    kw.setdefault("created_at", _now())
    kw.setdefault("enabled", 1)
    vals = [kw.get(f) for f in fields]
    return await execute(f"INSERT INTO sites({','.join(fields)}) VALUES({','.join('?' * len(fields))})", vals)


async def update_site(site_id: int, **kw: Any) -> None:
    if not kw:
        return
    sets = ", ".join(f"{k}=?" for k in kw)
    await execute(f"UPDATE sites SET {sets} WHERE id=?", list(kw.values()) + [site_id])


async def delete_site(site_id: int) -> None:
    await execute("DELETE FROM sites WHERE id=?", (site_id,))


# ------------------------------------------------------------------ databases
async def list_dbs() -> list[dict]:
    return await rows("SELECT * FROM databases ORDER BY id DESC")


async def add_db_record(name: str, db_user: str, db_pass: str, charset: str = "utf8mb4",
                        remark: str = "") -> int:
    return await execute("INSERT INTO databases(name,db_user,db_pass,charset,remark,created_at) "
                         "VALUES(?,?,?,?,?,?)", (name, db_user, db_pass, charset, remark, _now()))


async def delete_db_record(db_id: int) -> None:
    await execute("DELETE FROM databases WHERE id=?", (db_id,))


async def get_db_record(db_id: int) -> dict | None:
    return await one("SELECT * FROM databases WHERE id=?", (db_id,))


# ------------------------------------------------------------------ tasks
async def add_task(kind: str, title: str, log_path: str) -> int:
    return await execute("INSERT INTO tasks(kind,title,status,progress,message,log_path,created_at) "
                         "VALUES(?,?,?,?,?,?,?)", (kind, title, "running", 0, "排队中", log_path, _now()))


async def update_task(task_id: int, **kw: Any) -> None:
    if not kw:
        return
    sets = ", ".join(f"{k}=?" for k in kw)
    await execute(f"UPDATE tasks SET {sets} WHERE id=?", list(kw.values()) + [task_id])


async def get_task(task_id: int) -> dict | None:
    return await one("SELECT * FROM tasks WHERE id=?", (task_id,))


async def list_tasks(limit: int = 30) -> list[dict]:
    return await rows("SELECT * FROM tasks ORDER BY id DESC LIMIT ?", (limit,))


# ------------------------------------------------------------------ cron
async def list_crons() -> list[dict]:
    return await rows("SELECT * FROM cron_jobs ORDER BY id DESC")


async def add_cron(name: str, expr: str, command: str) -> int:
    return await execute("INSERT INTO cron_jobs(name,expr,command,enabled,created_at) VALUES(?,?,?,1,?)",
                         (name, expr, command, _now()))


async def delete_cron(cron_id: int) -> None:
    await execute("DELETE FROM cron_jobs WHERE id=?", (cron_id,))


async def toggle_cron(cron_id: int, enabled: bool) -> None:
    await execute("UPDATE cron_jobs SET enabled=? WHERE id=?", (1 if enabled else 0, cron_id))


# ------------------------------------------------------------------ audit
async def list_audit(limit: int = 100) -> list[dict]:
    return await rows("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)
