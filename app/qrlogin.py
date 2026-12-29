"""扫码登录 + App API 令牌。

两条入口共用一个二维码：
  1. 网页端：登录页点「扫码登录」→ 面板给出二维码 → 手机扫 → 手机确认 → 网页自动登录
  2. App 端：App 里扫同一个码（确认参数一样），确认时拿一个长期 API 令牌，
     之后 App 全程走 `Authorization: Bearer <token>`，**不用 cookie**（这就是「API 模式」）

安全设计：
  · 二维码里带一次性 secret（60 秒有效），光有 id 没法被别的手机确认
  · 网页只能轮询，自己拿不到会话；会话必须由「已经登录的手机」点头才发
  · secret 用过即作废；过期自动清理
  · API 令牌只存哈希不可逆？这里存明文但仅 root 可读库，配合「吊销」按钮
"""
from __future__ import annotations

import json
import secrets
import time
from typing import Any

import aiosqlite

from .core import DB_FILE

SCHEMA = """
CREATE TABLE IF NOT EXISTS qr_login (
    id       TEXT PRIMARY KEY,
    secret   TEXT NOT NULL,
    status   TEXT NOT NULL DEFAULT 'waiting',   -- waiting | approved | expired
    created  INTEGER NOT NULL,
    expires  INTEGER NOT NULL,
    user     TEXT,
    ip       TEXT,
    ua       TEXT
);
CREATE TABLE IF NOT EXISTS api_tokens (
    token     TEXT PRIMARY KEY,
    name      TEXT,
    user      TEXT NOT NULL,
    created   INTEGER NOT NULL,
    last_used INTEGER
);
"""

TTL = 60          # 二维码有效期（秒），够扫但不会挂太久


async def ensure() -> None:
    async with aiosqlite.connect(DB_FILE) as db:
        await db.executescript(SCHEMA)
        await db.commit()


async def new(base_url: str) -> dict:
    """生成一个扫码会话，返回给网页的二维码内容。"""
    await ensure()
    qid = secrets.token_hex(8)
    secret = secrets.token_urlsafe(16)
    now = int(time.time())
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM qr_login WHERE expires < ?", (now - 600,))
        await db.execute(
            "INSERT INTO qr_login(id,secret,status,created,expires) VALUES(?,?,?,?,?)",
            (qid, secret, "waiting", now, now + TTL))
        await db.commit()
    url = f"{base_url.rstrip('/')}/qr/{qid}?k={secret}"
    svg = ""
    try:
        import segno
        svg = segno.make(url, error="m").svg_data_uri(scale=3, dark="#04120d", light="#ffffff",
                                                      border=2)
    except Exception:  # noqa: BLE001  没装 segno 时前端会退回显示链接
        svg = ""
    return {"id": qid, "secret": secret, "url": url, "svg": svg,
            "expires": now + TTL, "ttl": TTL}


async def peek(qid: str) -> dict | None:
    await ensure()
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        rows = await db.execute_fetchall("SELECT * FROM qr_login WHERE id=?", (qid,))
    return dict(rows[0]) if rows else None


async def confirm(qid: str, secret: str, user: str, ip: str, ua: str, api: bool) -> dict:
    """手机端确认：网页拿会话，App 拿令牌。secret 不对一律拒。"""
    row = await peek(qid)
    if not row:
        return {"ok": False, "error": "二维码不存在"}
    if row["status"] != "waiting":
        return {"ok": False, "error": "这个二维码已经用过了"}
    if int(row["expires"]) < int(time.time()):
        return {"ok": False, "error": "二维码已过期，请在面板上刷新"}
    if not secrets.compare_digest(str(row["secret"]), str(secret or "")):
        return {"ok": False, "error": "二维码校验失败（secret 不对）"}
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("UPDATE qr_login SET status='approved', user=?, ip=?, ua=? WHERE id=?",
                         (user, ip, ua[:200], qid))
        await db.commit()
    out: dict[str, Any] = {"ok": True, "user": user}
    if api:
        out["token"] = await issue_token(user, "扫码登录的 App")
    return out


async def poll(qid: str, secret: str, consume: bool = True) -> dict:
    """网页轮询：approved 才回会话；consume=True 时立刻把这条记录标记用掉。"""
    row = await peek(qid)
    if not row:
        return {"status": "gone"}
    if not secrets.compare_digest(str(row["secret"]), str(secret or "")):
        return {"status": "invalid"}
    if int(row["expires"]) < int(time.time()) and row["status"] == "waiting":
        return {"status": "expired"}
    if row["status"] != "approved":
        return {"status": "waiting", "left": max(0, int(row["expires"]) - int(time.time()))}
    if consume:
        async with aiosqlite.connect(DB_FILE) as db:
            await db.execute("UPDATE qr_login SET status='expired' WHERE id=?", (qid,))
            await db.commit()
    return {"status": "approved", "user": row["user"]}


# ------------------------------------------------------------------ API 令牌
async def issue_token(user: str, name: str = "App") -> str:
    await ensure()
    token = "qp_" + secrets.token_urlsafe(28)
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("INSERT INTO api_tokens(token,name,user,created) VALUES(?,?,?,?)",
                         (token, name[:60], user, int(time.time())))
        await db.commit()
    return token


async def check_token(token: str) -> str | None:
    if not token or not token.startswith("qp_"):
        return None
    await ensure()
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        rows = await db.execute_fetchall("SELECT * FROM api_tokens WHERE token=?", (token,))
        if not rows:
            return None
        await db.execute("UPDATE api_tokens SET last_used=? WHERE token=?", (int(time.time()), token))
        await db.commit()
    return rows[0]["user"]


async def list_tokens() -> list[dict]:
    await ensure()
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        rows = await db.execute_fetchall(
            "SELECT token,name,user,created,last_used FROM api_tokens ORDER BY created DESC")
    return [{**dict(r), "token": r["token"][:12] + "…"} for r in rows]


async def revoke_token(token: str) -> bool:
    await ensure()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("DELETE FROM api_tokens WHERE token=?", (token,))
        await db.commit()
        return (cur.rowcount or 0) > 0


async def revoke_all(user: str | None = None) -> int:
    await ensure()
    async with aiosqlite.connect(DB_FILE) as db:
        if user:
            cur = await db.execute("DELETE FROM api_tokens WHERE user=?", (user,))
        else:
            cur = await db.execute("DELETE FROM api_tokens")
        await db.commit()
        return cur.rowcount or 0


# ------------------------------------------------------------------ 手机确认页
PAGE_CSS = """
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
 background:radial-gradient(1200px 600px at 50% -10%,#0d3b2e,#070b0a 60%);
 font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
 color:#e6f2ec;padding:20px}
.card{width:100%;max-width:420px;background:#0e1512;border:1px solid #1e2b26;border-radius:18px;
 padding:26px 22px;box-shadow:0 24px 60px rgba(0,0,0,.5)}
.mark{width:46px;height:46px;border-radius:13px;display:grid;place-items:center;font-weight:700;
 font-size:22px;color:#04120d;background:linear-gradient(160deg,#48e0a0,#22b47a)}
h1{font-size:20px;margin:16px 0 6px}
p.sub{color:#8fa8a0;margin:0 0 18px;font-size:13px}
.kv{display:flex;justify-content:space-between;gap:10px;padding:8px 0;border-top:1px dashed #1e2b26;font-size:13px}
.kv span:first-child{color:#8fa8a0}
input{width:100%;padding:11px 13px;margin:0 0 10px;border-radius:10px;border:1px solid #24322c;
 background:#0a1210;color:#e6f2ec;font-size:14px}
button{width:100%;padding:13px;border:0;border-radius:11px;font-size:15px;font-weight:600;
 background:linear-gradient(160deg,#48e0a0,#22b47a);color:#04120d;cursor:pointer;margin-top:8px}
button.ghost{background:#141d19;color:#cfe3da;border:1px solid #24322c}
.msg{margin-top:14px;font-size:13px;color:#f2b36b;min-height:20px;word-break:break-all}
.ok{color:#4fe0a6}
.token{margin-top:10px;padding:10px;border-radius:9px;background:#0a1210;border:1px solid #24322c;
 font-size:12px;word-break:break-all;color:#9fe8c6}
"""

PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>扫码确认 · QuicPanel</title><style>__CSS__</style></head>
<body><div class="card">
  <div class="mark">Q</div>
  <h1>确认登录 QuicPanel</h1>
  <p class="sub">这个二维码来自面板登录页。确认后，那台电脑会用你的账号登录。</p>
  <div class="kv"><span>方式</span><span id="mode">网页登录</span></div>
  <div class="kv"><span>有效期</span><span id="ttl">60 秒</span></div>
  <div id="creds">
    <input id="u" placeholder="管理员用户名" autocomplete="username">
    <input id="p" type="password" placeholder="口令" autocomplete="current-password">
  </div>
  <button id="go">确认登录</button>
  <button class="ghost" id="goapi">我是 App，发一个 API 令牌</button>
  <div class="msg" id="msg"></div>
  <div id="tok"></div>
</div>
<script>
var qid=__QID__, k=__SECRET__, mode="web";
function $(s){return document.querySelector(s)}
function msg(t,ok){var m=$("#msg");m.textContent=t;m.className="msg"+(ok?" ok":"")}
fetch("/api/me").then(function(r){if(r.ok)$("#creds").style.display="none"}).catch(function(){});
$("#go").onclick=function(){send(false)};
$("#goapi").onclick=function(){$("#mode").textContent="App · API 令牌";send(true)};
function send(api){
  var body={id:qid,k:k,api:api};
  var u=$("#u").value.trim(), p=$("#p").value;
  if(u&&p){body.username=u;body.password=p}
  msg("正在确认…");
  fetch("/api/qr/confirm",{method:"POST",headers:{"Content-Type":"application/json","X-Requested-With":"QuicPanel"},body:JSON.stringify(body)})
   .then(function(r){return r.json().then(function(d){return {s:r.status,d:d}})})
   .then(function(x){
      if(x.d&&x.d.ok){msg("已确认，那台电脑马上会登录成功",true);
        if(x.d.token){$("#tok").innerHTML='<div class="token">'+x.d.token+'</div>';
          msg("API 令牌已生成，复制到 App 里就行（App 走 Bearer，不用 cookie）",true)}}
      else{msg((x.d&&(x.d.error||x.d.detail))||"确认失败")}
   }).catch(function(){msg("网络错误")});
}
</script></body></html>"""


def page(qid: str, secret: str) -> str:
    import json as _json
    return (PAGE.replace("__CSS__", PAGE_CSS)
            .replace("__QID__", _json.dumps(qid))
            .replace("__SECRET__", _json.dumps(secret)))
