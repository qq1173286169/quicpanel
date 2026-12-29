"""配置文件中心：Nginx / MySQL / Redis / PHP 的主配置，面板里直接改。

设计要点：
1. 只开放白名单文件（主配置 + 面板生成的片段），不许读 /etc/shadow 之类；
2. 每条指令都带「作用 / 默认值 / 影响范围 / 改了会怎样」，前端按行标在编辑区旁边；
3. 写之前先备份 `.qpbak`，写完跑组件自己的语法校验，不过就回滚 + 不重载；
4. 重载只 reload，不 restart（除了 Redis 这种只能重启才吃配置的）。
"""
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

from . import core
from .core import NGINX_CONF, PHP_PREFIX, sh

MYSQL_CONF = core.BASE / "my.cnf.d" / "quicpanel.cnf"
REDIS_CONF = core.BASE / "server" / "redis" / "conf" / "redis.conf"
NGINX_MAIN = NGINX_CONF / "nginx.conf"
NGINX_GLOBAL = NGINX_CONF / "conf.d" / "00-quicpanel-global.conf"
NGINX_WAF = NGINX_CONF / "conf.d" / "00-waf.conf"

# ------------------------------------------------------------------ 文件清单
def _php_ini(version: str) -> Path:
    return PHP_PREFIX / version / "lib" / "php.ini"


def php_versions() -> list[str]:
    if not PHP_PREFIX.exists():
        return []
    out = []
    for p in sorted(PHP_PREFIX.iterdir()):
        if p.is_dir() and (_php_ini(p.name)).exists():
            out.append(p.name)
    return out


def files(comp: str, version: str | None = None) -> list[dict]:
    """某组件可编辑的文件清单（含「这个文件管什么」）。"""
    comp = (comp or "").lower()
    if comp == "nginx":
        return [
            {"id": "nginx.conf", "title": "主配置 nginx.conf",
             "path": str(NGINX_MAIN), "role": "全局：进程数、连接数、MIME、日志格式、include 关系。改错了整台服务器都起不来。"},
            {"id": "global.conf", "title": "全局调优 00-quicpanel-global.conf",
             "path": str(NGINX_GLOBAL), "role": "面板生成的 http 级调优片段：gzip、keepalive、client_max_body_size、限速区等。优先改这里，不动主配置。"},
            {"id": "waf.conf", "title": "WAF 全局 00-waf.conf",
             "path": str(NGINX_WAF), "role": "WAF 的全局开关与共享内存区（限速、人机校验）。平时在「WAF」页开盾，这里只在排查时手动动。"},
        ]
    if comp == "mysql":
        return [
            {"id": "quicpanel.cnf", "title": "MySQL 参数 quicpanel.cnf",
             "path": str(MYSQL_CONF), "role": "面板托管的参数文件，被 /etc/mysql/my.cnf 用 !includedir 引进去。缓冲池、连接数、慢查询、字符集都在这里。"},
        ]
    if comp == "redis":
        return [
            {"id": "redis.conf", "title": "Redis 主配置 redis.conf",
             "path": str(REDIS_CONF), "role": "内存上限与淘汰策略、持久化（RDB/AOF）、绑定地址、密码、超时。改完必须重启才生效。"},
        ]
    if comp == "php":
        vers = [version] if version else php_versions()
        return [{"id": v, "title": f"PHP {v} · php.ini", "path": str(_php_ini(v)),
                 "role": "该版本的运行时：内存上限、上传大小、执行时间、OPcache、错误显示、时区。只影响这个版本的 FPM 池。"}
                for v in vers]
    return []


# ------------------------------------------------------------------ 指令说明
# key = 指令名（nginx 用第一个词，ini 用 key）；value = 作用 / 默认 / 影响 / 建议
DOCS: dict[str, dict[str, dict]] = {
    "nginx": {
        "worker_processes": {
            "effect": "工作进程数，决定能用满几个 CPU 核。", "default": "1（面板生成 auto）",
            "scope": "整个 Nginx 实例；改完 reload 即生效。", "tip": "auto = 跟 CPU 核数一致，小机器别手动写死大数。"},
        "worker_connections": {
            "effect": "单个 worker 能同时处理的连接数，反向代理时一条客户端连接会占两条。", "default": "512（面板优化页设 8192）",
            "scope": "events 块；并发上限 ≈ worker_processes × worker_connections。", "tip": "调大要同步看 ulimit -n；报 too many open files 就是文件描述符不够。"},
        "keepalive_timeout": {
            "effect": "长连接空闲多久断开。", "default": "75s（面板设 65s）",
            "scope": "http / server 级；影响复用率与并发占用。", "tip": "静态站 30–65 就够，接口站别少于 15，不然 TLS 握手变多。"},
        "client_max_body_size": {
            "effect": "允许客户端上传的最大请求体。", "default": "1m",
            "scope": "http / server / location；超了直接 413。", "tip": "和 PHP 的 upload_max_filesize、post_max_size 一起调，否则上传还是失败。"},
        "sendfile": {
            "effect": "用内核 sendfile 零拷贝发静态文件，省内存拷贝。", "default": "off",
            "scope": "http / server / location。", "tip": "静态站开 on；sendfile on 时 tcp_nopush 也跟着开。"},
        "gzip": {
            "effect": "响应体压缩，省带宽、快首屏。", "default": "off",
            "scope": "http / server / location；只压文本类，图片视频别压。", "tip": "gzip_comp_level 4–5 是性价比区间，9 会明显吃 CPU。"},
        "ssl_protocols": {
            "effect": "允许哪些 TLS 版本握手。", "default": "TLSv1.2 TLSv1.3（站点按面板勾选生成）",
            "scope": "server；TLS1.0 在 nginx 里写作 TLSv1。", "tip": "HTTP/3 走 QUIC 固定 TLS1.3，这里的开关只影响 TCP 的 HTTPS。"},
        "http3": {
            "effect": "开启 HTTP/3（QUIC over UDP 443）。", "default": "on（站点勾了 H3 时）",
            "scope": "server；需要 listen 443 quic。", "tip": "UDP 443 被安全组/防火墙挡了就走不通，面板「系统」页能看 UDP 监听。"},
        "server_tokens": {
            "effect": "是否在响应头和错误页暴露 nginx 版本号。", "default": "on",
            "scope": "http / server / location。", "tip": "对外站点建议 off，少给扫描器一个指纹。"},
        "access_log": {
            "effect": "访问日志路径与格式（面板的监控报表、IP 统计、H3 占比全从这里读）。", "default": "/www/wwwlogs/<站点>.log main",
            "scope": "server；log_format main 定义在 nginx.conf。", "tip": "改格式时保留 remote_addr、request_time、$server_protocol 这几个字段，否则报表会缺列。"},
        "error_log": {
            "effect": "错误日志路径与级别。", "default": "logs/error.log error",
            "scope": "main / http / server。", "tip": "排障临时调 info/warn，长期开着会写满磁盘。"},
        "proxy_read_timeout": {
            "effect": "等后端响应的超时。", "default": "60s",
            "scope": "location（反代站点）。", "tip": "长任务接口（导出、AI 流式）要单独调大到 300s 以上。"},
        "limit_req": {
            "effect": "按来源 IP / 虚拟主机限速，超出返回 503。", "default": "未启用",
            "scope": "location；共享内存区在 00-waf.conf。", "tip": "WAF 页的限速预设会自动写这里，手改注意别和预设重复。"},
    },
    "mysql": {
        "innodb_buffer_pool_size": {
            "effect": "InnoDB 缓存表数据与索引的内存池，MySQL 性能最关键的一个参数。", "default": "128M",
            "scope": "全局；需要重启 mysqld。", "tip": "独占机器给物理内存 50–70%；和 PHP/Redis 同机时留够余量，别把内存吃满触发 OOM。"},
        "max_connections": {
            "effect": "允许的最大并发连接数。", "default": "151",
            "scope": "全局；改完重启。", "tip": "PHP-FPM 的 pm.max_children × 每请求连接数 不能长期超过它，否则报 Too many connections。"},
        "innodb_flush_log_at_trx_commit": {
            "effect": "每次事务提交是否刷盘，直接决定「断电会丢多少数据」。", "default": "1（最安全）",
            "scope": "全局；重启生效。", "tip": "1=不丢；2=丢最近 1 秒但快很多；0=最快最不安全。钱相关的库别动。"},
        "character-set-server": {
            "effect": "服务端默认字符集。", "default": "utf8mb4",
            "scope": "全局；重启生效，且只影响新建库/表。", "tip": "坚持 utf8mb4（支持 emoji），别用 utf8（那是 utf8mb3，缺 4 字节字符）。"},
        "slow_query_log": {
            "effect": "记录执行超过 long_query_time 的 SQL。", "default": "OFF",
            "scope": "全局；可动态开。", "tip": "排查卡顿时临时打开，配合 long_query_time=1，看完记得关，日志涨得快。"},
        "long_query_time": {
            "effect": "慢查询阈值（秒）。", "default": "10",
            "scope": "全局 / 会话。", "tip": "线上建议 1–2 秒，超过这个值的 SQL 基本都要加索引。"},
        "innodb_log_file_size": {
            "effect": "InnoDB redo 日志单个文件大小，影响写性能与崩溃恢复时间。", "default": "48M",
            "scope": "全局；MySQL 8 可动态改。", "tip": "写多的库给 256M–1G，恢复时间会变长。"},
        "max_allowed_packet": {
            "effect": "单条 SQL / 单个包的最大字节数。", "default": "64M（8.0）",
            "scope": "全局 / 会话。", "tip": "批量导入大 SQL 报 Packet too large 就调这里。"},
        "tmp_table_size": {
            "effect": "内存临时表上限，超了会落磁盘。", "default": "16M",
            "scope": "全局；和 max_heap_table_size 一起调。", "tip": "有大量 GROUP BY / 排序的站点给 64–128M。"},
        "skip_name_resolve": {
            "effect": "跳过连接时的 DNS 反解。", "default": "OFF",
            "scope": "全局；重启生效。", "tip": "强烈建议 ON，否则每个新连接都要等一次 DNS，连接慢得莫名其妙。"},
    },
    "redis": {
        "maxmemory": {
            "effect": "Redis 能用的最大内存，超了按淘汰策略处理。", "default": "0（不限，危险）",
            "scope": "全局；CONFIG SET 可动态生效。", "tip": "一定要设，按机器内存的 50–60% 给，剩下的留给系统和 MySQL。"},
        "maxmemory-policy": {
            "effect": "内存满时的淘汰策略。", "default": "noeviction（写入直接报错）",
            "scope": "全局；动态生效。", "tip": "纯缓存用 allkeys-lru；带持久化的重要数据用 volatile-lru，别用 allkeys-* 免得把关键 key 淘汰掉。"},
        "appendonly": {
            "effect": "AOF 持久化，每次写操作追加日志。", "default": "no",
            "scope": "全局；重启生效。", "tip": "要「重启不丢数据」就 yes；纯缓存可以 no，只靠 RDB。"},
        "save": {
            "effect": "RDB 快照触发条件（多少秒内多少次写）。", "default": "3600 1 300 100 60 10000",
            "scope": "全局；动态可改。", "tip": "写频繁的实例别设太密，fork 时会有毛刺；可以只留一条 900 1。"},
        "requirepass": {
            "effect": "连接密码。", "default": "空（无密码）",
            "scope": "全局；改完要重启或 CONFIG SET requirepass。", "tip": "面板「Redis」页改密码更稳（会同步写数据库并重启），手改容易和面板记录不一致。"},
        "bind": {
            "effect": "监听地址。", "default": "127.0.0.1 -::1",
            "scope": "全局；重启生效。", "tip": "只给本机用就保持 127.0.0.1；开 0.0.0.0 必须同时设密码 + 防火墙，否则等于裸奔。"},
        "protected-mode": {
            "effect": "无密码且监听公网时拒绝外部连接的兜底保护。", "default": "yes",
            "scope": "全局。", "tip": "别关。真要对外就把 bind 和 requirepass 配好。"},
        "timeout": {
            "effect": "空闲客户端多少秒后被断开。", "default": "0（不断）",
            "scope": "全局。", "tip": "设 300 能回收僵尸连接，但客户端要自己处理重连。"},
        "tcp-keepalive": {
            "effect": "TCP 层保活探测间隔。", "default": "300",
            "scope": "全局。", "tip": "默认值基本够用，跨公网连接可降到 60。"},
    },
    "php": {
        "memory_limit": {
            "effect": "单个 PHP 请求能用的内存上限。", "default": "128M",
            "scope": "当前 php.ini 对应的版本，只影响这个版本的 FPM。", "tip": "WordPress 建议 256M；别设 -1（不限），一个死循环能吃掉整机内存。"},
        "max_execution_time": {
            "effect": "脚本最长执行时间（秒），超时被 kill。", "default": "30",
            "scope": "当前版本；CLI 不受此限（另有 max_execution_time 的 CLI 值）。", "tip": "跑采集/导出给 300；Nginx 的 fastcgi_read_timeout 要一起放大，否则先被 Nginx 掐断。"},
        "upload_max_filesize": {
            "effect": "单个上传文件大小上限。", "default": "2M",
            "scope": "当前版本；还要 ≤ post_max_size，且 Nginx client_max_body_size 不能更小。", "tip": "三处一起调：Nginx 100M / post 100M / upload 100M。"},
        "post_max_size": {
            "effect": "整个 POST 请求体上限（含表单所有字段和文件）。", "default": "8M",
            "scope": "当前版本。", "tip": "必须 ≥ upload_max_filesize。"},
        "opcache.enable": {
            "effect": "OPcache 字节码缓存，生产环境必开。", "default": "1（面板默认开）",
            "scope": "当前版本；改完 reload php-fpm。", "tip": "开了之后改 PHP 代码要 opcache_reset() 或重载，否则看到的还是旧代码。"},
        "opcache.memory_consumption": {
            "effect": "OPcache 共享内存大小。", "default": "128M",
            "scope": "当前版本；重启 FPM 生效。", "tip": "项目多给 256M；太小会频繁淘汰缓存，命中率掉下来。"},
        "opcache.validate_timestamps": {
            "effect": "是否检查 PHP 文件修改时间（关掉性能最好，但改代码不生效）。", "default": "1",
            "scope": "当前版本。", "tip": "生产且走发布流程可以 0；开发机保持 1。"},
        "opcache.revalidate_freq": {
            "effect": "每隔几秒检查一次文件时间戳。", "default": "2",
            "scope": "当前版本；validate_timestamps=1 时才有意义。", "tip": "配合 0 或 60 用，别设成 0 又开 validate（每次都 stat）。"},
        "date.timezone": {
            "effect": "默认时区。", "default": "UTC",
            "scope": "当前版本；影响 date() / 日志时间 / 定时任务。", "tip": "国内站设 Asia/Shanghai，不然时间差 8 小时。"},
        "display_errors": {
            "effect": "是否把错误直接输出到页面。", "default": "Off（生产应该 Off）",
            "scope": "当前版本。", "tip": "生产务必 Off，否则报错里带路径、SQL、密钥；调试时临时开。"},
        "error_reporting": {
            "effect": "记录/显示哪些级别的错误。", "default": "E_ALL & ~E_DEPRECATED & ~E_STRICT",
            "scope": "当前版本。", "tip": "生产用 E_ALL（都记日志）+ display_errors Off，别用 ~E_ALL 把错误吞掉。"},
        "max_input_vars": {
            "effect": "单个请求最多接受多少个表单变量。", "default": "1000",
            "scope": "当前版本。", "tip": "后台表单字段多（商品属性、菜单）超了会「保存后丢字段」，调到 3000–5000。"},
        "expose_php": {
            "effect": "是否在响应头暴露 PHP 版本（X-Powered-By）。", "default": "On",
            "scope": "当前版本。", "tip": "改 Off，少一个指纹。"},
        "session.gc_maxlifetime": {
            "effect": "会话文件多久没被访问算过期。", "default": "1440s",
            "scope": "当前版本。", "tip": "要和 session 目录清理、Redis 会话 TTL 对齐，不然会出现「莫名掉登录」。"},
        "realpath_cache_size": {
            "effect": "文件路径解析缓存大小。", "default": "4096k",
            "scope": "当前版本。", "tip": "框架站点（Laravel/ThinkPHP）给 4096k 以上，能省不少 stat。"},
        "disable_functions": {
            "effect": "禁用的危险函数。", "default": "空（面板默认禁一批）",
            "scope": "当前版本。", "tip": "至少禁 exec/system/shell_exec/passthru/proc_open/popen；注意别把站点要用的（如 putenv）一起禁了。"},
    },
}

# 指令在文件里怎么被认出来（nginx 是 `key value;`，ini 是 `key = value`）
NGINX_LINE = re.compile(r"^\s*([a-z_][a-z0-9_]*)\s+[^;]*;")
INI_LINE = re.compile(r"^\s*([a-zA-Z_][a-zA-Z0-9_.]*)\s*=")
# redis.conf 是 `key value` 这种空格分隔的写法（没有等号）
REDIS_LINE = re.compile(r"^\s*([a-z][a-z0-9-]*)\s+(\S.*)$")


def _path_of(comp: str, file_id: str) -> Path:
    for f in files(comp):
        if f["id"] == file_id:
            return Path(f["path"])
    raise FileNotFoundError(f"{comp} 下没有可编辑文件 {file_id}")


def annotate(comp: str, content: str) -> list[dict]:
    """按行扫描内容，把命中的指令配上说明（含行号，前端可直接跳过去）。"""
    doc = DOCS.get(comp, {})
    pat = {"nginx": NGINX_LINE, "redis": REDIS_LINE}.get(comp, INI_LINE)
    out: list[dict] = []
    seen: dict[str, int] = {}
    for i, line in enumerate(content.splitlines(), 1):
        if not line.strip() or line.strip().startswith("#"):
            continue
        m = pat.match(line)
        if not m:
            continue
        key = m.group(1)
        info = doc.get(key)
        if not info:
            continue
        seen[key] = seen.get(key, 0) + 1
        out.append({"line": i, "key": key, "value": line.strip()[:120],
                    "times": seen[key], **info})
    return out


# ------------------------------------------------------------------ 读写
def backup(path: Path) -> str:
    bak = path.with_suffix(path.suffix + f".qpbak")
    shutil.copy2(path, bak)
    # 只留最近 5 份，按时间戳另存
    stamp = time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(path, path.with_name(f"{path.name}.{stamp}.qpbak"))
    olds = sorted(path.parent.glob(f"{path.name}.*.qpbak"))
    for old in olds[:-5]:
        old.unlink(missing_ok=True)
    return str(bak)


def read(comp: str, file_id: str) -> dict:
    path = _path_of(comp, file_id)
    if not path.exists():
        raise FileNotFoundError(str(path))
    content = path.read_text(errors="replace")
    return {"comp": comp, "id": file_id, "path": str(path), "content": content,
            "docs": annotate(comp, content),
            "files": [{"id": f["id"], "title": f["title"], "role": f["role"]} for f in files(comp)]}


def _validate(comp: str, path: Path, version: str | None) -> core.Result:
    if comp == "nginx":
        return sh(["nginx", "-t"], timeout=30)
    if comp == "php":
        ver = version or path.parent.parent.name
        return sh([str(PHP_PREFIX / ver / "sbin" / "php-fpm"), "-t", "-y", str(core.PHP_PREFIX / ver / "etc" / "php-fpm.conf")], timeout=30)
    if comp == "mysql":
        return sh(["mysqld", "--defaults-file=/etc/mysql/my.cnf", "--validate-config"], timeout=40)
    if comp == "redis":
        # redis 没有 --test，只能起一个临时实例读一遍配置
        return sh(["redis-server", str(path), "--port", "0", "--daemonize", "yes",
                   "--pidfile", "/tmp/qp-redis-check.pid", "--save", ""], timeout=20)
    return core.Result(cmd=[], code=0)


def _reload(comp: str, version: str | None) -> core.Result:
    if comp == "nginx":
        return sh(["systemctl", "reload", "nginx"], timeout=30)
    if comp == "php":
        ver = version or (php_versions()[0] if php_versions() else "")
        return sh(["systemctl", "reload", f"php-fpm-{ver}"], timeout=30)
    if comp == "mysql":
        return sh(["systemctl", "restart", "mysqld"], timeout=120)
    if comp == "redis":
        return sh(["systemctl", "restart", "redis"], timeout=60)
    return core.Result(cmd=[], code=0)


def write(comp: str, file_id: str, content: str, version: str | None = None) -> dict:
    path = _path_of(comp, file_id)
    if not path.exists():
        raise FileNotFoundError(str(path))
    if not content.strip():
        return {"ok": False, "rolled_back": False, "output": "配置文件不能写成空的（会直接把组件改坏）"}
    old = path.read_text(errors="replace")
    bak = backup(path)
    path.write_text(content, encoding="utf-8")
    test = _validate(comp, path, version or (file_id if comp == "php" else None))
    if not test.ok:
        path.write_text(old, encoding="utf-8")   # 回滚，别把服务留在起不来的状态
        return {"ok": False, "rolled_back": True, "backup": bak,
                "output": test.text[-1500:] or "语法校验没通过，已回滚"}
    rel = _reload(comp, version or (file_id if comp == "php" else None))
    return {"ok": rel.ok, "rolled_back": False, "backup": bak, "reloaded": rel.ok,
            "output": (test.text + "\n" + rel.text)[-1500:].strip()}
