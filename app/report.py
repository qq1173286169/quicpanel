"""网站监控报表：访问日志聚合 + 流量来路 + IP 统计 + IP 属地（12 小时缓存）。

数据来源就是 nginx 的 access log（`main` 格式），不依赖任何外部统计脚本：
    $remote_addr - $remote_user [$time_local] "$request" $status $body_bytes_sent
    "$http_referer" "$http_user_agent" proto=$server_protocol h3=$http3 rt=$request_time
末尾那几个 proto/h3/rt 有就读、没有也不影响（兼容 nginx 默认 combined 格式）。

IP 属地走第三方开放接口，结果按 IP 缓存 12 小时（`ip_geo` 表），过期才重新查：
    ip-api   http://ip-api.com/batch  一次 100 个，免费 45 次/分，中文地名（默认）
    ip-sb    https://api.ip.sb/geoip/<ip>   HTTPS，一次一个，英文地名
    custom   自填 URL 模板（{ip} 占位），返回 JSON 里自动找 country/region/city/isp
"""
from __future__ import annotations

import ipaddress
import json
import re
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import aiosqlite
import asyncio
import httpx

from .core import DB_FILE, WWWLOGS
from . import stats, store

LOG_RE = re.compile(
    r'^(?P<ip>\S+) - (?P<user>\S+) \[(?P<tm>[^\]]+)\] "(?P<req>[^"]*)" '
    r'(?P<status>\d{3}) (?P<bytes>\d+|-) "(?P<ref>[^"]*)" "(?P<ua>[^"]*)"'
    r'(?: .*?proto=(?P<proto>[A-Za-z0-9./]+))?'
)
MAX_BYTES = 32 * 1024 * 1024       # 单次最多读日志尾部 32MB，30 天的大站也够
MAX_GEO_LOOKUP = 300               # 单次报表最多补查多少个新 IP，剩下的下轮再查
GEO_TTL = 12 * 3600                # 属地缓存 12 小时

DEFAULT_GEO: dict[str, Any] = {
    "enabled": True,
    "provider": "ip-api",          # ip-api | ip-sb | custom | off
    "custom_url": "",
    "ttl_hours": 12,
}

# 搜索引擎 / 社交 / 其它来路归并（只影响「来源」那一栏的分类，不影响原始外链明细）
SEARCH_HOSTS = (
    "google.", "bing.com", "baidu.com", "sogou.com", "so.com", "sm.cn", "yandex.",
    "duckduckgo.com", "yahoo.", "ecosia.org", "naver.com", "qwant.com", "startpage.com",
)
SOCIAL_HOSTS = (
    "weibo.com", "weibo.cn", "t.cn", "zhihu.com", "douban.com", "xiaohongshu.com", "xhslink.com",
    "douyin.com", "tiktok.com", "kuaishou.com", "bilibili.com", "b23.tv", "qq.com", "weixin.qq.com",
    "t.me", "telegram.", "twitter.com", "x.com", "facebook.com", "fb.me", "instagram.com",
    "linkedin.com", "reddit.com", "pinterest.", "youtube.com", "youtu.be", "threads.net",
)
BOT_UA = (
    "bot", "spider", "crawl", "slurp", "baiduspider", "yandex", "bingpreview", "petalbot",
    "semrush", "ahrefs", "mj12", "dotbot", "uptime", "curl/", "wget", "python-requests",
    "go-http-client", "headlesschrome", "phantomjs", "scrapy", "axios", "okhttp",
)


def slug(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]", "_", str(name or "")).strip("_") or "site"


def log_path(site: str) -> Path:
    return Path(WWWLOGS) / f"{slug(site)}.log"


def _ts(tm: str) -> float:
    try:
        return datetime.strptime(tm, "%d/%b/%Y:%H:%M:%S %z").timestamp()
    except Exception:  # noqa: BLE001
        try:
            return datetime.strptime(tm, "%d/%b/%Y:%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        except Exception:  # noqa: BLE001
            return 0.0


# ------------------------------------------------------------------ 属地配置
async def geo_cfg() -> dict:
    raw = await store.get_setting("report_geo", "")
    cfg = dict(DEFAULT_GEO)
    if raw:
        try:
            cfg.update(json.loads(raw) or {})
        except Exception:  # noqa: BLE001
            pass
    cfg["ttl_hours"] = int(cfg.get("ttl_hours") or 12)
    return cfg


async def save_geo_cfg(patch: dict) -> dict:
    cfg = await geo_cfg()
    for k in ("enabled", "provider", "custom_url", "ttl_hours"):
        if k in patch and patch[k] is not None:
            cfg[k] = patch[k]
    cfg["ttl_hours"] = max(1, min(168, int(cfg.get("ttl_hours") or 12)))
    cfg["provider"] = cfg.get("provider") if cfg.get("provider") in ("ip-api", "ip-sb", "custom", "off") else "ip-api"
    if cfg["provider"] != "off" and not cfg.get("enabled"):
        cfg["provider"] = "off"
    await store.set_setting("report_geo", json.dumps(cfg, ensure_ascii=False))
    return cfg


async def _ensure_table() -> None:
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "CREATE TABLE IF NOT EXISTS ip_geo ("
            " ip TEXT PRIMARY KEY, country TEXT, region TEXT, city TEXT, isp TEXT,"
            " src TEXT, ts INTEGER NOT NULL)"
        )
        await db.commit()


# ------------------------------------------------------------------ 属地缓存
async def _cache_get(ips: list[str], ttl: int) -> dict[str, dict]:
    if not ips:
        return {}
    await _ensure_table()
    since = int(time.time()) - ttl
    out: dict[str, dict] = {}
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        for i in range(0, len(ips), 400):
            chunk = ips[i:i + 400]
            marks = ",".join("?" * len(chunk))
            rows = await db.execute_fetchall(
                f"SELECT * FROM ip_geo WHERE ts>=? AND ip IN ({marks})", [since, *chunk]
            )
            for r in rows:
                out[r["ip"]] = {
                    "country": r["country"] or "", "region": r["region"] or "",
                    "city": r["city"] or "", "isp": r["isp"] or "", "src": r["src"] or "",
                    "ts": r["ts"], "cached": True,
                }
    return out


async def _cache_put(rows: list[dict]) -> None:
    if not rows:
        return
    await _ensure_table()
    now = int(time.time())
    async with aiosqlite.connect(DB_FILE) as db:
        await db.executemany(
            "INSERT INTO ip_geo(ip,country,region,city,isp,src,ts) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(ip) DO UPDATE SET country=excluded.country, region=excluded.region,"
            " city=excluded.city, isp=excluded.isp, src=excluded.src, ts=excluded.ts",
            [(r["ip"], r.get("country", ""), r.get("region", ""), r.get("city", ""),
              r.get("isp", ""), r.get("src", ""), now) for r in rows],
        )
        await db.commit()


async def cache_stats() -> dict:
    await _ensure_table()
    ttl = int((await geo_cfg())["ttl_hours"]) * 3600
    now = int(time.time())
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        total = (await db.execute_fetchall("SELECT COUNT(*) c FROM ip_geo"))[0]["c"]
        fresh = (await db.execute_fetchall(
            "SELECT COUNT(*) c FROM ip_geo WHERE ts>=?", [now - ttl]))[0]["c"]
        recent = await db.execute_fetchall(
            "SELECT ip,country,region,city,isp,src,ts FROM ip_geo ORDER BY ts DESC LIMIT 8")
    return {"total": total, "fresh": fresh, "stale": max(0, total - fresh),
            "ttl_hours": ttl // 3600,
            "recent": [dict(r) for r in recent]}


def _private(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
        return a.is_private or a.is_loopback or a.is_reserved or a.is_link_local
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ 第三方查询
async def _q_ipapi(ips: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    url = "http://ip-api.com/batch?lang=zh-CN&fields=status,country,regionName,city,isp,query"
    async with httpx.AsyncClient(timeout=4) as cli:
        for i in range(0, len(ips), 100):
            batch = ips[i:i + 100]
            res = await cli.post(url, json=batch)
            res.raise_for_status()
            for item in res.json() or []:
                ip = item.get("query") or ""
                if not ip:
                    continue
                if item.get("status") == "success":
                    out[ip] = {"country": item.get("country") or "", "region": item.get("regionName") or "",
                               "city": item.get("city") or "", "isp": item.get("isp") or "", "src": "ip-api"}
                else:
                    out[ip] = {"country": "", "region": "", "city": "", "isp": "", "src": "ip-api:miss"}
    return out


async def _q_ipsb(ips: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    async with httpx.AsyncClient(timeout=3) as cli:
        for ip in ips[:60]:
            try:
                res = await cli.get(f"https://api.ip.sb/geoip/{ip}")
                res.raise_for_status()
                d = res.json() or {}
                out[ip] = {"country": d.get("country") or "", "region": d.get("region") or "",
                           "city": d.get("city") or "", "isp": d.get("isp") or d.get("organization") or "",
                           "src": "ip-sb"}
            except Exception:  # noqa: BLE001
                out[ip] = {"country": "", "region": "", "city": "", "isp": "", "src": "ip-sb:miss"}
    return out


def _pick(d: dict, *keys: str) -> str:
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


async def _q_custom(ips: list[str], tpl: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not tpl:
        return out
    async with httpx.AsyncClient(timeout=6, follow_redirects=True) as cli:
        for ip in ips[:60]:
            try:
                res = await cli.get(tpl.replace("{ip}", ip))
                res.raise_for_status()
                d = res.json() or {}
                out[ip] = {"country": _pick(d, "country", "country_name", "countryName"),
                           "region": _pick(d, "region", "regionName", "province", "region_name"),
                           "city": _pick(d, "city", "cityName"),
                           "isp": _pick(d, "isp", "org", "organization", "asn_organization"),
                           "src": "custom"}
            except Exception:  # noqa: BLE001
                out[ip] = {"country": "", "region": "", "city": "", "isp": "", "src": "custom:miss"}
    return out


async def geo_probe(cfg: dict | None = None, sample: str = "8.8.8.8") -> dict:
    """连通性自测：查一个公网 IP，把原始结果带回页面显示。"""
    cfg = cfg or await geo_cfg()
    provider = cfg.get("provider") or "ip-api"
    if provider == "off":
        return {"ok": False, "provider": "off", "error": "当前已关闭第三方查询"}
    t0 = time.time()
    try:
        if provider == "ip-api":
            res = await _q_ipapi([sample])
        elif provider == "ip-sb":
            res = await _q_ipsb([sample])
        else:
            res = await _q_custom([sample], cfg.get("custom_url") or "")
        info = res.get(sample) or {}
        ok = bool(info.get("country"))
        return {"ok": ok, "provider": provider, "sample": sample, "result": info,
                "ms": int((time.time() - t0) * 1000),
                "error": "" if ok else "接口没返回地名（可能被墙、限流或模板不对）"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "provider": provider, "sample": sample,
                "ms": int((time.time() - t0) * 1000), "error": f"{type(e).__name__}: {e}"}


async def resolve(ips: list[str], cfg: dict | None = None) -> tuple[dict[str, dict], dict]:
    """批量拿属地：先命中 12 小时缓存，缺的才去第三方查，查到的立刻落缓存。"""
    cfg = cfg or await geo_cfg()
    ttl = int(cfg["ttl_hours"]) * 3600
    uniq = list(dict.fromkeys(ips))
    out: dict[str, dict] = {}
    for ip in uniq:
        if _private(ip):
            out[ip] = {"country": "内网", "region": "", "city": "", "isp": "局域网 / 本机",
                       "src": "local", "cached": True}
    pub = [ip for ip in uniq if ip not in out]
    cached = await _cache_get(pub, ttl)
    out.update(cached)
    miss = [ip for ip in pub if ip not in cached]
    stats = {"asked": len(pub), "hit": len(cached), "miss": len(miss), "fetched": 0}
    if not miss or cfg.get("provider") in (None, "off") or not cfg.get("enabled"):
        return out, stats
    look = miss[:MAX_GEO_LOOKUP]
    try:
        # 总预算 4 秒：接不通（被墙 / 没网 / 限流）也要立刻出报表，剩下的下次再补
        if cfg.get("provider") == "ip-sb":
            got = await asyncio.wait_for(_q_ipsb(look), timeout=5.0)
        elif cfg.get("provider") == "custom":
            got = await asyncio.wait_for(_q_custom(look, cfg.get("custom_url") or ""), timeout=5.0)
        else:
            got = await asyncio.wait_for(_q_ipapi(look), timeout=5.0)
    except Exception:  # noqa: BLE001  第三方挂了 / 超时都不能让报表挂
        got = {}
    rows = []
    for ip, info in got.items():
        if info.get("country"):
            rows.append({"ip": ip, **info})
            out[ip] = {**info, "cached": False}
        else:
            out[ip] = {**info, "cached": False}
    await _cache_put(rows)
    stats["fetched"] = len(rows)
    return out, stats


async def purge_cache() -> int:
    await _ensure_table()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("DELETE FROM ip_geo")
        await db.commit()
        return cur.rowcount or 0


# ------------------------------------------------------------------ 日志解析
def _read_tail(path: Path) -> tuple[list[str], int]:
    if not path.exists():
        return [], 0
    size = path.stat().st_size
    with path.open("rb") as fh:
        if size > MAX_BYTES:
            fh.seek(size - MAX_BYTES)
            fh.readline()          # 丢掉被截断的半行
        raw = fh.read()
    return raw.decode("utf-8", "replace").splitlines(), size


def _classify_ref(host: str, self_hosts: set[str]) -> str:
    h = (host or "").lower()
    if not h or h in self_hosts:
        return "direct"
    if any(h.endswith(s) or s in h for s in SEARCH_HOSTS):
        return "search"
    if any(h.endswith(s) or s in h for s in SOCIAL_HOSTS):
        return "social"
    return "referral"


def _device(ua: str) -> str:
    u = (ua or "").lower()
    if any(b in u for b in BOT_UA):
        return "bot"
    if any(k in u for k in ("ipad", "tablet", "kindle")):
        return "tablet"
    if any(k in u for k in ("iphone", "android", "mobile", "harmonyos", "phone")):
        return "mobile"
    if not u or u == "-":
        return "unknown"
    return "desktop"


def _browser(ua: str) -> str:
    u = (ua or "").lower()
    for key, name in (("edg/", "Edge"), ("opr/", "Opera"), ("firefox", "Firefox"),
                      ("chrome", "Chrome"), ("safari", "Safari"), ("msie", "IE"),
                      ("micromessenger", "微信"), ("qqbrowser", "QQ 浏览器")):
        if key in u:
            return name
    return "其它" if u and u != "-" else "未知"


def _bot_name(ua: str) -> str:
    u = (ua or "").lower()
    for key, name in (("baiduspider", "Baiduspider"), ("googlebot", "Googlebot"),
                      ("bingbot", "Bingbot"), ("yandex", "YandexBot"), ("petalbot", "PetalBot"),
                      ("semrush", "Semrush"), ("ahrefs", "Ahrefs"), ("mj12", "MJ12bot"),
                      ("curl/", "curl"), ("python-requests", "python-requests"),
                      ("go-http-client", "Go-http"), ("scrapy", "Scrapy")):
        if key in u:
            return name
    return "其它爬虫"


def _hot_urls(cur: dict, probe: dict, source: str) -> list[dict]:
    """URL 热度榜：优先用探针口径（能带页面标题和去重访客数），没有探针就退回日志。"""
    if source == "probe" and probe.get("hot_pages"):
        rows = [{"path": r["path"], "title": r.get("title") or "", "pv": r["pv"],
                 "uv": r.get("uv") or 0, "pct": r["pct"]} for r in probe["hot_pages"]]
    else:
        titles = {r["path"]: r.get("title") or "" for r in (probe.get("hot_pages") or [])}
        rows = [{"path": p, "title": titles.get(p, ""), "pv": n, "uv": 0, "pct": _pct(n, cur["pv"])}
                for p, n in cur["paths"].most_common(20)]
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows[:20]


def _pct(n: int, total: int) -> float:
    return round(n * 100.0 / total, 1) if total else 0.0


def _pretty(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def aggregate(lines: list[str], since: float, until: float, self_hosts: set[str],
              bucket_hours: int) -> dict:
    uv_ips: Counter = Counter()
    ips: Counter = Counter()
    sources: Counter = Counter()
    ref_hosts: Counter = Counter()
    status: Counter = Counter()
    devices: Counter = Counter()
    browsers: Counter = Counter()
    bots: Counter = Counter()
    h3 = 0
    protos: Counter = Counter()
    total_bytes = 0
    paths: Counter = Counter()
    ua_of: dict[str, str] = {}
    last_of: dict[str, float] = {}
    parsed = 0
    buckets = max(1, int(round(bucket_hours)))
    series: dict[int, dict] = defaultdict(lambda: {"pv": 0, "ipset": set()})
    bucket_sec = max(1, int((until - since) / buckets))

    for line in lines:
        m = LOG_RE.match(line)
        if not m:
            continue
        ts = _ts(m.group("tm"))
        if ts < since or ts > until:
            continue
        parsed += 1
        ip = m.group("ip")
        ua = m.group("ua")
        ref = m.group("ref")
        st = m.group("status")
        try:
            blen = int(m.group("bytes") or 0)
        except ValueError:
            blen = 0
        total_bytes += max(0, blen)
        ips[ip] += 1
        uv_ips[ip] = 1
        dev = _device(ua)
        devices[dev] += 1
        browsers[_browser(ua)] += 1
        if dev == "bot":
            bots[_bot_name(ua)] += 1
        status[f"{st[0]}xx"] += 1
        proto = (m.groupdict().get("proto") or "").upper()
        proto = {"HTTP/1.0": "HTTP/1.0", "HTTP/1.1": "HTTP/1.1",
                 "HTTP/2.0": "HTTP/2", "HTTP/2": "HTTP/2",
                 "HTTP/3.0": "HTTP/3", "HTTP/3": "HTTP/3"}.get(proto, proto)
        if proto:
            protos[proto] += 1
            if proto.endswith("3.0") or "HTTP/3" in proto or "QUIC" in proto:
                h3 += 1
        elif "h3=" in line and "h3=1" in line:
            h3 += 1
        req = m.group("req").split()
        if len(req) >= 2:
            paths[req[1].split("?")[0][:200]] += 1
        host = ""
        if ref and ref != "-":
            try:
                host = re.sub(r"^https?://([^/]+).*$", r"\1", ref).lower()
                host = host.split(":")[0]
            except Exception:  # noqa: BLE001
                host = ""
        if host:
            ref_hosts[host] += 1
        sources[_classify_ref(host, self_hosts)] += 1
        ua_of.setdefault(ip, ua)
        last_of[ip] = max(last_of.get(ip, 0), ts)
        idx = min(buckets - 1, max(0, int((ts - since) // bucket_sec)))
        series[idx]["pv"] += 1
        series[idx]["ipset"].add(ip)

    pv_total = parsed
    return {
        "parsed": parsed,
        "pv": pv_total,
        "uv": len(uv_ips),
        "ips": ips,
        "sources": sources,
        "ref_hosts": ref_hosts,
        "status": status,
        "devices": devices,
        "browsers": browsers,
        "bots": bots,
        "paths": paths,
        "h3": h3,
        "protocols": protos,
        "bytes": total_bytes,
        "ua_of": ua_of,
        "last_of": last_of,
        "series": [
            {"t": int(since + i * bucket_sec), "pv": series[i]["pv"], "uv": len(series[i]["ipset"])}
            for i in range(buckets)
        ],
    }


async def build(site: str, hours: int = 24) -> dict:
    hours = max(1, min(24 * 30, int(hours or 24)))
    path = log_path(site)
    now = time.time()
    since = now - hours * 3600
    lines, size = _read_tail(path)
    self_hosts: set[str] = set()
    try:
        for s in await store.list_sites():
            if s.get("name") == site:
                self_hosts = {str(d).lower().split(":")[0] for d in (s.get("domains") or [])}
    except Exception:  # noqa: BLE001
        pass
    bucket_hours = 24 if hours <= 24 else (72 if hours <= 168 else hours // 24)
    cur = aggregate(lines, since, now, self_hosts, bucket_hours)
    prev = aggregate(lines, since - hours * 3600, since, self_hosts, 1)

    probe = await stats.build(site, hours)
    # IP 统计 = 日志里的 IP + 探针访客的 IP（探针权重用它自己的 PV，避免日志被刷时失真）
    ip_pv: Counter = Counter(cur["ips"])
    for v in probe.get("visitors") or []:
        if v.get("ip"):
            ip_pv[v["ip"]] += int(v.get("pv") or 1)
    top_ip_list = [ip for ip, _ in ip_pv.most_common(24)]
    cfg = await geo_cfg()
    geo, geo_stats = await resolve(top_ip_list, cfg)

    def geo_text(ip: str) -> str:
        g = geo.get(ip) or {}
        parts = [x for x in (g.get("country"), g.get("region"), g.get("city")) if x]
        return " ".join(parts) or "未知"

    sources = []
    labels = {"direct": "直接访问", "search": "搜索引擎", "social": "社交平台", "referral": "外部链接"}
    for key in ("direct", "search", "social", "referral"):
        n = cur["sources"].get(key, 0)
        sources.append({"key": key, "label": labels[key], "pv": n, "pct": _pct(n, cur["pv"])})

    device_labels = {"desktop": "电脑", "mobile": "手机", "tablet": "平板", "bot": "爬虫", "unknown": "未知"}
    devices = [{"key": k, "label": device_labels.get(k, k), "pv": v, "pct": _pct(v, cur["pv"])}
               for k, v in cur["devices"].most_common()]

    geo_by_region: Counter = Counter()
    geo_by_country: Counter = Counter()
    unknown = 0
    for ip, pv in ip_pv.items():
        g = geo.get(ip)
        if ip in geo:
            if g.get("country"):
                geo_by_country[g["country"] or "未知"] += pv
                geo_by_region[(g.get("country") or "") + " · " + (g.get("region") or g.get("city") or "—")] += pv
            else:
                unknown += pv
        else:
            unknown += pv

    def pv_prev() -> int:
        return prev["pv"]

    for v in probe.get("visitors") or []:
        v["geo"] = geo_text(v.get("ip") or "")

    probe_pv = int(probe.get("pv") or 0)
    cover = _pct(probe_pv, cur["pv"]) if cur["pv"] else (100.0 if probe_pv else 0.0)
    # 探针口径优先，但要先证明它真的覆盖了整站：覆盖率太低说明探针没注入成功（或站点不是 HTML），
    # 这时候硬用探针数字反而少算，退回日志口径并把原因写清楚。
    if probe_pv and (not cur["pv"] or cover >= 40):
        source = "probe"
        note = "探针口径：PV/UV 由浏览器端上报（爬虫不发 JS，天然排除），覆盖率 %.0f%%" % cover
    elif probe_pv:
        source = "log"
        note = ("探针只覆盖了 %.1f%% 的访问，先用日志口径显示；"
                "确认站点是 HTML 页面且 nginx 已注入 /__qp_stat.js" % cover)
    else:
        source = "log"
        note = "探针还没收到数据，先按日志口径显示；打开「统计探针」后数据更准"
    return {
        "site": site,
        "probe": probe,
        "accuracy": {
            "source": source,
            "probe_pv": probe_pv,
            "log_pv": cur["pv"],
            "cover_pct": cover,
            "bot_pct": _pct(cur["devices"].get("bot", 0), cur["pv"]),
            "note": note,
        },
        "hours": hours,
        "log": str(path),
        "log_size": size,
        "log_exists": path.exists(),
        "lines": len(lines),
        "parsed": cur["parsed"],
        "range": {"from": int(since), "to": int(now)},
        "kpi": {
            "pv": cur["pv"], "uv": cur["uv"], "ips": len(cur["ips"]),
            "bytes_h": _pretty(cur["bytes"]),
            "err_pct": _pct(sum(cur["status"].get(k, 0) for k in ("4xx", "5xx")), cur["pv"]),
            "h3_pct": _pct(cur["h3"], cur["pv"]),
            "bot_pct": _pct(cur["devices"].get("bot", 0), cur["pv"]),
            "pv_prev": pv_prev(), "uv_prev": prev["uv"],
        },
        "series": cur["series"],
        # 连接协议分布：验证 HTTP/3 到底有没有被用上（h3 占比是这套环境的硬指标）
        "protocols": [{"name": k, "pv": v, "pct": _pct(v, cur["pv"])}
                      for k, v in cur["protocols"].most_common(5)],
        "protocols_note": ("" if cur["protocols"]
                           else "这批日志里没有 proto= 字段（日志格式没带 $server_protocol），先在 Nginx 设置里应用默认日志格式"),
        "sources": sources,
        "referrers": [{"host": h, "pv": n, "pct": _pct(n, cur["pv"])}
                      for h, n in cur["ref_hosts"].most_common(10)],
        "geo": {
            "countries": [{"name": k, "pv": v, "pct": _pct(v, cur["pv"])}
                          for k, v in geo_by_country.most_common(8)],
            "regions": [{"name": k, "pv": v, "pct": _pct(v, cur["pv"])}
                        for k, v in geo_by_region.most_common(12)],
            "unknown": unknown,
            "stats": geo_stats,
            "cache": await cache_stats(),
            "conf": cfg,
        },
        "top_ips": [{
            "ip": ip, "pv": pv, "pct": _pct(pv, max(1, sum(ip_pv.values()))),
            "geo": geo_text(ip),
            "isp": (geo.get(ip) or {}).get("isp") or "",
            "cached": bool((geo.get(ip) or {}).get("cached")),
            "device": _device(cur["ua_of"].get(ip, "")) if ip in cur["ua_of"] else (
                next((v.get("dev", "") for v in probe.get("visitors") or [] if v.get("ip") == ip), "")),
            "ua": (cur["ua_of"].get(ip, "") or "")[:120],
            "last": int(cur["last_of"].get(ip, 0) or next(
                (cur["range"]["to"] for _ in [0]), 0)),
        } for ip, pv in ip_pv.most_common(12)],
        "devices": devices,
        "browsers": [{"name": k, "pv": v, "pct": _pct(v, cur["pv"])}
                     for k, v in cur["browsers"].most_common(6)],
        "bots": [{"name": k, "pv": v, "pct": _pct(v, cur["pv"])}
                 for k, v in cur["bots"].most_common(6)],
        "status": {k: cur["status"].get(k, 0) for k in ("2xx", "3xx", "4xx", "5xx")},
        "top_paths": [{"path": p, "pv": n, "pct": _pct(n, cur["pv"])}
                      for p, n in cur["paths"].most_common(10)],
        # URL 热度榜 Top 20：探针口径带标题和访客数，日志口径只有路径和次数
        "hot_urls": _hot_urls(cur, probe, source),
    }
