"""卡片原地改名 + 玻璃菜单 + 主界面底栏的自测（不碰硬件）。

跑法：python3 tools/test_overlay_ui.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication

from app.core.paths import APP_VERSION
from app.core.settings import AppSettings
from app.ui.main_window import MainWindow
from app.ui.theme import THEME_DARK, THEME_LIGHT, Theme
from app.ui.widgets import (DeviceCard, GlassMenu, MENU_ITEM_H, MENU_PAD_V,
                            MENU_SEP_H)

app = QApplication([])
FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = ""):
    if not ok:
        FAILS.append(name if not detail else f"{name} ({detail})")
    print(f"{'✅' if ok else '❌'} {name}{('  ← ' + detail) if detail and not ok else ''}")


# ---------------------------------------------------------------- 原地改名
theme = Theme(THEME_LIGHT)
card = DeviceCard(theme, dev_key="046D:C53F")
card.set_data("G304 Lightspeed", "046D:C53F · 2.4G", "2.4G", 90, "ok", "mouse")
got: list[tuple[str, str]] = []
card.renamed.connect(lambda k, n: got.append((k, n)))

check("未开始编辑时没有输入框", card._edit is None)
card.start_rename()
check("改名后出现输入框", card._edit is not None)
check("输入框预填当前名称", card._edit is not None
      and card._edit.text() == "G304 Lightspeed",
      card._edit.text() if card._edit else "")
check("输入框落在标题行上", card._edit is not None
      and card._edit.y() >= 100 and card._edit.height() <= 30,
      str(card._edit.geometry()) if card._edit else "")

card._edit.setText("我的鼠标")
card._edit.returnPressed.emit()
app.processEvents()
check("回车提交改名", got == [("046D:C53F", "我的鼠标")], str(got))
check("提交后输入框移除", card._edit is None)

# 名称没变不该落库
card.start_rename()
card._edit.setText("G304 Lightspeed")
card._edit.returnPressed.emit()
app.processEvents()
check("名称未变不触发写库", len(got) == 1, str(got))

# 清空 = 恢复默认
card.start_rename()
card._edit.setText("   ")
card._edit.returnPressed.emit()
app.processEvents()
check("清空即为恢复默认（发空串）", got[-1] == ("046D:C53F", ""), str(got[-1]))

# Esc 放弃
card.start_rename()
card._edit.setText("不该保存")
app.sendEvent(card._edit, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape,
                                    Qt.NoModifier))
app.processEvents()
check("Esc 放弃编辑", card._edit is None and len(got) == 2, str(got))

# 编辑中点击卡片不应触发「复制信息」
clicked: list[int] = []
card.clicked.connect(lambda: clicked.append(1))
card.start_rename()
ev = QMouseEvent(QEvent.MouseButtonPress, QPoint(10, 10), Qt.LeftButton,
                 Qt.LeftButton, Qt.NoModifier)
card.mousePressEvent(ev)
check("编辑时点击不误触复制", not clicked, str(clicked))

# 窗口失去激活时的失焦**不算**用户点走：右键菜单收起那一下会给输入框发
# 一次 FocusOut，以前照常提交 → 用户看到的就是「输入框弹一下就没了」
card_edit = card._edit
app.sendEvent(card_edit, QEvent(QEvent.FocusOut))
app.processEvents()
check("窗口未激活时失焦不提交改名", card._edit is not None)

# 点在输入框以外的任何控件上都要收尾（macOS 的按钮/标签不抢焦点，
# 光等 FocusOut 的话输入框会一直黏在卡片上）
from PySide6.QtWidgets import QWidget  # noqa: E402
other = QWidget()
other.show()
edit = card._edit
inside = QMouseEvent(QEvent.MouseButtonPress, QPointF(4, 4), Qt.LeftButton,
                     Qt.LeftButton, Qt.NoModifier)
# 点在输入框**里面**（放光标）不能收尾 —— 坐标判断写反会变成「一点就提交」
center = edit.mapToGlobal(edit.rect().center())
ev_in = QMouseEvent(QEvent.MouseButtonPress, center, center, Qt.LeftButton,
                    Qt.LeftButton, Qt.NoModifier)
QApplication.sendEvent(other, ev_in)
app.processEvents()
check("点输入框里面不收尾", card._edit is not None)
outside = QMouseEvent(QEvent.MouseButtonPress, QPointF(4, 4), Qt.LeftButton,
                      Qt.LeftButton, Qt.NoModifier)
QApplication.sendEvent(other, outside)
app.processEvents()
check("点输入框外即收尾", card._edit is None)
other.deleteLater()
card._end_rename(commit=False)

# ---------------------------------------------------------------- 玻璃菜单
menu = GlassMenu(theme)
acts = [menu.addAction("重命名设备…"), menu.addAction("复制设备信息")]
menu.addSeparator()
menu.addAction("恢复默认名称")

expect_h = MENU_PAD_V * 2 + MENU_ITEM_H * 3 + MENU_SEP_H
check("菜单高度按条目算准", menu.height() == expect_h,
      f"{menu.height()} vs {expect_h}")
check("菜单宽度不小于最小宽", menu.width() >= 150, str(menu.width()))

check("第一项命中", menu._item_at(MENU_PAD_V + 2) == 0)
check("第二项命中", menu._item_at(MENU_PAD_V + MENU_ITEM_H + 2) == 1)
sep_y = MENU_PAD_V + MENU_ITEM_H * 2 + 2
check("分隔线不可点", menu._item_at(sep_y) == -1)
# _item_at 返回的是 _items 里的下标，分隔线占了一个位置，所以是 3
check("第三项命中", menu._item_at(sep_y + MENU_SEP_H + 2) == 3)

fired: list[str] = []
menu2 = GlassMenu(theme)
menu2.add_action("重命名设备…", lambda: fired.append("rename"))
menu2.addSeparator()
menu2.add_action("恢复默认名称", lambda: fired.append("reset"))
menu2._items[0].trigger()
menu2._items[2].trigger()
check("条目回调按序触发", fired == ["rename", "reset"], str(fired))

# 深色主题下也要能重建尺寸
menu3 = GlassMenu(Theme(THEME_DARK))
menu3.addAction("打开主窗口")
menu3.apply_theme(Theme(THEME_LIGHT))
check("换主题后尺寸仍有效", menu3.width() > 0 and menu3.height() > 0)

# 唤起菜单的那一下「抬起」会落在刚显示出来的菜单上：没在菜单里按下过，
# 就不能当成点选（否则菜单会一闪就关，右键根本选不到条目）
menu4 = GlassMenu(theme)
fired2: list[str] = []
menu4.add_action("重命名设备…", lambda: fired2.append("hit"))
release = QMouseEvent(QEvent.MouseButtonRelease, QPointF(40, MENU_PAD_V + 8),
                      Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
# 不 show()：离屏平台下 showEvent 会去挂原生玻璃材质（winId 是假的），
# 那一步会直接段错误。这里只验事件判定逻辑。
menu4.mouseReleaseEvent(release)
check("未经按下的抬起不触发条目", not fired2 and menu4._pressed is False,
      str(fired2))
press = QMouseEvent(QEvent.MouseButtonPress, QPointF(40, MENU_PAD_V + 8),
                    Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
menu4.mousePressEvent(press)
menu4.mouseReleaseEvent(release)
check("菜单内按下再抬起才触发", fired2 == ["hit"], str(fired2))

# ---------------------------------------------------------------- 主界面底栏
# 主窗口要调 set_window_appearance（拿 winId 里的 NSWindow），离屏平台的
# winId 不是真指针，碰它会段错误 —— 所以这一段只在真实 cocoa 平台跑。
if app.platformName() == "cocoa":
    win = MainWindow(AppSettings())
    win.resize(660, 600)
    win.show()
    app.processEvents()
    check("底栏显示版本号", win.lbl_version.text() == f"v{APP_VERSION}",
          win.lbl_version.text())
    check("版本号与底栏同一行", win.lbl_version.y() == win.footer.y(),
          f"{win.lbl_version.y()} vs {win.footer.y()}")
    # 内容区左右边距各 20 点：版本号右缘应当贴住右边距（即窗口右下角）
    check("版本号贴在右下角",
          abs(win.lbl_version.geometry().right() - (win.width() - 20)) <= 2,
          f"{win.lbl_version.geometry().right()} vs {win.width() - 20}")
    win.hide()
else:
    print(f"… 跳过主界面底栏检查（当前平台 {app.platformName()} 没有原生窗口）")

# ------------------------------------------- 设备类型 ↔ 示例插画/产品图对应
# 卡片和面板行的图都由 DeviceInfo.kind 决定：键盘画键帽阵列、鼠标画蛋形
# 剪影，登记了产品图的则贴产品图。这里把「型号表登记的类型」和「图片
# 本身的形状」对上，防止以后改映射时把鼠标图贴到键盘上（或反过来）。
from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtGui import QPainter, QPixmap  # noqa: E402

from app.core.paths import resource_path  # noqa: E402
from app.engine.models import (DeviceInfo, KNOWN_DEVICES, guess_kind,  # noqa: E402
                               kind_from_name)
from app.ui.widgets import _ICON_MAP, device_photo, draw_device_icon  # noqa: E402

for key, fname in _ICON_MAP.items():
    path = resource_path(fname)
    check(f"{key} 产品图存在", os.path.exists(path), path)
    pm = device_photo(key)
    check(f"{key} 产品图能加载", pm is not None and not pm.isNull(), fname)
    if pm is None or pm.isNull():
        continue
    # 键盘图一律是横图、鼠标图一律是竖图（见 app/resources 里三张图）
    shape = "keyboard" if pm.width() >= pm.height() else "mouse"
    vid, pid = int(key[:4], 16), int(key[5:], 16)
    known = KNOWN_DEVICES.get((vid, pid))
    if known:
        check(f"{key} 图片方向与型号表一致", known[1] == shape,
              f"{fname} {pm.width()}x{pm.height()}→{shape}, 登记={known[1]}")

# 型号表里的每一台：guess_kind 必须原样返回登记的类型（不能靠接口兜底翻案）
for (vid, pid), (_, kind) in KNOWN_DEVICES.items():
    dev = DeviceInfo(key=f"{vid:04X}:{pid:04X}", vid=vid, pid=pid)
    check(f"{dev.key} 类型判为 {kind}", guess_kind(dev) == kind,
          guess_kind(dev))

check("自报名字判鼠标",
      kind_from_name("G304 Lightspeed Wireless Gaming Mouse") == "mouse")
check("自报名字判键盘",
      kind_from_name("VGN V108 2.4G Keyboard") == "keyboard")
check("泛化接收器名不猜类型",
      kind_from_name("USB Receiver") is None)

canvas = QPixmap(240, 120)
canvas.fill(Qt.transparent)
painter = QPainter(canvas)
for shape in ("keyboard", "mouse", "headset", "other"):
    draw_device_icon(painter, QRectF(0, 0, 240, 120), shape, theme)
check("四类插画都能绘制", True)
painter.end()

print()
if FAILS:
    print(f"失败 {len(FAILS)} 项：")
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print("全部通过 ✅")
