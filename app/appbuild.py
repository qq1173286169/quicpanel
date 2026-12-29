"""把一个站点打包成安卓 APK（WebView 外壳，装好就能用）。

和宝塔那类面板不同，这里不指望用户自己去装 Android SDK：
页面先把 JDK / build-tools / android.jar / zip 四样东西逐个探测清楚，
缺哪个就在面板里点一下补齐（apt 装 JDK，Google 仓库清单取最新 build-tools 与 platform，
包体走国内镜像测速择优），齐了之后一键出成品 APK，产物直接可下载安装。

签名证书首次构建时生成并固定存放在 /www/server/panel/ssl/app/quicpanel.jks，
同一个包名后续升级必须复用同一张证书，否则用户手机上装不上新版本。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import string
import time
from pathlib import Path

from . import core, tasks
from .core import PANEL_DIR, SERVER, SSL_DIR, sh

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
SDK_DIR = Path(os.environ.get("QP_ANDROID_SDK") or (SERVER / "android-sdk"))
APPS_DIR = PANEL_DIR / "apps"
ICON_DIR = PANEL_DIR / "icons" / "app"
KEYSTORE = SSL_DIR / "app" / "quicpanel.jks"
KS_PASS_FILE = PANEL_DIR / "app_keystore.pass"

PKG_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
RESERVED_PKG = ("android", "com.android", "com.google", "java", "javax", "kotlin")

# 演示模式下页面要看起来是齐的，真机环境一律以实际探测为准
_DEMO_TOOLS = {
    "jdk": "21", "build_tools": "android-37.0", "platform": "android-37.2",
}


# ------------------------------------------------------------------ 工具探测
def _latest_dir(parent: Path) -> str:
    if not parent.is_dir():
        return ""
    names = [p.name for p in parent.iterdir() if p.is_dir()]
    if not names:
        return ""

    def key(n: str):
        return [int(x) for x in re.findall(r"\d+", n)]

    return sorted(names, key=key)[-1]


def _javac() -> tuple[str, str]:
    """返回 (javac 路径, 版本号)。优先 QP_JAVA_HOME，其次 PATH，最后扫 /usr/lib/jvm。"""
    cands: list[Path] = []
    home = os.environ.get("QP_JAVA_HOME")
    if home:
        cands.append(Path(home) / "bin" / "javac")
    which = shutil.which("javac")
    if which:
        cands.append(Path(which))
    jvm = Path("/usr/lib/jvm")
    if jvm.is_dir():
        for p in sorted(jvm.glob("java-1[789]*/bin/javac"), reverse=True):
            cands.append(p)
        for p in sorted(jvm.glob("java-2*/bin/javac"), reverse=True):
            cands.append(p)
    for c in cands:
        if c.is_file() and os.access(c, os.X_OK):
            out = sh([str(c), "-version"], timeout=20)
            ver = (out.text.split()[-1] if out.text.split() else "")
            return str(c), ver.strip()
    return "", ""


def tools() -> dict:
    """探测打包 APK 需要的四样东西，缺什么补什么由前端一键调 install_tools。"""
    bt = _latest_dir(SDK_DIR / "build-tools")
    pl = _latest_dir(SDK_DIR / "platforms")
    javac, jdk_ver = _javac()

    bt_dir = SDK_DIR / "build-tools" / bt if bt else None
    bt_bins = {b: bool(bt_dir and (bt_dir / b).is_file()) for b in
               ("aapt2", "d8", "zipalign", "apksigner")} if bt_dir else {}
    bt_ok = bool(bt) and all(bt_bins.values())
    jar_ok = bool(pl) and (SDK_DIR / "platforms" / pl / "android.jar").is_file()
    zip_ok = bool(shutil.which("zip")) or Path("/usr/bin/zip").is_file()

    if core.DEMO:
        jdk_ver = jdk_ver or _DEMO_TOOLS["jdk"]
        bt = bt or _DEMO_TOOLS["build_tools"]
        pl = pl or _DEMO_TOOLS["platform"]
        bt_ok = jar_ok = zip_ok = True
        javac = javac or "/usr/lib/jvm/java-21-openjdk-amd64/bin/javac"

    items = [
        {
            "key": "jdk", "name": "JDK（javac / keytool）", "ok": bool(javac),
            "detail": f"OpenJDK {jdk_ver}" if javac else "未检测到 javac",
            "fix": "apt 安装 openjdk-17-jdk-headless",
        },
        {
            "key": "build_tools", "name": "Android build-tools", "ok": bt_ok,
            "detail": (f"{bt} · " + " ".join(f"{k}{'✓' if v else '✗'}" for k, v in bt_bins.items()))
            if bt else "未下载 build-tools",
            "fix": "从官方清单取最新版，镜像下载约 65MB",
        },
        {
            "key": "platform", "name": "Android SDK Platform（android.jar）", "ok": jar_ok,
            "detail": f"{pl} · android.jar" if jar_ok else "缺 android.jar，编译时没有 API 可用",
            "fix": "从官方清单取最新版，镜像下载约 65MB",
        },
        {
            "key": "zip", "name": "zip / unzip", "ok": zip_ok,
            "detail": "合并 dex、打工程包用" if zip_ok else "缺 zip 命令",
            "fix": "apt 安装 zip unzip",
        },
    ]
    return {
        "ok": all(i["ok"] for i in items),
        "demo": core.DEMO,
        "sdk": str(SDK_DIR),
        "items": items,
        "missing": [i["key"] for i in items if not i["ok"]],
    }


async def install_tools() -> int:
    """后台装齐工具链（只补缺的，已经有的环节脚本自己会跳过）。"""
    SDK_DIR.mkdir(parents=True, exist_ok=True)
    return await tasks.run_script("app-sdk", "安装 Android 打包工具链",
                                  ["bash", str(SCRIPTS / "install_android_sdk.sh"), str(SDK_DIR)])


# ------------------------------------------------------------------ 证书
def keystore_password() -> str:
    if KS_PASS_FILE.is_file():
        pwd = KS_PASS_FILE.read_text(encoding="utf-8").strip()
        if pwd:
            return pwd
    KS_PASS_FILE.parent.mkdir(parents=True, exist_ok=True)
    pwd = "qp" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(28))
    KS_PASS_FILE.write_text(pwd, encoding="utf-8")
    os.chmod(KS_PASS_FILE, 0o600)
    return pwd


def keystore_info() -> dict:
    if not KEYSTORE.is_file():
        return {"exists": False, "path": str(KEYSTORE), "dn": "", "valid_to": ""}
    out = sh(["keytool", "-list", "-v", "-keystore", str(KEYSTORE),
              "-storepass", keystore_password(), "-alias", "quicpanel"], timeout=30)
    txt = out.text
    if core.DEMO and "Owner" not in txt:      # 演示模式下 sh 是空壳，给一份稳定的展示值
        return {"exists": True, "path": str(KEYSTORE),
                "dn": "CN=QuicPanel App, O=QuicPanel, C=CN",
                "valid_to": "2056-12-18"}
    dn = re.search(r"Owner:\s*(.+)", txt)
    until = re.search(r"Valid from:.+?until:\s*(.+)", txt)
    return {"exists": True, "path": str(KEYSTORE), "dn": dn.group(1).strip() if dn else "",
            "valid_to": _date_only(until.group(1).strip()) if until else ""}


def _date_only(text: str) -> str:
    """keytool 给的是 Mon Dec 18 11:47:38 CST 2056，转成 2056-12-18 更好读。"""
    try:
        from datetime import datetime
        return datetime.strptime(" ".join(text.split()[:6]), "%a %b %d %H:%M:%S %Z %Y").strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001
        return text


# ------------------------------------------------------------------ 产物列表
def apps() -> list[dict]:
    APPS_DIR.mkdir(parents=True, exist_ok=True)
    out: list[dict] = []
    for meta_path in sorted(APPS_DIR.glob("*.apk.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        apk = APPS_DIR / meta.get("file", "")
        if not apk.is_file():
            continue
        meta["size"] = apk.stat().st_size
        meta["mtime"] = int(apk.stat().st_mtime)
        out.append(meta)
    return out


def delete(file: str) -> bool:
    safe = Path(file).name
    if not safe.endswith(".apk"):
        return False
    apk = APPS_DIR / safe
    meta = APPS_DIR / (safe + ".json")
    removed = False
    for p in (apk, meta):
        if p.is_file():
            p.unlink()
            removed = True
    return removed


def default_package(name: str, site_domain: str = "") -> str:
    """按站点域名生成包名：blog.example.com -> com.example.blog。"""
    host = (site_domain or name or "app").lower()
    host = re.sub(r"^https?://", "", host).split("/")[0].split(":")[0]
    parts = [p for p in host.split(".") if p and p not in ("www",)]
    if len(parts) >= 2:
        parts = list(reversed(parts))
    else:
        parts = ["app"] + parts
    clean = [re.sub(r"[^a-z0-9_]", "", p) or "app" for p in parts]
    pkg = ".".join(["com"] + clean)
    return pkg[:60].strip(".")


# ------------------------------------------------------------------ 构建
def validate(payload: dict) -> dict:
    name = (payload.get("name") or "").strip()
    pkg = (payload.get("pkg") or "").strip()
    url = (payload.get("url") or "").strip()
    ver = (payload.get("version") or "1.0.0").strip()
    code = payload.get("version_code") or 1

    if not name or len(name) > 24:
        raise ValueError("App 名称要 1-24 个字")
    if not PKG_RE.match(pkg):
        raise ValueError("包名要像 com.example.blog：小写字母开头，至少两段，用点分隔")
    if pkg.startswith(RESERVED_PKG):
        raise ValueError("包名不能占用系统保留前缀（android / com.android / com.google / java）")
    if not re.match(r"^https?://[^\s/]+\.[^\s/]+", url):
        raise ValueError("站点地址要写成 https://域名 的形式")
    if not re.match(r"^\d+\.\d+\.\d+$", ver):
        raise ValueError("版本号要写成 1.0.0 这种三段式")
    try:
        code = int(code)
    except (TypeError, ValueError):
        raise ValueError("版本序号要是整数") from None
    if code < 1 or code > 2_100_000_000:
        raise ValueError("版本序号超范围")
    return {"name": name, "pkg": pkg, "url": url.rstrip("/"), "version": ver, "version_code": code}


async def build(payload: dict, icon_path: str | None = None) -> tuple[int, dict]:
    data = validate(payload)
    status = tools()
    if not status["ok"]:
        missing = "、".join(i["name"] for i in status["items"] if not i["ok"])
        raise RuntimeError(f"打包环境还缺：{missing}。点「一键补齐」装好再生成。")

    APPS_DIR.mkdir(parents=True, exist_ok=True)
    out = APPS_DIR / f"{data['pkg']}-{data['version']}.apk"
    args = ["bash", str(SCRIPTS / "build_apk.sh"),
            f"APP_NAME={data['name']}", f"APP_URL={data['url']}", f"PKG={data['pkg']}",
            f"VER_NAME={data['version']}", f"VER_CODE={data['version_code']}",
            f"OUT={out}", f"QP_SDK_DIR={SDK_DIR}", f"KEYSTORE={KEYSTORE}",
            f"KS_PASS={keystore_password()}"]
    javac, _ = _javac()
    if javac:
        args.append(f"QP_JAVA_HOME={Path(javac).parent.parent}")
    if icon_path:
        args.append(f"ICON={icon_path}")

    task_id = await tasks.run_script("app-build", f"打包 {data['name']} {data['version']}", args,
                                     timeout=1800)
    return task_id, {**data, "out": str(out)}


def save_icon(upload_name: str, content: bytes) -> str:
    """校验并保存上传的图标（必须是 PNG，建议 512 见方）。"""
    if not content:
        raise ValueError("图标文件是空的")
    if len(content) > 3 * 1024 * 1024:
        raise ValueError("图标不能超过 3MB")
    if not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("图标要 PNG 格式（JPG 请先另存为 PNG）")
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    path = ICON_DIR / f"icon-{int(time.time())}.png"
    path.write_bytes(content)
    os.chmod(path, 0o644)
    return str(path)
