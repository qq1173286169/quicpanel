#!/usr/bin/env python3
"""QuicPanel 启动入口：从 config.json 读端口 / 安全入口 / HTTPS，再拉起 uvicorn。

systemd 直接跑这个文件，所以：
  - `bt` 改端口、开关 HTTPS 只需要改 config.json + 重启服务，不用动 systemd 单元；
  - 面板换证书也不需要重新注册服务。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from app import panelcfg  # noqa: E402


def main() -> None:
    cfg = panelcfg.load()
    host = os.environ.get("QP_HOST") or cfg.get("host") or "0.0.0.0"
    port = int(os.environ.get("QP_PORT") or cfg.get("port") or 8888)

    kwargs: dict = {"log_level": os.environ.get("QP_LOG_LEVEL", "info"), "access_log": True}
    if cfg.get("https"):
        if panelcfg.https_ready():
            kwargs["ssl_certfile"] = cfg["cert"]
            kwargs["ssl_keyfile"] = cfg["key"]
            print(f"[QuicPanel] HTTPS 已启用，证书 {cfg['cert']}")
        else:
            print("[QuicPanel] 配置要求 HTTPS 但证书缺失，本次以 HTTP 启动（可用 cx https on 重新开启）")

    entry = cfg.get("entry")
    if entry:
        print(f"[QuicPanel] 安全入口已启用：/{entry}（直接访问根路径返回 404）")

    print(f"[QuicPanel] 监听 {host}:{port}")
    import uvicorn  # 延迟导入，方便 --help 场景

    uvicorn.run("app.main:app", host=host, port=port, workers=1, **kwargs)


if __name__ == "__main__":
    main()
