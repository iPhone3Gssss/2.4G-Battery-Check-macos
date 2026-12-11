"""应用内的路径定位。

源码运行时，资源位于 <项目根>/app/resources；打成 .app 之后，整个 app 包
被压进 PyInstaller 归档，模块的 __file__ 不再指向真实文件，按原来那种
"从 __file__ 往上数几层"的写法会得到一个不存在的路径，产品图便静默退回
手绘 —— 界面上看起来就是"图片没加载出来"。

所以所有资源查找统一走这里：打包后优先用 sys._MEIPASS（PyInstaller 的
解包目录），否则退回源码目录。集中一处，避免各模块各拼一份。
"""
from __future__ import annotations

import os
import sys

# 版本号的**唯一来源**：主界面右下角显示的是它，打包时 2.4G-Battery-Check.spec
# 也读它写进 Info.plist（那里不再各写一份，避免界面上写的和包里的对不上）。
APP_VERSION = "1.0.15"


def bundle_root() -> str:
    """应用根目录：打包后是解包目录，源码运行时是项目根目录。"""
    frozen_dir = getattr(sys, "_MEIPASS", None)
    if frozen_dir:
        return str(frozen_dir)
    # app/core/paths.py -> app/core -> app -> 项目根
    return os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))


def resource_dir() -> str:
    """资源目录（图标、产品图）。"""
    return os.path.join(bundle_root(), "app", "resources")


def resource_path(name: str) -> str:
    """资源文件的绝对路径。"""
    return os.path.join(resource_dir(), name)
