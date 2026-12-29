"""认证与会话：scrypt 口令哈希、数据库会话、登录限速、CSRF 头校验。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time
from typing import Annotated

from fastapi import Cookie, Depends, Header, HTTPException, Request, status

from . import store

SESSION_COOKIE = "qp_session"
SESSION_TTL = 12 * 3600
MAX_FAILS = 6
LOCK_WINDOW = 600

_fails: dict[str, list[float]] = {}


# ------------------------------------------------------------------ 口令
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1${}${}".format(
        base64.b64encode(salt).decode(), base64.b64encode(digest).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64),
                                n=int(n), r=int(r), p=int(p), dklen=len(base64.b64decode(hash_b64)))
        return hmac.compare_digest(digest, base64.b64decode(hash_b64))
    except (ValueError, TypeError):
        return False


# ------------------------------------------------------------------ 限速
def _key(ip: str, username: str) -> str:
    return f"{ip}|{username.lower()}"


def check_rate_limit(ip: str, username: str) -> None:
    now = time.time()
    hits = [t for t in _fails.get(_key(ip, username), []) if now - t < LOCK_WINDOW]
    _fails[_key(ip, username)] = hits
    if len(hits) >= MAX_FAILS:
        wait = int(LOCK_WINDOW - (now - hits[0]))
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            f"尝试次数过多，请 {max(wait, 1)} 秒后再试")


def note_failure(ip: str, username: str) -> None:
    _fails.setdefault(_key(ip, username), []).append(time.time())


def clear_failures(ip: str, username: str) -> None:
    _fails.pop(_key(ip, username), None)


# ------------------------------------------------------------------ 会话
async def create_session(username: str, ip: str, ua: str) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    await store.execute("INSERT INTO sessions(token,username,ip,ua,created_at,expires_at) "
                        "VALUES(?,?,?,?,?,?)", (token, username, ip, ua[:200], now, now + SESSION_TTL))
    await store.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
    return token


async def revoke_session(token: str) -> None:
    await store.execute("DELETE FROM sessions WHERE token=?", (token,))


async def current_user(token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
                       authorization: Annotated[str | None, Header()] = None) -> str:
    """两条认证通道，随便走哪条：

    · Cookie 会话（网页端，12 小时）
    · `Authorization: Bearer qp_xxx`（App / 脚本，长期令牌，页面「扫码登录」可签发）
    """
    if authorization and authorization.lower().startswith("bearer "):
        from . import qrlogin          # 避免循环导入
        user = await qrlogin.check_token(authorization.split(None, 1)[1].strip())
        if user:
            return user
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "API 令牌无效或已被吊销")
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "未登录")
    row = await store.one("SELECT * FROM sessions WHERE token=?", (token,))
    if not row or row["expires_at"] < time.time():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "会话已过期")
    return row["username"]


async def require_login(request: Request,
                        user: str = Depends(current_user),
                        x_requested_with: Annotated[str | None, Header()] = None) -> str:
    """写操作统一走这个依赖：已登录 + 必须带自定义头（挡掉表单类 CSRF）。"""
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if (x_requested_with or "") != "QuicPanel":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "缺少 X-Requested-With 头")
    return user


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "-"


# ------------------------------------------------------------------ 初始化管理员
async def bootstrap_admin() -> str | None:
    """首次启动创建一个随机口令的管理员，返回明文口令（仅这一次）。"""
    exists = await store.scalar("SELECT COUNT(*) FROM users")
    if exists:
        return None
    password = secrets.token_urlsafe(12)
    await store.execute("INSERT INTO users(username,pass_hash,created_at) VALUES(?,?,?)",
                        ("admin", hash_password(password), int(time.time())))
    flag = os.environ.get("QP_SHOW_INIT_PASSWORD", "1") == "1"
    if flag:
        from .core import PANEL_DIR
        path = PANEL_DIR / "initial_password.txt"
        path.write_text(f"用户名: admin\n初始口令: {password}\n（登录后请立即修改，本文件可删除）\n",
                        encoding="utf-8")
        os.chmod(path, 0o600)
    return password
