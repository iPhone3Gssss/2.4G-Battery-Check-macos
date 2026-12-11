"""验证低电量通知的尺寸与截断（不需要真实硬件，也不需要显示窗口）。

这版的尺寸是照着系统横幅实测值定的（339×69 逻辑点、图标 30）：单行正文 69 点、
两行 85 点。测试守住三件事 —— 高度跟行数走、超长正文必须收在卡片里、
空文本不崩。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# 用真实平台插件：offscreen 没有系统字体，中文会退到"Sans Serif"，
# 折行宽度就不可比，测出来的行数没意义。

from PySide6.QtWidgets import QApplication

import app.ui.toast as toast_mod
from app.ui.theme import THEME_DARK, THEME_LIGHT, Theme
from app.ui.toast import (BODY_Y, BOTTOM, ICON, LINE_H, MAX_LINES, PAD, TEXT_GAP,
                          W, Toast, _text_w)

app = QApplication.instance() or QApplication([])

SHORT = "G304 Lightspeed 电量只剩 9%，请及时更换电池"
LONG = ("VGN DragonFly F2 Pro Max 电量只剩 15%，接收器信号较弱，"
        "建议先充电再继续使用，避免游戏中突然断连影响操作手感。")


def check(name, cond, detail=""):
    print(f"[{'OK ' if cond else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))
    assert cond, name


def make(body, theme=THEME_LIGHT):
    t = Toast(Theme(theme), "电量偏低", body)
    return t


# ---- 1. 宽度与图标尺寸对齐系统横幅 ----
check("横幅宽度 340 点（系统实测 339）", W == 340, str(W))
check("图标 30 点（原来 38 太大）", ICON == 30, str(ICON))
check("正文可用宽度 = 卡片宽 - 图标 - 两侧留白",
      _text_w() == W - PAD - ICON - TEXT_GAP - PAD, str(_text_w()))

# ---- 2. 单行正文：高 69，正好一行 ----
t1 = make(SHORT)
check("单行正文只占一行", t1._lines == 1, str(t1._lines))
check("单行高度 69", t1.height() == BODY_Y + LINE_H + BOTTOM, str(t1.height()))
check("单行正文未被截断", t1.body == SHORT, t1.body[:20])
t1.hide()
Toast.dismiss_all()

# ---- 3. 超长正文：收到两行 + 省略号，高度 85 ----
t2 = make(LONG)
check("超长正文被收到两行", t2._lines == MAX_LINES, str(t2._lines))
check("两行高度 85", t2.height() == BODY_Y + MAX_LINES * LINE_H + BOTTOM,
      str(t2.height()))
check("截断后以省略号结尾", t2.body.endswith("…"), t2.body[-12:])
check("截断后比原文短", len(t2.body) < len(LONG),
      f"{len(t2.body)} < {len(LONG)}")
check("截断后仍只有两行", t2._wrap_count(t2.body) <= MAX_LINES)
t2.hide()
Toast.dismiss_all()

# ---- 4. 空正文 / 深色主题 ----
t3 = make("")
check("空正文不崩且按一行算", t3._lines == 1 and t3.height() == 69)
t3.hide()
Toast.dismiss_all()

t4 = make(SHORT, THEME_DARK)
check("深色主题同样只占一行", t4._lines == 1 and t4.height() == 69)
t4.hide()
Toast.dismiss_all()

# ---- 5. 收掉通知后活动列表要清空（否则会一直往下叠）----
check("活动通知列表已清空", not toast_mod._active, str(len(toast_mod._active)))

print("\n全部通过 ✅")
