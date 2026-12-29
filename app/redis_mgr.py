"""Redis 管理：装最新版、改参数、改密码、重启。

和 MySQL 一样用官方源码编译，落在 /www/server/redis，systemd 托管成 qp-redis。
密码只落在 redis.conf（0600）和面板数据库里，不写进任何可被 ps 看到的命令行。
"""
from __future__ import annotations

import re
import secrets
import string
from pathlib import Path

from . import core, tasks, versions
from .core import SERVER, sh

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
PREFIX = SERVER / "redis"
BIN = PREFIX / "bin" / "redis-server"
CLI = PREFIX / "bin" / "redis-cli"
CONF = PREFIX / "conf" / "redis.conf"
DATA = PREFIX / "data"

# 面板里可直接调的参数：key -> (说明, 默认值, 可选值/范围)
CONF_KEYS: dict[str, tuple[str, str, str]] = {
    "maxmemory": ("最大内存，超过就按淘汰策略清理", "256mb", "例如 256mb / 1gb，0 表示不限制"),
    "maxmemory-policy": ("内存满了怎么淘汰", "allkeys-lru",
                         "noeviction / allkeys-lru / volatile-lru / allkeys-random"),
    "appendonly": ("AOF 持久化，重启不丢数据（推荐开）", "yes", "yes / no"),
    "appendfsync": ("AOF 刷盘策略，everysec 是速度与安全的平衡", "everysec",
                    "always / everysec / no"),
    "save": ("RDB 快照时机（秒 变更数 对）", "900 1 300 10 60 10000", "空字符串表示关闭 RDB"),
    "timeout": ("空闲连接超时秒数，0 表示不断", "0", "0 或正整数"),
    "tcp-keepalive": ("TCP 保活秒数", "300", "正整数"),
    "databases": ("逻辑库数量", "16", "1-256"),
    "io-threads": ("IO 线程数，建议 ≤ CPU 核数", "1", "1-16"),
}

PASSWORD_KEY = "requirepass"


def rand_password(length: int = 24) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


# ------------------------------------------------------------------ 安装
async def install(version: str) -> int:
    return await tasks.run_script("redis-install", f"安装 Redis {version}",
                            ["bash", str(SCRIPTS / "install_redis.sh"), version])


# ------------------------------------------------------------------ 读配置
def _read_conf() -> dict[str, str]:
    """解析 redis.conf，只取面板关心的键；后出现的覆盖前面的（和 Redis 行为一致）。"""
    out: dict[str, str] = {}
    if not CONF.exists():
        return out
    for line in CONF.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        key = parts[0]
        if key in CONF_KEYS or key == PASSWORD_KEY:
            out[key] = parts[1].strip() if len(parts) > 1 else ""
    return out


def info() -> dict:
    data = versions.redis_info()
    conf = _read_conf()
    return {
        **data,
        "conf": str(CONF),
        "conf_keys": {k: {"hint": v[0], "default": v[1], "options": v[2]} for k, v in CONF_KEYS.items()},
        "values": {k: conf.get(k, v[1]) for k, v in CONF_KEYS.items()},
        "password_set": bool(conf.get(PASSWORD_KEY)),
        "data_dir": str(DATA),
    }


def _write_conf_key(key: str, value: str) -> None:
    """就地改一行；没有就追加。保留原文件其余内容与注释。"""
    text = CONF.read_text(encoding="utf-8") if CONF.exists() else ""
    line = f"{key} {value}".rstrip()
    pattern = re.compile(rf"^\s*{re.escape(key)}\s+.*$", re.MULTILINE)
    if pattern.search(text):
        text = pattern.sub(line, text, count=1)
    else:
        text = text.rstrip() + "\n" + line + "\n"
    core.write_file(CONF, text, 0o600)


def save_config(values: dict[str, str]) -> dict:
    CONF.parent.mkdir(parents=True, exist_ok=True)
    applied: dict[str, str] = {}
    for key, raw in values.items():
        if key not in CONF_KEYS:
            continue
        value = str(raw).strip()
        if key == "maxmemory" and value and value != "0" and not re.fullmatch(r"\d+[kmgt]?b", value):
            return {"ok": False, "output": f"maxmemory 格式不对：{value}（示例 256mb / 1gb / 0）"}
        if key in ("timeout", "tcp-keepalive", "databases", "io-threads") and not re.fullmatch(r"\d+", value):
            return {"ok": False, "output": f"{key} 必须是整数"}
        _write_conf_key(key, value)
        applied[key] = value
    res = restart()
    return {"ok": res.ok, "applied": applied, "output": res.text[-800:]}


def set_password(password: str) -> dict:
    if len(password) < 8:
        return {"ok": False, "output": "密码至少 8 位"}
    _write_conf_key(PASSWORD_KEY, password)
    res = restart()
    return {"ok": res.ok, "output": res.text[-400:] or "已写入 redis.conf 并重启"}


def restart() -> core.Result:
    return sh(["systemctl", "restart", "qp-redis"], timeout=30)


def cli(args: list[str], timeout: int = 15) -> core.Result:
    """带密码调 redis-cli，密码走环境变量，不进 argv。"""
    pwd = _read_conf().get(PASSWORD_KEY, "")
    env_prefix = ["env", f"REDISCLI_AUTH={pwd}"] if pwd else []
    return sh(env_prefix + [str(CLI), "-p", str(core.REDIS_PORT)] + args, timeout=timeout)


def stats() -> dict:
    """INFO 里挑几个好懂的指标。"""
    res = cli(["info", "memory"])
    mem = {}
    for line in (res.out or "").splitlines():
        if ":" in line and not line.startswith("#"):
            k, v = line.split(":", 1)
            mem[k.strip()] = v.strip()
    hit = cli(["info", "stats"])
    ratio = None
    for line in (hit.out or "").splitlines():
        if line.startswith("keyspace_hits:"):
            hits = int(line.split(":")[1] or 0)
            for l2 in (hit.out or "").splitlines():
                if l2.startswith("keyspace_misses:"):
                    misses = int(l2.split(":")[1] or 0)
                    total = hits + misses
                    ratio = round(hits * 100 / total, 1) if total else None
    return {
        "used_memory_human": mem.get("used_memory_human"),
        "used_memory_peak_human": mem.get("used_memory_peak_human"),
        "maxmemory_human": mem.get("maxmemory_human") or mem.get("maxmemory"),
        "hit_rate": ratio,
    }
