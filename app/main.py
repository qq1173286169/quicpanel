"""应用入口：uvicorn app.main:app"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import (__version__, cert_mgr, core, nginx_mgr, panelcfg, qrlogin, security, stats,
               store, updater, waf)
from .api import router
from .core import LOG_DIR, PANEL_DIR, ensure_dirs

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
BOOT = time.time()


def setup_logging() -> None:
    ensure_dirs()
    handler = logging.FileHandler(LOG_DIR / "panel.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if os.environ.get("QP_CONSOLE_LOG", "1") == "1":
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter("%(asctime)s %(levelname)s: %(message)s"))
        root.addHandler(console)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    await store.init()
    password = await security.bootstrap_admin()
    if password:
        logging.getLogger("quicpanel").warning(
            "首次启动：用户名 admin，初始口令 %s（见 %s）", password,
            PANEL_DIR / "initial_password.txt")
    if not core.DEMO:
        try:
            nginx_mgr.ensure_global()   # 全局 HTTP/3 调优片段
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("quicpanel").warning("写入全局 nginx 片段失败：%s", exc)
        asyncio.create_task(_safe(updater.auto_check_if_due()))
        asyncio.create_task(_waf_watch())
    _cfg = panelcfg.load()
    logging.getLogger("quicpanel").info(
        "QuicPanel %s 启动完成，端口 %s，安全入口 %s，HTTPS %s", __version__, _cfg["port"],
        ("/" + _cfg["entry"]) if _cfg.get("entry") else "关闭", "开" if _cfg.get("https") else "关")
    yield


async def _waf_watch() -> None:
    """WAF 后台：盾到期自动关、按日志自动封禁（默认 2 分钟一轮）。"""
    log = logging.getLogger("quicpanel.waf")
    while True:
        await asyncio.sleep(120)
        try:
            await waf.tick()
        except Exception as exc:  # noqa: BLE001
            log.warning("WAF 定时任务异常：%s", exc)


async def _safe(coro) -> None:
    try:
        await coro
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("quicpanel").warning("后台任务异常：%s", exc)


app = FastAPI(title="QuicPanel", version=__version__, docs_url=None, redoc_url=None,
              openapi_url=None, lifespan=lifespan)


@app.middleware("http")
async def slow_log(request: Request, call_next):
    """请求耗时埋点：超过 2 秒就在日志里点名，避免"面板突然转圈"无从查起。"""
    t0 = time.time()
    resp = await call_next(request)
    cost = time.time() - t0
    if cost > 2 and request.url.path.startswith("/api/"):
        logging.getLogger("quicpanel").warning("慢请求 %s %s %.1fs", request.method, request.url.path, cost)
    resp.headers["X-QP-Cost"] = f"{cost:.3f}"
    return resp


@app.middleware("http")
async def entry_guard(request: Request, call_next):
    """安全入口：设了 entry 之后，只有 /<entry> 能打开面板，其余路径一律 404。

    /api 与 /static 仍可访问（都要求登录会话 / 只是静态资源），
    这样前端不用感知入口前缀，克隆/爆破扫描器却扫不到登录页。
    """
    entry = (panelcfg.load().get("entry") or "").strip("/")
    if entry:
        path = request.url.path
        if path in (f"/{entry}", f"/{entry}/"):
            request.scope["path"] = "/"          # 交给下面的 SPA 路由渲染首页
        elif path == "/api" or path.startswith("/api/") or path.startswith("/static/"):
            pass
        elif path.startswith("/__qp_stat") or path.startswith("/qr/"):
            # 探针脚本/上报、手机扫码确认页：站点域名会反代进来，不能被安全入口挡掉
            pass
        else:
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
    return await call_next(request)
app.include_router(router)

if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


@app.get("/api/health")
async def health():
    return {"ok": True, "version": __version__, "uptime": int(time.time() - BOOT), "demo": core.DEMO}


@app.get("/__qp_stat.js")
async def stat_script():
    """站点通过 /__qp_stat.js 拉到这个探针（nginx 反代 + sub_filter 注入）。"""
    return Response(stats.PROBE_JS, media_type="application/javascript; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=600"})


@app.get("/qr/{qid}")
async def qr_page(qid: str, k: str = ""):
    """手机扫码后落到这里：确认登录（网页）或换一个 API 令牌（App）。"""
    row = await qrlogin.peek(qid)
    if not row:
        return HTMLResponse("<meta charset='utf-8'><p style='font:16px sans-serif;padding:40px'>"
                            "二维码不存在或已过期，请在面板登录页重新生成。</p>", status_code=404)
    return HTMLResponse(qrlogin.page(qid, k))


@app.get("/")
async def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/{path:path}")
async def spa(path: str):
    """前端是单页应用，未命中的路径都回 index.html；但 /api/* 未命中必须是 JSON 404。"""
    if path == "api" or path.startswith("api/"):
        return JSONResponse(status_code=404, content={"detail": f"接口不存在：/{path}"})
    candidate = WEB_DIR / path
    if candidate.is_file():
        return FileResponse(candidate)
    return FileResponse(WEB_DIR / "index.html")


@app.exception_handler(Exception)
async def on_error(request: Request, exc: Exception):
    logging.getLogger("quicpanel").exception("未处理异常 %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": f"服务器内部错误：{exc}"})


def main() -> None:
    import uvicorn
    kwargs = {"host": core.PANEL_HOST, "port": core.PANEL_PORT, "log_level": "warning"}
    cert = os.environ.get("QP_TLS_CERT")
    key = os.environ.get("QP_TLS_KEY")
    if cert and key:
        kwargs.update(ssl_certfile=cert, ssl_keyfile=key)
    uvicorn.run("app.main:app", **kwargs)


if __name__ == "__main__":
    main()
