"""文件管理：只在 /www/wwwroot 内活动，防止越权读写系统文件。"""
from __future__ import annotations

import os
import shutil
import stat
import time
from pathlib import Path

from .core import WWWROOT, ensure_dirs, sh

MAX_EDIT_BYTES = 2 * 1024 * 1024
TEXT_EXT = {".php", ".html", ".htm", ".css", ".js", ".json", ".txt", ".md", ".yml", ".yaml",
            ".conf", ".ini", ".env", ".sql", ".xml", ".log", ".htaccess", ".tpl"}


class PathError(ValueError):
    pass


def safe(rel: str) -> Path:
    ensure_dirs()
    base = WWWROOT.resolve()
    target = (base / rel.lstrip("/")).resolve() if rel else base
    if base != target and base not in target.parents:
        raise PathError("路径越界")
    return target


def ls(rel: str = "") -> dict:
    target = safe(rel)
    if not target.exists():
        raise PathError("目录不存在")
    entries = []
    for item in sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower())):
        try:
            st = item.stat()
        except OSError:
            continue
        try:
            rel_item = str(item.relative_to(WWWROOT.resolve()))
        except ValueError:
            rel_item = str(item)
        entries.append({
            "name": item.name,
            "path": rel_item,
            "dir": item.is_dir(),
            "size": st.st_size if item.is_file() else 0,
            "mtime": int(st.st_mtime),
            "mode": stat.filemode(st.st_mode),
            "editable": item.is_file() and item.suffix.lower() in TEXT_EXT
                        and st.st_size <= MAX_EDIT_BYTES,
        })
    rel_path = "" if target == WWWROOT.resolve() else str(target.relative_to(WWWROOT.resolve()))
    parent = str(Path(rel_path).parent) if rel_path and rel_path != "." else ""
    return {"path": rel_path, "parent": parent, "entries": entries}


def read(rel: str) -> dict:
    target = safe(rel)
    if not target.is_file():
        raise PathError("不是文件")
    if target.stat().st_size > MAX_EDIT_BYTES:
        raise PathError("文件超过 2MB，请从服务器上直接编辑")
    return {"path": rel, "content": target.read_text(errors="replace"), "mtime": int(target.stat().st_mtime)}


def save(rel: str, content: str) -> dict:
    target = safe(rel)
    if not target.parent.exists():
        raise PathError("父目录不存在")
    backup = None
    if target.exists():
        backup = target.with_suffix(target.suffix + f".bak{int(time.time())}")
        shutil.copy2(target, backup)
    target.write_text(content, encoding="utf-8")
    return {"ok": True, "path": rel, "backup": str(backup) if backup else None,
            "size": target.stat().st_size}


def mkdir(rel: str) -> dict:
    target = safe(rel)
    target.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "path": str(target)}


def remove(rel: str) -> dict:
    target = safe(rel)
    if target == WWWROOT.resolve():
        raise PathError("不能删除根目录")
    if target.is_dir():
        shutil.rmtree(target)
    elif target.exists():
        target.unlink()
    return {"ok": True, "path": rel}


def rename(old: str, new: str) -> dict:
    src, dst = safe(old), safe(new)
    if dst.exists():
        raise PathError("目标已存在")
    src.rename(dst)
    return {"ok": True, "from": old, "to": new}


def chmod(rel: str, mode: str, recursive: bool = False) -> dict:
    val = int(mode, 8)
    target = safe(rel)
    if recursive and target.is_dir():
        for root, dirs, files in os.walk(target):
            for name in dirs + files:
                os.chmod(Path(root) / name, val)
    os.chmod(target, val)
    return {"ok": True, "path": rel, "mode": mode}


def unzip(rel: str) -> dict:
    target = safe(rel)
    res = sh(["unzip", "-o", str(target), "-d", str(target.parent)], timeout=300)
    return {"ok": res.ok, "output": res.text[-800:]}


def compress(rel: str) -> dict:
    target = safe(rel)
    archive = target.parent / f"{target.name}-{time.strftime('%Y%m%d%H%M')}.zip"
    res = sh(["zip", "-r", str(archive), target.name], timeout=600, cwd=target.parent)
    return {"ok": res.ok, "file": str(archive), "output": res.text[-500:]}


def disk_usage() -> dict:
    total = used = 0
    for root, _dirs, files in os.walk(WWWROOT):
        for name in files:
            try:
                used += (Path(root) / name).stat().st_size
            except OSError:
                pass
    return {"files_bytes": used, "root": str(WWWROOT)}
