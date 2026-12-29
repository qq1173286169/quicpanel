"""前端探针统计（比日志更准的那一层）。

为什么要有它：nginx 日志只能看到「请求」，看不到「一个真人看了几页、停了多久、
是不是刷新了一下又被算成两次」。宝塔那套报表之所以被人吐槽不准，就是拿日志硬凑。
这里改成浏览器端上报：

  1. 站点 vhost 注入 /__qp_stat.js（nginx sub_filter，页面不用改代码）
  2. 探针生成访客 ID（localStorage，退化为 cookie），每看一页上报一次 pv
  3. 离开页面时上报停留时长（sendBeacon，关标签页也不丢）
  4. 上报落到面板 /api/stat/hit（同源、免登录、按 IP 限流），存 stat_hits 表
  5. 报表页优先用探针数据，日志只用来算 4xx/5xx、爬虫占比和安全侧的事实

准确性的几个关键点：
  · UV 用访客 ID，不按 IP —— NAT / 移动网络下按 IP 算 UV 一定偏低
  · 2 秒内同 (访客, 页面) 的重复上报直接丢掉 —— 防刷新重复计数
  · 停留时长按页面各算一段，多页累加；超过 1 小时的挂机段不计
  · 爬虫不发 JS，所以探针数据天然是「真人流量」，和日志的差额就是爬虫/直连
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from typing import Any

import aiosqlite

from .core import DB_FILE

SCHEMA = """
CREATE TABLE IF NOT EXISTS stat_hits (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      INTEGER NOT NULL,
    site    TEXT    NOT NULL,
    ev      TEXT    NOT NULL DEFAULT 'pv',   -- pv | dur
    vid     TEXT,                            -- 访客 ID（前端 localStorage 生成）
    sid     TEXT,                            -- 会话 ID（一次打开算一个）
    ip      TEXT,
    path    TEXT,
    ref     TEXT,
    ua      TEXT,
    dev     TEXT,
    br      TEXT,
    w       INTEGER DEFAULT 0,
    dur     INTEGER DEFAULT 0,
    title   TEXT
);
CREATE INDEX IF NOT EXISTS idx_stat_site_ts ON stat_hits(site, ts);
CREATE INDEX IF NOT EXISTS idx_stat_vid ON stat_hits(vid, ts);
"""

KEEP_DAYS = 90              # 明细留 90 天，报表能看 30 天
MAX_PATH = 200
MAX_REF = 400
MAX_UA = 200

SEARCH_HOSTS = ("google.", "bing.com", "baidu.com", "sogou.com", "so.com", "sm.cn", "yandex.",
                "duckduckgo.com", "yahoo.", "naver.com", "ecosia.org", "startpage.com")
SOCIAL_HOSTS = ("weibo.com", "weibo.cn", "t.cn", "zhihu.com", "douban.com", "xiaohongshu.com",
                "xhslink.com", "douyin.com", "tiktok.com", "kuaishou.com", "bilibili.com",
                "b23.tv", "qq.com", "weixin.qq.com", "t.me", "telegram.", "twitter.com",
                "x.com", "facebook.com", "fb.me", "instagram.com", "linkedin.com", "reddit.com",
                "youtube.com", "youtu.be", "pinterest.", "threads.net")

_hits: dict[str, list[float]] = defaultdict(list)   # 简易限流：ip -> [ts,...]
_last: dict[tuple[str, str], float] = {}            # 防刷新重复：(vid, path) -> ts


async def ensure() -> None:
    async with aiosqlite.connect(DB_FILE) as db:
        await db.executescript(SCHEMA)
        await db.commit()


def _clean(s: Any, limit: int) -> str:
    return re.sub(r"[\x00-\x1f]", "", str(s or ""))[:limit]


def _host(ref: str) -> str:
    if not ref or ref == "-":
        return ""
    m = re.match(r"^https?://([^/]+)", ref)
    if not m:
        return ""
    return m.group(1).lower().split(":")[0]


def classify(host: str, self_hosts: set[str] | None = None) -> str:
    h = (host or "").lower()
    if not h or h in (self_hosts or set()):
        return "direct"
    if any(s in h for s in SEARCH_HOSTS):
        return "search"
    if any(s in h for s in SOCIAL_HOSTS):
        return "social"
    return "referral"


def too_fast(ip: str, limit: int = 600, window: int = 60) -> bool:
    now = time.time()
    arr = _hits.get(ip) or []
    arr = [t for t in arr if now - t < window]
    _hits[ip] = arr
    if len(arr) >= limit:
        return True
    arr.append(now)
    return False


async def collect(payload: dict, site: str, ip: str, ua: str) -> dict:
    """收一条上报。字段都在前端算好了，这里只做清洗、去重、落库。"""
    await ensure()
    ev = "dur" if str(payload.get("e")) == "dur" else "pv"
    vid = _clean(payload.get("vid"), 40)
    sid = _clean(payload.get("sid"), 40)
    path = _clean(payload.get("path"), MAX_PATH) or "/"
    ref = _clean(payload.get("ref"), MAX_REF)
    title = _clean(payload.get("title"), 120)
    try:
        w = int(payload.get("w") or 0)
    except Exception:  # noqa: BLE001
        w = 0
    try:
        dur = max(0, min(3600, int(payload.get("dur") or 0)))
    except Exception:  # noqa: BLE001
        dur = 0
    dev = _clean(payload.get("dev"), 16) or "unknown"
    br = _clean(payload.get("br"), 16) or "unknown"

    now = int(time.time())
    if ev == "pv":
        key = (vid, path)
        if _last.get(key, 0) > time.time() - 2:
            return {"ok": True, "skip": "dup"}
        _last[key] = time.time()
        if len(_last) > 20000:
            _last.clear()

    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT INTO stat_hits(ts,site,ev,vid,sid,ip,path,ref,ua,dev,br,w,dur,title) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (now, site, ev, vid, sid, ip, path, ref, ua[:MAX_UA], dev, br, w, dur, title),
        )
        if now % 50 == 0:
            await db.execute("DELETE FROM stat_hits WHERE ts < ?", (now - KEEP_DAYS * 86400,))
        await db.commit()
    return {"ok": True}


def _pct(n: int, total: int) -> float:
    return round(n * 100.0 / total, 1) if total else 0.0


async def build(site: str, hours: int = 24) -> dict:
    """把探针明细聚合成报表要的样子。没有数据时返回全 0，页面会提示去开探针。"""
    await ensure()
    hours = max(1, min(24 * 30, int(hours or 24)))
    now = int(time.time())
    since = now - hours * 3600
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        rows = await db.execute_fetchall(
            "SELECT ts,ev,vid,sid,ip,path,ref,dev,br,dur,title FROM stat_hits "
            "WHERE site=? AND ts>=?", (site, since))
        total_all = (await db.execute_fetchall(
            "SELECT COUNT(*) c FROM stat_hits WHERE site=?", (site,)))[0]["c"]
        last_ts = (await db.execute_fetchall(
            "SELECT MAX(ts) t FROM stat_hits WHERE site=?", (site,)))[0]["t"] or 0

    pv = 0
    vids: set[str] = set()
    sessions: dict[str, dict] = {}
    pages: Counter = Counter()
    sources: Counter = Counter()
    devs: Counter = Counter()
    brs: Counter = Counter()
    visitors: Counter = Counter()
    vip: dict[str, str] = {}
    vdev: dict[str, str] = {}
    pvid: dict[str, set] = {}
    ptitles: dict[str, Counter] = {}
    durs: dict[str, int] = {}
    bucket = 3600 if hours <= 24 else (6 * 3600 if hours <= 168 else 86400)
    series: dict[int, dict] = defaultdict(lambda: {"pv": 0, "v": set()})

    for r in rows:
        if r["ev"] == "dur":
            sid, d = r["sid"] or "", int(r["dur"] or 0)
            if sid and 0 < d <= 3600:
                durs[sid] = durs.get(sid, 0) + d
            continue
        pv += 1
        vid = r["vid"] or ("ip:" + (r["ip"] or ""))
        sid = r["sid"] or vid
        vids.add(vid)
        visitors[vid] += 1
        if r["ip"] and vid not in vip:
            vip[vid] = r["ip"]
        if vid not in vdev:
            vdev[vid] = r["dev"] or "unknown"
        s = sessions.setdefault(sid, {"pv": 0, "ips": set()})
        s["pv"] += 1
        s["ips"].add(r["ip"] or "")
        _p = r["path"] or "/"
        pages[_p] += 1
        pvid.setdefault(_p, set()).add(vid)
        if r["title"]:
            ptitles.setdefault(_p, Counter())[str(r["title"])[:80]] += 1
        sources[classify(_host(r["ref"] or ""))] += 1
        devs[r["dev"] or "unknown"] += 1
        brs[r["br"] or "unknown"] += 1
        idx = int((int(r["ts"]) - since) // bucket)
        idx = max(0, min(int((now - since) // bucket), idx))
        series[idx]["pv"] += 1
        series[idx]["v"].add(vid)

    n_sess = len(sessions)
    bounce = sum(1 for s in sessions.values() if s["pv"] == 1)
    avg_dur = int(sum(durs.values()) / len(durs)) if durs else 0
    labels = {"direct": "直接访问", "search": "搜索引擎", "social": "社交平台", "referral": "外部链接"}
    device_labels = {"desktop": "电脑", "mobile": "手机", "tablet": "平板", "bot": "爬虫", "unknown": "未知"}

    top_v = [{"vid": v, "pv": n, "ip": vip.get(v, ""), "dur": durs.get(v, 0),
              "dev": vdev.get(v, "unknown")} for v, n in visitors.most_common(12)]
    return {
        "on": total_all > 0,
        "hits_all": total_all,
        "last_hit": last_ts,
        "pv": pv,
        "uv": len(vids),
        "sessions": n_sess,
        "bounce_pct": _pct(bounce, n_sess),
        "avg_dur": avg_dur,
        "pages_per_session": round(pv / n_sess, 1) if n_sess else 0,
        "series": [{"t": int(since + i * bucket), "pv": series[i]["pv"], "uv": len(series[i]["v"])}
                   for i in range(int((now - since) // bucket) + 1)],
        "sources": [{"key": k, "label": labels[k], "pv": sources.get(k, 0), "pct": _pct(sources.get(k, 0), pv)}
                    for k in ("direct", "search", "social", "referral")],
        "devices": [{"key": k, "label": device_labels.get(k, k), "pv": n, "pct": _pct(n, pv)}
                    for k, n in devs.most_common()],
        "browsers": [{"name": k, "pv": n, "pct": _pct(n, pv)} for k, n in brs.most_common(6)],
        "top_pages": [{"path": p, "pv": n, "pct": _pct(n, pv)} for p, n in pages.most_common(10)],
        # URL 热度榜：路径 + 页面标题 + 访客数（同一访客反复看只算一个访客）
        "hot_pages": [{"path": p, "title": (ptitles.get(p).most_common(1)[0][0] if ptitles.get(p) else ""),
                       "pv": n, "uv": len(pvid.get(p) or ()), "pct": _pct(n, pv)}
                      for p, n in pages.most_common(20)],
        "visitors": top_v,
    }


async def count(site: str) -> dict:
    """某个站点现有的探针数据量（给探针设置页显示）。"""
    await ensure()
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        row = (await db.execute_fetchall(
            "SELECT COUNT(*) c, MAX(ts) t FROM stat_hits WHERE site=?", (site,)))[0]
    return {"hits": row["c"], "last": row["t"] or 0}


async def purge(site: str | None = None) -> int:
    await ensure()
    async with aiosqlite.connect(DB_FILE) as db:
        if site:
            cur = await db.execute("DELETE FROM stat_hits WHERE site=?", (site,))
        else:
            cur = await db.execute("DELETE FROM stat_hits")
        await db.commit()
        return cur.rowcount or 0


# ------------------------------------------------------------------ 前端探针脚本
PROBE_JS = r"""(function(){
"use strict";
var L=window.location, EP="/__qp_stat/hit";
function g(k,s){try{return (s?sessionStorage:localStorage).getItem(k)}catch(e){return null}}
function st(k,v,s){try{(s?sessionStorage:localStorage).setItem(k,v)}catch(e){}}
function uid(){var v=g("qp_vid");if(!v){v="v"+Date.now().toString(36)+Math.random().toString(36).slice(2,10);st("qp_vid",v)}return v}
function sid(){var v=g("qp_sid",1);if(!v){v="s"+Date.now().toString(36)+Math.random().toString(36).slice(2,8);st("qp_sid",v,1)}return v}
var ua=navigator.userAgent||"";
if(/bot|spider|crawl|slurp|headless|phantom|python-requests|curl\/|wget|go-http|axios|okhttp/i.test(ua))return;
var dev=/ipad|tablet|kindle/i.test(ua)?"tablet":(/iphone|android|mobile|harmonyos/i.test(ua)?"mobile":"desktop");
var br=/edg\//i.test(ua)?"Edge":/opr\//i.test(ua)?"Opera":/firefox/i.test(ua)?"Firefox":/chrome/i.test(ua)?"Chrome":/safari/i.test(ua)?"Safari":"other";
var vid=uid(), ss=sid(), t0=Date.now(), sent=false;
function post(d){var b;try{b=JSON.stringify(d)}catch(e){return}
  try{if(navigator.sendBeacon&&navigator.sendBeacon(EP,new Blob([b],{type:"application/json"})))return}catch(e){}
  try{fetch(EP,{method:"POST",body:b,headers:{"Content-Type":"application/json"},mode:"same-origin",keepalive:true})}catch(e){}}
function pv(){sent=true;post({e:"pv",vid:vid,sid:ss,path:(L.pathname+L.search).slice(0,200),ref:document.referrer||"",dev:dev,br:br,w:screen.width||0,title:(document.title||"").slice(0,120)})}
var done=false;
function dur(){if(done||!sent)return;done=true;var d=Math.round((Date.now()-t0)/1000);
  if(d<1||d>3600)return;post({e:"dur",vid:vid,sid:ss,path:L.pathname.slice(0,200),dur:d,dev:dev,br:br})}
if(document.readyState==="complete")pv();else window.addEventListener("load",pv,{once:true});
document.addEventListener("visibilitychange",function(){if(document.visibilityState==="hidden")dur()});
window.addEventListener("pagehide",dur);
})();"""
