"""面板自身的运行配置（端口 / 安全入口 / HTTPS），落在 PANEL_DIR/config.json。

和数据库里的站点、库表配置分开：这份是"进程怎么起来"的配置，
`run.py` 在启动 uvicorn 前读它，所以改端口、换证书不需要改 systemd 单元。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .core import PANEL_DIR

CONFIG_FILE = PANEL_DIR / "config.json"

DEFAULTS = {
    "port": 8888,
    "host": "0.0.0.0",
    "entry": "",          # 安全入口：/qp_xxxx，留空表示根路径直接可访问
    "https": False,
    "cert": "",
    "key": "",
}

ENTRY_RE = re.compile(r"^[A-Za-z0-9_-]{3,32}$")
RESERVED = {"api", "static", "health", "docs"}


def load() -> dict:
    cfg = dict(DEFAULTS)
    try:
        if CONFIG_FILE.exists():
            data = json.loads(CONFIG_FILE.read_text() or "{}")
            if isinstance(data, dict):
                cfg.update({k: v for k, v in data.items() if k in DEFAULTS or k == "updated_at"})
    except (ValueError, OSError):
        pass
    return cfg


def save(cfg: dict) -> dict:
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    clean = {k: cfg.get(k, DEFAULTS[k]) for k in DEFAULTS}
    clean["port"] = int(clean["port"] or DEFAULTS["port"])
    CONFIG_FILE.write_text(json.dumps(clean, ensure_ascii=False, indent=2))
    try:
        CONFIG_FILE.chmod(0o600)
    except OSError:
        pass
    return clean


def update(**kw) -> dict:
    cfg = load()
    cfg.update({k: v for k, v in kw.items() if k in DEFAULTS})
    return save(cfg)


def valid_entry(entry: str) -> bool:
    return entry == "" or (bool(ENTRY_RE.match(entry)) and entry.lower() not in RESERVED)


def access_url(ip: str = "<服务器IP>") -> str:
    cfg = load()
    scheme = "https" if cfg.get("https") else "http"
    tail = f"/{cfg['entry']}" if cfg.get("entry") else "/"
    return f"{scheme}://{ip}:{cfg['port']}{tail}"


def https_ready() -> bool:
    cfg = load()
    return bool(cfg.get("https") and cfg.get("cert") and Path(cfg["cert"]).exists()
                and cfg.get("key") and Path(cfg["key"]).exists())
