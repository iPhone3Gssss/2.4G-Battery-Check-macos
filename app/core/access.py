"""「输入监控」授权的用户侧操作：打开设置、重启应用。

为什么要单独一个模块：授权这件事有两个坑，都在 UI 里处理会更乱。

1. **勾选是与代码签名绑定的。** 重新打包后签名变了，系统设置里的旧勾选
   不会自动生效，看着仍是开着的，程序里查到的却是 denied —— 用户得在
   系统设置里删掉旧条目重新勾一次，所以界面要能把人直接送到那一页。
2. **授予后运行中的进程不一定马上生效。** 实测勾完开关，进程里查仍是
   denied，重开一次就好。所以这里提供 relaunch()，让 UI 能自己重启。
"""
from __future__ import annotations

import logging
import os
import shlex
import subprocess
import sys

log = logging.getLogger("core.access")

_PRIVACY_URL = ("x-apple.systempreferences:com.apple.preference.security"
                "?Privacy_ListenEvent")


def open_privacy_pane() -> bool:
    """跳到「隐私与安全性 › 输入监控」。"""
    try:
        subprocess.Popen(["open", _PRIVACY_URL])
        return True
    except OSError as exc:
        log.warning("打开输入监控设置失败: %s", exc)
        return False


def bundle_path() -> str | None:
    """取当前 .app 的路径（未打包运行返回 None）。"""
    if not getattr(sys, "frozen", False):
        return None
    exe = os.path.realpath(sys.executable)          # …/App.app/Contents/MacOS/App
    app = os.path.dirname(os.path.dirname(os.path.dirname(exe)))
    return app if app.endswith(".app") else None


def relaunch() -> bool:
    """重启自身（授权改完必须重开进程才生效）。"""
    app = bundle_path()
    if not app:
        log.info("非打包运行，跳过自动重启")
        return False
    try:
        # 延后 1 秒再开：新旧实例同时驻留会出现两个菜单栏图标
        subprocess.Popen(["/bin/sh", "-c",
                          f"sleep 1; /usr/bin/open -n {shlex.quote(app)}"],
                         start_new_session=True)
    except OSError as exc:
        log.warning("重启应用失败: %s", exc)
        return False
    log.info("已安排重启：%s", app)
    return True
