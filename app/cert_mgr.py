"""证书管理：acme.sh 申请 Let's Encrypt / ZeroSSL，或本地自签。

自签证书用途：站点开了 HTTP/3 但还没真实证书时，先让 QUIC 能跑起来。
HTTP/3 必须有 TLS 1.3 证书，没证书的 443 quic 监听会直接起不来。
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from pathlib import Path

from . import core, nginx_mgr
from .core import BASE, SSL_DIR, SERVER, sh, write_file

ACME_HOME = SERVER / "acme"
ACME_SH = ACME_HOME / "acme.sh"
ACME_WEBROOT = BASE / "wwwacme"


# ------------------------------------------------------------------ acme.sh
def ensure_acme() -> core.Result:
    if ACME_SH.exists():
        return core.Result(cmd=["acme.sh"], code=0, out=f"已安装：{ACME_SH}")
    if core.DEMO:
        return core.Result(cmd=["acme.sh"], code=0, out="演示模式：跳过安装", simulated=True)
    ACME_WEBROOT.mkdir(parents=True, exist_ok=True)
    res = sh(["git", "clone", "--depth", "1", "https://github.com/acmesh-official/acme.sh.git",
              str(ACME_HOME)], timeout=180)
    if res.ok:
        res = sh(["bash", str(ACME_HOME / "acme.sh"), "--install", "--nocron"], timeout=120)
    return res


def issue(site_name: str, domains: list[str], webroot: str, ca: str = "letsencrypt") -> dict:
    """用 webroot 方式签证书并落到面板统一目录。"""
    ensure_acme()
    first = domains[0]
    base = SSL_DIR / nginx_mgr.slug(site_name)
    base.mkdir(parents=True, exist_ok=True)
    args = [str(ACME_SH), "--issue", "--webroot", webroot,
            "--server", ca, "--keylength", "ec-256", "--force"]
    for d in domains:
        args += ["-d", d]
    res = sh(args, timeout=300)
    if not res.ok:
        return {"ok": False, "step": "issue", "output": res.text[-1500:]}

    res = sh([str(ACME_SH), "--install-cert", "-d", first, "--keylength", "ec-256",
              "--key-file", str(base / "key.pem"),
              "--fullchain-file", str(base / "fullchain.pem")], timeout=120)
    if not res.ok:
        return {"ok": False, "step": "install-cert", "output": res.text[-1500:]}

    return {"ok": True, "cert": str(base / "fullchain.pem"), "key": str(base / "key.pem"),
            "output": res.text[-800:]}


def self_signed(name: str, domains: list[str]) -> dict:
    base = SSL_DIR / nginx_mgr.slug(name)
    base.mkdir(parents=True, exist_ok=True)
    crt, key = base / "selfsigned.crt", base / "selfsigned.key"
    san = ",".join(f"DNS:{d}" for d in domains if not re.fullmatch(r"[\d.]+", d))
    ips = ",".join(f"IP:{d}" for d in domains if re.fullmatch(r"[\d.]+", d))
    alt = ",".join(x for x in (san, ips) if x) or f"DNS:{domains[0]}"
    res = sh(["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048", "-days", "365",
              "-subj", f"/CN={domains[0]}", "-addext", f"subjectAltName={alt}",
              "-keyout", str(key), "-out", str(crt)], timeout=60)
    return {"ok": res.ok, "cert": str(crt), "key": str(key), "output": res.text[-600:]}


def cert_meta(path: str | Path) -> dict | None:
    p = Path(path)
    if not p.exists():
        return None
    res = sh(["openssl", "x509", "-in", str(p), "-noout", "-enddate", "-subject",
              "-ext", "subjectAltName"], timeout=15)
    text = res.out + res.err
    end = re.search(r"notAfter=(.+)", text)
    days = None
    if end:
        try:
            dt = datetime.strptime(end.group(1).strip(), "%b %d %H:%M:%S %Y %Z")
            days = (dt.replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)).days
        except ValueError:
            days = None
    issuer = "self-signed" if "self-signed" in text or "CN =" in text and "Let's Encrypt" not in text else "CA"
    return {"path": str(p), "not_after": end.group(1).strip() if end else None,
            "days_left": days, "issuer": issuer,
            "san": (re.search(r"DNS:([^,\n]+)", text) or [None, ""])[1]}


def list_certs() -> list[dict]:
    items: list[dict] = []
    if SSL_DIR.exists():
        for crt in sorted(SSL_DIR.glob("*/*.crt")) + sorted(SSL_DIR.glob("*/*/fullchain.pem")):
            meta = cert_meta(crt)
            if meta:
                meta["site"] = crt.parent.name
                items.append(meta)
        for pem in sorted(SSL_DIR.glob("*/fullchain.pem")):
            meta = cert_meta(pem)
            if meta:
                meta["site"] = pem.parent.name
                items.append(meta)
    if not items:
        meta = cert_meta(SSL_DIR / "selfsigned.crt")
        if meta:
            items.append({**meta, "site": "panel"})
    return items


def renew_all() -> core.Result:
    if not ACME_SH.exists():
        return core.Result(cmd=["acme.sh"], code=1, err="acme.sh 未安装")
    return sh([str(ACME_SH), "--cron", "--home", str(ACME_HOME)], timeout=900)


def write_selfsigned_default() -> None:
    """面板自身用：没有证书时生成一张，保证 8888 也能开 HTTPS/H3。"""
    crt = SSL_DIR / "panel.crt"
    if crt.exists():
        return
    self_signed("panel", ["localhost", "127.0.0.1"])
    src = SSL_DIR / "panel" / "selfsigned.crt"
    if src.exists():
        crt.write_bytes(src.read_bytes())
