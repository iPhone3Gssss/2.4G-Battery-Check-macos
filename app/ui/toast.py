"""低电量提醒：仿 macOS 通知横幅（右上角，圆角卡片 + 应用图标）。

尺寸与排版对照系统横幅实测（macOS 26，1080p 屏）：一条「标题 + 两行正文」的
系统通知约 **339×69 逻辑点**，应用图标 30×30，左内边距 13，标题 13 点、
正文 12 点。之前这版是 344×96 + 38 点图标 + 9/10 点小字 —— 卡片比系统大一圈，
字却更小，横向还空出一大截，正是用户说的「界面太大、留白太多、不像 macOS」。
现在高度按正文实际行数（1~2 行）算出来，不再固定 96。

背景挂系统材质（``app/core/vibrancy.py`` 的 Backdrop），并且用 macOS 26 的
**Clear（透明玻璃）** 样式：能看清背后的桌面，而不是盖一块白底。早先这里铺的
是 ``QColor(255,255,255,214)``，那等于把玻璃彻底盖死 —— 用户反馈的「白底、
不像 macOS」就是指这个。

但通知里是 11~12 点的密排小字，纯透明玻璃压不住花壁纸：深色主题下正文会糊进
背景（用户反馈「字体和背景不好分辨」）。所以这里单独用一档比菜单/面板更实的
染色（见 ``_TINT``），并在玻璃上改用 ``glass_text*`` 那组更亮的文字色。
拿不到系统材质时才退回不透明底色 —— 宁可不好看，也不能把字糊在画面上。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QFontMetrics, QLinearGradient,
                           QPainter, QPainterPath, QPen, QTextLayout)
from PySide6.QtWidgets import QApplication, QWidget

from app.core import macos as native
from app.core.settings import APP_TITLE
from app.core.vibrancy import Backdrop
from app.ui.native_icon import battery_pixmap
from app.ui.theme import Theme, ui_font

W = 340                # 系统横幅实测 ~339 点宽
PAD = 13               # 左/右/上/下内边距
ICON = 30              # 图标槽位（系统横幅是 30 点）
ICON_TOP = 11
TEXT_GAP = 11          # 图标与文字之间的间距
LINE_H = 16            # 正文行高
NAME_Y = 10            # 应用名那一行的 y
TITLE_Y = 24           # 标题的 y
BODY_Y = 42            # 正文第一行的 y
BOTTOM = 11            # 正文下方的留白（单行 69 点，与系统横幅同高）
MAX_LINES = 2          # 正文最多两行，超出截断加省略号
# 通知的底色比菜单/面板更实：通知里是密集的小字，压在任意壁纸上都必须读得清。
# 实测「Clear 玻璃 + 深色主题」只有很淡的染色时，正文会糊在明亮壁纸里
# （用户反馈「深色模式字体和背景不好分辨」），所以这里单独给一档更实的色。
_TINT = {"light": QColor(255, 255, 255, 84), "dark": QColor(22, 22, 26, 206)}
MARGIN_X = 20          # 离屏幕右边缘
MARGIN_TOP = 8         # 离菜单栏下沿
GAP = 8                # 多条通知之间
LIFE_MS = 5200

_active: list["Toast"] = []


def _text_x() -> int:
    return PAD + ICON + TEXT_GAP


def _text_w() -> int:
    return W - _text_x() - PAD


class Toast(QWidget):
    """屏幕右上角自动消失的通知卡片。"""

    def __init__(self, theme: Theme, title: str, body: str,
                 percent=None, charging: bool = False):
        super().__init__()
        self.theme = theme
        self.title = title
        # 通知左侧图标与菜单栏保持一致：同一套 SF Symbol 电池符号 + 同一电量
        self.percent = percent
        self.charging = charging
        # 正文可能很长：先按可用宽度折行，超过两行就截断加省略号
        self.body = self._fit_body(body)
        self._lines = self._count_lines(self.body)
        self._backdrop = Backdrop(inset=0, radius=14)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool
                            | Qt.WindowStaysOnTopHint
                            | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(W, self._height_for(self._lines))
        _active.append(self)
        self._reposition()
        QTimer.singleShot(LIFE_MS, self._expire)

    # ---- 排版计算 ----
    def _height_for(self, lines: int) -> int:
        """标题区固定，正文按行数长（1 行 69 点、2 行 85 点，与系统横幅同高）。"""
        return BODY_Y + lines * LINE_H + BOTTOM

    @staticmethod
    def _wrap_count(text: str) -> int:
        """正文在给定宽度下真实需要几行。

        用 QTextLayout 而不是 QFontMetrics.boundingRect：后者对中英混排的
        折行点算得不准（实测把「…请及时更换电池」算成一行），高度算少了正文
        就会溢出卡片底边。
        """
        if not text:
            return 1
        lay = QTextLayout(text, ui_font(12))
        lay.beginLayout()
        n = 0
        while True:
            line = lay.createLine()
            if not line.isValid():
                break
            line.setLineWidth(_text_w())
            line.setPosition(QPointF(0, 0))
            n += 1
            if n > MAX_LINES:
                break
        lay.endLayout()
        return max(1, n)

    def _count_lines(self, text: str) -> int:
        return min(MAX_LINES, self._wrap_count(text))

    def _fit_body(self, text: str) -> str:
        """把正文裁到最多两行；裁过就补省略号。"""
        text = (text or "").strip()
        if not text:
            return ""
        # 注意用 _wrap_count 判断：_count_lines 已经按 MAX_LINES 截断过，
        # 拿它做判断永远成立，正文再长也不会被裁（实拍过一整行溢到卡片外面）。
        if self._wrap_count(text) <= MAX_LINES:
            return text
        lo, hi = 0, len(text)
        while lo < hi:                      # 二分找最长可容纳前缀
            mid = (lo + hi + 1) // 2
            if self._wrap_count(text[:mid] + "…") <= MAX_LINES:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo].rstrip() + "…"

    # ---- 布局 ----
    @staticmethod
    def _reposition():
        screen = QApplication.primaryScreen()
        geo = screen.availableGeometry()      # 已排除菜单栏
        y = geo.top() + MARGIN_TOP
        for t in _active:
            t.move(geo.right() - t.width() - MARGIN_X, y)
            y += t.height() + GAP

    def showEvent(self, event):
        super().showEvent(event)
        # 窗口有了 NSView 才能挂系统材质；失败返回 None，退回不透明底色
        self._backdrop.attach(self)
        # 系统玻璃按窗口 appearance 挑明暗：不同步的话深色主题会得到浅色玻璃
        native.set_window_appearance(int(self.winId()), self.theme.name == "dark")

    def _expire(self):
        if self in _active:
            _active.remove(self)
        self._backdrop.detach()
        self.close()
        self.deleteLater()
        Toast._reposition()

    @staticmethod
    def notify(theme: Theme, title: str, body: str,
               percent=None, charging: bool = False) -> "Toast":
        t = Toast(theme, title, body, percent, charging)
        t.show()
        Toast._reposition()
        return t

    @staticmethod
    def dismiss_all():
        """打开面板／菜单前收掉所有通知。

        通知和托盘面板都贴在屏幕右上角（这里 ``MARGIN_TOP=8``，面板是
        ``top+6``），同时出现就是两块界面叠在一起。1.0.5 已经让主窗口和
        面板互斥，通知也得算进「同一时刻只有一个浮层」这条规则里。
        ``_expire`` 里本来就判了 ``if self in _active``，且 QObject 销毁时
        Qt 会断开它的 QTimer 连接，所以提前 close 不会重复触发回调。
        """
        for t in list(_active):
            _active.remove(t)
            t._backdrop.detach()
            t.close()
            t.deleteLater()

    # ---- 绘制 ----
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = self.theme
        h = self.height()
        # 玻璃上的文字色单独取：玻璃会混进背后的亮度，沿用实色底那套
        # （深色主题的 #A1A1A6）会淡到几乎看不见 —— 用户实拍反馈过
        on_glass = self._backdrop.active
        path = QPainterPath()
        path.addRoundedRect(QRectF(0.5, 0.5, W - 1, h - 1), 14, 14)

        if not self._backdrop.active:
            # 没有系统材质：只能自己给一块实色底，先保证读得清
            p.fillPath(path, t.tray_bg)
            p.setPen(QPen(t.tray_border, 1))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        else:
            # 透明玻璃：不铺白底，只留一层随主题的薄染色（Clear 也必须有这点
            # 底色，否则白字压在浅色桌面上会直接消失）
            base = _TINT["dark"] if t.name == "dark" else _TINT["light"]
            top = QColor(base)
            bottom = QColor(base)
            bottom.setAlpha(max(0, base.alpha() - 14))     # 下沿略透，保留玻璃感
            tint = QLinearGradient(QRectF(0.5, 0.5, W - 1, h - 1).topLeft(),
                                   QRectF(0.5, 0.5, W - 1, h - 1).bottomLeft())
            tint.setColorAt(0.0, top)
            tint.setColorAt(1.0, bottom)
            p.fillPath(path, QBrush(tint))
            # 上亮下暗的边缘反光，玻璃的「厚度」全在这一笔
            edge = QLinearGradient(QRectF(0.5, 0.5, W - 1, h - 1).topLeft(),
                                   QRectF(0.5, 0.5, W - 1, h - 1).bottomLeft())
            edge.setColorAt(0.0, t.glass_edge_top)
            edge.setColorAt(0.55, t.glass_edge_soft)
            edge.setColorAt(1.0, t.glass_edge_bottom)
            p.setPen(QPen(QBrush(edge), 1))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)

        # 图标：菜单栏那张电池符号，按当前电量画（用主题文字色，和菜单栏的
        # 单色模板图观感一致）。历史版本这里放的是应用 logo —— 一个绿色方块
        # 电池，和菜单栏图标对不上，用户明确要求统一。
        icon_rect = QRectF(PAD, ICON_TOP, ICON, ICON)
        glyph = battery_pixmap(self.percent, self.charging,
                               t.glass_text if on_glass else t.text, height=18.0)
        if glyph is not None:
            size = glyph.deviceIndependentSize()
            p.drawPixmap(int(icon_rect.center().x() - size.width() / 2),
                         int(icon_rect.center().y() - size.height() / 2), glyph)
        else:
            # 取不到系统符号才退回一个中性的圆角块（不再用电池色，避免误读成电量）
            p.setPen(Qt.NoPen)
            p.setBrush(t.text_faint)
            p.drawRoundedRect(icon_rect.adjusted(5, 5, -5, -5), 4, 4)

        tx = _text_x()
        tw = _text_w()

        c_app = t.glass_text_faint if on_glass else t.text_faint
        c_title = t.glass_text if on_glass else t.text
        c_body = t.glass_text_dim if on_glass else t.text_dim

        # 第一行：应用名 + 「现在」（系统横幅同样把时间右对齐在同一行）
        f = ui_font(11)
        p.setFont(f)
        p.setPen(c_app)
        p.drawText(QRectF(tx, NAME_Y, tw - 42, 13), Qt.AlignLeft | Qt.AlignVCenter,
                   APP_TITLE)
        p.drawText(QRectF(W - PAD - 42, NAME_Y, 42, 13),
                   Qt.AlignRight | Qt.AlignVCenter, "现在")

        # 第二行：标题（系统用 13 点 semibold）
        f2 = ui_font(13, True)
        p.setFont(f2)
        p.setPen(c_title)
        title = QFontMetrics(f2).elidedText(self.title, Qt.ElideRight, tw)
        p.drawText(QRectF(tx, TITLE_Y, tw, 17), Qt.AlignLeft | Qt.AlignVCenter, title)

        # 第三段：正文（1~2 行，12 点，次要色）
        f3 = ui_font(12)
        p.setFont(f3)
        p.setPen(c_body)
        p.drawText(QRectF(tx, BODY_Y, tw, self._lines * LINE_H),
                   Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, self.body)
        p.end()
