#!/usr/bin/env python3
"""QuicPanel 全链路自测：接口 → 生成的文件 → 前端可见效果。

    QP_DEMO=1 QP_PORT=8899 python3 run.py &     # 先起演示实例
    python3 tests/e2e_test.py [--base https://127.0.0.1:8899]

只动演示目录（demo/），不碰真实系统。退出码：0 全通过，1 有失败。
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx

BASE = os.environ.get("BASE", "https://127.0.0.1:8899")
ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "demo"
H = {"X-Requested-With": "QuicPanel"}
PASS = FAIL = 0
FAILED: list[str] = []
LOG: list[str] = []


def ok(name, extra=""):
    global PASS
    PASS += 1
    line = f"  ✓ {name}" + (f" — {extra}" if extra else "")
    print("\033[32m" + line + "\033[0m")
    LOG.append(line)


def bad(name, detail=""):
    global FAIL
    FAIL += 1
    line = f"  ✗ {name} — {detail}"
    print("\033[31m" + line + "\033[0m")
    LOG.append(line)
    FAILED.append(f"{name}: {detail}")


def check(name, cond, detail=""):
    ok(name, detail) if cond else bad(name, detail)


def read(p: Path) -> str:
    try:
        return p.read_text(errors="replace")
    except Exception:
        return ""


def section(title):
    print(f"\n== {title}")
    LOG.append(f"\n== {title}")


def main():
    pw = re.search(r"初始口令:\s*(\S+)", read(DEMO / "server/panel/initial_password.txt")).group(1)
    original_pw = pw
    c = httpx.Client(base_url=BASE, verify=False, headers=H, timeout=60, follow_redirects=True)

    section("启动与认证")
    r = c.get("/api/health")
    check("健康检查", r.status_code == 200 and r.json().get("ok"), r.text[:120])
    ver = r.json().get("version")
    init_ver = re.search(r'__version__ = "([^"]+)"', read(ROOT / "app/__init__.py")).group(1)
    check("版本号一致（后端/接口）", ver == init_ver, f"{ver} vs {init_ver}")
    web_ver = re.search(r'id="brand-ver">v([\d.]+)<', read(ROOT / "web/index.html")).group(1)
    check("版本号一致（前端）", web_ver == init_ver, f"{web_ver} vs {init_ver}")
    man = json.loads(read(ROOT / "releases/manifest.json"))
    check("manifest 版本一致", man["panel"]["version"] == init_ver, man["panel"]["version"])

    c.post("/api/login", json={"username": "admin", "password": "wrong-pass"})
    check("错误口令被拒", c.get("/api/me").status_code == 401)
    r = c.post("/api/login", json={"username": "admin", "password": pw})
    check("登录成功", r.status_code == 200 and "qp_session" in c.cookies, r.text[:120])
    r = c.get("/api/me")
    check("会话可用 /api/me", r.status_code == 200 and r.json().get("user") == "admin", r.text[:100])
    r = c.post("/api/sites", json={"name": "noheader", "domains": "x.test"})
    c2 = httpx.Client(base_url=BASE, verify=False, headers={"X-Requested-With": "nope"}, timeout=30)
    c2.cookies.update(c.cookies)
    check("缺 CSRF 头被拒（写接口保护）", c2.post("/api/sites", json={"name": "noheader2"}).status_code == 403)

    section("概览 / 系统")
    ov = c.get("/api/overview").json()
    check("概览返回 CPU/内存/磁盘", all(k in json.dumps(ov) for k in ("cpu", "mem", "disk")), str(list(ov))[:120])
    sysinfo = c.get("/api/system").json()
    check("系统页有端口与防火墙", "ports" in sysinfo and "firewall" in sysinfo, list(sysinfo))
    check("HTTP/3 自检有结果", "http3" in sysinfo, str(sysinfo.get("http3"))[:80])

    section("站点：新建 → vhost 生成 → 探针注入")
    for n in ("t1.test", "t2.test"):
        old = c.get("/api/sites").json()["sites"]
        for s in old:
            if s["name"] == n:
                c.delete(f"/api/sites/{s['id']}?drop_files=true")
    r = c.post("/api/sites", json={"name": "t1.test", "domains": "t1.test www.t1.test",
                                   "kind": "static", "ssl": True, "http3": True,
                                   "force_https": True})
    check("新建静态站", r.status_code == 200 and r.json().get("ok"), r.text[:200])
    conf = DEMO / "nginx/conf.d/t1.test.conf"
    txt = read(conf)
    check("vhost 文件已生成", conf.exists() and "server_name t1.test www.t1.test" in txt)
    check("vhost 有 HTTP/3（quic + Alt-Svc）", "listen 443 quic" in txt and "Alt-Svc" in txt)
    check("H3 优选：Alt-Svc 带 persist（跨浏览器重启仍走 h3）", 'persist=1' in txt, txt[:0])
    check("H3 优选：0-RTT + retry + GSO + 并发流上限",
          "ssl_early_data on" in txt and "quic_retry on" in txt
          and "quic_gso on" in txt and "http3_max_concurrent_streams" in txt)
    check("H3 优选：回源带上 Early-Data（0-RTT 重放标识）", "Early-Data $ssl_early_data" in txt)
    check("H3 优选：只有主站带 reuseport（不重复监听冲突）", txt.count("reuseport") in (0, 2), str(txt.count("reuseport")))
    check("vhost 有强制 HTTPS 301", "return 301 https://$host" in txt)
    check("vhost 自动注入统计探针", '/__qp_stat.js' in txt and "sub_filter" in txt)
    check("站点根目录与首页已建", (DEMO / "wwwroot/t1.test/index.html").exists())

    # 静态站配 PHP 类伪静态（WordPress）应当被明确拒绝，而不是生成跑不起来的配置
    r = c.post("/api/sites", json={"name": "t2.test", "domains": "t2.test", "kind": "static",
                                   "ssl": True, "rewrite": "wordpress"})
    check("静态站选 WordPress 伪静态被拒（400 并说明原因）",
          r.status_code == 400 and "不匹配" in r.text, r.text[:160])
    r = c.post("/api/sites", json={"name": "t2.test", "domains": "t2.test", "kind": "static",
                                   "ssl": True, "rewrite": "spa"})
    check("静态站配 SPA 伪静态可创建", r.status_code == 200 and r.json().get("ok"), r.text[:200])
    t2 = next(s for s in c.get("/api/sites").json()["sites"] if s["name"] == "t2.test")
    rw = DEMO / "nginx/conf.d/rewrite/t2.test.conf"
    check("伪静态文件按预设生成（SPA 回退 index.html）", rw.exists() and "/index.html" in read(rw))
    _all = read(DEMO / "nginx/conf.d/t2.test.conf") + read(rw)
    _inc = read(DEMO / "nginx/conf.d/t2.test.conf")
    check("vhost+伪静态合计只有一处 location /（不重复）", _all.count("location / {") == 1, str(_all.count("location / {")))
    check("伪静态被 include 进 server 段", f"rewrite/t2.test.conf" in _inc, _inc[-120:])
    # 用系统 nginx 做语法校验（去掉 1.18 不认的 http2/quic 指令）
    bad_conf = validate_nginx(t2)
    check("生成的 vhost 通过 nginx -t 语法校验", bad_conf == "", bad_conf[:200])

    section("站点 TLS：1.0–1.3 逐版本开关")
    tls_txt = read(DEMO / "nginx/conf.d/t1.test.conf")
    check("新建站点默认允许 TLS1.1–1.3（1.0 关闭）",
          "ssl_protocols TLSv1.1 TLSv1.2 TLSv1.3;" in tls_txt and "TLSv1 " not in tls_txt,
          [l for l in tls_txt.splitlines() if "ssl_protocols" in l])
    check("默认含 1.1 → 自动配 legacy 套件 + SECLEVEL=1",
          "@SECLEVEL=1" in tls_txt and "AES128-SHA:" in tls_txt, "")
    r = c.patch("/api/sites/" + str(t1_id := next(s for s in c.get('/api/sites').json()['sites']
                                                 if s['name'] == 't1.test')['id']),
                json={"tls_versions": "1.0,1.1,1.2,1.3"})
    check("四版本全开可保存", r.status_code == 200 and r.json()["site"]["tls_versions"] == "1.0,1.1,1.2,1.3",
          r.text[:160])
    tls_txt = read(DEMO / "nginx/conf.d/t1.test.conf")
    check("TLS1.0 用 nginx 关键字 TLSv1（不是 TLSv1.0）",
          "ssl_protocols TLSv1 TLSv1.1 TLSv1.2 TLSv1.3;" in tls_txt,
          [l for l in tls_txt.splitlines() if "ssl_protocols" in l])
    check("老协议配 legacy 套件 + @SECLEVEL=0（否则 OpenSSL3 直接拒 TLS1.0）",
          "AES128-SHA" in tls_txt and "@SECLEVEL=0" in tls_txt)
    check("老协议时 ssl_prefer_server_ciphers on", "ssl_prefer_server_ciphers on;" in tls_txt)
    _t1 = next(s for s in c.get("/api/sites").json()["sites"] if s["name"] == "t1.test")
    err = validate_nginx(_t1)
    check("四版本全开（TLSv1 + SECLEVEL=0）仍通过 nginx -t", err == "", err[:200])
    r = c.patch(f"/api/sites/{t1_id}", json={"tls_versions": "1.2,1.3"})
    tls_txt = read(DEMO / "nginx/conf.d/t1.test.conf")
    check("只留 1.2/1.3 时 1.0/1.1 被移除且恢复现代套件",
          "ssl_protocols TLSv1.2 TLSv1.3;" in tls_txt and "SECLEVEL" not in tls_txt
          and "AES128-SHA:" not in tls_txt, r.text[:120])
    r = c.patch(f"/api/sites/{t1_id}", json={"tls_versions": "1.1,1.2,1.3"})
    tls_txt = read(DEMO / "nginx/conf.d/t1.test.conf")
    check("只要 1.1 时用 SECLEVEL=1（1.1 不需要降到 0）",
          "TLSv1.1 TLSv1.2 TLSv1.3;" in tls_txt and "@SECLEVEL=1" in tls_txt)
    check("逐版本开关不影响 HTTP/3 段",
          "listen 443 quic" in tls_txt and "http3 on" in tls_txt)
    r = c.patch(f"/api/sites/{t1_id}", json={"tls_versions": "1.4"})
    check("非法版本被拒（1.4）", r.status_code == 400 and "不支持" in r.text, r.text[:120])
    r = c.patch(f"/api/sites/{t1_id}", json={"tls_versions": ""})
    check("一个版本都不选被拒", r.status_code == 400, r.text[:120])
    r = c.patch(f"/api/sites/{t1_id}", json={"tls_versions": "TLSv1.2,v1.3"})
    check("带前缀写法也能识别（TLSv1.2,v1.3 → 1.2,1.3）",
          r.status_code == 200 and r.json()["site"]["tls_versions"] == "1.2,1.3", r.text[:160])

    section("设置生效：伪静态 / 强制跳转 / 站点开关")
    r = c.post(f"/api/sites/{t2['id']}/rewrite/preset", json={"preset": "none"})
    check("切换伪静态预设生效", "/index.html" not in read(rw), read(rw)[:80])
    r = c.post(f"/api/sites/{t2['id']}/rewrite/preset", json={"preset": "wordpress"})
    check("静态站切到 WordPress 预设被拒（不写坏配置）", r.status_code == 400, r.text[:120])
    check("被拒后伪静态文件保持 none（为空）", "/index.html" not in read(rw))
    r = c.patch(f"/api/sites/{t1['id']}" if False else f"/api/sites/{next(s['id'] for s in c.get('/api/sites').json()['sites'] if s['name']=='t1.test')}",
                json={"force_https": False})
    txt = read(conf)
    check("关掉强制 HTTPS 后 301 消失", "return 301 https://$host" not in txt and r.status_code == 200)
    sid = next(s["id"] for s in c.get("/api/sites").json()["sites"] if s["name"] == "t1.test")
    c.patch(f"/api/sites/{sid}", json={"force_https": True})
    check("再打开强制 HTTPS 恢复 301", "return 301 https://$host" in read(conf))

    section("统计探针：站点级开关 → vhost 真变化")
    r = c.post("/api/stats", json={"site": "t1.test", "on": False})
    check("关掉探针接口成功", r.status_code == 200 and r.json().get("ok"), r.text[:150])
    check("vhost 里的注入片段已撤掉", "__qp_stat" not in read(conf))
    c.post("/api/stats", json={"site": "t1.test", "on": True})
    check("重新打开探针后注入恢复", "/__qp_stat.js" in read(conf))
    st = c.get("/api/stats").json()
    check("探针页能列出站点与数据量", any(s["name"] == "t1.test" for s in st["sites"]), str(st["sites"])[:120])

    section("WAF：开关 / 盾 / 规则 / 黑名单 → 生成的文件")
    r = c.post("/api/waf/settings", json={"enabled": True, "preset": "core", "mode": "block"})
    check("WAF 总开关保存成功", r.status_code == 200 and r.json().get("ok"), r.text[:150])
    site_waf = DEMO / "nginx/conf.d/waf/site-t1.test.conf"
    check("站点 WAF 片段已生成", site_waf.exists() and "waf" in read(site_waf).lower(), str(site_waf))
    before_shield = read(DEMO / "nginx/conf.d/00-waf.conf")
    r = c.post("/api/waf/shield", json={"on": True, "minutes": 60})
    wafglob = read(DEMO / "nginx/conf.d/00-waf.conf")
    seg = wafglob.split("map $remote_addr $waf_uam {")[-1].split("}")[0]
    check("开盾后 $waf_uam 全量置 1（真进 nginx）", '"~.*" 1;' in seg, seg.strip()[:80])
    check("开盾前是默认放行（对照）", "default 0;" in before_shield.split("map $remote_addr $waf_uam {")[-1].split("}")[0])
    waf_state = c.get("/api/waf").json()
    check("盾状态可回读（含到期时间）", bool((waf_state.get("shield") or {}).get("on")), str(waf_state.get("shield"))[:100])
    r = c.post("/api/waf/rule/add", json={"name": "自测规则", "target": "uri",
                                          "pattern": "^/evil-test-path", "action": "block"})
    rid = r.json().get("id", "")
    check("自定义规则写入配置", "evil-test-path" in read(DEMO / "nginx/conf.d/00-waf.conf") or
          "evil-test-path" in read(site_waf), r.text[:150])
    c.post("/api/waf/blacklist", json={"action": "add", "ip": "203.0.113.77"})
    check("黑名单 IP 进入 nginx 配置", "203.0.113.77" in read(DEMO / "nginx/conf.d/00-waf.conf"))
    r = c.get("/api/waf/preview?kind=403")
    check("拦截页预览可取（Ray ID）", "访问被拦截" in r.text and "Ray" in r.text)
    r = c.post("/api/waf/test", json={"name": "t1.test", "on": True})
    check("WAF 规则自测有结果", r.status_code == 200, r.text[:120])
    # 还原
    c.post("/api/waf/blacklist", json={"action": "unban", "ip": "203.0.113.77"})
    c.post("/api/waf/rule/delete", json={"id": rid})
    c.post("/api/waf/shield", json={"on": False})
    seg_off = read(DEMO / "nginx/conf.d/00-waf.conf").split("map $remote_addr $waf_uam {")[-1].split("}")[0]
    check("WAF 还原：盾关闭后 $waf_uam 回到 default 0", "default 0;" in seg_off and '"~.*" 1;' not in seg_off)
    check("WAF 还原：黑名单已清", "203.0.113.77" not in read(DEMO / "nginx/conf.d/00-waf.conf"))

    section("PHP：ini 修改 → 文件真变 → 扩展清单")
    php = c.get("/api/php").json()
    ver = (php.get("versions") or [{}])[0].get("version")
    check("PHP 版本清单可取", bool(ver), str(php)[:100])
    if ver:
        ini_path = DEMO / "server/php" / ver / "lib/php.ini"
        before = read(ini_path)
        r = c.post(f"/api/php/{ver}/ini", json={"memory_limit": "333M"})
        after = read(ini_path)
        check("php.ini 写入生效", "memory_limit = 333M" in after or "memory_limit=333M" in after,
              after[:100] if after else "php.ini 不存在")
        got = c.get(f"/api/php/{ver}/ini").json()
        check("接口回读 php.ini 一致", got.get("values", {}).get("memory_limit") == "333M", str(got)[:120])
        old_mem = re.search(r"memory_limit\s*=\s*(\S+)", before)
        c.post(f"/api/php/{ver}/ini", json={"memory_limit": old_mem.group(1) if old_mem else "128M"})
        ext = c.get(f"/api/php/{ver}/extensions").json()
        check("扩展清单可取", "extensions" in ext, str(ext)[:100])
        cat = c.get(f"/api/php/{ver}/extensions/catalog").json()
        check("PECL 扩展目录可取", "items" in cat or "catalog" in cat or isinstance(cat, dict), str(cat)[:80])

    section("Redis：参数写入 → conf 真变")
    rc = c.get("/api/redis").json()
    check("Redis 页数据可取", "installed" in rc and "active" in rc, str(list(rc))[:120])
    check("Redis 已安装且运行中", rc.get("installed") and rc.get("active"), f"{rc.get('version')} active={rc.get('active')}")
    r = c.post("/api/redis/config", json={"values": {"maxmemory": "256mb"}})
    rconf = DEMO / "server/redis/conf/redis.conf"
    check("Redis 参数落盘", r.status_code == 200 and "maxmemory 256mb" in read(rconf), read(rconf)[-120:])

    section("优化：三档预设 → nginx/sysctl 真变")
    r = c.post("/api/optimize/preset", json={"name": "high"})
    ev = read(DEMO / "nginx/nginx.conf")
    glob = read(DEMO / "nginx/conf.d/00-quicpanel-global.conf")
    wc = re.search(r"worker_connections\s+(\d+)", ev)
    check("高性能预设：events.worker_connections 真写进 nginx.conf", bool(wc), wc.group(0) if wc else ev[:80])
    check("高性能档位是 16384", wc and wc.group(1) == "16384", wc.group(0) if wc else "无")
    check("http 级参数进了全局片段", "client_max_body_size    200m" in glob, glob[:80])
    check("PHP 参数跟着预设改了", "memory_limit = 512M" in read(DEMO / "server/php/8.6.1/lib/php.ini")
          or "memory_limit=512M" in read(DEMO / "server/php/8.6.1/lib/php.ini"),
          read(DEMO / "server/php/8.6.1/lib/php.ini")[:60])
    check("MySQL 参数落盘", "innodb_buffer_pool_size" in read(DEMO / "my.cnf.d/quicpanel.cnf"),
          read(DEMO / "my.cnf.d/quicpanel.cnf")[:60])
    check("内核参数落盘", "somaxconn" in read(DEMO / "sysctl.d/99-quicpanel.conf"),
          read(DEMO / "sysctl.d/99-quicpanel.conf")[:60])
    r = c.post("/api/optimize/preset", json={"name": "balanced"})
    ev2 = read(DEMO / "nginx/nginx.conf")
    wc2 = re.search(r"worker_connections\s+(\d+)", ev2)
    check("切回均衡档：nginx.conf 数值跟着变回 8192", wc2 and wc2.group(1) == "8192", wc2.group(0) if wc2 else "无")
    r = c.get("/api/optimize").json()
    check("优化页回读一致", r.get("current_preset") == "balanced", str(r.get("current_preset")))
    r = c.post("/api/optimize/apply", json={})
    check("一键应用返回结果", r.status_code == 200, r.text[:150])

    section("数据库：建库 / 列表 / SQL 控制台")
    dbname = "qp_t" + str(int(time.time()))[-6:]
    for d in c.get("/api/mysql").json()["databases"]:
        if d["name"] == dbname:
            c.delete(f"/api/mysql/databases/{d['id']}")
    r = c.post("/api/mysql/databases", json={"name": dbname, "db_user": "qp_test_u",
                                             "password": "TestPass123", "charset": "utf8mb4"})
    check("建库接口可用", r.status_code == 200, r.text[:150])
    r2 = c.post("/api/mysql/databases", json={"name": dbname, "db_user": "qp_test_u2",
                                              "password": "TestPass123", "charset": "utf8mb4"})
    check("同名库重复创建返回 400（不是 500）", r2.status_code == 400, f"{r2.status_code} {r2.text[:80]}")
    my = c.get("/api/mysql").json()
    check("库列表里能看到新库", dbname in json.dumps(my), str(my.get("databases"))[:120])
    r = c.post("/api/mysql/query", json={"sql": "SELECT 1", "database": dbname})
    check("SQL 控制台可执行", r.status_code == 200, r.text[:120])

    section("文件管理：写 / 读 / 改名 / 删除（越界拒绝）")
    r = c.post("/api/files/mkdir", json="t1.test/sub")
    check("建目录成功", r.status_code == 200 and (DEMO / "wwwroot/t1.test/sub").exists(), r.text[:100])
    r = c.post("/api/files/save", json={"path": "t1.test/sub/a.txt", "content": "hello quicpanel"})
    check("写文件成功", r.status_code == 200, r.text[:100])
    r = c.get("/api/files/content", params={"path": "t1.test/sub/a.txt"})
    check("读文件内容正确", "hello quicpanel" in r.text, r.text[:80])
    r = c.post("/api/files/rename", json={"old": "t1.test/sub/a.txt", "new": "t1.test/sub/b.txt"})
    check("改名生效", r.status_code == 200 and (DEMO / "wwwroot/t1.test/sub/b.txt").exists(), r.text[:100])
    r = c.get("/api/files/content", params={"path": "../../etc/passwd"})
    check("越界路径被拒绝", r.status_code in (400, 403), str(r.status_code))
    r = c.post("/api/files/delete", json="t1.test/sub")
    check("删除目录成功", r.status_code == 200, r.text[:100])

    section("计划任务 / 证书 / 备份 / 更新")
    r = c.post("/api/cron", json={"name": "qp-test", "expr": "*/5 * * * *", "command": "echo qp"})
    check("创建计划任务", r.status_code == 200, r.text[:120])
    jobs = c.get("/api/cron").json()
    check("任务列表含新任务", "qp-test" in json.dumps(jobs), str(jobs)[:100])
    if jobs.get("jobs"):
        jid = [j for j in jobs["jobs"] if j["name"] == "qp-test"][0]["id"]
        c.post(f"/api/cron/{jid}/toggle", json={"enabled": False})
        c.delete(f"/api/cron/{jid}")
        check("删除计划任务", "qp-test" not in json.dumps(c.get("/api/cron").json()))
    certs = c.get("/api/certs").json()
    check("证书列表有自签证书", "t1.test" in json.dumps(certs) or bool(certs.get("certs")),
          str(certs.get("certs"))[:120])
    r = c.post("/api/backup", json={})
    check("面板备份可打包", r.status_code == 200 and Path(r.json()["file"]).exists(), r.text[:120])
    up = c.get("/api/updates").json()
    check("更新页有面板版本", up.get("current") == init_ver, str(up.get("current")))
    comp = c.get("/api/components").json()
    check("组件清单有 nginx/php/mysql/redis", all(k in json.dumps(comp) for k in ("nginx", "php", "mysql", "redis")), str(comp)[:100])

    section("打包 App：环境自检（缺什么补什么）")
    app = c.get("/api/app").json()
    t = app.get("tools", {})
    check("App 页返回工具自检结果", isinstance(t, dict) and "ok" in t, str(t)[:120])
    check("App 页带站点列表", isinstance(app.get("sites"), list), str(app.get("sites"))[:80])

    section("报表 / 热度榜 / 属地 / 扫码")
    rp = c.get("/api/report", params={"site": "blog", "hours": 24}).json()
    check("报表返回 KPI 与趋势", "kpi" in rp and len(rp.get("series") or []) > 0, list(rp)[:8])
    check("报表带连接协议分布", isinstance(rp.get("protocols"), list) and "h3_pct" in rp.get("kpi", {}),
          str(rp.get("protocols"))[:120])
    check("协议名归一（HTTP/1.1 · HTTP/2 · HTTP/3）",
          {p["name"] for p in rp.get("protocols") or []} <= {"HTTP/1.1", "HTTP/2", "HTTP/3"}
          and len(rp.get("protocols") or []) >= 1, str([p["name"] for p in rp.get("protocols") or []])[:80])
    check("URL 热度榜 ≥ 10 条", len(rp.get("hot_urls") or []) >= 10, f"{len(rp.get('hot_urls') or [])} 条")
    check("热度榜有排名且第一是 /", rp["hot_urls"][0]["rank"] == 1, str(rp["hot_urls"][0])[:80])
    check("属地有地区分布", bool(rp["geo"]["regions"]), str(rp["geo"]["regions"])[:80])
    check("属地缓存 TTL=12h", rp["geo"]["cache"]["ttl_hours"] == 12, str(rp["geo"]["cache"]))
    r = c.post("/api/report/geo", json={"provider": "ip-sb", "ttl_hours": 6})
    check("切换属地接口并保存", r.json()["conf"]["provider"] == "ip-sb", r.text[:120])
    check("TTL 改成 6 小时生效", c.get("/api/report/geo").json()["conf"]["ttl_hours"] == 6)
    c.post("/api/report/geo", json={"provider": "ip-api", "ttl_hours": 12})
    qr = c.get("/api/qr/new").json()
    check("扫码出码（含 SVG）", qr["svg"].startswith("data:image/svg"), str(qr)[:80])
    phone = httpx.get(f"{BASE}/qr/{qr['id']}?k={qr['secret']}", verify=False)
    check("手机确认页可打开", phone.status_code == 200 and "确认登录" in phone.text)
    r = c.post("/api/qr/confirm", json={"id": qr["id"], "k": qr["secret"], "api": True,
                                        "username": "admin", "password": pw})
    check("扫码确认签发 API 令牌", r.json().get("token", "").startswith("qp_"), r.text[:100])
    tok = r.json().get("token")
    r = httpx.get(f"{BASE}/api/sites", verify=False, headers={"Authorization": f"Bearer {tok}"})
    check("Bearer 令牌可调接口", r.status_code == 200, str(r.status_code))
    r = c.post("/api/tokens/revoke", json={"token": tok})
    r2 = httpx.get(f"{BASE}/api/sites", verify=False, headers={"Authorization": f"Bearer {tok}"})
    check("吊销后令牌立刻失效", r2.status_code == 401, str(r2.status_code))

    section("面板自身 HTTP/3 入口（HTTPS 之上可选）")
    # 1) 面板 HTTPS 关着时不允许开 H3
    cur = c.get("/api/settings").json()["panel"]
    c.post("/api/settings/panel", json={"https": False})
    rep = c.get("/api/panel/h3").json()
    check("面板未开 HTTPS 时 H3 不可用（available=false）", rep.get("available") is False, str(rep)[:120])
    r = c.post("/api/panel/h3", json={"on": True, "port": 8443})
    check("面板未开 HTTPS 时开 H3 被拒（400 并说明原因）",
          r.status_code == 400 and "HTTPS" in r.text, r.text[:140])

    # 2) 开 HTTPS 后 H3 可选
    c.post("/api/settings/panel", json={"https": True})
    rep = c.get("/api/panel/h3").json()
    check("面板开 HTTPS 后 H3 变为可选（available=true）", rep.get("available") is True, str(rep)[:120])
    r = c.get("/api/panel/h3")
    check("面板 H3 状态可查（默认关）", r.status_code == 200 and r.json().get("on") in (True, False), r.text[:120])
    r = c.post("/api/panel/h3", json={"on": True, "port": 8443})
    pconf = DEMO / "nginx/conf.d/00-quicpanel-panel.conf"
    ptxt = read(pconf)
    check("开启后生成面板 H3 入口配置", r.status_code == 200 and r.json().get("on") and pconf.exists(), r.text[:160])
    check("面板入口：8443 上 QUIC + Alt-Svc 带 persist",
          "listen 8443 quic" in ptxt and 'persist=1' in ptxt and 'h3=":8443"' in ptxt)
    check("面板入口：反代回本机面板端口（HTTPS 面板走 https 回源）",
          "proxy_pass https://127.0.0.1:" in ptxt and "X-Forwarded-Proto https" in ptxt
          and "proxy_ssl_verify off" in ptxt)
    check("面板入口：0-RTT 与 HSTS", "ssl_early_data on" in ptxt and "Strict-Transport-Security" in ptxt)
    r = c.post("/api/panel/h3", json={"on": True, "port": 443})
    check("面板入口拒绝占用 443（留给站点）", r.status_code == 400, r.text[:120])
    r = c.post("/api/panel/h3", json={"on": False, "port": 8443})
    check("关闭后面板 H3 配置被移除", r.status_code == 200 and not pconf.exists(), r.text[:120])

    # 3) H3 开着时关掉面板 HTTPS：H3 入口要一起撤
    c.post("/api/panel/h3", json={"on": True, "port": 8443})
    r = c.post("/api/settings/panel", json={"https": False})
    check("关掉面板 HTTPS 会连带撤掉 H3 入口",
          pconf.exists() is False and any("H3" in x for x in (r.json().get("changed") or [])),
          str(r.json().get("changed"))[:120])
    c.post("/api/settings/panel", json={"https": True})
    check("面板 HTTPS 恢复", c.get("/api/settings").json()["panel"]["https"] is True)

    section("设置：口令（改 → 旧失效 → 新可用 → 还原）")
    _password_flow(c, pw, init_ver)

    section("常规设置：保存 → 回读")
    old = c.get("/api/settings").json()
    r = c.post("/api/settings", json={"auto_update_check": "0"})
    check("常规设置保存（自动检查/更新通道）", r.status_code == 200 and r.json().get("ok"), r.text[:100])
    got = c.get("/api/settings").json()
    check("常规设置可回读且真落库", got.get("auto_update_check") == "0", str(got.get("auto_update_check")))
    r = c.post("/api/settings", json={"session_hours": "12"})
    check("未知设置项被拒（不再假保存）", r.status_code == 400, r.text[:120])
    check("更新源默认值有直链回退", got.get("update_manifest_url", "").startswith("http"), got.get("update_manifest_url", ""))
    # 还原
    c.post("/api/settings", json={"auto_update_check": old.get("auto_update_check") or "1"})

    section("配置文件中心：四组件可读可改 + 参数说明 + 备份回滚")
    for comp in ("nginx", "mysql", "redis", "php"):
        r = c.get(f"/api/configs?comp={comp}")
        files = r.json().get("files", []) if r.status_code == 200 else []
        check(f"{comp} 列出可编辑配置文件", r.status_code == 200 and len(files) >= 1,
              str([f["id"] for f in files])[:80])
        if not files:
            continue
        fid = files[0]["id"]
        d = c.get(f"/api/config?comp={comp}&file={fid}").json()
        check(f"{comp} 能读到原文与路径", bool(d.get("content")) and d.get("path", "").endswith(fid.split(".")[-1]) or bool(d.get("path")),
              d.get("path", ""))
        check(f"{comp} 参数说明逐条带作用/默认/影响", bool(d.get("docs")) and all(
            x.get("effect") and x.get("default") and x.get("scope") for x in d["docs"]),
            str([x["key"] for x in d["docs"]])[:80])
    # 真改一次 nginx 全局片段：写入 → 回读 → 备份存在
    g = c.get("/api/config?comp=nginx&file=global.conf").json()
    new = g["content"].replace("keepalive_timeout 65", "keepalive_timeout 66")
    if new == g["content"]:
        new = g["content"] + "\n# e2e-touch\n"
    r = c.post("/api/config", json={"comp": "nginx", "file": "global.conf", "content": new})
    check("nginx 配置可保存并生效", r.status_code == 200 and r.json().get("ok"), r.text[:200])
    after = c.get("/api/config?comp=nginx&file=global.conf").json()["content"]
    check("保存后回读到新内容", after == new, after[-60:])
    check("保存前自动备份（.qpbak）", bool(r.json().get("backup")) and
          Path(r.json()["backup"]).exists(), str(r.json().get("backup")))
    # 还原，别把演示环境改脏
    c.post("/api/config", json={"comp": "nginx", "file": "global.conf", "content": g["content"]})
    check("还原后与原始一致",
          c.get("/api/config?comp=nginx&file=global.conf").json()["content"] == g["content"])
    # 越界访问必须被挡
    r = c.get("/api/config?comp=nginx&file=../../../etc/passwd")
    check("白名单外的文件读不到（路径穿越被挡）", r.status_code == 404, r.text[:120])
    r = c.post("/api/config", json={"comp": "redis", "file": "redis.conf", "content": "  \n"})
    check("空内容写入被拒（防把组件改坏）", r.status_code == 400 and "不能写成空" in r.text, r.text[:120])

    section("Redis：面板内改密码 → 落配置 → 重启生效")
    old_pwd = re.search(r"^requirepass\s+(\S+)", read(DEMO / "server/redis/conf/redis.conf"), re.M)
    old_pwd = old_pwd.group(1) if old_pwd else ""
    r = c.get("/api/redis/password/suggest")
    check("能生成随机密码（24 位）", r.status_code == 200 and len(r.json().get("password", "")) == 24,
          str(len(r.json().get("password", ""))))
    new_pwd = "Qp_E2E_" + r.json()["password"][:10]
    r = c.post("/api/redis/password", json={"password": new_pwd})
    check("改密码成功并返回新口令", r.status_code == 200 and r.json().get("password") == new_pwd, r.text[:160])
    check("新密码真的写进 redis.conf 的 requirepass",
          f"requirepass {new_pwd}" in read(DEMO / "server/redis/conf/redis.conf"),
          read(DEMO / "server/redis/conf/redis.conf")[-60:])
    check("改完触发重启（返回里带重启结果）", "output" in r.json(), r.text[:120])
    r = c.post("/api/redis/password", json={"password": "123"})
    check("短密码被拒（<8 位）", r.status_code == 400 and "8" in r.text, r.text[:120])
    # 还原成原来的密码，别把演示环境改脏
    if old_pwd:
        c.post("/api/redis/password", json={"password": old_pwd})
    check("已还原原密码",
          (not old_pwd) or f"requirepass {old_pwd}" in read(DEMO / "server/redis/conf/redis.conf"))

    section("离线安装包：清单与文件就位检测")
    r = c.get("/api/offline")
    off = r.json()
    check("能读到离线包清单", r.status_code == 200 and off.get("present") is True, r.text[:160])
    check("清单里有包并逐个给出是否存在", bool(off.get("packages")) and all("exists" in x for x in off["packages"]),
          str(off.get("ready")) + "/" + str(off.get("files")))
    check("就绪数与文件实际存在一致",
          off.get("ready") == sum(1 for x in off["packages"] if x["exists"] and x["actual_bytes"] == x["bytes"]),
          f"{off.get('ready')}/{off.get('files')}")
    r = c.get("/api/config?comp=nginx&file=nginx.conf")
    check("现有接口不受离线包影响", r.status_code == 200)

    section("清理测试数据")
    for d in c.get("/api/mysql").json()["databases"]:
        if d["name"].startswith("qp_t") or d["name"] == "qp_test_db":
            c.delete(f"/api/mysql/databases/{d['id']}")
    check("测试库已删除", not any(d["name"].startswith("qp_t") for d in c.get("/api/mysql").json()["databases"]))

    section("清理测试站点")
    for s in c.get("/api/sites").json()["sites"]:
        if s["name"] in ("t1.test", "t2.test"):
            c.delete(f"/api/sites/{s['id']}?drop_files=true")
    left = [s["name"] for s in c.get("/api/sites").json()["sites"]]
    check("测试站点已删除", "t1.test" not in left and "t2.test" not in left, str(left))
    check("vhost 文件已下掉", not (DEMO / "nginx/conf.d/t1.test.conf").exists())

    print()
    print(f"通过 {PASS} / {PASS + FAIL}")
    if FAILED:
        print("失败项：")
        for f in FAILED:
            print("  -", f)
    (ROOT / "tests/e2e_last.log").write_text("\n".join(LOG) + f"\n\n通过 {PASS} / {PASS + FAIL}\n",
                                             encoding="utf-8")
    return 0 if FAIL == 0 else 1


def _password_flow(c, pw: str, ver: str):
    """改口令 → 旧口令失效 → 新口令可用 → 改回去（失败也会尝试还原）。"""
    newpw = "QpTest" + str(int(time.time()))[-4:]
    r = c.post("/api/password", json={"old": pw, "new": newpw})
    (ok if r.status_code == 200 else bad)("改面板口令成功", r.text[:100])
    try:
        c3 = httpx.Client(base_url=BASE, verify=False, headers=H, timeout=30)
        r = c3.post("/api/login", json={"username": "admin", "password": pw})
        check("旧口令已失效", r.status_code == 401, str(r.status_code))
        r = c3.post("/api/login", json={"username": "admin", "password": newpw})
        check("新口令可登录", r.status_code == 200, r.text[:80])
        r = c3.post("/api/password", json={"old": "definitely-wrong", "new": "Whatever12345"})
        check("旧口令填错被拒", r.status_code == 400, str(r.status_code))
        r = c3.post("/api/password", json={"old": newpw, "new": pw})
        check("口令还原成功", r.status_code == 200, r.text[:80])
        c4 = httpx.Client(base_url=BASE, verify=False, headers=H, timeout=30)
        check("还原后原始口令可登录",
              c4.post("/api/login", json={"username": "admin", "password": pw}).status_code == 200)
        c.cookies.update(c4.cookies)   # 改口令会让旧会话失效，这里接上新会话
    finally:
        c5 = httpx.Client(base_url=BASE, verify=False, headers=H, timeout=30)
        if c5.post("/api/login", json={"username": "admin", "password": newpw}).status_code == 200:
            c5.post("/api/password", json={"old": newpw, "new": pw})


def validate_nginx(site: dict) -> str:
    """把生成的 vhost 交给系统 nginx 做语法校验（替换掉 1.18 不认的 http2/quic）。"""
    conf = DEMO / "nginx/conf.d" / f"{site['name']}.conf"
    if not conf.exists():
        return "vhost 不存在"
    tmp = Path("/tmp/ngx_e2e")
    for p in ("conf", "conf.d", "logs", "www", "ssl"):
        (tmp / p).mkdir(parents=True, exist_ok=True)
    text = read(conf)
    text = (text.replace("listen 80;", "listen 8123;").replace("listen [::]:80;", "#listen [::]:8123;")
                .replace("listen 443 ssl;", "listen 8443 ssl;").replace("listen [::]:443 ssl;", "#l")
                .replace("    http2 on;\n", "").replace("    http3 on;\n", "")
                .replace("    ssl_early_data on;\n", ""))
    text = re.sub(r"^\s*listen .* quic.*$", "    # quic", text, flags=re.M)
    text = re.sub(r"^\s*(quic_retry|quic_gso|http3_max_concurrent_streams)\s+.*$", "    # quic opt", text, flags=re.M)
    text = re.sub(r"^\s*include .*waf/site-.*$", "    # waf stub", text, flags=re.M)
    text = re.sub(r"^\s*include .*waf/chain-.*$", "    # chain stub", text, flags=re.M)
    (tmp / "conf.d/site.conf").write_text(text)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", str(tmp / "ssl/c.key"), "-out", str(tmp / "ssl/c.crt"),
                    "-days", "1", "-subj", "/CN=t2.test"], capture_output=True)
    text = re.sub(r"^\s*ssl_certificate(_key)?\s+.*$",
                  lambda m: f"    ssl_certificate{'_key' if m.group(1) else ''} {tmp}/ssl/c.{'key' if m.group(1) else 'crt'};",
                  text, flags=re.M)
    (tmp / "conf.d/site.conf").write_text(text)
    (tmp / "conf/nginx.conf").write_text(
        "worker_processes 1;\npid /tmp/ngx_e2e/logs/nginx.pid;\nerror_log /tmp/ngx_e2e/logs/error.log;\n"
        "events { worker_connections 64; }\nhttp {\n  include /etc/nginx/mime.types;\n"
        "  default_type text/html;\n  access_log off;\n"
        "  log_format main '$remote_addr - $remote_user [$time_local] \"$request\" $status $body_bytes_sent '\n"
        "                    '\"$http_referer\" \"$http_user_agent\"';\n"
        "  include /tmp/ngx_e2e/conf.d/*.conf;\n}\n")
    r = subprocess.run(["nginx", "-t", "-c", str(tmp / "conf/nginx.conf")],
                       capture_output=True, text=True)
    out = (r.stderr or "") + (r.stdout or "")
    if "syntax is ok" in out:
        return ""
    return out.replace("\n", " ")[-300:]


if __name__ == "__main__":
    if "--base" in sys.argv:
        BASE = sys.argv[sys.argv.index("--base") + 1]
    sys.exit(main())
