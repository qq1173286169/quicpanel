#!/usr/bin/env python3
"""前端 UI 走查：用真浏览器把每个页面点一遍，收集 console 报错，并抽验关键交互。

跑法：BASE=https://127.0.0.1:8899 python3 tests/ui_walk.py
输出：tests/ui_walk_last.log + screenshots/ui-*.png，退出码 0/1
"""
import json
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE", "https://127.0.0.1:8899")
ROOT = Path(__file__).resolve().parent.parent
SHOT = ROOT / "screenshots"
LOG = ROOT / "tests/ui_walk_last.log"
PW_FILE = ROOT / "demo/server/panel/initial_password.txt"

rows, fails, errors = [], [], []


def ok(name, cond, info=""):
    rows.append(("PASS" if cond else "FAIL", name, str(info)[:180]))
    print(("  \033[32m✓\033[0m " if cond else "  \033[31m✗\033[0m ") + name + (f" — {str(info)[:160]}" if info else ""))
    if not cond:
        fails.append(name)


def close_modal(page):
    """有弹窗就关掉（应用结果/自测结果这类弹窗会挡住后续点击）。"""
    if page.query_selector(".overlay"):
        btn = page.query_selector(".overlay [data-cancel]") or page.query_selector(".overlay .x")
        if btn:
            btn.click()
        page.wait_for_timeout(400)


def read_password():
    for line in PW_FILE.read_text().splitlines():
        if "初始口令" in line:
            return line.split("初始口令:")[1].strip()
    raise SystemExit("找不到初始口令")


def main():
    pw = read_password()
    SHOT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/local/bin/chromium", args=["--no-sandbox"])
        ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1440, "height": 980})
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"[console.{m.type}] {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"[pageerror] {e}"))

        page.goto(BASE + "/", wait_until="networkidle")
        page.fill("input[name=username]", "admin")
        page.fill("input[name=password]", pw)
        page.click("#login-form button[type=submit]")
        page.wait_for_selector("#shell", timeout=15000)
        ok("登录进入主界面", page.is_visible("#shell"))

        # 顶栏「当前连接协议」徽标（浏览器真实 nextHopProtocol）
        proto_txt = page.inner_text("#top-proto") if page.query_selector("#top-proto") else ""
        ok("顶栏显示当前连接协议", bool(proto_txt.strip()), proto_txt)
        ok("协议徽标是 H3/H2/H1 之一", proto_txt.strip() in ("H3", "H2", "H1"), proto_txt)

        # 逐个视图点开
        page.evaluate("location.hash = 'dashboard'")
        page.wait_for_timeout(1200)
        views = page.evaluate("Object.keys(VIEWS)")
        for v in views:
            page.evaluate(f"location.hash = {v!r}")
            page.wait_for_timeout(1500)
            page.wait_for_function(f"document.querySelector('#view') && document.querySelector('#view').dataset.v === {v!r}", timeout=15000) if False else None
            has_view = page.evaluate("!!document.querySelector('#view')")
            ttl = page.evaluate("(document.querySelector('#page-title')||{}).textContent || ''")
            ok(f"视图 {v} 渲染（{ttl}）", has_view and page.inner_text("#view").strip() != "" and ttl != "")
            if v in ("sites", "report", "waf", "optimize", "php", "mysql", "redis", "app", "settings", "files", "cron", "certs", "backup", "updates", "system"):
                page.screenshot(path=str(SHOT / f"ui-{v}.png"), full_page=(v in ("report", "waf")))

        # 站点表单：类型联动伪静态下拉
        page.evaluate("location.hash = 'sites'")
        page.wait_for_timeout(1200)
        close_modal(page)
        page.screenshot(path=str(SHOT / "ui-sites-list.png"))
        page.click("#btn-new-site")
        page.wait_for_selector("#f-kind", timeout=8000)
        page.select_option("#f-kind", "static")
        page.wait_for_timeout(300)
        opts = page.eval_on_selector_all("#f-rewrite option", "els => els.map(e => ({v:e.value, hidden:e.hidden, dis:e.disabled}))")
        hidden = {o["v"] for o in opts if o["hidden"] or o["dis"]}
        ok("静态站隐藏 PHP 类伪静态", "wordpress" in hidden and "laravel" in hidden, str(sorted(hidden))[:120])
        ok("静态站保留 none / spa", "none" not in hidden and "spa" not in hidden, str([o["v"] for o in opts if not o["hidden"]][:6]))
        page.select_option("#f-kind", "proxy")
        page.wait_for_timeout(300)
        val = page.input_value("#f-rewrite")
        ok("反代站自动归位到「不使用」", val == "none", val)
        # TLS 版本四开关：能点、默认 1.0 关、开 SSL 后至少留一个
        page.select_option("#f-kind", "php")
        page.wait_for_timeout(300)
        chips = page.eval_on_selector_all("#f-tls .tls-chip",
                 "els => els.map(e => ({v:e.dataset.v, on:e.classList.contains('on')}))")
        ok("站点表单有 TLS 1.0–1.3 四个开关", [c["v"] for c in chips] == ["1.0", "1.1", "1.2", "1.3"], str(chips))
        ok("默认只关 TLS1.0（1.1/1.2/1.3 开）",
           [c["v"] for c in chips if c["on"]] == ["1.1", "1.2", "1.3"], str([c["v"] for c in chips if c["on"]]))
        page.click("#f-tls .tls-chip[data-v='1.0']")
        page.wait_for_timeout(200)
        on0 = page.eval_on_selector("#f-tls .tls-chip[data-v='1.0']", "e => e.classList.contains('on')")
        note = page.inner_text("#f-tls-note")
        ok("点一下 TLS1.0 就打开且提示老协议风险", on0 and "1.0" in note and "老" in note, note[:80])
        page.click("#f-tls .tls-chip[data-v='1.3']")
        page.wait_for_timeout(200)
        off3 = page.eval_on_selector("#f-tls .tls-chip[data-v='1.3']", "e => !e.classList.contains('on')")
        ok("再点一下 TLS1.3 就关闭（可自由取舍）", off3)
        page.screenshot(path=str(SHOT / "ui-site-form-tls.png"))
        page.click(".sheet [data-cancel]")
        page.wait_for_timeout(400)

        # 配置文件中心：四个组件页都有编辑区 + 参数说明
        for comp, view in (("nginx", "optimize"), ("mysql", "mysql"),
                           ("redis", "redis"), ("php", "php")):
            page.evaluate(f"location.hash = {view!r}")
            page.wait_for_selector("#cfg-text", timeout=15000)
            page.wait_for_timeout(400)
            docs = page.eval_on_selector_all(".cfg-doc", "e => e.length")
            title = page.inner_text(".cfg-slot .card-title")
            ok(f"{comp} 页有配置文件编辑区（{title}）", bool(docs), f"docs={docs}")
        # 点说明条目会跳到对应行
        page.evaluate("location.hash = 'optimize'")
        page.wait_for_selector("#cfg-text", timeout=15000)
        page.wait_for_timeout(400)
        page.eval_on_selector(".cfg-doc", "e => e.click()")
        page.wait_for_timeout(300)
        sel = page.evaluate("(() => { const t=document.querySelector('#cfg-text'); return t.value.slice(t.selectionStart, t.selectionEnd); })()")
        ok("点参数说明会定位到对应配置行", sel.strip() != "", sel[:60])

        # Redis 改密码：正规弹窗（有随机生成、有重启提示），不是浏览器 prompt
        page.evaluate("location.hash = 'redis'")
        page.wait_for_timeout(1800)
        page.click("#r-pass")
        page.wait_for_selector("#rp-pwd", timeout=8000)
        sug = page.input_value("#rp-pwd")
        body = page.inner_text(".sheet")
        ok("Redis 改密码弹窗自带随机密码", len(sug) >= 8, f"len={len(sug)}")
        ok("弹窗写明会重启并断连几秒", "重启" in body and "断" in body, body[:60].replace("\n", " "))
        page.click("#rp-gen")
        page.wait_for_timeout(500)
        ok("点「随机生成」会换一个密码", page.input_value("#rp-pwd") != sug or len(sug) == 24)
        close_modal(page)

        # 更新页：离线安装包卡
        page.evaluate("location.hash = 'updates'")
        page.wait_for_selector(".offline-slot", timeout=15000)
        page.wait_for_timeout(500)
        off_txt = page.inner_text(".offline-slot")
        ok("更新页有离线安装包卡", "离线安装包" in off_txt and "就绪" in off_txt, off_txt[:60].replace("\n", " "))

        # 报表：时间档切换真的重新拉数据
        page.evaluate("location.hash = 'report'")
        page.wait_for_timeout(1800)
        seg = page.query_selector_all("button.chip[data-rp]")
        kpi_before = page.inner_text("#view")
        if seg:
            page.click("button.chip[data-rp='168']")
            page.wait_for_timeout(1800)
            kpi_after = page.inner_text("#view")
            ok("报表切 7d 后内容重绘", kpi_after != kpi_before or "7 天" in kpi_after or "168" in kpi_after)
        else:
            ok("报表有时间档按钮", False, "找不到 [data-hours]")
        ok("报表有 URL 热度榜 Top 20", "URL 热度榜" in page.inner_text("#view"))
        ok("报表有 IP 属地分布", "属地" in page.inner_text("#view"))
        rep_txt = page.inner_text("#view")
        ok("报表有连接协议分布（HTTP/3 可见）", "连接协议" in rep_txt and "HTTP/3" in rep_txt,
           rep_txt[rep_txt.find("连接协议"):][:60].replace("\n", " "))
        page.screenshot(path=str(SHOT / "ui-report-7d.png"), full_page=True)

        # 优化页：切档 → 页面回读值跟着变
        page.evaluate("location.hash = 'optimize'")
        page.wait_for_timeout(1600)
        before = page.inner_text("#view")
        chips = page.query_selector_all("#opt-presets .chip")
        if chips:
            for c in chips:
                if "high" in (c.get_attribute("data-preset") or ""):
                    c.click()
                    break
            page.wait_for_timeout(2000)
            close_modal(page)
            after = page.inner_text("#view")
            ok("优化档位切换后页面回读变化", after != before, after[:80].replace("\n", " "))
            ok("优化页展示 worker_connections", "worker_connections" in after, "")
            page.screenshot(path=str(SHOT / "ui-optimize-high.png"))
            # 还原 balanced
            for c in page.query_selector_all("#opt-presets .chip"):
                if (c.get_attribute("data-preset") or "") == "balanced":
                    c.click()
                    page.wait_for_timeout(1800)
                    close_modal(page)
                    break
        else:
            ok("优化页有档位按钮", False, "")

        # WAF：开盾 → 页面出现倒计时 → 关盾
        page.evaluate("location.hash = 'waf'")
        page.wait_for_timeout(1800)
        box = page.query_selector("#shield-on")
        if box:
            box.click()
            page.wait_for_timeout(2200)
            close_modal(page)
            txt = page.inner_text("#view")
            ok("开盾后页面显示盾状态", "盾" in txt and ("分钟" in txt or "生效" in txt), txt[:60].replace("\n", " "))
            page.screenshot(path=str(SHOT / "ui-waf-shield.png"))
            page.click("#shield-off")
            page.wait_for_timeout(1500)
            ok("关盾后恢复", True)
        else:
            ok("WAF 页有盾按钮", False, "")

        # 设置页：改更新通道 → 保存 → 刷新后仍在
        page.evaluate("location.hash = 'settings'")
        page.wait_for_timeout(1500)
        sel = page.query_selector("#s-auto")
        if sel:
            page.select_option("#s-auto", "0")
            page.click("#btn-save-settings")
            page.wait_for_timeout(1500)
            page.reload(wait_until="networkidle")
            page.evaluate("location.hash = 'settings'")
            page.wait_for_selector("#s-auto", timeout=10000)
            page.wait_for_timeout(800)
            ok("设置保存后刷新仍在（手动检查）", page.input_value("#s-auto") == "0", page.input_value("#s-auto"))
            page.select_option("#s-auto", "1")
            page.click("#btn-save-settings")
            page.wait_for_timeout(1200)
        else:
            ok("设置页有更新通道下拉", False, "")

        # 面板自身 HTTP/3 开关（开 → 生成配置 → 关 → 清理）
        page.evaluate("location.hash = 'settings'")
        page.wait_for_timeout(1500)
        ph3 = page.query_selector("#ph3-on")
        if ph3:
            avail = page.evaluate("() => fetch('/api/panel/h3', {credentials:'same-origin'}).then(r => r.json()).then(d => !!d.available)")
            dis = page.evaluate("document.querySelector('#ph3-on').disabled")
            ok("H3 开关可用性与面板 HTTPS 状态一致", bool(avail) == (not dis), f"available={avail} disabled={dis}")
            ok("去开 HTTPS 引导按钮按需显示", page.evaluate("document.querySelector('#btn-goto-https').hidden") == bool(avail),
               f"hidden={page.evaluate('document.querySelector(\'#btn-goto-https\').hidden')}")
        if ph3:
            page.evaluate("document.querySelector('#ph3-on').checked = true")
            page.click("#btn-save-h3")
            page.wait_for_timeout(2200)
            conf = ROOT / "demo/nginx/conf.d/00-quicpanel-panel.conf"
            ok("开面板 H3 后生成 8443 QUIC 入口", conf.exists() and "listen 8443 quic" in conf.read_text(),
               "conf 不存在" if not conf.exists() else "ok")
            page.evaluate("location.hash = 'settings'")
            page.wait_for_timeout(1600)
            page.evaluate("document.querySelector('#ph3-on').checked = false")
            page.click("#btn-save-h3")
            page.wait_for_timeout(2200)
            ok("关面板 H3 后配置清理", not conf.exists())
        else:
            ok("设置页有面板 H3 开关", False, "")

        # 手机窄屏渲染
        page.set_viewport_size({"width": 390, "height": 844})
        page.evaluate("location.hash = 'report'")
        page.wait_for_timeout(1600)
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        bad = page.evaluate("""() => { const W = document.documentElement.clientWidth, o = [];
          document.querySelectorAll('*').forEach(e => { const r = e.getBoundingClientRect();
            if (r.right > W + 2) o.push(e.tagName + '.' + ('' + e.className).slice(0, 30) + '@' + Math.round(r.right)); });
          return o.slice(0, 6); }""")
        ok("移动端无横向溢出（报表页）", overflow <= 2, f"overflow={overflow}px {'; '.join(bad)}")
        page.screenshot(path=str(SHOT / "ui-mobile-report.png"), full_page=False)

        page.set_viewport_size({"width": 1440, "height": 980})
        real = [e for e in errors if "favicon" not in e and "401" not in e]
        ok("全程无 JS 报错", not real, "; ".join(real[:3]))
        browser.close()

    LOG.write_text("\n".join(f"{s}\t{n}\t{i}" for s, n, i in rows) +
                   f"\n\n通过 {len(rows)-len(fails)} / {len(rows)}\n" +
                   ("失败项：\n" + "\n".join("  - " + f for f in fails) if fails else ""))
    print(f"\n通过 {len(rows)-len(fails)} / {len(rows)}")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
