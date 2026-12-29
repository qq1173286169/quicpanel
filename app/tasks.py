"""后台任务：把耗时的编译/安装丢到后台，前端轮询进度。

约定：脚本每推进一段就打印一行 ``[QP] <0-99> <说明>``，
面板解析它更新进度条，剩下的输出原样写进日志文件。
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Awaitable, Callable

from . import core, store
from .core import TASK_LOG_DIR

Progress = Callable[[int, str], Awaitable[None]]
_children: dict[int, asyncio.subprocess.Process] = {}


async def run_script(kind: str, title: str, args: list[str],
                     post: Callable[[], Awaitable[None]] | None = None,
                     timeout: int = 3600) -> int:
    """启动一个后台脚本任务，立刻返回 task_id。"""
    TASK_LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = TASK_LOG_DIR / f"{kind}-{int(time.time())}-{abs(hash(title)) % 10000}.log"
    task_id = await store.add_task(kind, title, str(log_path))
    asyncio.create_task(_runner(task_id, args, log_path, post, timeout))
    return task_id


async def _runner(task_id: int, args: list[str], log_path: Path,
                  post: Callable[[], Awaitable[None]] | None, timeout: int) -> None:
    await store.update_task(task_id, message="已启动")
    if core.DEMO:
        await _demo_run(task_id, args, log_path, post)
        return

    try:
        with log_path.open("w", encoding="utf-8") as fh:
            fh.write(f"$ {' '.join(args)}\n")
            fh.flush()
            proc = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            _children[task_id] = proc
            try:
                assert proc.stdout
                async with asyncio.timeout(timeout):
                    while True:
                        raw = await proc.stdout.readline()
                        if not raw:
                            break
                        line = raw.decode("utf-8", "replace").rstrip()
                        fh.write(line + "\n")
                        fh.flush()
                        if line.startswith("[QP]"):
                            parts = line[4:].strip().split(" ", 1)
                            if parts and parts[0].isdigit():
                                await store.update_task(task_id, progress=min(int(parts[0]), 99),
                                                        message=parts[1] if len(parts) > 1 else "")
            finally:
                await proc.wait()
        ok = proc.returncode == 0
        await store.update_task(task_id, status="done" if ok else "failed",
                                progress=100 if ok else 0,
                                message="完成" if ok else f"失败，退出码 {proc.returncode}",
                                finished_at=int(time.time()))
        if ok and post:
            await post()
    except Exception as exc:  # noqa: BLE001
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"\n[panel] 任务异常：{exc}\n")
        await store.update_task(task_id, status="failed", message=f"异常：{exc}",
                                finished_at=int(time.time()))
    finally:
        _children.pop(task_id, None)


async def _demo_run(task_id: int, args: list[str], log_path: Path,
                    post: Callable[[], Awaitable[None]] | None) -> None:
    steps = ["检查依赖", "下载官方源码", "校验 sha256", "configure", "编译中（make -j4）",
             "安装到 /www/server", "写 systemd unit", "自检 HTTP/3 模块"]
    with log_path.open("w", encoding="utf-8") as fh:
        fh.write(f"$ {' '.join(args)}   （演示模式：不真正编译）\n")
        for i, step in enumerate(steps, 1):
            pct = int(i / len(steps) * 100) - 3
            await store.update_task(task_id, progress=max(pct, 0), message=step)
            fh.write(f"[QP] {pct} {step}\n{time.strftime('%T')}  {step} ... ok\n")
            fh.flush()
            await asyncio.sleep(0.8)
    await store.update_task(task_id, status="done", progress=100, message="完成",
                            finished_at=int(time.time()))
    if post:
        await post()


async def cancel(task_id: int) -> None:
    proc = _children.get(task_id)
    if proc and proc.returncode is None:
        proc.terminate()
    await store.update_task(task_id, status="failed", message="已取消",
                            finished_at=int(time.time()))


def task_log(task_id: int) -> str:
    row = None
    return str(row)


async def tail(task_id: int, lines: int = 200) -> str:
    row = await store.get_task(task_id)
    if not row:
        return ""
    return core.read_tail(Path(row["log_path"]), lines)
