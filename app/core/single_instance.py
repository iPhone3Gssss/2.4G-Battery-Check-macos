"""单实例保护：POSIX 文件锁（macOS 原生机制）。

多开一份会多出一个菜单栏图标和一整套扫描线程，很容易让人以为程序出了问题。
锁句柄在整个进程生命周期内保持打开，进程退出时由系统释放。
"""
from __future__ import annotations

import fcntl
import logging
import os
import subprocess

log = logging.getLogger(__name__)

LOCK_DIR = os.path.expanduser("~/Library/Application Support/2.4GBatteryCheck")

_handle = None


def acquire(name: str | None = None) -> bool:
    """尝试取得单实例锁。返回 True 表示首次启动，False 表示已有实例在运行。

    name 仅供测试注入独立锁名使用（避免干扰正在运行的真实实例）。
    """
    global _handle
    path = os.path.join(LOCK_DIR, f"{name or 'instance'}.lock")
    try:
        os.makedirs(LOCK_DIR, exist_ok=True)
        handle = open(path, "a+")
    except OSError as exc:
        log.warning("单实例锁不可用（%s），继续启动", exc)
        return True
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return False
    _handle = handle          # 保持打开：进程退出前锁不会释放
    return True


def notify_already_running() -> None:
    """提示用户程序已在菜单栏运行（用系统原生对话框，失败静默）。"""
    try:
        subprocess.run(
            ["osascript", "-e",
             'display alert "外设电量监控已在运行" message '
             '"请在屏幕右上角的菜单栏查看图标。" as informational buttons {"好"}'],
            capture_output=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        pass
