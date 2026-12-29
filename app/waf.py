"""WAF：nginx 原生规则防火墙（不依赖第三方模块）+ 类 Cloudflare 的拦截页与「盾」。

三层结构
--------
1. http 层 ``conf.d/00-waf.conf``：规则 map（URI / 参数 / UA / 方法，值 1=拦截 2=挑战）、
   白名单、黑名单、限速区、``log_format waf``；
2. server 层 ``conf.d/waf/site-<站点>.conf``：判定链 ``ban -> block -> challenge -> shield``、
   站点的 ``error_page`` 指向自建的 403 / 429 / 验证页；
3. 页面层 ``conf.d/waf/pages/*.html``：SSI 模板，把 IP、Ray ID、时间、命中维度填进去，
   长得像 Cloudflare 的那种拦截页，但完全是自己的域名和品牌。

「盾」= 类 Cloudflare 的 Under Attack Mode：临时把限速调到最紧，并让所有首次访问（非静态资源）
先过一次 JS 验证，验证通过发 30 分钟通行 cookie；面板里可选 1/6/24 小时后自动关。

「智能」体现在两处
----------------
* 规则分级：明显的攻击直接 403，模糊的可疑行为先给验证页（少误杀真人）；
* 自动封禁：后台线程按日志统计，同一 IP 在窗口期内被拦超过阈值就进黑名单（带到期时间）。
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
from pathlib import Path

from . import core, store
from .core import NGINX_CONF, WWWLOGS, sh, write_file

WAF_DIR = NGINX_CONF / "conf.d" / "waf"
PAGES_DIR = WAF_DIR / "pages"
HTTP_CONF = NGINX_CONF / "conf.d" / "00-waf.conf"

# ---------------------------------------------------------------- 规则库
# target：uri / args / ua / method（all = uri + args）
# action：block = 直接 403；challenge = 先给验证页（真人一秒就过）
# 正则一律大小写不敏感，不要写锚点 $、不要用双引号，别碰 nginx 的变量语法。
RULES: list[dict] = [
    # ---------------- 通用：注入 / 穿越 / 命令执行 / 探测
    {"id": "sqli_union", "group": "core", "name": "SQL 注入：union select",
     "target": "all", "pattern": r"union(\s|\+|%20)+(all(\s|\+|%20)+)?select",
     "action": "block", "on": True},
    {"id": "sqli_select", "group": "core", "name": "SQL 注入：select ... from（易误判）",
     "target": "args", "pattern": r"select.+from", "action": "challenge", "on": False},
    {"id": "sqli_sleep", "group": "core", "name": "SQL 盲注：sleep / benchmark",
     "target": "all", "pattern": r"(sleep|benchmark|pg_sleep)\(\s*\d", "action": "block", "on": True},
    {"id": "sqli_outfile", "group": "core", "name": "SQL 写文件：into outfile",
     "target": "all", "pattern": r"into(\s|\+|%20)+(out|dump)file", "action": "block", "on": True},
    {"id": "sqli_schema", "group": "core", "name": "SQL 探库：information_schema",
     "target": "all", "pattern": r"information_schema", "action": "block", "on": True},
    {"id": "xss_script", "group": "core", "name": "XSS：script 标签",
     "target": "all", "pattern": r"(<|%3c)script", "action": "challenge", "on": True},
    {"id": "xss_event", "group": "core", "name": "XSS：onerror / onload 事件",
     "target": "all", "pattern": r"on(error|load|mouseover|click|focus)\s*=",
     "action": "challenge", "on": True},
    {"id": "xss_js", "group": "core", "name": "XSS：javascript: 伪协议",
     "target": "all", "pattern": r"javascript:|vbscript:", "action": "challenge", "on": True},
    {"id": "xss_iframe", "group": "core", "name": "XSS：iframe 注入",
     "target": "all", "pattern": r"(<|%3c)iframe", "action": "challenge", "on": True},
    {"id": "traversal", "group": "core", "name": "路径穿越：../",
     "target": "uri", "pattern": r"\.\./|%2e%2e/|%252e%252e", "action": "block", "on": True},
    {"id": "cmd_exec", "group": "core", "name": "命令注入：管道执行",
     "target": "all", "pattern": r"(;|\||`)\s*(wget|curl|nc|bash|sh|python|perl)\s",
     "action": "block", "on": True},
    {"id": "php_code", "group": "core", "name": "PHP 代码注入：eval / system",
     "target": "all",
     "pattern": r"(base64_decode|eval|assert|system|passthru|shell_exec)\s*\(",
     "action": "block", "on": True},
    {"id": "sensitive", "group": "core", "name": "敏感文件：.git / .env / .svn",
     "target": "uri",
     "pattern": r"/\.(git|svn|hg|env|aws)/|/\.env|\.DS_Store|composer\.(json|lock)",
     "action": "block", "on": True},
    {"id": "backup_probe", "group": "core", "name": "备份文件探测：.sql / .bak / .swp",
     "target": "uri", "pattern": r"\.(sql|bak|old|swp|tar\.gz)", "action": "challenge", "on": False},
    {"id": "scanner_ua", "group": "core", "name": "扫描器 UA：sqlmap / nikto / nuclei",
     "target": "ua",
     "pattern": r"sqlmap|nikto|nmap|masscan|acunetix|nuclei|gobuster|dirbuster|wpscan|zgrab|censys",
     "action": "block", "on": True},
    {"id": "empty_ua", "group": "core", "name": "空 UA：脚本直连（易误判）",
     "target": "ua", "pattern": r"^-$", "action": "challenge", "on": False},
    {"id": "bad_method", "group": "core", "name": "危险方法：TRACE / TRACK",
     "target": "method", "pattern": r"^(TRACE|TRACK|DEBUG)", "action": "block", "on": True},

    # ---------------- WordPress 专属
    {"id": "wp_uploads_php", "group": "wp", "name": "上传目录禁止执行 PHP（挂马重灾区）",
     "target": "uri", "pattern": r"^/wp-content/uploads/.*\.(php|phtml|phar)",
     "action": "block", "on": True},
    {"id": "wp_config", "group": "wp", "name": "直接访问 wp-config.php",
     "target": "uri", "pattern": r"^/wp-config\.php", "action": "block", "on": True},
    {"id": "wp_debug_log", "group": "wp", "name": "debug.log 泄露",
     "target": "uri", "pattern": r"^/wp-content/debug\.log", "action": "block", "on": True},
    {"id": "wp_author_enum", "group": "wp", "name": "用户枚举：?author=N",
     "target": "args", "pattern": r"(^|&)author=\d+", "action": "challenge", "on": True},
    {"id": "wp_rest_users", "group": "wp", "name": "REST 枚举：/wp/v2/users",
     "target": "uri", "pattern": r"^/wp-json/wp/v2/users", "action": "challenge", "on": True},
    {"id": "wp_rest_route", "group": "wp", "name": "REST 枚举：rest_route=/wp/v2/users",
     "target": "args", "pattern": r"rest_route=/wp/v2/users", "action": "challenge", "on": True},
    {"id": "wp_xmlrpc", "group": "wp", "name": "xmlrpc.php 爆破入口",
     "target": "uri", "pattern": r"^/xmlrpc\.php", "action": "block", "on": False},
    {"id": "wp_readme", "group": "wp", "name": "readme.html / license.txt 版本泄露",
     "target": "uri", "pattern": r"^/(readme|license)\.(html|txt)", "action": "challenge", "on": False},
    {"id": "wp_install", "group": "wp", "name": "install.php 重装探测",
     "target": "uri", "pattern": r"^/wp-admin/install\.php", "action": "challenge", "on": False},
    {"id": "wp_backup", "group": "wp", "name": "wp-content 备份包探测",
     "target": "uri", "pattern": r"^/wp-content/.*\.(sql|zip|tar|gz)",
     "action": "challenge", "on": False},
    {"id": "wp_theme_editor", "group": "wp", "name": "后台主题/插件编辑器（可关）",
     "target": "uri", "pattern": r"^/wp-admin/(theme|plugin)-editor\.php",
     "action": "challenge", "on": False},
]

# 限速档位（r/m 表示每分钟；nginx 1.17+ 支持）
RATE = {
    "core": {"all": ("60r/s", 120), "login": ("20r/m", 5), "xmlrpc": ("5r/m", 2), "cron": ("30r/m", 10)},
    "wp": {"all": ("60r/s", 120), "login": ("12r/m", 4), "xmlrpc": ("5r/m", 2), "cron": ("30r/m", 10)},
    "strict": {"all": ("30r/s", 60), "login": ("6r/m", 2), "xmlrpc": ("2r/m", 1), "cron": ("10r/m", 3)},
    # 盾（Under Attack）
    "shield": {"all": ("5r/s", 10), "login": ("4r/m", 1), "xmlrpc": ("1r/m", 1), "cron": ("6r/m", 2)},
}

PRESETS = {
    "core": {"title": "通用", "desc": "注入 / 穿越 / 探测 / 扫描器，任何站点都能开"},
    "wp": {"title": "WordPress", "desc": "通用规则 + WP 专属（登录限速、xmlrpc、上传目录禁 PHP、用户枚举）"},
    "strict": {"title": "严格", "desc": "全规则 + 更紧的限速，适合被刷过的站"},
}

DEFAULTS = {
    "enabled": True,
    "preset": "wp",
    "mode": "block",          # block / log
    "sites": {},              # {slug: {"on": true, "wp": true}}
    "rules_off": [],          # 被明确关掉的规则 id
    "rules_on": [],           # 被明确打开（覆盖目录默认 off）的规则 id
    "custom": [],             # 自定义规则
    "whitelist": {"ips": [], "urls": []},
    "shield": {"on": False, "until": 0},        # 盾：类 Cloudflare Under Attack
    "autoban": {"on": True, "threshold": 20, "window_min": 10, "ban_min": 30},
    "blacklist": [],          # [{"ip":..., "until": ts, "hits": n, "reason": "..."}]
}


# ---------------------------------------------------------------- 状态读写
async def load() -> dict:
    raw = await store.get_setting("waf")
    cfg = json.loads(raw) if raw else {}
    out = json.loads(json.dumps(DEFAULTS))
    out.update({k: v for k, v in cfg.items() if k in DEFAULTS})
    out["whitelist"] = {**DEFAULTS["whitelist"], **(cfg.get("whitelist") or {})}
    out["shield"] = {**DEFAULTS["shield"], **(cfg.get("shield") or {})}
    out["autoban"] = {**DEFAULTS["autoban"], **(cfg.get("autoban") or {})}
    return out


async def save(cfg: dict) -> None:
    await store.set_setting("waf", json.dumps(cfg, ensure_ascii=False))


def shield_active(cfg: dict) -> bool:
    """盾是否还在生效；到期就当成关。"""
    sh_ = cfg.get("shield") or {}
    if not sh_.get("on"):
        return False
    until = int(sh_.get("until") or 0)
    return until == 0 or until > time.time()


async def rules(cfg: dict | None = None) -> list[dict]:
    """规则最终状态：显式开 > 显式关 > 目录默认；严格预设默认全开。"""
    cfg = cfg or await load()
    off = set(cfg.get("rules_off") or [])
    on = set(cfg.get("rules_on") or [])
    strict = (cfg.get("preset") or "wp") == "strict"

    def state(r: dict) -> bool:
        if r["id"] in on:
            return True
        if r["id"] in off:
            return False
        return True if strict else bool(r.get("on"))

    items = [{**r, "on": state(r)} for r in RULES]
    items += [{**c, "on": (c["id"] not in off), "custom": True} for c in (cfg.get("custom") or [])]
    return items


def _active(cfg: dict, site: dict, items: list[dict]) -> list[dict]:
    preset = cfg.get("preset") or "wp"
    wp_mode = bool((cfg.get("sites") or {}).get(slug(site["name"]), {}).get("wp"))
    if preset in ("wp", "strict"):
        wp_mode = True
    return [r for r in items if r.get("on") and (r.get("group") != "wp" or wp_mode)]


def slug(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9._-]+", "-", name.strip()).strip("-").lower()
    return s or "site"


def site_conf(site: dict) -> Path:
    return WAF_DIR / f"site-{slug(site['name'])}.conf"


def fpm_conf(site: dict) -> Path:
    return WAF_DIR / f"fpm-{slug(site['name'])}.conf"


def chain_conf(site: dict) -> Path:
    return WAF_DIR / f"chain-{slug(site['name'])}.conf"


def include_path(site: dict) -> str:
    return str(site_conf(site))


def _sock(site: dict) -> str:
    ver = site.get("php_version") or "8.6"
    return f"/run/php/qp-{slug(site['name'])}-{ver}.sock"


# ---------------------------------------------------------------- 生成：http 层
def _map_block(name: str, var: str, items: list[dict], target: str) -> str:
    """一条 map 装一个目标维度的全部正则；值 1=拦截，2=挑战（拦截优先）。

    注意 var 用 ``$uri`` / ``$args`` 而不是 ``$request_uri``：error_page 内部跳转时
    ``$request_uri`` 仍是用户原始地址，规则会再次命中所生成的拦截页，页面就出不来。
    """
    groups: dict[int, list[tuple[str, str]]] = {1: [], 2: []}
    for r in items:
        if r["target"] == target or (target in ("uri", "args") and r["target"] == "all"):
            val = 1 if (r.get("action") or "block") == "block" else 2
            groups[val].append((r["id"], r["pattern"]))
    lines = []
    for val in (1, 2):
        for rid, p in groups[val]:
            lines.append(f'    "~*{p}"  {val};   # {rid}')
    body = "\n".join(lines)
    if not body:
        return f"map ${var} ${name} {{\n    default 0;\n}}\n"
    return f"map ${var} ${name} {{\n    default 0;\n{body}\n}}\n"


def render_http(cfg: dict, sites: list[dict], items: list[dict]) -> str:
    active_sites = [s for s in sites if (cfg.get("sites") or {}).get(slug(s["name"]), {}).get("on")]
    allrules: list[dict] = []
    for s in active_sites:
        for r in _active(cfg, s, items):
            if r not in allrules:
                allrules.append(r)

    shield = shield_active(cfg)
    bans = [b for b in (cfg.get("blacklist") or []) if int(b.get("until") or 0) > time.time()]

    head = [
        "# ============================================================",
        "# QuicPanel WAF（http 层）：规则 map + 白/黑名单 + 限速区 + 日志格式",
        f"# 生成时间 {time.strftime('%Y-%m-%d %H:%M:%S')}  预设 {cfg.get('preset')}  "
        f"模式 {cfg.get('mode')}  盾 {'开' if shield else '关'}",
        f"# 生效站点 {len(active_sites)} 个，规则 {len(allrules)} 条，黑名单 {len(bans)} 个 IP",
        "# ============================================================",
    ]
    if not cfg.get("enabled") or not active_sites:
        return "\n".join(head + ["# WAF 未启用，下面全空：不产生任何拦截和限速", ""])

    uri = [r for r in allrules if r["target"] in ("uri", "all")]
    args = [r for r in allrules if r["target"] in ("args", "all")]
    ua = [r for r in allrules if r["target"] == "ua"]
    meth = [r for r in allrules if r["target"] == "method"]

    parts = ["\n".join(head), ""]
    parts.append(_map_block("waf_uri", "uri", uri, "uri"))
    parts.append(_map_block("waf_args", "args", args, "args"))
    parts.append(_map_block("waf_ua", "http_user_agent", ua, "ua"))
    parts.append(_map_block("waf_meth", "request_method", meth, "method"))
    parts.append("""# 四个维度拼成一串：1=拦截类命中，2=只命中挑战类，0=干净
map "$waf_uri$waf_args$waf_ua$waf_meth" $waf_class {
    "~1" 1;
    "~2" 2;
    default 0;
}

# 内部页面豁免：0=正常请求，1=正在渲染我们自己的拦截/验证页
# （error_page 内部跳转会再次经过这些 if，不豁免就会自己拦自己，页面出不来）
map $uri $waf_int {
    "~^/__qp_waf/" 1;
    default 0;
}
""")

    ips = [x for x in (cfg.get("whitelist") or {}).get("ips", []) if x.strip()]
    urls = [x for x in (cfg.get("whitelist") or {}).get("urls", []) if x.strip()]
    ip_body = "\n".join(f'    "{x.strip()}" 1;' for x in ips) or "    # 无"
    url_body = "\n".join(f'    "~*{x.strip()}" 1;' for x in urls) or "    # 无"
    ban_body = "\n".join(f'    "{b["ip"]}" 1;' for b in bans) or "    # 无"
    ban_note = "\n".join(
        f'    # {b["ip"]} 到期 {time.strftime("%m-%d %H:%M", time.localtime(int(b["until"])))}'
        for b in bans)
    uam_line = '    "~.*" 1;' if shield else "    default 0;"
    parts.append(f"""# 白名单：IP 精确/前缀写在左边，URL 用正则前缀
map $remote_addr $waf_wl_ip {{
    default 0;
{ip_body}
}}
map $request_uri $waf_wl_url {{
    default 0;
{url_body}
}}

# 自动封禁的黑名单（面板按日志统计后写入，到期自动消失）
map $remote_addr $waf_ban {{
    default 0;
{ban_body}
}}
{ban_note}

# 通行 cookie（验证页 JS 写入，30 分钟有效；只放行「挑战类」，硬拦截规则照样拦）
map $cookie_qp_clear $waf_clear {{
    "~^qp1-" 1;
    default 0;
}}

# 判定：拦截类命中且不在白名单 -> 硬拦；只命中挑战类 -> 验证页（有 cookie 就放行）
# 末尾的 $waf_int 是内部页面豁免位（"1000" 才拦；渲染自身页面时是 "1001"，不匹配）
map "$waf_class$waf_wl_ip$waf_wl_url$waf_int" $waf_block {{
    "1000" 1;
    default 0;
}}
map "$waf_class$waf_wl_ip$waf_wl_url$waf_int$waf_clear" $waf_chal {{
    "20000" 1;
    default 0;
}}
map "$waf_ban$waf_wl_ip$waf_int" $waf_block_ban {{
    "100" 1;
    default 0;
}}

# 盾：首次访问（非静态资源）先验证
map $remote_addr $waf_uam {{
{uam_line}
}}
map $uri $waf_asset {{
    "~*\\.(css|js|mjs|png|jpe?g|gif|webp|avif|svg|ico|woff2?|ttf|otf|mp4|webm|map)" 1;
    default 0;
}}
map "$waf_uam$waf_clear$waf_wl_ip$waf_wl_url$waf_asset$waf_int" $waf_uam_chal {{
    "100000" 1;
    default 0;
}}

# 记录：被拦 / 被限速 / 被挑战，都进 WAF 日志
map "$waf_block$waf_block_ban$waf_chal$waf_uam_chal$status" $waf_logged {{
    "~^1" 1;
    "~(403|429|511)" 1;
    default 0;
}}

log_format waf '$remote_addr - [$time_local] "$request" $status '
               'block=$waf_block ban=$waf_block_ban chal=$waf_chal uam=$waf_uam_chal '
               'class=$waf_class ref="$http_referer" agent="$http_user_agent"';
""")

    rate = RATE["shield"] if shield else RATE.get(cfg.get("preset") or "wp", RATE["wp"])
    parts.append(f"""# 限速区（登录 / xmlrpc / cron 分档，普通请求一档）
limit_req_zone $binary_remote_addr zone=qp_waf_all:16m rate={rate['all'][0]};
limit_req_zone $binary_remote_addr zone=qp_waf_login:16m rate={rate['login'][0]};
limit_req_zone $binary_remote_addr zone=qp_waf_xmlrpc:16m rate={rate['xmlrpc'][0]};
limit_req_zone $binary_remote_addr zone=qp_waf_cron:16m rate={rate['cron'][0]};
limit_req_status 429;
limit_req_log_level warn;
""")
    return "\n".join(parts)


# ---------------------------------------------------------------- 生成：server 层
def render_site(site: dict, cfg: dict, items: list[dict]) -> str:
    slug_ = slug(site["name"])
    conf = (cfg.get("sites") or {}).get(slug_) or {}
    if not cfg.get("enabled") or not conf.get("on"):
        return (f"# WAF · {site['name']} · 未启用\n"
                f"# 站点想单独开启：面板 → WAF → 站点开关\n")

    preset = cfg.get("preset") or "wp"
    wp_mode = preset in ("wp", "strict") or bool(conf.get("wp"))
    mode = cfg.get("mode") or "block"
    shield = shield_active(cfg)
    rate = RATE["shield"] if shield else RATE.get(preset, RATE["wp"])
    act = items

    lines = [
        "# ============================================================",
        f"# WAF · {site['name']} · 预设 {preset} · 模式 {mode} · 盾 {'开' if shield else '关'}",
        f"# 生成时间 {time.strftime('%Y-%m-%d %H:%M:%S')}（改规则请回面板，手改会被覆盖）",
        "# ============================================================",
        f"limit_req zone=qp_waf_all burst={rate['all'][1]} nodelay;",
        "# 自建拦截 / 验证页（SSI 模板，带 IP / Ray ID / 时间）",
        "error_page 403 /__qp_waf/403.html;",
        "error_page 429 /__qp_waf/429.html;",
        "error_page 511 /__qp_waf/challenge.html;",
        "location ^~ /__qp_waf/ {",
        "    internal;",
        f"    alias {PAGES_DIR}/;",
        "    ssi on;",
        "    charset utf-8;",
        '    add_header Cache-Control "no-store" always;',
        "}",
        "",
        "# 判定链（黑名单 -> 硬拦 -> 验证页 -> 盾）在每个 location 内 include 同一份链，",
        f"# 链文件：{chain_conf(site)}",
        f"access_log {WWWLOGS / ('waf-' + slug_ + '.log')} waf if=$waf_logged;",
    ]

    if wp_mode:
        fpm = fpm_conf(site)
        chain = chain_conf(site)
        lines += [
            "",
            "# ---- WordPress 专属 ----",
            "# 后台登录限速：正常人不会 1 分钟试 6 次以上",
            "location = /wp-login.php {",
            f"    include {chain};",
            f"    limit_req zone=qp_waf_login burst={rate['login'][1]} nodelay;",
            f"    include {fpm};",
            "}",
            "# wp-cron 被外部高频触发（常见刷接口手段）",
            "location = /wp-cron.php {",
            f"    include {chain};",
            f"    limit_req zone=qp_waf_cron burst={rate['cron'][1]} nodelay;",
            f"    include {fpm};",
            "}",
        ]
        xml_on = any(r["id"] == "wp_xmlrpc" and r.get("on") for r in act)
        if xml_on and mode == "block":
            lines += ["# xmlrpc 直接拒（WP 的爆破老入口，绝大多数站用不到）",
                      "location = /xmlrpc.php { return 403; }"]
        else:
            lines += ["location = /xmlrpc.php {",
                      f"    include {chain};",
                      f"    limit_req zone=qp_waf_xmlrpc burst={rate['xmlrpc'][1]} nodelay;",
                      f"    include {fpm};",
                      "}"]
        lines += [
            "# 上传目录里的 PHP 一律不执行（挂马最常见落点）",
            "location ~* ^/wp-content/uploads/.*\\.(?:php|phtml|phar)$ { deny all; }",
            "# wp-config 不允许直接访问",
            "location = /wp-config.php { deny all; }",
        ]
    return "\n".join(lines) + "\n"


def render_chain(site: dict, cfg: dict) -> str:
    """判定链：被 include 进每个 location。

    为什么必须放 location 里：server 层的 ``if`` 触发 ``return 403`` 时，nginx 不会
    去渲染 ``error_page``（实测 1.18 / 1.31 都如此），拦截页就出不来；location 里则正常。
    """
    slug_ = slug(site["name"])
    conf = (cfg.get("sites") or {}).get(slug_) or {}
    if not cfg.get("enabled") or not conf.get("on"):
        return f"# WAF · {site['name']} · 未启用（判定链为空）\n"
    mode = cfg.get("mode") or "block"
    if mode != "block":
        return f"# WAF · {site['name']} · 只记录模式（不拦不挑战，仅写日志）\n"
    return f"""# WAF 判定链 · {site['name']}
if ($waf_block_ban) {{ return 403; }}
if ($waf_block)     {{ return 403; }}
if ($waf_chal)      {{ return 511; }}
if ($waf_uam_chal)  {{ return 511; }}
"""


def render_fpm(site: dict) -> str:
    return f"""# WAF 专用 PHP 处理片段 · {site['name']}（与站点主配置同参数）
fastcgi_pass unix:{_sock(site)};
fastcgi_index index.php;
include fastcgi_params;
fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;
fastcgi_param HTTPS           $https if_not_empty;
fastcgi_read_timeout 300s;
fastcgi_buffer_size 128k;
fastcgi_buffers 8 128k;
"""


# ---------------------------------------------------------------- 拦截页（SSI 模板）
PAGE_CSS = """
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:radial-gradient(1200px 600px at 50% -10%,#1b3a34 0%,#0d1214 55%,#080b0c 100%);
color:#e8eef0;font:15px/1.7 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
padding:24px}
.card{width:100%;max-width:640px;background:rgba(20,27,29,.86);border:1px solid rgba(53,224,161,.18);
border-radius:18px;padding:34px 34px 26px;box-shadow:0 24px 60px rgba(0,0,0,.45)}
.mark{width:46px;height:46px;border-radius:12px;display:flex;align-items:center;justify-content:center;
background:linear-gradient(135deg,#35e0a1,#1f9d76);color:#06231a;font-weight:800;font-size:22px;margin-bottom:18px}
h1{font-size:23px;margin:0 0 6px;letter-spacing:.2px}
.sub{color:#8fa0a4;font-size:13.5px;margin:0 0 22px}
.reason{background:rgba(53,224,161,.06);border-left:3px solid #35e0a1;border-radius:8px;
padding:12px 14px;margin:0 0 20px;font-size:13.5px;color:#cfe6dd}
dl{display:grid;grid-template-columns:110px 1fr;gap:8px 14px;margin:0 0 20px;font-size:13px}
dt{color:#8fa0a4}
dd{margin:0;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:#dfe9ea;word-break:break-all}
.tip{color:#8fa0a4;font-size:12.5px;border-top:1px solid rgba(255,255,255,.07);padding-top:14px}
.tip b{color:#b9c8ca;font-weight:600}
a{color:#35e0a1;text-decoration:none}
.bar{height:3px;border-radius:3px;background:rgba(255,255,255,.06);overflow:hidden;margin:22px 0 0}
.bar i{display:block;height:100%;width:40%;background:linear-gradient(90deg,transparent,#35e0a1,transparent);
animation:run 1.15s linear infinite}
@keyframes run{from{transform:translateX(-60%)}to{transform:translateX(220%)}}
.spin{width:44px;height:44px;border-radius:50%;border:3px solid rgba(53,224,161,.16);
border-top-color:#35e0a1;animation:sp .9s linear infinite;margin:0 0 20px}
@keyframes sp{to{transform:rotate(360deg)}}
"""

PAGE_HEAD = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>{title}</title><style>{css}</style></head><body>
<div class="card">
"""

PAGE_TAIL = """
<div class="tip">
  <b>为什么看到这个页面</b>：本站部署了 QuicPanel WAF，会对请求做安全检查。
  正常浏览一般不会触发；如果你是被误拦，稍等几分钟再试，或联系站长说明访问的页面。
</div>
</div></body></html>
"""


def _page_403() -> str:
    return (PAGE_HEAD.format(title="访问被拒绝 · 403", css=PAGE_CSS) + """
<div class="mark">Q</div>
<h1>访问被拦截</h1>
<p class="sub">你的请求命中了本站的安全防护规则，已被拒绝</p>
<div class="reason">命中的是 <b><!--# echo var="waf_class" default="1" --></b> 类规则（注入 / 越权 / 敏感路径等），
这类请求不会被放行，换个正常地址即可继续浏览。</div>
<dl>
  <dt>Ray ID</dt><dd><!--# echo var="request_id" default="-" --></dd>
  <dt>时间</dt><dd><!--# echo var="time_local" default="-" --></dd>
  <dt>你的 IP</dt><dd><!--# echo var="remote_addr" default="-" --></dd>
  <dt>访问域名</dt><dd><!--# echo var="host" default="-" --></dd>
  <dt>请求</dt><dd><!--# echo var="request" default="-" --></dd>
</dl>
""" + PAGE_TAIL)


def _page_429() -> str:
    return (PAGE_HEAD.format(title="请求过于频繁 · 429", css=PAGE_CSS) + """
<div class="mark">Q</div>
<h1>请求有点太频繁了</h1>
<p class="sub">你的来源 IP 在短时间内的请求数超过了本站允许的频率</p>
<div class="reason">这不是封禁，是限速。等 1-2 分钟再刷新就能恢复；
如果是脚本或采集程序，请降低并发或加上合理的间隔。</div>
<dl>
  <dt>Ray ID</dt><dd><!--# echo var="request_id" default="-" --></dd>
  <dt>时间</dt><dd><!--# echo var="time_local" default="-" --></dd>
  <dt>你的 IP</dt><dd><!--# echo var="remote_addr" default="-" --></dd>
  <dt>访问域名</dt><dd><!--# echo var="host" default="-" --></dd>
  <dt>请求</dt><dd><!--# echo var="request" default="-" --></dd>
</dl>
<div class="bar"><i></i></div>
""" + PAGE_TAIL)


def _page_challenge() -> str:
    return (PAGE_HEAD.format(title="正在进行安全验证", css=PAGE_CSS) + """
<div class="spin"></div>
<h1>正在进行安全验证</h1>
<p class="sub">本站正在检查你的浏览器，通过后会自动继续</p>
<div class="reason">这一步只在首次访问或站点开启「盾」时出现，通常 1 秒内完成，不需要你点任何按钮。</div>
<dl>
  <dt>Ray ID</dt><dd><!--# echo var="request_id" default="-" --></dd>
  <dt>时间</dt><dd><!--# echo var="time_local" default="-" --></dd>
  <dt>你的 IP</dt><dd><!--# echo var="remote_addr" default="-" --></dd>
  <dt>访问域名</dt><dd><!--# echo var="host" default="-" --></dd>
</dl>
<script>
(function () {
  // 30 分钟通行 cookie：写完后立刻重载原地址
  var token = 'qp1-' + Math.random().toString(36).slice(2) + Date.now().toString(36);
  document.cookie = 'qp_clear=' + token + '; path=/; max-age=1800; SameSite=Lax';
  setTimeout(function () { location.reload(); }, 900);
})();
</script>
""" + PAGE_TAIL)


def write_pages() -> None:
    PAGES_DIR.mkdir(parents=True, exist_ok=True)
    for name, html in (("403.html", _page_403()), ("429.html", _page_429()),
                       ("challenge.html", _page_challenge())):
        p = PAGES_DIR / name
        if not p.exists() or p.read_text() != html:
            write_file(p, html)


_ECHO = re.compile(r'<!--#\s*echo\s+var="([^"]+)"(?:\s+default="([^"]*)")?\s*-->')


def render_preview(kind: str = "403", ip: str = "203.0.113.45",
                   uri: str = "/?id=1+union+select+1,2,3") -> str:
    """把 SSI 占位符换成人能看的示例值，给面板里「预览拦截页」用（不进 nginx）。"""
    html = {"429": _page_429, "challenge": _page_challenge}.get(kind, _page_403)()
    sample = {
        "remote_addr": ip,
        "request_id": "qp" + format(abs(hash(ip + kind)) % 0xFFFFFFFFFFFF, "012x"),
        "time_local": time.strftime("%d/%b/%Y:%H:%M:%S +0800"),
        "host": "blog.example.com",
        "server_name": "blog.example.com",
        "request": f"GET {uri} HTTP/1.1",
        "waf_class": "1",
    }
    return _ECHO.sub(lambda m: sample.get(m.group(1), m.group(2) or "-"), html)


# ---------------------------------------------------------------- 生效
async def apply(cfg: dict | None = None, sites: list[dict] | None = None,
                reload: bool = True) -> dict:
    """重新生成 http 层 + 每个站点的 server 层，然后 nginx -t / reload。"""
    cfg = cfg or await load()
    # 不按 enabled 过滤：站点被停用时 vhost 里可能还留着 include，
    # 文件缺失会让 nginx -t 直接挂，所以每个站点的片段都始终存在（内容可为空注释）。
    sites = list(sites or [])
    items = await rules(cfg)

    WAF_DIR.mkdir(parents=True, exist_ok=True)
    write_pages()
    write_file(HTTP_CONF, render_http(cfg, sites, items))

    wanted: set[Path] = set()
    for s in sites:
        p = site_conf(s)
        text = render_site(s, cfg, items)
        if not p.exists() or p.read_text() != text:
            write_file(p, text)
        wanted.add(p)
        cp = chain_conf(s)
        ctext = render_chain(s, cfg)
        if not cp.exists() or cp.read_text() != ctext:
            write_file(cp, ctext)
        wanted.add(cp)
        fp = fpm_conf(s)
        ftext = render_fpm(s)
        if not fp.exists() or fp.read_text() != ftext:
            write_file(fp, ftext)

    for stale in list(WAF_DIR.glob("site-*.conf")) + list(WAF_DIR.glob("chain-*.conf")):
        if stale not in wanted:
            stale.unlink()

    if not reload:
        return {"ok": True, "rules": len([r for r in items if r.get("on")]), "sites": len(wanted)}
    test = sh(["nginx", "-t"], timeout=30)
    if not test.ok:
        # 配置炸了就整体退回禁用态（http 层 + 站点层都要清），别把站点拖死
        write_file(HTTP_CONF, "# WAF 生成失败，已临时关闭。错误见 nginx -t 输出\n")
        for p in list(WAF_DIR.glob("site-*.conf")) + list(WAF_DIR.glob("chain-*.conf")):
            write_file(p, f"# WAF 生成失败已临时关闭 · {p.stem}\n")
        return {"ok": False, "output": test.text[-1200:]}
    reloaded = sh(["systemctl", "reload", "nginx"], timeout=30)
    return {"ok": reloaded.ok, "output": (test.text + reloaded.text)[-800:],
            "rules": len([r for r in items if r.get("on")]),
            "sites": len(wanted)}


# ---------------------------------------------------------------- 日志
def log_path(site: str) -> Path:
    return WWWLOGS / f"waf-{slug(site)}.log"


_TS = re.compile(r"\[(\d{2}/\w{3}/\d{4}:\d{2}:\d{2}:\d{2} [+\-]\d{4})\]")


def _ts(line: str) -> float:
    m = _TS.search(line)
    if not m:
        return 0.0
    try:
        return dt.datetime.strptime(m.group(1), "%d/%b/%Y:%H:%M:%S %z").timestamp()
    except ValueError:
        return 0.0


def parse_log(site: str, lines: int = 100) -> list[dict]:
    raw = core.read_tail(log_path(site), lines)
    out = []
    pat = re.compile(r'^(\S+) - \[([^\]]+)\] "([^"]*)" (\d{3}) '
                     r'block=(\d) ban=(\d) chal=(\d) uam=(\d) class=(\d)')
    for line in raw.splitlines():
        m = pat.match(line)
        if not m:
            continue
        ip, ts, req, status, block, ban, chal, uam, cls = m.groups()
        kind = ("黑名单" if ban == "1" else
                "规则拦截" if block == "1" else
                "安全验证" if (chal == "1" or uam == "1") else
                "限速")
        out.append({"ip": ip, "time": ts, "request": req, "status": int(status),
                    "kind": kind, "class": int(cls), "ts": _ts(line)})
    return out[::-1]


def clear_log(site: str) -> dict:
    p = log_path(site)
    try:
        if p.exists():
            p.write_text("")
            return {"ok": True}
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "note": "还没有日志文件"}


# ---------------------------------------------------------------- 自动封禁
async def autoban(cfg: dict | None = None, sites: list[dict] | None = None) -> dict:
    """按日志统计：窗口期内同一 IP 被拦超过阈值 -> 进黑名单（带到期）。"""
    cfg = cfg or await load()
    ab = cfg.get("autoban") or {}
    now = time.time()

    live = [b for b in (cfg.get("blacklist") or []) if int(b.get("until") or 0) > now]
    if len(live) != len(cfg.get("blacklist") or []):
        cfg["blacklist"] = live          # 清掉过期的
        await save(cfg)

    if not ab.get("on"):
        return {"ok": True, "added": [], "banned": len(live)}

    sites = sites if sites is not None else await store.list_sites()
    wl_ips = [x.strip() for x in (cfg.get("whitelist") or {}).get("ips", []) if x.strip()]
    window = int(ab.get("window_min") or 10) * 60
    threshold = int(ab.get("threshold") or 20)
    ban_sec = int(ab.get("ban_min") or 30) * 60

    counter: dict[str, int] = {}
    for s in sites:
        for item in parse_log(s["name"], 2000):
            if now - (item["ts"] or now) > window:
                continue
            if item["status"] in (403, 429):
                counter[item["ip"]] = counter.get(item["ip"], 0) + 1

    have = {b["ip"] for b in live}
    added = []
    for ip, hits in counter.items():
        if hits < threshold or ip in have:
            continue
        if any(ip == w or (w.endswith(".") and ip.startswith(w)) for w in wl_ips):
            continue          # 白名单里的 IP 永远不封
        live.append({"ip": ip, "until": int(now + ban_sec), "hits": hits,
                     "reason": f"{window // 60} 分钟内被拦 {hits} 次"})
        added.append(ip)

    if added:
        cfg["blacklist"] = live
        await save(cfg)
        await apply(cfg, sites)
    return {"ok": True, "added": added, "banned": len(live)}


async def tick() -> None:
    """后台定时调用：盾到期自动关、清过期黑名单、跑一次自动封禁。"""
    cfg = await load()
    sh_ = cfg.get("shield") or {}
    if sh_.get("on") and int(sh_.get("until") or 0) and int(sh_["until"]) <= time.time():
        sh_["on"] = False
        cfg["shield"] = sh_
        await save(cfg)
        await apply(cfg, await store.list_sites())
    await autoban(cfg)


# ---------------------------------------------------------------- 规则自测
SAMPLES = [
    {"name": "SQL 注入", "target": "args", "value": "id=1 union select 1,2,3"},
    {"name": "XSS", "target": "args", "value": "q=<script>alert(1)</script>"},
    {"name": "路径穿越", "target": "uri", "value": "/download?file=../../etc/passwd"},
    {"name": "敏感文件", "target": "uri", "value": "/.env"},
    {"name": "扫描器 UA", "target": "ua", "value": "sqlmap/1.8 (http://sqlmap.org)"},
    {"name": "WP 上传挂马", "target": "uri", "value": "/wp-content/uploads/2026/12/x.php"},
    {"name": "WP 用户枚举", "target": "args", "value": "author=1"},
    {"name": "WP 配置泄露", "target": "uri", "value": "/wp-config.php.bak"},
]


def self_test(cfg: dict, site_wp: bool = True) -> list[dict]:
    """纯 Python 侧的正则自测：哪条样本会被哪条规则拦下 / 送验证页。"""
    items = []
    off = set(cfg.get("rules_off") or [])
    for r in RULES + (cfg.get("custom") or []):
        if r["id"] in off:
            continue
        if r.get("group") == "wp" and not site_wp:
            continue
        items.append(r)

    out = []
    for s in SAMPLES:
        hits, acts = [], set()
        for r in items:
            if r["target"] not in (s["target"], "all"):
                continue
            try:
                if re.search(r["pattern"], s["value"], re.I):
                    hits.append(r["name"])
                    acts.add(r.get("action") or "block")
            except re.error:
                continue
        action = "block" if "block" in acts else ("challenge" if hits else "")
        out.append({**s, "hits": hits, "action": action, "blocked": action == "block",
                    "challenged": action == "challenge"})
    return out
