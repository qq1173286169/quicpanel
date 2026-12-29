"""系统信息：概览指标、服务状态、端口、防火墙。"""
from __future__ import annotations

import os
import platform
import socket
import time
from pathlib import Path

import psutil

from . import core, mysql_mgr, nginx_mgr, versions
from .core import sh


def _pct(part: float, total: float) -> float:
    return round(part / total * 100, 1) if total else 0.0


def overview() -> dict:
    vm = psutil.virtual_memory()
    du = psutil.disk_usage("/")
    la1, la5, la15 = os.getloadavg()
    boot = psutil.boot_time()
    net = psutil.net_io_counters()
    return {
        "hostname": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()}",
        "distro": _distro(),
        "arch": platform.machine(),
        "kernel": platform.release(),
        "uptime": int(time.time() - boot),
        "cpu": {
            "cores": psutil.cpu_count(logical=True) or 1,
            "percent": psutil.cpu_percent(interval=0.25),
            "load": [round(la1, 2), round(la5, 2), round(la15, 2)],
        },
        "memory": {
            "total": vm.total, "used": vm.total - vm.available,
            "percent": _pct(vm.total - vm.available, vm.total),
        },
        "swap": {
            "total": psutil.swap_memory().total,
            "percent": psutil.swap_memory().percent,
        },
        "disk": {"total": du.total, "used": du.used, "percent": du.percent, "path": "/"},
        "net": {"sent": net.bytes_sent, "recv": net.bytes_recv},
        "processes": len(psutil.pids()),
    }


def _distro() -> str:
    p = Path("/etc/os-release")
    if p.exists():
        for line in p.read_text().splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    return platform.platform()


def top_processes(limit: int = 6) -> list[dict]:
    items = []
    for proc in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
        try:
            info = proc.info
            if (info["cpu_percent"] or 0) < 0.1:
                continue
            items.append({"pid": info["pid"], "name": info["name"],
                          "cpu": round(info["cpu_percent"] or 0, 1),
                          "mem": round(info["memory_percent"] or 0, 1)})
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return sorted(items, key=lambda x: x["cpu"], reverse=True)[:limit]


def services() -> list[dict]:
    nginx = versions.nginx_info()
    items = [{
        "name": "Nginx", "version": nginx.get("version"),
        "active": sh(["systemctl", "is-active", "nginx"], timeout=8).out.strip() == "active",
        "detail": f"HTTP/3 {'✓' if nginx.get('http_v3') else '✗'} · OpenSSL {nginx.get('openssl') or '-'}",
    }]
    for php in versions.php_installed():
        items.append({
            "name": f"PHP {php['version']}", "version": php["version"],
            "active": sh(["systemctl", "is-active", f"qp-php{php['version']}"], timeout=8)
            .out.strip() == "active",
            "detail": "FPM 独立进程池",
        })
    my = mysql_mgr.info()
    items.append({"name": "MySQL", "version": my.get("version") or "-",
                  "active": bool(my.get("active")), "detail": "socket /run/mysqld/mysqld.sock"})
    return items


def ports() -> list[dict]:
    res = sh(["ss", "-lntup"], timeout=10)
    out = []
    for line in res.out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 5:
            continue
        proto = parts[0]
        local = parts[4]
        proc = parts[-1] if "users:" in parts[-1] else ""
        out.append({"proto": proto, "local": local,
                    "proc": proc.replace("users:((\"", "").replace("\"))", "").split("\",")[0]})
    return out[:40]


def firewall() -> dict:
    ufw = sh(["ufw", "status"], timeout=10)
    if ufw.ok and "Status:" in ufw.out:
        rules = [ln.strip() for ln in ufw.out.splitlines()[3:] if ln.strip()]
        return {"kind": "ufw", "active": "Status: active" in ufw.out, "rules": rules,
                "raw": ufw.out}
    fwd = sh(["firewall-cmd", "--state"], timeout=10)
    if fwd.ok:
        ports_out = sh(["firewall-cmd", "--list-ports"], timeout=10).out.strip()
        return {"kind": "firewalld", "active": True,
                "rules": [p for p in ports_out.split() if p], "raw": ports_out}
    return {"kind": "none", "active": False, "rules": [],
            "raw": "未检测到 ufw / firewalld，端口默认全开"}


def open_port(port: int, proto: str = "tcp") -> core.Result:
    fw = firewall()
    if fw["kind"] == "ufw":
        return sh(["ufw", "allow", f"{port}/{proto}"], timeout=20)
    if fw["kind"] == "firewalld":
        return sh(["firewall-cmd", "--permanent", "--add-port", f"{port}/{proto}"], timeout=20)
    return core.Result(cmd=["noop"], code=0, out="没有启用防火墙，端口已可直接访问")


def close_port(port: int, proto: str = "tcp") -> core.Result:
    fw = firewall()
    if fw["kind"] == "ufw":
        return sh(["ufw", "delete", "allow", f"{port}/{proto}"], timeout=20)
    if fw["kind"] == "firewalld":
        return sh(["firewall-cmd", "--permanent", "--remove-port", f"{port}/{proto}"], timeout=20)
    return core.Result(cmd=["noop"], code=0, out="没有启用防火墙")


def http3_status() -> dict:
    nginx = nginx_mgr.info()
    check = nginx_mgr.h3_selfcheck()
    udp_blocked = not check["quic_listening"]
    fw = firewall()
    return {
        "enabled": bool(nginx.get("http_v3")),
        "nginx_version": nginx.get("version"),
        "openssl": nginx.get("openssl"),
        "quic_owner": next((s["name"] for s in sorted(nginx_mgr._sync_sites(),
                                                      key=lambda x: x["name"])
                            if s.get("http3") and s.get("ssl") and s.get("enabled")), None),
        "sites": check["sites"],
        "udp_listening": check["quic_listening"],
        "firewall": fw["kind"],
        "hint": ("UDP 443 没在监听：确认 nginx 已 reload，且防火墙放行 udp/443"
                 if udp_blocked else "QUIC 已在 UDP 443 监听"),
    }
