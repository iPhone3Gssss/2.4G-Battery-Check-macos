"""开机自启：~/Library/LaunchAgents 下的 launchd 代理（macOS 原生机制）。

Windows 版写注册表 Run 项；macOS 对应的是 launchd。这里生成一个 LaunchAgent
plist，用 `launchctl bootstrap` 装载。命令行判定方式与 Windows 版一致：
plist 里的参数必须与当前可执行文件路径一致，路径变了视为未启用并自愈。
"""
from __future__ import annotations

import logging
import os
import plistlib
import subprocess
import sys

log = logging.getLogger(__name__)

LABEL = "com.vgn.2gbatterychk"
PLIST_PATH = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")
AUTOSTART_ARGS = ["--tray"]


def _program_arguments() -> list[str]:
    """开机启动要用完整路径：launchd 不继承当前 shell 的工作目录。"""
    if getattr(sys, "frozen", False):
        return [sys.executable, *AUTOSTART_ARGS]
    return [sys.executable, os.path.abspath(sys.argv[0]), *AUTOSTART_ARGS]


def _read() -> dict | None:
    try:
        with open(PLIST_PATH, "rb") as fh:
            return plistlib.load(fh)
    except (OSError, plistlib.InvalidFileException):
        return None


def _launchctl(*args: str) -> bool:
    try:
        result = subprocess.run(["launchctl", *args], capture_output=True, timeout=10)
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("launchctl %s 失败: %s", " ".join(args), exc)
        return False


def is_enabled() -> bool:
    """plist 存在且参数与当前可执行文件一致。"""
    data = _read()
    if not data:
        return False
    return list(data.get("ProgramArguments") or []) == _program_arguments()


def set_enabled(enabled: bool) -> bool:
    domain = f"gui/{os.getuid()}"
    _launchctl("bootout", domain, PLIST_PATH)          # 先卸掉旧定义，忽略失败
    if not enabled:
        try:
            os.remove(PLIST_PATH)
        except FileNotFoundError:
            return True
        except OSError as exc:
            log.warning("删除 LaunchAgent 失败: %s", exc)
            return False
        return True

    payload = {
        "Label": LABEL,
        "ProgramArguments": _program_arguments(),
        "RunAtLoad": True,
        "KeepAlive": False,
        "ProcessType": "Interactive",
        "StandardOutPath": os.path.expanduser("~/Library/Logs/2.4GBatteryCheck.out.log"),
        "StandardErrorPath": os.path.expanduser("~/Library/Logs/2.4GBatteryCheck.err.log"),
    }
    try:
        os.makedirs(os.path.dirname(PLIST_PATH), exist_ok=True)
        os.makedirs(os.path.expanduser("~/Library/Logs"), exist_ok=True)
        with open(PLIST_PATH, "wb") as fh:
            plistlib.dump(payload, fh)
    except OSError as exc:
        log.warning("写入 LaunchAgent 失败: %s", exc)
        return False
    return _launchctl("bootstrap", domain, PLIST_PATH)


def sync_path() -> bool:
    """plist 存在但指向旧路径/旧参数时改写并重新装载。"""
    data = _read()
    if not data:
        return False
    if list(data.get("ProgramArguments") or []) == _program_arguments():
        return False
    return set_enabled(True)
