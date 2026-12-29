"""
QuicPanel 核心运行时：路径约定、命令执行、演示模式。

设计原则
--------
1. 所有系统操作都走 ``sh()`` 一个出口，方便审计、超时控制、演示模式拦截。
2. 命令一律用 list 形式传参，不走 shell=True，避免注入。
3. 演示模式（QP_DEMO=1）下不碰真实系统：命令只记录不执行，
   但配置文件、站点目录仍写在沙箱里，方便查看生成结果。
"""
from __future__ import annotations

import logging
import os
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

DEMO = os.environ.get("QP_DEMO", "0") == "1"

# ---------------------------------------------------------------- 路径约定
# 生产环境：和宝塔类似，统一放在 /www 下，避免污染系统目录
BASE = Path(os.environ.get("QP_BASE", "/www"))
if DEMO:
    BASE = Path(os.environ.get("QP_DEMO_BASE", Path(__file__).resolve().parent.parent / "demo"))

WWWROOT = BASE / "wwwroot"            # 站点根目录
WWWLOGS = BASE / "wwwlogs"            # 站点日志
SERVER = BASE / "server"              # 自编译的 nginx / php / mysql
PANEL_DIR = SERVER / "panel"          # 面板自身数据
SSL_DIR = SERVER / "panel" / "ssl"    # 面板与站点证书
NGINX_PREFIX = SERVER / "nginx"       # 源码编译 nginx 时的 --prefix
NGINX_CONF = Path(os.environ.get("QP_NGINX_CONF") or (BASE / "nginx" if DEMO else "/etc/nginx"))
PHP_PREFIX = SERVER / "php"
MYSQL_DATA = SERVER / "mysql" / "data"
REDIS_PREFIX = SERVER / "redis"          # 源码编译 redis 时的 --prefix
REDIS_PORT = int(os.environ.get("QP_REDIS_PORT", "6379"))

DB_FILE = PANEL_DIR / "panel.db"
LOG_DIR = PANEL_DIR / "logs"
TASK_LOG_DIR = LOG_DIR / "tasks"

PANEL_PORT = int(os.environ.get("QP_PORT", "8888"))
PANEL_HOST = os.environ.get("QP_HOST", "0.0.0.0")

IS_ROOT = os.geteuid() == 0

log = logging.getLogger("quicpanel")


def ensure_dirs() -> None:
    for d in (WWWROOT, WWWLOGS, PANEL_DIR, LOG_DIR, TASK_LOG_DIR, SSL_DIR, NGINX_CONF / "conf.d"):
        d.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------- 命令执行
@dataclass
class Result:
    cmd: list[str]
    code: int = 0
    out: str = ""
    err: str = ""
    ms: int = 0
    simulated: bool = False

    @property
    def ok(self) -> bool:
        return self.code == 0

    @property
    def text(self) -> str:
        return (self.out or self.err).strip()

    def as_dict(self) -> dict:
        return {"cmd": " ".join(shlex.quote(c) for c in self.cmd), "code": self.code,
                "out": self.out, "err": self.err, "ms": self.ms, "simulated": self.simulated}


def _demo_result(cmd: list[str]) -> Result:
    """演示模式下的假执行：读操作给出可信的假数据，写操作直接成功。"""
    joined = " ".join(cmd)
    fake = ""
    if cmd[:2] == ["nginx", "-V"] or joined.startswith("nginx -V"):
        fake = ("nginx version: nginx/1.31.11 (QuicPanel)\n"
                "built by gcc 13.2.0 (Ubuntu 13.2.0)\n"
                "built with OpenSSL 3.5.10 22 Dec 2026\n"
                "TLS SNI support enabled\n"
                "configure arguments: --prefix=/www/server/nginx --with-http_ssl_module "
                "--with-http_v2_module --with-http_v3_module --with-http_realip_module "
                "--with-http_gzip_static_module --with-http_stub_status_module "
                "--with-stream --with-cc-opt='-O2'")
    elif cmd[:2] == ["nginx", "-t"]:
        fake = "nginx: the configuration file /www/server/nginx/conf/nginx.conf syntax is ok\n" \
               "nginx: configuration file /www/server/nginx/conf/nginx.conf test is successful"
    elif cmd[:1] == ["systemctl"]:
        fake = "active"
    elif cmd[:2] == ["ss", "-lntup"] or cmd[:1] == ["ss"]:
        fake = ("Netid State  Local Address:Port  Peer Address:Port Process\n"
                "udp   UNCONN 0.0.0.0:443         0.0.0.0:*\n"
                "tcp   LISTEN 0.0.0.0:80          0.0.0.0:*\n"
                "tcp   LISTEN 0.0.0.0:443         0.0.0.0:*\n"
                "tcp   LISTEN 0.0.0.0:3306        0.0.0.0:*")
    elif any("redis-server" in str(c) for c in cmd[:1]) and "--version" in cmd:
        fake = ("Redis server v=8.12.2 sha=00000000:0 malloc=jemalloc-5.3.0 bits=64 "
                "build=qp20261226")
    elif any("redis-cli" in str(c) for c in cmd[:1]):
        fake = "PONG" if "ping" in [x.lower() for x in cmd] else "OK"
    elif cmd[:1] == ["mysql"] and "--version" in cmd:
        fake = "mysql  Ver 8.4.13 for Linux on x86_64 (MySQL Community Server - GPL)"
    elif any(str(c).endswith("/php") for c in cmd[:1]) and "-v" in cmd:
        fake = "PHP 8.6.1 (cli) (built: Dec 17 2026)"
    return Result(cmd=cmd, code=0, out=fake, ms=3, simulated=True)


def sh(cmd: str | list[str], timeout: int = 120, cwd: Path | None = None) -> Result:
    """执行系统命令。生产环境下非 root 自动补 sudo -n。"""
    args = shlex.split(cmd) if isinstance(cmd, str) else [str(c) for c in cmd]
    if not args:
        return Result(cmd=[], code=1, err="empty command")

    if DEMO:
        res = _demo_result(args)
        _audit(args, res)
        return res

    if not IS_ROOT and args[0] not in ("sudo",):
        args = ["sudo", "-n"] + args

    t0 = time.time()
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                              cwd=str(cwd) if cwd else None)
        res = Result(cmd=args, code=proc.returncode, out=proc.stdout, err=proc.stderr,
                     ms=int((time.time() - t0) * 1000))
    except subprocess.TimeoutExpired:
        res = Result(cmd=args, code=124, err=f"命令超时（{timeout}s）", ms=timeout * 1000)
    except FileNotFoundError as exc:
        res = Result(cmd=args, code=127, err=f"未找到命令：{exc.filename}", ms=0)
    _audit(args, res)
    return res


def _audit(args: list[str], res: Result) -> None:
    log.info("exec[%s] %s -> %s", res.code, " ".join(args)[:200], res.ms)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with (LOG_DIR / "exec.log").open("a", encoding="utf-8") as fh:
            verb = "SIM" if res.simulated else "RUN"
            fh.write(f"{time.strftime('%F %T')} {verb} [{res.code}] {' '.join(args)}\n")
    except OSError:
        pass


def write_file(path: Path, content: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    os.chmod(path, mode)


def read_tail(path: Path, lines: int = 200) -> str:
    if not path.exists():
        return ""
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            block = min(size, max(8192, lines * 200))
            fh.seek(size - block)
            data = fh.read().decode("utf-8", "replace")
        return "\n".join(data.splitlines()[-lines:])
    except OSError as exc:
        return f"读取失败：{exc}"


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num) < 1024:
            return f"{num:.1f}{unit}"
        num /= 1024
    return f"{num:.1f}PB"


@dataclass
class Ctx:
    """一次请求需要带上的上下文，预留给未来的多用户扩展。"""
    user: str = "admin"
    extra: dict = field(default_factory=dict)
