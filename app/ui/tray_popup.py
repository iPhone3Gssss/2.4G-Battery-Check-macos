"""菜单栏下拉面板：本应用唯一的一级界面。

三个设计决定：

1. **同时只有一个窗口。** 以前点菜单栏图标弹这块面板，主窗口又另开一个，
   右上角两块界面叠在一起。现在面板是入口：要改设置时点面板底部的
   「显示主界面」，面板先关、主窗口再开。
2. **用真正的子控件。** 旧版整块 QPainter 手绘：按钮画进画布就得自己做
   命中测试、长设备名只能硬裁、行高写死。改成 QVBoxLayout + 自绘行之后，
   高度由内容决定，文字用 elidedText 省略，按钮是真的 QPushButton。
3. **背景交给系统画。** 面板背后挂一块 ``NSGlassEffectView``（macOS 26 的
   Liquid Glass）或 ``NSVisualEffectView``（老系统的 popover 材质），自己只
   在上面叠一层薄色和边缘反光。系统材质拿不到时退回不透明底色。

窗口本身**不画任何东西**（也没有 paintEvent）：圆角玻璃由 ``_Panel`` 画。
1.0.10 曾在窗口上叠 16 层纯黑椭圆当投影，那圈「四周一片黑晕」就是它。
"""
from __future__ import annotations

import time

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QLinearGradient,
                           QPainter, QPainterPath, QPen)
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from app.core import macos as native
from app.core.settings import APP_TITLE
from app.core.vibrancy import Backdrop
from app.engine.models import (ST_NO_ACCESS, ST_NO_API, ST_OK, ST_SLEEPING,
                               friendly_name)
from app.engine.scanner import DeviceState
from app.ui.native_icon import battery_pixmap
from app.ui.theme import THEME_DARK, Theme, ui_font
from app.ui.widgets import device_photo, draw_device_icon

# 不再自绘投影：早先这里留 16 点边距画「16 层纯黑、越外越淡」的假投影，
# 叠出来的是一圈看得见层次的灰黑光晕（用户反馈「四周一圈黑色阴影」）。
# 现在阴影交给窗口服务器（按 alpha 形状生成的高斯阴影），窗口里不留边距。
_WIDTH = 322        # 面板自身宽度（不含投影留白）
_ROW_H = 56         # 单个设备行高
_PAD = 14           # 面板内左右边距
_HEADER_H = 32
_FOOTER_H = 40
_BTN_H = 26         # macOS 控件标准高度，胶囊圆角取一半
_RADIUS = 16.0

# macOS 系统强调色（浅色 #007AFF / 深色 #0A84FF），主按钮用上下渐变做出
# 液态玻璃那种「有一点厚度」的观感，纯平色会显得比系统控件单薄
_ACCENT = {"light": ("#0A84FF", "#0062CC"), "dark": ("#2E9BFF", "#0060DF")}


def _css(c: QColor) -> str:
    """颜色 → 样式表串。

    半透明色不能走 ``name()``（会丢掉 alpha），也不能指望 Qt 认 #AARRGGBB，
    统一写成 rgba() 最稳。
    """
    return f"rgba({c.red()},{c.green()},{c.blue()},{c.alpha()})"


def _display(st: DeviceState) -> str:
    """行标题：用户自定义名 > 型号表/产品名（与主窗口同一套判定）。"""
    return st.display_name or friendly_name(st.info)


def _state_text(st: DeviceState) -> str:
    """行副标题：把状态翻成一句人话，别让用户读状态码。"""
    r = st.reading
    if r is None:
        return "等待扫描"
    if r.status == ST_OK and r.charging:
        return "充电中"
    if r.status == ST_SLEEPING:
        return "休眠 · 动一下唤醒"
    if r.status == ST_NO_API:
        return "固件未上报电量"
    if r.status == ST_NO_ACCESS:
        # 只说"未授权"：下面那条橙色按钮才会说"去授权"，不重复同一句话
        return "系统未授权"
    return r.connection or "2.4G"


def _percent_text(st: DeviceState) -> str:
    """右侧电量文本；读不到时给破折号，绝不拿 0% 冒充。"""
    r = st.reading
    if r is not None and r.percent is not None \
            and r.status in (ST_OK, ST_SLEEPING):
        return f"{r.percent}%"
    return "—"


class _Row(QWidget):
    """一台设备一行：图标 + 名称/状态 + 电池符号 + 电量数字。"""

    def __init__(self, theme: Theme, state: DeviceState, divider: bool):
        super().__init__()
        self.theme = theme
        self.state = state
        self._divider = divider
        self.glass = False        # 画在系统玻璃上时要换一套文字色
        self.setFixedHeight(_ROW_H)

    def sizeHint(self):
        """显式给出行高。

        只调 setFixedHeight 时 QWidget.sizeHint() 仍是 (-1, -1)，QVBoxLayout
        只能退回 minimumSizeHint 估算；面板高度因此在「刚重建完行」的那一帧
        算错（内容被裁）。这里直接报出真实尺寸。
        """
        return QSize(_WIDTH, _ROW_H)

    def set_theme(self, theme: Theme):
        self.theme = theme
        self.update()

    def set_glass(self, glass: bool):
        if glass != self.glass:
            self.glass = glass
            self.update()

    def paintEvent(self, event):
        t = self.theme
        st = self.state
        r = st.reading
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        # ---- 设备图：产品图优先（等比缩放进 30×30），没有就画剪影 ----
        icon = QRectF(_PAD, (_ROW_H - 30) / 2, 30, 30)
        photo = device_photo(st.info.key)
        drawn = False
        if photo is not None and not photo.isNull():
            scaled = photo.scaled(int(icon.width()), int(icon.height()),
                                  Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.drawPixmap(
                int(icon.x() + (icon.width() - scaled.width()) / 2),
                int(icon.y() + (icon.height() - scaled.height()) / 2), scaled)
            drawn = True
        if not drawn:
            draw_device_icon(p, icon, st.info.kind, t)

        # ---- 名称 / 状态 ----
        txt_x = _PAD + 42.0
        pct_text = _percent_text(st)
        p.setFont(ui_font(13, weight=QFont.Weight.DemiBold, tabular=True))
        pct_w = QFontMetrics(p.font()).horizontalAdvance(pct_text)
        glyph_w = 26.0                       # 电池符号占位（不含则自然留白）
        text_w = max(40.0, self.width() - txt_x - _PAD - pct_w - glyph_w - 12)

        p.setFont(ui_font(13, weight=QFont.Weight.Medium))
        p.setPen(t.glass_text if self.glass else t.text)
        fm = QFontMetrics(p.font())
        p.drawText(QRectF(txt_x, 8, text_w, 19), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(_display(st), Qt.ElideRight, int(text_w)))

        p.setFont(ui_font(11))
        # 玻璃会把背后亮度混进来，副标题用专门的玻璃文字色，避免糊在背景里
        p.setPen(t.glass_text_dim if self.glass else t.text_dim)
        fm2 = QFontMetrics(p.font())
        sub = f"{st.info.key} · {_state_text(st)}"
        p.drawText(QRectF(txt_x, 28, text_w, 16), Qt.AlignLeft | Qt.AlignVCenter,
                   fm2.elidedText(sub, Qt.ElideRight, int(text_w)))

        # ---- 电量：数字 + 染色小电池 ----
        known = r is not None and r.percent is not None \
            and r.status in (ST_OK, ST_SLEEPING)
        if known:
            color = t.charge_on if (r.status == ST_OK and r.charging) \
                else t.battery_color(r.percent, r.status)
        else:
            color = t.batt_unknown
        p.setFont(ui_font(13, weight=QFont.Weight.DemiBold, tabular=True))
        p.setPen(color)
        p.drawText(QRectF(self.width() - _PAD - pct_w, 0, pct_w, _ROW_H),
                   Qt.AlignRight | Qt.AlignVCenter, pct_text)

        glyph = battery_pixmap(r.percent if known else None,
                               bool(known and r.charging), color, height=11.0)
        if glyph is not None:
            size = glyph.deviceIndependentSize()
            p.drawPixmap(int(self.width() - _PAD - pct_w - 7 - size.width()),
                         int((_ROW_H - size.height()) / 2), glyph)

        # ---- 行间分隔线（最后一行不画）----
        if self._divider:
            p.setPen(QPen(t.divider, 1))
            p.drawLine(int(_PAD), _ROW_H - 1, int(self.width() - _PAD), _ROW_H - 1)
        p.end()


class _Panel(QWidget):
    """圆角面板本体：底色（或玻璃薄色）+ 1px 边缘反光。

    投影不在这里画 —— 面板控件只有面板那么大，画在外面的阴影会被裁掉，
    交给外层 TrayPopup。
    """

    def __init__(self, theme: Theme):
        super().__init__()
        self.theme = theme
        self.glass = False        # 背后有没有挂上系统材质

    def set_theme(self, theme: Theme):
        self.theme = theme
        self.update()

    def set_glass(self, glass: bool):
        if glass != self.glass:
            self.glass = glass
            self.update()

    def paintEvent(self, event):
        t = self.theme
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path.addRoundedRect(rect, _RADIUS, _RADIUS)
        p.setBrush(Qt.NoBrush)

        if not self.glass:
            # 没有系统材质：不透明底色，任何壁纸下都能读
            p.fillPath(path, t.tray_bg)
            p.setPen(QPen(t.tray_border, 1))
            p.drawPath(path)
            p.end()
            return

        # 液态玻璃薄色：上浅下深，压住壁纸的花纹但不盖掉它
        tint = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        tint.setColorAt(0.0, t.glass_tint_top)
        tint.setColorAt(1.0, t.glass_tint_bottom)
        p.fillPath(path, QBrush(tint))

        # 边缘反光：上缘亮、下缘几乎透明，是「玻璃有厚度」的关键一笔
        edge = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        edge.setColorAt(0.0, t.glass_edge_top)
        edge.setColorAt(0.55, t.glass_edge_soft)
        edge.setColorAt(1.0, t.glass_edge_bottom)
        p.setPen(QPen(QBrush(edge), 1))
        p.drawPath(path)
        p.end()


class TrayPopup(QWidget):
    """点击菜单栏图标弹出的面板。"""

    refresh_requested = Signal()
    open_main_requested = Signal()
    access_requested = Signal()

    def __init__(self, theme: Theme):
        super().__init__()
        self.theme = theme
        self._rows: list[_Row] = []
        self._glass = False
        self._backdrop = Backdrop(inset=0, radius=_RADIUS)
        self.anchor_rect = None      # 状态栏图标矩形（打开面板前由 app.py 设置）
        self.anchor_point = None     # 点击位置；geometry 失效时用它定位图标
        # NoDropShadowWindowHint：不要任何阴影。自绘投影是一圈纯黑晕，系统
        # 阴影会在圆角外描出方形轮廓 —— 两种都不要，只留玻璃自己的边缘反光
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint
                            | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self._build()

    # ---------------------------------------------------------------- 构建
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._panel = _Panel(self.theme)
        root.addWidget(self._panel)

        col = QVBoxLayout(self._panel)
        col.setContentsMargins(0, 8, 0, 10)
        col.setSpacing(0)

        # ---- 标题行：应用名 + 更新时间 ----
        header = QWidget()
        header.setFixedHeight(_HEADER_H)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(_PAD, 0, _PAD, 0)
        hl.setSpacing(8)
        # 样式统一由 _apply_theme 设（这里再设一遍会被立刻覆盖，纯冗余）
        self.lbl_title = QLabel(APP_TITLE)
        self.lbl_time = QLabel("")
        hl.addWidget(self.lbl_title, 0)
        hl.addStretch(1)
        hl.addWidget(self.lbl_time, 0)
        col.addWidget(header)

        # ---- 设备行容器 ----
        self._rows_host = QWidget()
        self._rows_layout = QVBoxLayout(self._rows_host)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(0)
        col.addWidget(self._rows_host)

        # 没有设备时的一行提示（默认隐藏，由 set_states 决定）
        self.lbl_empty = QLabel("未检测到 2.4G 设备")
        self.lbl_empty.setAlignment(Qt.AlignCenter)
        self.lbl_empty.setFixedHeight(_ROW_H)
        self.lbl_empty.hide()
        col.addWidget(self.lbl_empty)

        # ---- 授权缺失时的警告行（可点击，直达设置）----
        self.btn_access = QPushButton("去「输入监控」授权")
        self.btn_access.setCursor(Qt.PointingHandCursor)
        self.btn_access.setFixedHeight(30)
        self.btn_access.clicked.connect(self.access_requested.emit)
        # 注意别在这里 hide() 按钮本身：显隐一律交给外层 wrapper，
        # 否则 wrapper 显示时按钮自己的 hidden 标记还在，仍然是看不见的
        self._access_wrap = QWidget()
        al = QHBoxLayout(self._access_wrap)
        al.setContentsMargins(_PAD, 2, _PAD, 4)
        al.addWidget(self.btn_access)
        self._access_wrap.hide()
        col.addWidget(self._access_wrap)

        # ---- 底部操作：立即刷新 / 显示主界面 ----
        footer = QWidget()
        footer.setFixedHeight(_FOOTER_H)
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(_PAD, 4, _PAD, 0)
        fl.setSpacing(8)
        self.btn_refresh = QPushButton("立即刷新")
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.setFixedHeight(_BTN_H)
        self.btn_refresh.clicked.connect(self.refresh_requested.emit)
        self.btn_main = QPushButton("显示主界面")
        self.btn_main.setCursor(Qt.PointingHandCursor)
        self.btn_main.setFixedHeight(_BTN_H)
        self.btn_main.clicked.connect(self.open_main_requested.emit)
        fl.addWidget(self.btn_refresh, 0)
        fl.addStretch(1)
        fl.addWidget(self.btn_main, 0)
        col.addWidget(footer)

        self._apply_theme()

    # ---------------------------------------------------------------- 主题
    def set_theme(self, theme: Theme):
        self.theme = theme
        self._panel.set_theme(theme)
        for row in self._rows:
            row.set_theme(theme)
        self._apply_theme()
        self.update()
        if self.isVisible():
            # 面板开着的时候切主题：玻璃材质和文字亮度也得立刻跟上，
            # 否则白底玻璃配深色字会瞬间变成一团糊
            self._sync_appearance()

    def _apply_theme(self):
        t = self.theme
        accent_top, accent_bottom = _ACCENT.get(t.name, _ACCENT["light"])
        # 有玻璃时按钮也应该是玻璃胶囊；没有时退回实色，保证对比度
        if self._glass:
            btn_bg, btn_hover = t.glass_btn_bg, t.glass_btn_hover
            btn_press, btn_border = t.glass_btn_press, t.glass_btn_border
        else:
            btn_bg, btn_hover = t.btn_bg, t.btn_hover
            btn_press, btn_border = t.seg_track, t.card_border

        self.setStyleSheet(
            f"QWidget {{ color: {(t.glass_text if self._glass else t.text).name()}; }}"
            f"QLabel {{ background: transparent; }}")

        # 字号/字重统一由 QFont 给（样式表里的 px 和点数不是一回事，
        # 会在 Retina 上偏大）；这里只管颜色、胶囊形状和三种状态
        self.btn_refresh.setFont(ui_font(12, weight=QFont.Weight.Medium))
        self.btn_refresh.setStyleSheet(
            f"QPushButton {{ background: {_css(btn_bg)};"
            f" color: {t.btn_text.name()};"
            f" border: 1px solid {_css(btn_border)};"
            f" border-radius: {_BTN_H // 2}px; padding: 2px 14px; }}"
            f"QPushButton:hover {{ background: {_css(btn_hover)}; }}"
            f"QPushButton:pressed {{ background: {_css(btn_press)}; }}")

        c_title = t.glass_text if self._glass else t.text
        c_dim = t.glass_text_dim if self._glass else t.text_dim
        self.lbl_title.setFont(ui_font(13, weight=QFont.Weight.DemiBold))
        self.lbl_title.setStyleSheet(
            f"color: {c_title.name()}; background: transparent;")
        self.lbl_time.setFont(ui_font(11))
        self.lbl_time.setStyleSheet(
            f"color: {c_dim.name()}; background: transparent;")
        self.lbl_empty.setFont(ui_font(11))
        self.lbl_empty.setStyleSheet(
            f"color: {c_dim.name()}; background: transparent;")

        # 「显示主界面」是唯一的主操作：系统强调色胶囊 + 一点渐变厚度
        self.btn_main.setFont(ui_font(12, weight=QFont.Weight.DemiBold))
        self.btn_main.setStyleSheet(
            f"QPushButton {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1,"
            f" stop:0 {accent_top}, stop:1 {accent_bottom});"
            f" color: #FFFFFF; border: none;"
            f" border-radius: {_BTN_H // 2}px; padding: 2px 16px; }}"
            f"QPushButton:hover {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1,"
            f" stop:0 {accent_top}, stop:1 {accent_top}); }}")

        # 授权警告：橙色**文字**按钮（不做实心，避免抢主操作），左对齐贴着
        # 面板边距 —— 和上面的设备行同一条视觉轴，不是居中飘着的孤儿按钮
        self.btn_access.setFont(ui_font(11, weight=QFont.Weight.Medium))
        self.btn_access.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none;"
            f" color: {t.batt_warn.name()}; padding: 2px 4px; text-align: left; }}"
            f"QPushButton:hover {{ text-decoration: underline; }}")

    # ---------------------------------------------------------------- 数据
    def set_states(self, states: list[DeviceState]):
        """重建设备行（设备数量变化时布局要跟着变，所以按需重建）。"""
        for row in self._rows:
            self._rows_layout.removeWidget(row)
            row.setParent(None)
            row.deleteLater()
        self._rows = []
        for i, st in enumerate(states):
            row = _Row(self.theme, st, divider=i < len(states) - 1)
            row.set_glass(self._glass)
            self._rows.append(row)
            self._rows_layout.addWidget(row)
            # 新建的子控件默认是「隐藏」状态，布局会把它们当空的跳过；面板
            # 已经显示时这一跳要等到事件循环才补上，于是 _fit() 当场算出的
            # 高度是旧的、内容被裁掉（实测两行设备给了 0 行的高度）
            row.show()
        self.lbl_empty.setVisible(not states)
        # 授权缺失：只要有一台设备因没授权读不到，就把入口露出来。
        # 显隐作用在外层 wrapper 上，按钮自己不动 —— 只 hide 按钮的话
        # wrapper 仍占着高度，面板底部会空出一截。
        denied = any(s.reading is not None and s.reading.status == ST_NO_ACCESS
                     for s in states)
        self._access_wrap.setVisible(denied)
        self.lbl_time.setText(time.strftime("%H:%M", time.localtime()))
        self._fit()

    def set_refreshing(self):
        """手动刷新的即时反馈（扫描要等设备回包，不给反馈会以为按钮坏了）。

        收尾由 set_states 负责：新一轮结果到达时会把时间戳写回去。
        """
        self.lbl_time.setText("正在刷新…")

    # ---------------------------------------------------------------- 显示
    def _fit(self):
        """按内容撑开面板（高度由行数决定，不写死）。

        必须先让布局真正重算：刚重建完设备行时各层 sizeHint 都还是上一轮的
        缓存，直接读会按旧高度显示、内容被裁（实测按「空 / 1 行 / 4 行」顺序
        重建得到 178 / 122 / 152，全是错的）。顺序也有讲究 —— 先激活行布局
        并让 rows_host 重新上报尺寸，再激活面板布局，否则上层仍读旧缓存。
        """
        self._panel.setFixedWidth(_WIDTH)
        self.setFixedWidth(_WIDTH)
        self._rows_layout.activate()
        self._rows_host.updateGeometry()
        self._panel.layout().activate()
        self.setFixedHeight(self._panel.sizeHint().height())

    def _anchor(self):
        """贴在菜单栏图标**正下方**展开，像系统下拉菜单，而不是右上角浮窗。

        优先用 ``QSystemTrayIcon.geometry()``；它在部分 macOS 版本上会返回空
        矩形，这时退回「点击那一刻的鼠标位置」—— 用户点的是状态栏图标，鼠标
        就在图标上，比退回屏幕右上角准确得多。只有连鼠标位置都没有（例如
        程序主动调用）才退回右上角贴边。
        """
        geo = QApplication.primaryScreen().availableGeometry()
        tray = self.anchor_rect
        if tray is not None and tray.width() > 0:
            cx = tray.center().x()
        elif self.anchor_point is not None:
            cx = self.anchor_point.x()
        else:
            cx = None
        if cx is None:
            x = geo.right() - self.width() - 12
        else:
            # 窗口就是面板本体（不再有投影留白），居中直接减半宽即可；
            # 旧版多加了 16 点投影留白，面板会整体偏右。
            x = cx - self.width() // 2
            x = min(max(geo.left() + 8, x), geo.right() - self.width() - 8)
        self.move(int(x), int(geo.top() + 6))

    def _sync_appearance(self):
        """窗口外观（深/浅）要和主题说同一句话：玻璃材质按它挑明暗。"""
        native.set_window_appearance(int(self.winId()), self.theme.name == THEME_DARK)

    def _install_backdrop(self):
        """窗口显示后才有 NSView：这时才能把系统玻璃插到它下面。"""
        kind = self._backdrop.attach(self)
        glass = kind is not None
        if glass != self._glass:
            self._glass = glass
            self._panel.set_glass(glass)
            for row in self._rows:
                row.set_glass(glass)
            self._apply_theme()
        self._sync_appearance()

    def show_panel(self):
        self._fit()
        self._anchor()
        # 先挂玻璃再显示：show() 的第一帧就是玻璃。反过来做的话第一帧画的
        # 是不透明兜底色，会闪一下（深色主题下尤其明显）
        self._install_backdrop()
        self.show()
        self.raise_()
        # 必须把应用真正激活一次，否则面板里的按钮点不动：辅助应用（无 Dock
        # 图标）默认不是前台，macOS 会把落在非前台窗口上的第一次点击当成
        # 「激活这个应用」吃掉 —— 用户看到的就是「点显示主界面没反应」。
        # 系统自己的菜单/popover 也是这么做的（弹出即成为前台）。
        native.activate_window(int(self.winId()))
        # Qt 在真正显示时才把视图挂上窗口，所以显示后再确认一次
        self._install_backdrop()
