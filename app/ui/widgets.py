"""自定义绘制控件：电池图标、设备插画、设备卡片。"""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QBrush, QColor, QFont, QFontMetrics,
                           QLinearGradient, QMouseEvent, QPainter, QPainterPath,
                           QPaintEvent, QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLineEdit,
                               QPushButton, QWidget)

from app.core.vibrancy import Backdrop
from app.engine.models import (ST_OK, ST_SLEEPING, ST_UNSUPPORTED, ST_ERROR,
                               ST_NO_API, ST_NO_ACCESS)
from app.core import macos as native
from app.core.paths import resource_path
from app.ui.native_icon import battery_pixmap
from app.ui.theme import THEME_DARK, Theme, ui_font


# ---------------------------------------------------------------- 设备插画
def draw_keyboard(p: QPainter, rect: QRectF, theme: Theme):
    """S99 风格键盘插画：米白机身 + 蓝灰/深色键帽。"""
    p.setRenderHint(QPainter.Antialiasing)
    # 机身
    body = QPainterPath()
    body.addRoundedRect(rect, 6, 6)
    p.fillPath(body, QColor("#E8E4DC"))
    p.setPen(QPen(QColor("#C9C4B8"), 1))
    p.drawPath(body)
    # 键区
    margin_x = rect.width() * 0.055
    margin_y = rect.height() * 0.14
    kb = QRectF(rect.x() + margin_x, rect.y() + margin_y,
                rect.width() - margin_x * 2, rect.height() - margin_y * 2)
    rows, cols = 5, 15
    gap = kb.width() * 0.006
    kw = (kb.width() - gap * (cols - 1)) / cols
    kh = (kb.height() - gap * (rows - 1)) / rows
    accent = QColor("#6E86A0")
    dark = QColor("#2B3540")
    cream = QColor("#DDE3E8")
    for r in range(rows):
        for c in range(cols):
            x = kb.x() + c * (kw + gap)
            y = kb.y() + r * (kh + gap)
            w = kw
            # 特殊键宽
            if r == 0 and c in (0, cols - 1):
                w = kw * 1.15
            if r == rows - 1 and c == 0:
                w = kw * 1.3
            if r == rows - 1 and c == cols - 3:
                w = kw * 2.2  # 空格
            if r == rows - 1 and c in (cols - 2, cols - 1):
                continue  # 留给空格
            if r == rows - 1 and c > cols - 4:
                continue
            color = dark
            if (r + c) % 5 == 0:
                color = accent
            elif (r * cols + c) % 7 == 3:
                color = cream
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(x, y, w, kh), 1.5, 1.5)
    # 顶部装饰条
    p.setBrush(QColor("#8FA3B8"))
    p.drawRoundedRect(QRectF(rect.x() + rect.width() * 0.36, rect.y() + rect.height() * 0.045,
                             rect.width() * 0.28, rect.height() * 0.05), 2, 2)


def draw_mouse(p: QPainter, rect: QRectF, theme: Theme):
    """黑色游戏鼠标插画。

    比例：真机 DragonFly 约 63mm 宽 / 120mm 长（宽:高 ≈ 0.53），但纯剪影插画
    按实物比例画会显得又细又长——插画没有体积感，瘦一分就显十倍。这里取
    0.64（介于实物比例与卡片视觉重量之间），上半部圆、下半部略方。
    """
    p.setRenderHint(QPainter.Antialiasing)
    cx = rect.center().x()
    h = rect.height() * 0.98
    w = h * 0.64                       # 宽高比固定，不再随容器宽度变形
    if w > rect.width() * 0.9:          # 容器很窄时（如菜单栏小图标）再收敛
        w = rect.width() * 0.9
        h = min(h, w / 0.64)
    x = cx - w / 2
    top = rect.y() + (rect.height() - h) / 2

    # 轮廓：蛋形——前端收窄、腰在偏后、尾部圆钝。
    # 用四段三次贝塞尔拼一个蛋，比圆角矩形更像鼠标（圆角矩形不管怎么调都像药片）
    body = QPainterPath()
    body.moveTo(cx, top)
    body.cubicTo(cx + w * 0.40, top, x + w, top + h * 0.32, x + w, top + h * 0.56)
    body.cubicTo(x + w, top + h * 0.86, cx + w * 0.34, top + h, cx, top + h)
    body.cubicTo(cx - w * 0.34, top + h, x, top + h * 0.86, x, top + h * 0.56)
    body.cubicTo(x, top + h * 0.32, cx - w * 0.40, top, cx, top)
    body.closeSubpath()

    # 取色跟着卡片底色走：浅色卡片上用黑色剪影（贴近真机），深色卡片上换成
    # 浅灰剪影——否则 #232323 的鼠标贴在 #2C2C2E 的卡片上几乎看不见。
    on_dark = theme.card_bg.lightness() < 128
    if on_dark:
        c_top, c_bot = QColor("#DCDCE0"), QColor("#A8A8AE")
        c_edge, c_wheel = QColor("#F2F2F5"), QColor("#79797F")
        c_split, c_side, c_logo = QColor("#8E8E93"), QColor("#C2C2C7"), QColor("#8E8E93")
    else:
        c_top, c_bot = QColor("#4A4A4A"), QColor("#232323")
        c_edge, c_wheel = QColor("#141414"), QColor("#6A6A6A")
        c_split, c_side, c_logo = QColor("#5A5A5A"), QColor("#1E1E1E"), QColor("#7A7A7A")

    grad = QLinearGradient(0, top, 0, top + h)
    grad.setColorAt(0, c_top)
    grad.setColorAt(1, c_bot)
    p.fillPath(body, grad)
    p.setPen(QPen(c_edge, 1))
    p.drawPath(body)
    # 滚轮
    p.setPen(Qt.NoPen)
    p.setBrush(c_wheel)
    p.drawRoundedRect(QRectF(cx - w * 0.07, top + h * 0.17, w * 0.14, h * 0.13),
                      w * 0.07, w * 0.07)
    # 左右键分隔线
    p.setPen(QPen(c_split, 1.2))
    p.drawLine(QPointF(cx, top + h * 0.06), QPointF(cx, top + h * 0.30))
    # 侧键
    p.setPen(Qt.NoPen)
    p.setBrush(c_side)
    p.drawRoundedRect(QRectF(x - w * 0.06, top + h * 0.38, w * 0.08, h * 0.10), 2, 2)
    # LOGO 点
    p.setBrush(c_logo)
    p.drawEllipse(QPointF(cx, top + h * 0.58), w * 0.07, w * 0.07)


def draw_headset(p: QPainter, rect: QRectF, theme: Theme):
    p.setRenderHint(QPainter.Antialiasing)
    on_dark = theme.card_bg.lightness() < 128
    c_line = QColor("#DCDCE0") if on_dark else QColor("#4A4A4A")
    c_pad = QColor("#B4B4BA") if on_dark else QColor("#333333")
    p.setPen(QPen(c_line, max(2, rect.width() * 0.06)))
    p.drawArc(QRectF(rect.x(), rect.y(), rect.width(), rect.height() * 0.9), 0, 180 * 16)
    p.setBrush(c_pad)
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(rect.x() - rect.width() * 0.02, rect.y() + rect.height() * 0.42,
                             rect.width() * 0.14, rect.height() * 0.3), 3, 3)
    p.drawRoundedRect(QRectF(rect.x() + rect.width() * 0.88, rect.y() + rect.height() * 0.42,
                             rect.width() * 0.14, rect.height() * 0.3), 3, 3)


def draw_device_icon(p: QPainter, rect: QRectF, kind: str, theme: Theme):
    if kind == "keyboard":
        draw_keyboard(p, rect, theme)
    elif kind == "mouse":
        draw_mouse(p, rect, theme)
    elif kind == "headset":
        draw_headset(p, rect, theme)
    else:
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(theme.text_dim, 2))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 8, 8)
        p.drawText(rect, Qt.AlignCenter, "USB")


# ---------------------------------------------------------------- 产品图缓存
_ICON_MAP = {
    "391D:2A02": "icon_v108.png",       # VGN V108
    "391D:1A05": "icon_dragonfly.png",  # Dragonfly 3 Master+ (2.4G dongle)
    "391D:1005": "icon_dragonfly.png",  # Dragonfly 3 Master (USB 直连)
    "391D:1A25": "icon_dragonfly.png",  # Dragonfly 3 Ultra（2.4G，与 3 代同外形）
    "391D:1028": "icon_dragonfly.png",  # Dragonfly 3 Ultra（有线）
    "3554:FB3E": "photo_f2promax.png",  # DragonFly F2 Pro Max 官方外观图
}
_ICON_CACHE: dict = {}


def device_photo(key: str):
    """返回设备产品图（QPixmap），无则 None。"""
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    pm = None
    fname = _ICON_MAP.get(key)
    if fname:
        path = resource_path(fname)
        if os.path.exists(path):
            pm = QPixmap(path)
    _ICON_CACHE[key] = pm
    return pm


# ---------------------------------------------------------------- 设备卡片
# 卡片固定尺寸：主窗口按它算每行能放几张（见 MainWindow._columns）
CARD_W, CARD_H = 240, 224


MENU_RADIUS = 10.0
MENU_ITEM_H = 26        # macOS 原生菜单项约 22~24 点，带中文用 26 更透气
MENU_SEP_H = 9
MENU_PAD_V = 5
MENU_PAD_H = 6
MENU_TEXT_LEFT = 12


class GlassMenu(QWidget):
    """macOS 26 风格的玻璃菜单（透明玻璃 + 自绘条目）。

    为什么不用 ``QMenu``：两条都踩实过。

    1. 底色：QMenu 要靠 QSS 画 ``background`` + ``border-radius``，而那层底色
       是「矩形先铺满、再靠圆角裁」—— 一旦配投影，圆角外面就露出一圈方正黑边
       （用户两次实拍反馈的正是这个）。
    2. 玻璃：给 QMenu 的 popup 窗口插原生玻璃视图，会把窗口尺寸算坏 ——
       实测 172×94 直接变成 478×396，菜单里空出一大片，玻璃本身还缩成 0×0。
       换成 ``Qt::Popup`` 的普通窗口（和菜单栏面板同一条路径）就完全正常。

    所以这里自己画：窗口里只有一块圆角玻璃，条目、悬停高亮、分隔线都自己绘。
    ``Qt::Popup`` 由系统负责「点别处就关」，行为与原生菜单一致。
    """

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self._items: list = []          # QAction 或 None（分隔线）
        self._hover = -1
        self._pressed = False           # 菜单内部是否已经收到「按下」
        self._backdrop = Backdrop(inset=0, radius=MENU_RADIUS)
        # 透明底要在原生窗口创建前设好；不要阴影（见类注释）
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint
                            | Qt.NoDropShadowWindowHint)
        self.setMouseTracking(True)
        self.setFont(ui_font(13))

    # ---------------------------------------------------------------- 条目
    def addAction(self, item) -> QAction:        # noqa: N802 (对齐 QMenu 的名字)
        """加一条。可以给文本，也可以给现成的 QAction（托盘菜单要留着引用）。

        给 QAction 时用它的 text，点下去调 ``trigger()`` —— 这样 ``triggered``
        的连接、启用/禁用的状态都还是 QAction 自己那套，不用重造。
        """
        action = item if isinstance(item, QAction) else QAction(item, self)
        if action.parent() is None:
            action.setParent(self)
        self._items.append(action)
        self._resize()
        return action

    def add_action(self, label: str, callback):
        """便利写法：文本 + 回调（卡片右键菜单用）。"""
        action = self.addAction(label)
        action.triggered.connect(lambda *_: callback())
        return action

    def addSeparator(self):                      # noqa: N802
        self._items.append(None)
        self._resize()

    # ---------------------------------------------------------------- 主题
    def apply_theme(self, theme: Theme):
        self.theme = theme
        self.setFont(ui_font(13))
        self._resize()
        self.update()

    # ---------------------------------------------------------------- 尺寸
    def _item_at(self, y: int) -> int:
        top = MENU_PAD_V
        for i, item in enumerate(self._items):
            h = MENU_SEP_H if item is None else MENU_ITEM_H
            if top <= y < top + h:
                return i if item is not None else -1
            top += h
        return -1

    def _resize(self):
        fm = QFontMetrics(ui_font(13))
        width = max((fm.horizontalAdvance(a.text()) for a in self._items if a),
                    default=120)
        width = max(150, width + MENU_TEXT_LEFT + 22)
        height = MENU_PAD_V * 2 + sum(
            MENU_SEP_H if a is None else MENU_ITEM_H for a in self._items)
        self.setFixedSize(width, height)

    # ---------------------------------------------------------------- 显示
    def popup(self, pos):                        # noqa: N802
        """在 ``pos``（全局坐标）弹出；超出屏幕时自动上/左移。"""
        self._hover = -1
        self._pressed = False
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        geo = screen.availableGeometry()
        x = min(max(geo.left() + 4, pos.x()), geo.right() - self.width() - 4)
        y = pos.y()
        if y + self.height() > geo.bottom() - 4:
            y = pos.y() - self.height()
        self.move(int(x), int(y))
        self.show()
        self.raise_()
        self._backdrop.attach(self)
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        # 和菜单栏面板同一套：窗口存在之后才插得进原生玻璃
        self._backdrop.attach(self)
        # 系统玻璃按窗口 appearance 挑明暗：不同步的话深色主题会得到一块
        # 浅色玻璃，白字压在上面几乎看不见
        native.set_window_appearance(int(self.winId()),
                                     self.theme.name == THEME_DARK)
        self.update()

    # ---------------------------------------------------------------- 交互
    def mouseMoveEvent(self, event):
        idx = self._item_at(event.position().toPoint().y())
        if idx != self._hover:
            self._hover = idx
            self.update()

    def leaveEvent(self, event):
        self._hover = -1
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        # 记下「按下」发生在本菜单内：只有这一类抬起才看作点选。
        # 右键唤起菜单时，那一下的抬起会在菜单 show() 之后才派发过来，
        # 不区分就会「菜单刚出来就被自己的抬起关掉」（QMenu 内部同样这么判）。
        self._pressed = True
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if not self._pressed:
            return
        self._pressed = False
        idx = self._item_at(event.position().toPoint().y())
        if idx >= 0:
            action = self._items[idx]
            self.hide()
            action.trigger()
        else:
            self.hide()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key_Escape:
            self.hide()
            return
        if key in (Qt.Key_Down, Qt.Key_Up):
            actions = [i for i, a in enumerate(self._items) if a is not None]
            if not actions:
                return
            if self._hover in actions:
                step = actions.index(self._hover) + (1 if key == Qt.Key_Down else -1)
                self._hover = actions[step % len(actions)]
            else:
                self._hover = actions[0]
            self.update()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter) and self._hover >= 0:
            action = self._items[self._hover]
            self.hide()
            action.trigger()
            return
        super().keyPressEvent(event)

    # ---------------------------------------------------------------- 绘制
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = self.theme
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(rect, MENU_RADIUS, MENU_RADIUS)
        p.setBrush(Qt.NoBrush)

        if not self._backdrop.active:
            # 没有系统材质：圆角实色兜底（绝不铺矩形，矩形就是方角的来源）
            p.fillPath(path, t.card_bg)
            p.setPen(QPen(t.card_border, 1))
            p.drawPath(path)
        else:
            # 薄染色：Clear 用主题里那组很淡的值，磨砂材质再多补一点
            tint = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            tint.setColorAt(0.0, t.glass_tint_top)
            tint.setColorAt(1.0, t.glass_tint_bottom)
            p.fillPath(path, QBrush(tint))
            if not self._backdrop.clear:
                p.fillPath(path, QColor(255, 255, 255, 40)
                           if t.name != THEME_DARK else QColor(0, 0, 0, 60))
            # 上亮下暗的边缘反光：玻璃的「厚度」全在这一笔
            edge = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            edge.setColorAt(0.0, t.glass_edge_top)
            edge.setColorAt(0.55, t.glass_edge_soft)
            edge.setColorAt(1.0, t.glass_edge_bottom)
            p.setPen(QPen(QBrush(edge), 1))
            p.drawPath(path)

        # ---- 条目 ----
        fm = QFontMetrics(self.font())
        top = MENU_PAD_V
        for i, item in enumerate(self._items):
            if item is None:
                p.setPen(QPen(t.divider, 1))
                p.drawLine(MENU_PAD_H + 4, top + MENU_SEP_H // 2,
                           self.width() - MENU_PAD_H - 4, top + MENU_SEP_H // 2)
                top += MENU_SEP_H
                continue
            item_rect = QRectF(MENU_PAD_H, top, self.width() - MENU_PAD_H * 2,
                               MENU_ITEM_H)
            selected = i == self._hover
            if selected:
                hl = QPainterPath()
                hl.addRoundedRect(item_rect, 6, 6)
                p.fillPath(hl, t.accent)
            p.setPen(QColor("#FFFFFF") if selected else
                     (t.text if item.isEnabled() else t.text_faint))
            p.drawText(item_rect.adjusted(MENU_TEXT_LEFT, 0, -10, 0),
                       Qt.AlignLeft | Qt.AlignVCenter,
                       fm.elidedText(item.text(), Qt.ElideRight,
                                     int(item_rect.width()) - MENU_TEXT_LEFT - 10))
            top += MENU_ITEM_H
        p.end()


class DeviceCard(QWidget):
    """主窗口设备卡片：产品图/插画 + 名称 + ID + 连接方式 + 电量。"""
    clicked = Signal()
    copy_requested = Signal(str)      # dev_key
    renamed = Signal(str, str)        # dev_key, 新名称（空串 = 恢复默认）

    def __init__(self, theme: Theme, dev_key: str = "", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.dev_key = dev_key
        self.setFixedSize(CARD_W, CARD_H)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self._name = ""
        self._sub = ""
        self._conn = ""
        self._percent = None
        self._status = ST_UNSUPPORTED
        self._kind = "other"
        self._charging = False
        self._hover = False
        self._edit: QLineEdit | None = None    # 原地改名时叠在标题上的输入框
        self._edit_born = 0.0                  # 输入框建立的时刻（判断失焦噪声）

    def set_data(self, name: str, sub: str, conn: str, percent, status: str,
                 kind: str, charging: bool = False):
        self._name = name
        self._sub = sub
        self._conn = conn
        self._percent = percent
        self._status = status
        self._kind = kind
        self._charging = charging
        self.update()

    def paintEvent(self, event: QPaintEvent):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = self.theme
        # 玻璃卡片底：半透明 + 悬停微亮 + 内高光描边
        card = QRectF(1, 1, self.width() - 2, self.height() - 2)
        p.setPen(Qt.NoPen)
        p.setBrush(t.card_bg)
        p.drawRoundedRect(card, 10, 10)
        if self._hover:
            p.setBrush(t.btn_hover)
            p.drawRoundedRect(card, 10, 10)
        p.setPen(QPen(t.card_border, 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(card, 10, 10)
        # 插画：优先产品图，缺图退回手绘
        photo = device_photo(self.dev_key)
        if photo is not None and not photo.isNull():
            if self._kind == "keyboard":
                target = QRectF(18, 26, self.width() - 36, 82)
            else:
                target = QRectF(self.width() * 0.5 - 58, 14, 116, 88)
            scaled = photo.scaled(int(target.width()), int(target.height()),
                                  Qt.KeepAspectRatio, Qt.SmoothTransformation)
            px = target.x() + (target.width() - scaled.width()) / 2
            py = target.y() + (target.height() - scaled.height()) / 2
            if self._kind != "keyboard":
                # 厂商图多是白/银机身在白底上：卡片本身也是白的，不加衬底会
                # 整个"飘"起来。这里铺一块极淡的圆角底 + 一层柔和投影，
                # 浅色主题下给轮廓一个边界，深色主题下多一层体积感。
                shadow = QRectF(px + scaled.width() * 0.06,
                                py + scaled.height() * 0.92,
                                scaled.width() * 0.88, 12)
                grad = QRadialGradient(shadow.center(), shadow.width() / 2)
                grad.setColorAt(0, QColor(0, 0, 0, 78))
                grad.setColorAt(1, QColor(0, 0, 0, 0))
                p.setPen(Qt.NoPen)
                p.setBrush(grad)
                p.drawEllipse(shadow)
            p.drawPixmap(QRectF(px, py, scaled.width(), scaled.height()).toRect(),
                         scaled)
        else:
            art = QRectF(self.width() * 0.5 - 88, 16, 176, 84)
            if self._kind == "mouse":
                # 高一点、窄一点：与真机比例一致，也和键盘插画的高度对齐
                art = QRectF(self.width() * 0.5 - 40, 10, 80, 92)
            draw_device_icon(p, art, self._kind, self.theme)
        # 名称
        f = ui_font(12, True)
        p.setFont(f)
        p.setPen(self.theme.text)
        name = QFontMetrics(f).elidedText(self._name, Qt.ElideRight, self.width() - 32)
        p.drawText(QRectF(8, 108, self.width() - 16, 22), Qt.AlignCenter, name)
        # ID 行
        f2 = ui_font(8)
        p.setFont(f2)
        p.setPen(self.theme.text_faint)
        sub = QFontMetrics(f2).elidedText(self._sub, Qt.ElideRight, self.width() - 24)
        p.drawText(QRectF(6, 130, self.width() - 12, 16), Qt.AlignCenter, sub)
        # 底部行
        dot_color = self.theme.battery_color(self._percent, self._status)
        p.setPen(Qt.NoPen)
        p.setBrush(dot_color if self._status == ST_OK else self.theme.batt_unknown)
        p.drawEllipse(QPointF(24, self.height() - 24), 3.5, 3.5)
        f3 = ui_font(9)
        p.setFont(f3)
        if self._status == ST_OK and self._charging:
            # 充电中：橙色文字提示，优先于连接方式展示
            p.setPen(QPen(self.theme.batt_warn, 1))
            p.drawText(QRectF(32, self.height() - 32, 110, 18), Qt.AlignVCenter, "⚡ 充电中")
        else:
            p.setPen(self.theme.text_dim)
            # 左侧只表示连接方式；"休眠"/"未开放"等状态由右侧文字负责，避免重复
            conn_label = self._conn or "2.4G"
            p.drawText(QRectF(32, self.height() - 32, 110, 18), Qt.AlignVCenter, conn_label)
        # 电量文字 + 图标
        color = self.theme.battery_color(self._percent, self._status)
        if self._status == ST_OK and self._charging:
            color = self.theme.charge_on   # 充电中统一用系统绿
        if self._status == ST_OK and self._percent is not None:
            pct_text = f"{self._percent}%"
        elif self._status == ST_SLEEPING:
            pct_text = f"{self._percent}%" if self._percent is not None else "休眠"
        elif self._status == ST_NO_API:
            # 已确认设备存在、通道能写，但固件不回报电量（例如 25A7:FA70
            # 这类 2.4G 键盘接收器）。措辞要指向"设备没上报"，而不是让用户
            # 以为软件坏了。
            pct_text = "未上报"
        elif self._status == ST_NO_ACCESS:
            # 系统没给「输入监控」授权：设备根本没被打开，不是休眠也不是
            # 固件问题。必须说清"要授权"，用户才知道下一步做什么。
            pct_text = "需授权"
        elif self._status == ST_ERROR:
            # 2.4G 接收器同一时刻只允许一个进程打开，被占用（例如厂商驱动或
            # 诊断命令正在读）就会开设备失败。这属于「这一轮没读到」，不是
            # 程序出错，下一轮刷新会自动恢复，所以不写「失败」吓人。
            pct_text = "无响应"
        else:
            pct_text = "不支持"
        f4 = ui_font(11, True)
        p.setFont(f4)
        p.setPen(color)
        p.drawText(QRectF(self.width() - 122, self.height() - 34, 68, 22),
                   Qt.AlignRight | Qt.AlignVCenter, pct_text)
        # 电池图标：和菜单栏/面板/通知同一个自绘函数画（这一处曾经自己手画
        # 一套，填充比例和内边距都和别处不一样，肉眼能看出是两种电池）
        glyph = battery_pixmap(self._percent if self._status in (ST_OK, ST_SLEEPING)
                               else None,
                               bool(self._status == ST_OK and self._charging),
                               color, height=13.0)
        if glyph is not None:
            size = glyph.deviceIndependentSize()
            p.drawPixmap(int(self.width() - 16 - size.width()),
                         int(self.height() - 20 - size.height() / 2), glyph)
        p.end()

    # ---------------------------------------------------------------- 原地改名
    def start_rename(self):
        """直接在卡片标题处改名，不弹任何窗口。

        之前是弹一个 ``QInputDialog`` / 自绘 ``RenameDialog``：无边框窗口的
        四角在合成时总会露出方角黑边，怎么调都有残影。名字本来就画在卡片里
        （y=108 那 22 点高的标题区），干脆在这个位置盖一个输入框 —— 没有新
        窗口，就不存在窗口边角这回事，操作路径也短了（macOS 的 Finder 同样
        是原地改名）。
        """
        if self._edit is not None:
            self._edit.setFocus()
            return
        edit = QLineEdit(self._name, self)
        # 与 paintEvent 里标题的位置、字号完全对齐，视觉上就是标题变成了输入框
        edit.setGeometry(9, 106, self.width() - 18, 24)
        edit.setFont(ui_font(12, weight=QFont.Weight.Medium))
        edit.setAlignment(Qt.AlignCenter)
        edit.setMaxLength(40)
        # 只写 Qt 样式表真正支持的属性（outline、小数 px 都会让 QSS 整段解析失败）
        edit.setStyleSheet(
            f"QLineEdit {{ background: {self.theme.card_bg.name()};"
            f" color: {self.theme.text.name()};"
            f" border: 2px solid {self.theme.accent.name()};"
            " border-radius: 6px; padding: 0 5px; "
            f"selection-background-color: {self.theme.accent.name()}; }}")
        edit.returnPressed.connect(self._commit_rename)
        edit.installEventFilter(self)      # 回车之外的 Esc、失焦
        # 全局过滤只在改名期间挂着：Qt 只在「焦点交给别的控件」时才发
        # FocusOut，而 macOS 上的按钮/标签都不抢焦点 —— 不自己看鼠标，
        # 点了别处输入框仍会留在那儿（见 eventFilter）
        QApplication.instance().installEventFilter(self)
        self._edit = edit
        self._edit_born = time.monotonic()
        self.setCursor(Qt.IBeamCursor)
        edit.show()
        edit.selectAll()          # 直接输入即替换旧名（Finder 的原地改名同款）
        self._focus_edit()

    def _focus_edit(self, attempt: int = 0):
        """把键盘焦点抢到输入框上，窗口还没激活就隔几拍再试。

        右键菜单是原生弹出窗（``Qt::Popup``）：它一关，辅助应用会把激活状态
        交还系统，Qt 随即给刚建好的输入框发一次 FocusOut —— 照常处理就是
        用户看到的「输入框弹一下就自己退了」。这里先设一次焦点，等窗口真正
        成为 key window 再确认，最多重试 5 次（约 300ms），拿到就停。
        """
        edit = self._edit
        if edit is None:
            return
        edit.setFocus(Qt.MouseFocusReason)
        if self.window().isActiveWindow() or attempt >= 5:
            return
        QTimer.singleShot(60, lambda: self._focus_edit(attempt + 1))

    def eventFilter(self, obj, event):
        """Esc = 放弃，回车/点别处 = 保存（和 Finder 的原地改名一致）。"""
        if obj is self._edit:
            if event.type() == QEvent.KeyPress \
                    and event.key() == Qt.Key_Escape:
                self._end_rename(commit=False)
                return True
            if event.type() == QEvent.FocusOut:
                # 菜单收起那一瞬间的失焦是噪声，不是用户点走了：把焦点抢
                # 回来。0.8 秒之后（用户真去切别的 App）照常保存收尾。
                if time.monotonic() - self._edit_born < 0.8:
                    QTimer.singleShot(0, self._focus_edit)
                    return True
                # 用排队调用：直接在 FocusOut 里销毁这个还带着焦点的控件会
                # 在事件派发中途把它 delete 掉（Qt 会警告或崩）
                QTimer.singleShot(0, self._commit_rename)
        elif event.type() == QEvent.MouseButtonPress and self._edit is not None:
            # 全局过滤（改名期间才挂）：按下点落在输入框外面就收尾，
            # 不管点的是卡片别处、设置面板还是按钮
            edit = self._edit
            if isinstance(event, QMouseEvent):
                box = QRect(edit.mapToGlobal(QPoint(0, 0)), edit.size())
                if not box.contains(event.globalPosition().toPoint()):
                    self._end_rename(commit=True)
        return super().eventFilter(obj, event)

    def _commit_rename(self):
        self._end_rename(commit=True)

    def _end_rename(self, commit: bool):
        edit, self._edit = self._edit, None
        if edit is None:
            return
        # 先摘掉全局过滤：改名结束后不该再收到全应用的事件
        QApplication.instance().removeEventFilter(self)
        text = edit.text().strip()
        edit.hide()
        edit.deleteLater()
        self.setCursor(Qt.PointingHandCursor)
        self.update()
        if commit and text != self._name:
            # 空串表示「恢复默认名称」，由主窗口落到 settings 里
            self.renamed.emit(self.dev_key, text)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._edit is None:
            self.clicked.emit()
        super().mousePressEvent(event)

    def contextMenuEvent(self, event):
        menu = GlassMenu(self.theme, self)
        menu.add_action("重命名设备…", self.start_rename)
        menu.add_action("复制设备信息",
                        lambda: self.copy_requested.emit(self.dev_key))
        menu.addSeparator()
        menu.add_action("恢复默认名称",
                        lambda: self.renamed.emit(self.dev_key, ""))
        # 菜单挂在卡片下：卡片先被销毁时菜单跟着走，不会留一个孤儿窗口
        self._menu = menu
        menu.popup(event.globalPos())

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)


# ---------------------------------------------------------------- 分段控件
class SegmentedControl(QWidget):
    """macOS 分段控件（NSSegmentedControl 的外观）。

    外观要点：整组坐在一条浅色「凹槽」里，选中项是一块凸起的白色/浅灰圆角
    药丸，未选中项只是文字。之前那版是 iOS 风格——每段各自一颗独立按钮、
    选中项填绿色——在 macOS 上一眼就能看出不是系统控件。
    """
    value_changed = Signal(object)

    def __init__(self, options: list, parent=None):
        """options: [(label, value), ...]"""
        super().__init__(parent)
        self._buttons: list = []
        # 圆角凹槽要靠样式表给 QWidget 上底色，必须开 WA_StyledBackground
        self.setAttribute(Qt.WA_StyledBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)
        for label, value in options:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(24)
            b.setMinimumWidth(52)
            b.clicked.connect(self._on_click)
            lay.addWidget(b)
            self._buttons.append((b, value))
        self._value = None
        self._apply_style(None)

    def _apply_style(self, theme):
        if theme is None:
            track, thumb, thumb_txt = "#E3E3E5", "#FFFFFF", "#1D1D1F"
            txt, hover = "#1D1D1F", "#EDEDEF"
        else:
            track = theme.seg_track.name()
            thumb = theme.seg_thumb.name()
            thumb_txt = theme.seg_thumb_text.name()
            txt = theme.btn_text.name()
            hover = theme.btn_hover.name()
        self.setStyleSheet(
            "SegmentedControl { background: " + track + "; border-radius: 7px; }")
        for b, _ in self._buttons:
            # 圆角 5：贴住凹槽（7）减去内边距的观感
            b.setStyleSheet(
                "QPushButton { background: transparent; color: " + txt + ";"
                " border: none; border-radius: 5px; padding: 0 12px;"
                " font-size: 12px; }"
                "QPushButton:hover:!checked { background: " + hover + "; }"
                "QPushButton:checked { background: " + thumb + "; color: " + thumb_txt + ";"
                " font-weight: 600; }")

    def set_theme(self, theme):
        self._apply_style(theme)

    def _on_click(self):
        clicked = self.sender()
        for b, v in self._buttons:
            b.setChecked(b is clicked)
        new_val = self.value()
        if new_val != self._value:
            self._value = new_val
            self.value_changed.emit(new_val)

    def set_value(self, v):
        for b, val in self._buttons:
            b.setChecked(val == v)
        self._value = v

    def value(self):
        for b, v in self._buttons:
            if b.isChecked():
                return v
        return None
