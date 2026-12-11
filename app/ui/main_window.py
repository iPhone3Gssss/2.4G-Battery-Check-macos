"""主窗口：macOS 原生标题栏 + 不透明内容区。"""
from __future__ import annotations

import logging
import os
import time

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QIcon, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (QApplication, QGridLayout, QHBoxLayout,
                               QLabel, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from app.core.autostart import is_enabled as autostart_enabled, set_enabled
from app.core.macos import set_window_appearance
from app.core.paths import APP_VERSION, resource_path
from app.core.settings import APP_TITLE, LOW_THRESHOLD_OPTIONS, REFRESH_OPTIONS, THEME_OPTIONS
from app.engine.models import (ST_NO_ACCESS, ST_SLEEPING, friendly_name)
from app.engine.scanner import DeviceState
from app.ui.theme import THEME_LIGHT, Theme, resolve_theme
from app.ui.widgets import CARD_H, CARD_W, DeviceCard, SegmentedControl

log = logging.getLogger("ui.main")

TITLE = APP_TITLE

_ICON_PATH = resource_path("app.png")


class MainWindow(QWidget):
    refresh_requested = Signal()
    quit_requested = Signal()
    settings_changed = Signal()
    # 没拿到「输入监控」授权时，底栏会出现「去授权」，点了走这里
    access_settings_requested = Signal()

    def __init__(self, settings, theme_name: str = THEME_LIGHT):
        super().__init__()
        self.settings = settings
        self.theme = Theme(resolve_theme(settings.theme))
        self._cards: dict[str, DeviceCard] = {}
        self._states: list[DeviceState] = []
        self._last_update = 0.0
        self._user_resized = False
        self._auto_resizing = False

        self.setWindowTitle(TITLE)
        # 用系统原生窗口框架：左上角是 macOS 的交通灯按钮（关/最小化/缩放），
        # 圆角、阴影、拖动、双击标题栏缩放全由窗口服务器负责，比自己画一遍靠谱。
        self.setWindowFlags(Qt.Window | Qt.WindowCloseButtonHint
                            | Qt.WindowMinimizeButtonHint
                            | Qt.WindowFullscreenButtonHint)
        self.setMinimumSize(560, 420)
        self.resize(660, 600)
        if os.path.exists(_ICON_PATH):
            self.setWindowIcon(QIcon(_ICON_PATH))
        self.setStyleSheet(self.theme.stylesheet())
        self._apply_window_bg()

        self._build_ui()
        self._rebuild_styles()
        # 无 Dock、无应用菜单的辅助应用不会有默认的 Cmd+W / Cmd+Q，自己补上
        QShortcut(QKeySequence.StandardKey.Close, self, self.hide)
        QShortcut(QKeySequence.StandardKey.Quit, self, self.quit_requested.emit)

    # ---------------------------------------------------------------- UI 构建
    def _compact(self, seg: SegmentedControl) -> QWidget:
        """分段按钮紧凑排布（不被 grid 拉伸铺满）。"""
        holder = QWidget()
        hl = QHBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(seg)
        hl.addStretch(1)
        return holder

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 内容区 ----
        content = QWidget()
        self._content = content   # 供 _auto_height 读取真实高度
        cl = QVBoxLayout(content)
        cl.setContentsMargins(20, 16, 20, 14)
        cl.setSpacing(12)
        # 内容容器不画底：底色由窗口调色板提供（不透明）
        content.setAutoFillBackground(False)
        content.setStyleSheet("background: transparent;")

        # 标题在系统标题栏里，这里只放一行状态摘要
        self.subtitle = QLabel("正在扫描设备…")
        self.subtitle.setStyleSheet(
            f"color: {self.theme.text_dim.name()}; font-size: 12px;")
        cl.addWidget(self.subtitle)

        # 设备卡片网格。卡片自己会滚动，**设置面板和底栏不动** ——
        # 之前整块内容塞进一个滚动区，设备一多（6 台起）设置面板就被推到
        # 折叠线以下，用户以为界面缺了一块。
        self.cards_host = QWidget()
        self.cards_layout = QGridLayout(self.cards_host)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(12)
        self.cards_layout.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.cards_scroll = QScrollArea()
        self.cards_scroll.setWidgetResizable(True)
        self.cards_scroll.setFrameShape(QScrollArea.NoFrame)
        self.cards_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.cards_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.cards_scroll.viewport().setAutoFillBackground(False)
        self.cards_scroll.viewport().setStyleSheet("background: transparent;")
        self.cards_scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollArea > QWidget > QWidget { background: transparent; }"
            "QScrollBar:vertical { background: transparent; width: 8px; margin: 2px 2px 2px 0; }"
            "QScrollBar::handle:vertical { background: rgba(128,128,128,110);"
            " border-radius: 4px; min-height: 32px; }"
            "QScrollBar::handle:vertical:hover { background: rgba(128,128,128,170); }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }")
        self.cards_scroll.setWidget(self.cards_host)
        # 卡片再多也不许把窗口撑破：给scroll 一个能收缩的下限，多出来的滚动。
        # 一台都没读到时直接隐藏 —— 否则窗口中间会留一块 224 点高的空白。
        self.cards_scroll.setMinimumHeight(0)
        self.cards_scroll.setVisible(False)
        cl.addWidget(self.cards_scroll, 1)

        # ---- 设置面板（左标签 + 分段控件，macOS 风格）----
        panel = QWidget()
        panel.setObjectName("settingsPanel")
        self._panel = panel
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(16, 12, 16, 12)
        pl.setSpacing(10)

        self.lbl_settings = QLabel("设置")
        self.lbl_settings.setStyleSheet(
            f"color: {self.theme.text.name()}; font-size: 13px; font-weight: bold;")
        pl.addWidget(self.lbl_settings)

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(12)
        lbl_col = 150   # 标签列宽

        def _lbl(text):
            w = QLabel(text)
            w.setStyleSheet(f"color: {self.theme.text_dim.name()}; font-size: 12px;")
            w.setFixedWidth(lbl_col)
            return w

        # 立即刷新（放标题右侧）；不再挂 tooltip —— 悬停气泡和系统主题对不上，
        # 用户也明确说过不需要
        self.btn_refresh2 = QPushButton("立即刷新")
        self.btn_refresh2.clicked.connect(self.refresh_requested.emit)

        # 刷新间隔
        self.seg_refresh = SegmentedControl(REFRESH_OPTIONS)
        _refresh_values = [v for _, v in REFRESH_OPTIONS]
        self.seg_refresh.set_value(self.settings.refresh_seconds
                                   if self.settings.refresh_seconds in _refresh_values else 60)
        self.seg_refresh.value_changed.connect(self._on_refresh_changed)
        row_refresh = QHBoxLayout()
        row_refresh.addWidget(self.seg_refresh)
        row_refresh.addSpacing(16)
        row_refresh.addWidget(self.btn_refresh2)
        row_refresh.addStretch(1)
        grid.addWidget(_lbl("刷新间隔"), 0, 0)
        grid.addLayout(row_refresh, 0, 1)

        # 低电量提醒（开关 + 阈值同一行）
        self.seg_alert = SegmentedControl([("开", True), ("关", False)])
        self.seg_alert.set_value(self.settings.low_battery_alert)
        self.seg_alert.value_changed.connect(self._on_alert_toggled)
        self.seg_low = SegmentedControl([(f"{v}%", v) for v in LOW_THRESHOLD_OPTIONS])
        low = self.settings.low_battery_threshold
        self.seg_low.set_value(min(LOW_THRESHOLD_OPTIONS, key=lambda v: abs(v - low)))
        self.seg_low.value_changed.connect(self._on_low_threshold_changed)
        row_alert = QHBoxLayout()
        row_alert.setSpacing(14)
        row_alert.addWidget(self.seg_alert)
        row_alert.addWidget(self.seg_low)
        row_alert.addStretch(1)
        grid.addWidget(_lbl("低电量提醒"), 1, 0)
        grid.addLayout(row_alert, 1, 1)

        # 开机自启：以 launchd 的实际状态为准（用户可能在系统里手动删过 plist）
        real_autostart = autostart_enabled()
        self.settings.autostart = real_autostart
        self.seg_autostart = SegmentedControl([("开", True), ("关", False)])
        self.seg_autostart.set_value(real_autostart)
        self.seg_autostart.value_changed.connect(self._on_autostart_toggled)
        grid.addWidget(_lbl("开机自启"), 2, 0)
        grid.addWidget(self._compact(self.seg_autostart), 2, 1)

        # 主题
        self.seg_theme = SegmentedControl(THEME_OPTIONS)
        self.seg_theme.set_value(self.settings.theme)
        self.seg_theme.value_changed.connect(self._on_theme_changed)
        grid.addWidget(_lbl("主题"), 3, 0)
        grid.addWidget(self._compact(self.seg_theme), 3, 1)

        grid.setColumnStretch(1, 1)
        grid.setVerticalSpacing(14)
        for seg in (self.seg_refresh, self.seg_low, self.seg_autostart,
                    self.seg_alert, self.seg_theme):
            seg.set_theme(self.theme)
        pl.addLayout(grid)

        hint = QLabel("菜单栏图标：左键打开电量面板（面板里可回到本界面）；"
                      "重命名设备：右键设备卡片")
        hint.setStyleSheet(f"color: {self.theme.text_faint.name()}; font-size: 11px;")
        pl.addWidget(hint)

        row3 = QHBoxLayout()
        row3.addStretch(1)
        # macOS 不用整块红按钮表达「退出」；暗红文字按钮是 Finder/系统设置的惯用写法
        self.btn_quit = QPushButton("退出程序")
        self.btn_quit.setCursor(Qt.PointingHandCursor)
        self.btn_quit.clicked.connect(self.quit_requested.emit)
        row3.addWidget(self.btn_quit)
        pl.addLayout(row3)
        cl.addWidget(panel)

        # ---- 底部状态 ----
        self.footer = QLabel("等待扫描…")
        self.footer.setStyleSheet(f"color: {self.theme.text_faint.name()}; font-size: 11px;")
        # 授权缺失时底栏右侧浮出一个「去授权」链接式按钮：光写一句「去哪哪哪
        # 打开」用户还得自己找路，给个直达入口才算把话说完整。
        self.btn_access = QPushButton("去授权")
        self.btn_access.setCursor(Qt.PointingHandCursor)
        self.btn_access.setFlat(True)
        self.btn_access.clicked.connect(self.access_settings_requested.emit)
        self.btn_access.hide()
        # 版本号放右下角：和底栏其余文字同一行、同样的淡色小字，不抢注意力，
        # 但用户要确认「装的是哪一版」时不用翻 Info.plist
        self.lbl_version = QLabel(f"v{APP_VERSION}")
        self.lbl_version.setTextInteractionFlags(Qt.TextSelectableByMouse)
        foot_row = QHBoxLayout()
        foot_row.setContentsMargins(0, 0, 0, 0)
        foot_row.setSpacing(8)
        foot_row.addWidget(self.footer, 1)
        foot_row.addWidget(self.btn_access, 0)
        foot_row.addWidget(self.lbl_version, 0)
        cl.addLayout(foot_row)

        # 内容区直接铺满窗口：卡片在自己的滚动区里滚，设置面板和底栏永远可见。
        # （旧实现把整块内容塞进一个外层滚动区，设备一多就把设置面板顶到折叠线
        # 以下，看起来像界面缺了一块。）
        root.addWidget(content, 1)

    # ---------------------------------------------------------------- 外观
    def _apply_window_bg(self):
        """把窗口底色设成不透明的系统灰（macOS 内容窗口的观感）。

        不用 stylesheet 的 background：那会连带影响所有子控件；用调色板
        只改窗口自身，卡片/面板各自另有颜色。
        """
        pal = self.palette()
        pal.setColor(QPalette.Window, self.theme.window_bg)
        self.setAutoFillBackground(True)
        self.setPalette(pal)
        # 让窗口服务器把标题栏/交通灯也按当前主题的深浅来画
        set_window_appearance(int(self.winId()), self.theme.name == "dark")

    # ---------------------------------------------------------------- 数据更新
    def show_refreshing(self):
        """手动刷新的即时反馈。

        扫描一轮要等设备回包（休眠时更久），这期间界面什么都不动的话，
        用户会以为按钮坏了。这里先明确回一句「正在刷新」，读到结果后由
        update_devices 恢复。
        """
        self.btn_refresh2.setEnabled(False)
        self.btn_refresh2.setText("刷新中…")
        self.footer.setText("正在刷新…")

    def _display_name(self, st: DeviceState) -> str:
        return st.display_name or friendly_name(st.info)

    def _set_device_name(self, key: str, name: str):
        """卡片原地改名/恢复默认后的落库（名字为空即恢复默认）。"""
        self.settings.set_custom_name(key, name)
        self._refresh_names()

    def _refresh_names(self):
        """把 settings 中的自定义名同步到所有 DeviceState 并刷新显示。"""
        for st in self._states:
            st.display_name = self.settings.display_name(
                st.key, friendly_name(st.info))
        self.update_devices(self._states)

    @staticmethod
    def _has_reading(st: DeviceState) -> bool:
        """这台设备有没有可显示的电量数字。

        休眠设备会沿用上次读到的电量（scanner 填入 percent），所以「休眠 ·
        78%」也算有读数 —— 那是真数据，不是占位符。真正读不到的（固件未上报、
        未授权、无响应）percent 为 None，主界面不列它们。
        """
        return st.reading is not None and st.reading.percent is not None

    def update_devices(self, states: list[DeviceState]):
        # 主界面只列真正读到电量的设备（用户要求）：固件未上报、未授权、无响应
        # 的条目在这里只是噪音。授权提示仍按**全部**设备判断，否则唯一那台设备
        # 被过滤掉之后，「去授权」入口就跟着消失了 —— 用户会卡在没有任何线索
        # 的状态里。
        all_states = states
        states = [s for s in states if self._has_reading(s)]
        self._states = states
        self._last_update = time.time()
        # 手动刷新结束了（读到新一轮结果）：恢复按钮，避免一直卡在「刷新中」
        if not self.btn_refresh2.isEnabled():
            self.btn_refresh2.setEnabled(True)
            self.btn_refresh2.setText("立即刷新")
        seen = set()
        for st in states:
            seen.add(st.key)
            if st.key not in self._cards:
                card = DeviceCard(self.theme, dev_key=st.key)
                card.clicked.connect(lambda k=st.key: self._copy_device_info(k))
                card.renamed.connect(self._set_device_name)
                card.copy_requested.connect(self._copy_device_info)
                idx = len(self._cards)
                self._cards[st.key] = card
                self.cards_layout.addWidget(card, idx // 2, idx % 2)
        # 移除失效卡片
        for key in list(self._cards.keys()):
            if key not in seen:
                card = self._cards.pop(key)
                self.cards_layout.removeWidget(card)
                card.deleteLater()
        self._relayout()
        # 有卡片才显示卡片区（可见性变了要重新算高度）
        has_cards = bool(self._cards)
        if self.cards_scroll.isVisible() != has_cards:
            self.cards_scroll.setVisible(has_cards)
            self.cards_scroll.setMinimumHeight(CARD_H if has_cards else 0)
        for st in states:
            card = self._cards.get(st.key)
            if not card:
                continue
            r = st.reading
            if r is None:
                continue
            conn = "USB" if r.connection == "USB" else "2.4G"
            sub = f"{st.info.key} · {st.info.dongle_name or friendly_name(st.info)}"
            card.set_data(self._display_name(st), sub, conn, r.percent, r.status,
                          st.info.kind, r.charging)
        # 副标题：列出了哪些设备（有读数就算，休眠沿用上次电量的也列）
        names = [self._display_name(st) for st in states if self._has_reading(st)]
        if names:
            shown = " + ".join(names[:3]) + (f" 等 {len(names)} 个" if len(names) > 3 else "")
            self.subtitle.setText(shown)
        elif states:
            self.subtitle.setText("、".join(self._display_name(s) for s in states[:3]))
        elif all_states:
            # 设备是有的，只是这一轮没读到电量：不能说「未检测到设备」
            self.subtitle.setText(f"{len(all_states)} 个设备暂无可读电量数据")
        else:
            self.subtitle.setText("未检测到 2.4G 设备")
        # 底部状态。授权与「有没有设备」按全部设备统计，其余按主界面实际列出的
        # 设备统计 —— 两边口径不同是有意的，混在一起会说「1 个在线」却看不见卡片。
        ok = sum(1 for s in states if s.reading and s.reading.ok)
        sleeping = sum(1 for s in states
                       if s.reading is not None and s.reading.status == ST_SLEEPING)
        no_access = sum(1 for s in all_states
                        if s.reading is not None and s.reading.status == ST_NO_ACCESS)
        t = time.strftime("%H:%M:%S", time.localtime(self._last_update))
        self.btn_access.setVisible(bool(no_access))
        if no_access:
            # 没授权时读不到任何设备，这时候说"休眠"是误导：用户会一直等
            # 一个永远不会自己好的状态。把这个坑说全：授权页里连条目都可能
            # 没有（开发者版本的系统行为），得用「+」手动添加。
            self.footer.setText(
                f"未获得「输入监控」授权（设置里找不到本应用时点「+」添加）· 更新于 {t}")
        elif not states and all_states:
            self.footer.setText(
                f"{len(all_states)} 个设备暂无可读电量（固件未上报或休眠中）· 更新于 {t}")
        elif sleeping:
            self.footer.setText(f"更新于 {t} · {ok} 个在线，{sleeping} 个休眠"
                                f"（用一下设备即可唤醒）")
        elif not all_states:
            self.footer.setText(f"未检测到 2.4G 设备 · 更新于 {t}")
        else:
            self.footer.setText(f"更新于 {t} · 成功读取 {ok}/{len(all_states)} 个设备")
        # 延后一拍再算高度：刚 addWidget 时 sizeHint 还没更新，立即读会拿到旧值
        QTimer.singleShot(0, self._auto_height)

    def _columns(self) -> int:
        """卡片区一行能放几张（1~4，随窗口宽度变）。

        固定两列在窄窗里刚好、在宽窗里却浪费一大截空白；设备多时两列还会把
        窗口拉成一长条。这里按可用宽度算，宽了就多排几列。
        """
        width = self.cards_scroll.viewport().width()
        if width <= 0:
            width = max(1, self.width() - 40)
        gap = self.cards_layout.spacing()
        cols = (width + gap) // (CARD_W + gap)
        return max(1, min(4, int(cols)))

    def _auto_height(self):
        """按内容自适应窗口高度（用户手动缩放过则不打扰）。

        高度 = 固定块（摘要 + 设置面板 + 底栏）+ 卡片区所需高度。卡片区超出
        屏幕时它自己滚动，窗口不再一味长高 —— 设置面板和底栏必须一直看得见。
        """
        if self._user_resized or self.isMaximized():
            return
        lay = self._content.layout()
        if lay:
            lay.activate()
        cols = self._columns()
        rows = (len(self._cards) + cols - 1) // cols if self._cards else 0
        gap = self.cards_layout.spacing()
        cards_h = rows * CARD_H + max(0, rows - 1) * gap if rows else 0
        m = lay.contentsMargins() if lay else None
        fixed = (self.subtitle.sizeHint().height()
                 + self._panel.sizeHint().height()
                 + self.footer.sizeHint().height()
                 + (m.top() + m.bottom() if m else 30)
                 + (lay.spacing() * 3 if lay else 36))
        needed = fixed + cards_h
        # 留出标题栏和底部一点余量，别贴到屏幕边
        avail = self.screen().availableGeometry().height() - 16
        needed = min(needed, avail)
        if abs(self.height() - needed) > 8:
            self._auto_resizing = True   # 防止 resizeEvent 误标为用户缩放
            self.resize(self.width(), needed)
            self._auto_resizing = False

    def _relayout(self):
        """按卡片区可用宽度重排卡片（列数见 _columns）。"""
        cols = self._columns()
        for i, card in enumerate(self._cards.values()):
            self.cards_layout.addWidget(card, i // cols, i % cols)

    def resizeEvent(self, event):
        old = event.oldSize()
        # 首次 show 时 oldSize 无效 (-1,-1)，不是用户缩放，必须排除
        if (not self._user_resized and not self._auto_resizing
                and old.isValid() and old != self.size()):
            self._user_resized = True
        self._relayout()
        super().resizeEvent(event)

    def _copy_device_info(self, key: str):
        st = next((s for s in self._states if s.key == key), None)
        if not st:
            return
        r = st.reading
        pct = f"{r.percent}%" if r and r.percent is not None else "-"
        proto = r.protocol if r else "-"
        text = (f"{self._display_name(st)}\n{st.info.key}\n"
                f"协议: {proto}\n电量: {pct}\n"
                f"集合: {[f'{i.usage_page:04X}:{i.usage:04X}' for i in st.info.vendor_collections]}")
        QApplication.clipboard().setText(text)

    # ---------------------------------------------------------------- 设置事件
    def _on_refresh_changed(self, secs):
        self.settings.refresh_seconds = int(secs)
        self.settings_changed.emit()

    def _on_low_threshold_changed(self, v):
        self.settings.low_battery_threshold = int(v)
        self.theme.low_threshold = int(v)
        self.settings_changed.emit()
        if self._states:
            self.update_devices(self._states)

    def _on_theme_changed(self, theme_name):
        self.settings.theme = str(theme_name)
        self.settings_changed.emit()

    def _on_autostart_toggled(self, checked: bool):
        ok = set_enabled(bool(checked))
        if not ok:
            self.seg_autostart.set_value(autostart_enabled())
        else:
            self.settings.autostart = bool(checked)

    def _on_alert_toggled(self, checked: bool):
        self.settings.low_battery_alert = bool(checked)

    # ---------------------------------------------------------------- 主题
    def apply_theme(self, theme_name: str):
        self.theme = Theme(theme_name)
        self.theme.low_threshold = self.settings.low_battery_threshold
        self.setStyleSheet(self.theme.stylesheet())
        for card in self._cards.values():
            card.theme = self.theme
        self._apply_window_bg()
        self.update()
        self._rebuild_styles()

    def _rebuild_styles(self):
        t = self.theme
        self.subtitle.setStyleSheet(f"color: {t.text_dim.name()}; font-size: 12px;")
        self.footer.setStyleSheet(f"color: {t.text_faint.name()}; font-size: 11px;")
        self.lbl_version.setStyleSheet(
            f"color: {t.text_faint.name()}; font-size: 11px;")
        self.lbl_settings.setStyleSheet(
            f"color: {t.text.name()}; font-size: 13px; font-weight: bold;")
        panel = self.findChild(QWidget, "settingsPanel")
        if panel:
            panel.setStyleSheet(
                f"#settingsPanel {{ background: {t.panel_bg.name()};"
                f" border: 1px solid {t.card_border.name()}; border-radius: 12px; }}")
        self.btn_quit.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none;"
            f" color: {t.batt_low.name()}; font-size: 12px; padding: 4px 6px; }}"
            f"QPushButton:hover {{ text-decoration: underline; }}")
        # 系统链接蓝：浅色用 #007AFF，深色用 #0A84FF（和 macOS 一致）
        link = "#0A84FF" if t.name == "dark" else "#007AFF"
        self.btn_access.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none;"
            f" color: {link}; font-size: 11px; padding: 0 2px; }}"
            f"QPushButton:hover {{ text-decoration: underline; }}")
        for attr in ("seg_refresh", "seg_low", "seg_autostart", "seg_alert", "seg_theme"):
            seg = getattr(self, attr, None)
            if seg:
                seg.set_theme(t)
        if self._states:
            self.update_devices(self._states)
