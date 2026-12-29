"""计划任务：写 /etc/cron.d/quicpanel，等价于宝塔的“计划任务”但只留必要能力。"""
from __future__ import annotations

import re
from pathlib import Path

from . import core, store
from .core import sh, write_file

CRON_FILE = Path("/etc/cron.d/quicpanel")
PRESETS = {
    "每日备份站点": "0 3 * * * /www/server/panel/bin/backup.sh",
    "每周清理日志": "0 4 * * 0 find /www/wwwlogs -name '*.log' -mtime +14 -delete",
    "证书自动续签": "30 2 * * * /www/server/acme/acme.sh --cron --home /www/server/acme",
}


def valid_expr(expr: str) -> bool:
    parts = expr.split()
    if len(parts) != 5:
        return False
    return all(re.fullmatch(r"[\d*/,\-]+", p) for p in parts)


async def sync() -> core.Result:
    jobs = [j for j in await store.list_crons() if j["enabled"]]
    lines = ["# 由 QuicPanel 生成，勿手改", "SHELL=/bin/bash", "PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin"]
    for job in jobs:
        lines.append(f"{job['expr']} root {job['command']}  # {job['name']}")
    text = "\n".join(lines) + "\n"
    if core.DEMO:
        write_file(core.BASE / "cron.d-quicpanel", text)
        return core.Result(cmd=["cron"], code=0, out="演示模式：已写入沙箱", simulated=True)
    write_file(CRON_FILE, text, mode=0o644)
    return sh(["systemctl", "reload", "cron"], timeout=30)


async def add(name: str, expr: str, command: str) -> dict:
    if not valid_expr(expr):
        return {"ok": False, "error": "cron 表达式需为 5 段，例如 0 3 * * *"}
    job_id = await store.add_cron(name, expr, command)
    res = await sync()
    return {"ok": res.ok, "id": job_id, "output": res.text}


async def remove(cron_id: int) -> dict:
    await store.delete_cron(cron_id)
    res = await sync()
    return {"ok": res.ok, "output": res.text}


async def toggle(cron_id: int, enabled: bool) -> dict:
    await store.toggle_cron(cron_id, enabled)
    res = await sync()
    return {"ok": res.ok}


def run_now(command: str) -> dict:
    res = sh(["bash", "-c", command], timeout=600)
    return {"ok": res.ok, "output": (res.out + res.err)[-2000:]}
