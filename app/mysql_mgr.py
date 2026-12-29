"""MySQL 管理：装哪个版本、建库建用户、改密、导入导出。

面板不常驻数据库口令：root 凭据只落在 /www/server/panel/mysql_root.cnf（0600），
每次调用 mysql 客户端时用 --defaults-extra-file 引用，不写进命令行进程列表。
"""
from __future__ import annotations

import re
import secrets
import string
import time
from pathlib import Path

from . import core, tasks, versions
from .core import PANEL_DIR, WWWROOT, sh

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
ROOT_CNF = PANEL_DIR / "mysql_root.cnf"
SOCKET = "/run/mysqld/mysqld.sock"


def rand_password(length: int = 18) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


async def install(version: str) -> int:
    args = ["bash", str(SCRIPTS / "install_mysql.sh"), version]
    return await tasks.run_script("mysql-install", f"安装 MySQL {version}", args)


def info() -> dict:
    data = versions.mysql_info()
    data["socket"] = SOCKET
    data["credentials_ready"] = ROOT_CNF.exists()
    return data


# ------------------------------------------------------------------ 执行 SQL
def sql(statement: str, database: str | None = None, timeout: int = 60) -> core.Result:
    args = ["mysql", f"--defaults-extra-file={ROOT_CNF}", "--batch", "--raw",
            "--skip-column-names", "-e", statement]
    if database:
        args.append(database)
    return sh(args, timeout=timeout)


def sql_file(path: Path, database: str | None = None, timeout: int = 900) -> core.Result:
    args = ["bash", "-c",
            f"mysql --defaults-extra-file={ROOT_CNF} {database or ''} < {path}"]
    return sh(args, timeout=timeout)


def set_root_password(password: str) -> core.Result:
    stmt = (f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{password}';"
            f"CREATE USER IF NOT EXISTS 'root'@'127.0.0.1' IDENTIFIED BY '{password}';"
            f"GRANT ALL ON *.* TO 'root'@'127.0.0.1' WITH GRANT OPTION; FLUSH PRIVILEGES;")
    if core.DEMO:
        ROOT_CNF.parent.mkdir(parents=True, exist_ok=True)
        ROOT_CNF.write_text(f"[client]\nuser=root\npassword={password}\n", encoding="utf-8")
        return core.Result(cmd=["mysql"], code=0, out="ok", simulated=True)
    res = sh(["mysql", "--protocol", "socket", "-uroot", "-e", stmt], timeout=60)
    if res.ok:
        ROOT_CNF.write_text(f"[client]\nuser=root\npassword={password}\n", encoding="utf-8")
        ROOT_CNF.chmod(0o600)
    return res


# ------------------------------------------------------------------ 库与用户
def create(name: str, user: str, password: str, charset: str = "utf8mb4") -> dict:
    stmts = [
        f"CREATE DATABASE IF NOT EXISTS `{name}` DEFAULT CHARACTER SET {charset} "
        f"COLLATE {charset}_unicode_ci;",
        f"CREATE USER IF NOT EXISTS '{user}'@'localhost' IDENTIFIED BY '{password}';",
        f"CREATE USER IF NOT EXISTS '{user}'@'127.0.0.1' IDENTIFIED BY '{password}';",
        f"GRANT ALL PRIVILEGES ON `{name}`.* TO '{user}'@'localhost';",
        f"GRANT ALL PRIVILEGES ON `{name}`.* TO '{user}'@'127.0.0.1';",
        "FLUSH PRIVILEGES;",
    ]
    res = sql(" ".join(stmts))
    return {"ok": res.ok, "output": res.text[-800:]}


def drop(name: str, user: str | None = None) -> dict:
    stmts = [f"DROP DATABASE IF EXISTS `{name}`;"]
    if user:
        stmts += [f"DROP USER IF EXISTS '{user}'@'localhost';",
                  f"DROP USER IF EXISTS '{user}'@'127.0.0.1';"]
    res = sql(" ".join(stmts))
    return {"ok": res.ok, "output": res.text[-800:]}


def reset_password(user: str, password: str) -> dict:
    stmt = (f"ALTER USER '{user}'@'localhost' IDENTIFIED BY '{password}';"
            f"ALTER USER '{user}'@'127.0.0.1' IDENTIFIED BY '{password}'; FLUSH PRIVILEGES;")
    res = sql(stmt)
    return {"ok": res.ok, "output": res.text[-500:]}


def list_databases() -> list[dict]:
    """带上体积和表数量，比宝塔那种纯列表更好判断。"""
    q = ("SELECT table_schema, COUNT(*) AS tables, "
         "ROUND(SUM(data_length+index_length)/1024/1024, 2) AS mb "
         "FROM information_schema.tables "
         "WHERE table_schema NOT IN ('information_schema','mysql','performance_schema','sys') "
         "GROUP BY table_schema ORDER BY table_schema;")
    res = sql(q, timeout=30)
    items = []
    for line in res.out.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            items.append({"name": parts[0], "tables": int(parts[1] or 0),
                          "size_mb": float(parts[2] or 0)})
    if not items and core.DEMO:
        items = [{"name": "wordpress", "tables": 12, "size_mb": 2.4},
                 {"name": "app_prod", "tables": 38, "size_mb": 156.7}]
    return items


def dump(name: str) -> dict:
    out_dir = WWWROOT / ".backup"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.sql"
    res = sh(["bash", "-c",
              f"mysqldump --defaults-extra-file={ROOT_CNF} --single-transaction "
              f"--routines --triggers `{name}` > {target}"], timeout=900)
    return {"ok": res.ok, "file": str(target), "output": res.text[-500:]}


def restore(name: str, path: str) -> dict:
    res = sql_file(Path(path), database=name)
    return {"ok": res.ok, "output": res.text[-800:]}


def slow_queries(limit: int = 20) -> list[dict]:
    res = sql("SELECT id, user, time, LEFT(info, 120) FROM information_schema.processlist "
              "WHERE command != 'Sleep' ORDER BY time DESC LIMIT %d;" % limit, timeout=20)
    return [dict(zip(("id", "user", "time", "sql"), line.split("\t")))
            for line in res.out.splitlines() if line.count("\t") == 3]
