"""应用装配：QApplication + 菜单栏图标 + 扫描器接线。"""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QAction, QCursor
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from app.core import access as perm
from app.core import autostart
from app.core.macos import activate_window, become_accessory_app
from app.core.settings import AppSettings
from app.engine.models import (ST_NO_ACCESS, ST_NO_API, ST_OK, ST_SLEEPING,
                               friendly_name)
from app.engine.scanner import BatteryScanner, DeviceState
from app.hid.core import input_access, request_input_access
from app.ui.main_window import MainWindow, TITLE
from app.ui.native_icon import apply_status_icon, battery_icon
from app.ui.theme import THEME_AUTO, Theme, resolve_theme, system_is_dark
from app.ui.toast import Toast
from app.ui.tray_popup import TrayPopup
from app.ui.widgets import GlassMenu

log = logging.getLogger("ui.app")


class BatteryApp(QObject):
    """应用总控。"""

    # 扫描结果信号（扫描线程 -> 主线程）
    states_ready = Signal(list)

    def __init__(self, settings: AppSettings, silent: bool = False):
        super().__init__()
        self.settings = settings
        # 常驻菜单栏工具：只在菜单栏留图标，不占 Dock / Cmd-Tab
        if not become_accessory_app():
            log.info("仍以普通应用身份运行（Dock 里会看到图标）")
        # 静默启动（开机自启）：只驻留菜单栏，不弹主窗口、不弹提示
        self.silent = silent
        # 首轮扫描不弹低电量 toast（刚开机就蹦窗太吵）
        self._silent_skip_alert = silent
        # 自启路径自愈：程序挪过位置时自动改写 LaunchAgent 里的参数，避免开机启动失效
        try:
            autostart.sync_path()
        except Exception:
            pass
        self.theme_name = resolve_theme(settings.theme)
        self.scanner = BatteryScanner()
        self.scanner.interval = max(15, settings.refresh_seconds or 60)
        # 扫描线程只发信号，不碰 GUI（Qt 控件只能在主线程操作）
        self.scanner.subscribe(self.states_ready.emit)
        self.states_ready.connect(self._on_states)
        self.window = MainWindow(settings, self.theme_name)
        self.popup = TrayPopup(self.window.theme)
        self.tray = QSystemTrayIcon()
        self._alerted: set[str] = set()
        self._last_states: list = []
        # 「输入监控」授权轮询（仅在未授权时启用）
        self._access_timer = None
        self._restart_pending = False
        self._build_tray()
        # 系统主题变化定时检查
        self._theme_timer = QTimer(self)
        self._theme_timer.timeout.connect(self._check_system_theme)
        self._theme_timer.start(5000)

    # ---------------------------------------------------------------- 菜单栏
    def _build_tray(self):
        # 玻璃菜单：窗口自己不带任何实色矩形，四角不会再有方框黑边
        # 只有两项（用户明确要求）：其余动作都有更直接的入口 ——
        # 电量面板＝左键点图标，刷新＝面板/主界面上的按钮，
        # 授权＝主界面「去授权」和面板里的橙色提示。
        self._menu = GlassMenu(self.window.theme)
        self.act_open = QAction("打开主窗口", self._menu)
        self.act_open.triggered.connect(self._show_window)
        self._menu.addAction(self.act_open)
        self._menu.addSeparator()
        act_quit = QAction("退出", self._menu)
        act_quit.triggered.connect(QApplication.quit)
        self._menu.addAction(act_quit)
        # 菜单栏只留一个图标：系统电池符号，没数据时是半透明空电池
        self._set_tray_icon(dim=True)
        self.tray.setToolTip(f"{TITLE}\n正在扫描…")
        # 不用 setContextMenu：那会让 macOS 在**左键**点击时也把菜单弹出来，
        # 和我们的电量面板同时出现，两个界面叠在一起（用户反馈的正是这个）。
        # 现在左键只出面版，右键（Context）才弹菜单。
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()
        # 状态栏按钮要 tray.show() 之后才存在，图标尺寸的「原生覆盖」放这里
        apply_status_icon(None, dim=True)

    @staticmethod
    def _level_of(state: DeviceState):
        """一台设备用于菜单栏的电量：(percent, charging)，读不到给 (None, False)。"""
        r = state.reading
        if r is None:
            return None, False
        if r.percent is not None and r.status in (ST_OK, ST_SLEEPING):
            return r.percent, bool(r.charging)
        if r.status == ST_SLEEPING and state.last_percent is not None:
            # 休眠时拿不到新读数，沿用最后一次有效值 —— 否则设备一睡，图标就
            # 从「半格」突然跳成「空电池」，看着像掉电了
            return state.last_percent, False
        return None, False

    def _tray_tooltip(self, states: list[DeviceState]) -> str:
        """菜单栏图标只有电池，明细放悬停提示里。"""
        lines = [TITLE]
        for s in states:
            r = s.reading
            name = s.display_name or friendly_name(s.info)
            pct, charging = self._level_of(s)
            if r is None:
                lines.append(f"{name}：等待扫描")
            elif pct is not None:
                text = f"{pct}%（充电中）" if charging else f"{pct}%"
                if r.status == ST_SLEEPING:
                    text += "（休眠，上次读数）"
                lines.append(f"{name}：{text}")
            elif r.status == ST_NO_ACCESS:
                lines.append(f"{name}：需要「输入监控」授权")
            elif r.status == ST_NO_API:
                lines.append(f"{name}：固件未上报电量")
            else:
                lines.append(f"{name}：无电量数据")
        return "\n".join(lines)

    def _update_tray(self, states: list[DeviceState]):
        """按「所有设备里最低的那档电量」更新唯一的菜单栏图标。

        用户要求菜单栏只留软件自己的图标，所以不再按设备类型各放一个；
        取最低值是为了让「哪块快没电」一眼可见。完全没有任何读数时用半透明
        空电池表示「未上报」，和真正的 0% 区分开。
        """
        lowest = None                 # (percent, charging)
        for s in states:
            pct, charging = self._level_of(s)
            if pct is None:
                continue
            if lowest is None or pct < lowest[0]:
                lowest = (pct, charging)
        if lowest is None:
            self._set_tray_icon(dim=True)
        else:
            self._set_tray_icon(lowest[0], lowest[1])
        self.tray.setToolTip(self._tray_tooltip(states) if states
                             else f"{TITLE}\n未检测到设备")

    def _set_tray_icon(self, percent=None, charging: bool = False,
                       dim: bool = False):
        """更新菜单栏图标：先给 Qt 的 QIcon，再换成原生大图。

        Qt 那条链路会把图像压进 22 点方框（图标因此比旁边的系统图标小一号），
        所以紧接着用 ``apply_status_icon`` 直接改 NSStatusBarButton 的 NSImage。
        顺序不能颠倒 —— Qt 在 ``setIcon`` 里写入图像，我们必须在它之后覆盖。
        """
        self.tray.setIcon(battery_icon(percent, charging, dim))
        apply_status_icon(percent, charging, dim)

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:      # 左键：电量面板
            self._toggle_popup()
        elif reason == QSystemTrayIcon.Context:    # 右键：原生菜单
            self._show_menu()
        elif reason == QSystemTrayIcon.DoubleClick:
            self._show_window()

    def _show_menu(self):
        """在鼠标处弹原生菜单（左键已被面板占用，菜单走右键）。"""
        self.popup.close()
        # 菜单也落在右上角状态栏图标附近，先把通知收掉，别和它叠着
        Toast.dismiss_all()
        self._menu.popup(QCursor.pos())

    def _toggle_popup(self):
        if self.popup.isVisible():
            self.popup.close()
            log.info("收起电量面板")
            return
        # 同一时刻只留一个窗口：主窗口正开着的话先收起，否则面板会正好压在
        # 它的右上角，看着像两块界面叠在一起（用户反馈的就是这个）。
        self.window.hide()
        # 低电量通知同样贴右上角，打开面板前先收掉：面板本身就是最直接的
        # 电量展示，没必要再在它上面盖一张通知卡片。
        Toast.dismiss_all()
        # 打开面板时顺带刷一次，避免展示上一次扫描的旧数据
        self.scanner.refresh_now()
        self.popup.set_states(self._last_states)
        # macOS 上 QSystemTrayIcon.geometry() 通常能拿到状态栏图标矩形，
        # 面板就贴着它往正下方展开；偶尔拿不到时用点击那一刻的鼠标位置
        # 兜底（用户点的就是图标，鼠标必然在图标上），不再退回屏幕右上角。
        geo = self.tray.geometry()
        self.popup.anchor_rect = geo if geo.width() > 0 else None
        self.popup.anchor_point = QCursor.pos()
        self.popup.show_panel()
        log.info("打开电量面板")

    def _show_window(self):
        # 面板先关：主窗口和面板不并存，切换而不是叠加
        self.popup.close()
        log.info("打开主界面")
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()
        # accessory 应用不会自动置前，这里显式提一次，避免点了菜单栏却在后台打开
        activate_window(int(self.window.winId()))
        # 用户是「用鼠标点开」这个窗口的，此刻外设必定是醒着的 —— 顺手刷一次，
        # 免得打开窗口看到的是上一轮的「休眠」。
        self.scanner.refresh_now()

    def _manual_refresh(self):
        """「立即刷新」：先给界面一个明确回应，再排一轮扫描。

        面板是 ``Qt::Popup`` 窗口：Qt 会在**任何一次**鼠标点击后自动把它收起，
        连点在自己的按钮上也不例外。于是「立即刷新」看起来像坏了 —— 标题行
        刚写上「正在刷新…」，面板就没了，用户什么反馈都看不到。这里在 Qt 收完
        之后把面板放回来，让它一直显示到新一轮结果到达（``set_states`` 会把
        时间戳写回去）。主界面那个「立即刷新」不受影响：面板本来就没开。
        """
        panel_open = self.popup.isVisible()
        self.window.show_refreshing()
        self.popup.set_refreshing()
        self.scanner.refresh_now()
        if panel_open:
            # 0 毫秒排队即可：Qt 的收起发生在当前这次点击的事件派发末尾，
            # 等事件循环转回来时面板已经 hide 完，这时再 show 不会打架。
            QTimer.singleShot(0, self._restore_popup)

    def _restore_popup(self):
        """刷新点击后把被 Qt 自动收起的面板放回原处（不改几何、不重挂玻璃）。"""
        if not self.popup.isVisible():
            self.popup.show()
            self.popup.raise_()

    def _open_privacy_settings(self):
        """跳转到「隐私与安全性 › 输入监控」，并把「列表里找不到本应用」说清楚。

        先调 IOHIDRequestAccess：正常情况下系统会把本应用登记进该列表（未勾选）。
        但 ad-hoc 签名的开发者版本实测登记不上（tccd 只回 authValue=0，不写记录），
        列表里就会一个可勾的条目都没有 —— 用户看到的是「让我来授权，却没有这个
        应用」。所以这里除了开设置页，还要把「点 ＋ 手动添加」这条路直接讲出来。
        """
        request_input_access()
        perm.open_privacy_pane()
        Toast.notify(self.window.theme, "在「输入监控」里勾选本应用",
                     "列表里没有它时，点列表下方的「+」选中本应用"
                     "（本应用在 /Applications 里，可直接拖进去）")

    # ---------------------------------------------------------------- 数据
    def _on_states(self, states: list[DeviceState]):
        self._last_states = states
        # 自定义设备名注入
        for s in states:
            s.display_name = self.settings.display_name(s.key, None)
        self.window.update_devices(states)
        self.popup.set_states(states)
        # 菜单栏只有一个图标：所有设备里最低的那档电量
        self._update_tray(states)
        self._maybe_restart_for_access(states)
        # 低电量提醒：右下角玻璃 toast 弹窗
        # 静默启动（开机自启）时首轮不弹提示——刚开机就蹦窗属于打扰，
        # 电量状态已体现在菜单栏图标颜色上。这一轮里已经低电的设备记为「已知」，
        # 后续不再补弹（避免开机十秒后又突然冒出来）。之后新增的低电仍正常提醒。
        skip_once = self._silent_skip_alert
        if skip_once:
            self._silent_skip_alert = False
        if self.settings.low_battery_alert:
            threshold = self.settings.low_battery_threshold
            for s in states:
                r = s.reading
                if r and r.status == ST_OK and r.percent is not None and not r.charging \
                        and r.percent <= threshold:
                    if s.key not in self._alerted:
                        self._alerted.add(s.key)
                        # 面板开着时用户正在直接看电量，记为「已阅」但不再弹
                        # 通知：面板与通知都贴右上角，弹了就是两层重叠。
                        # 关掉面板后也不补弹（_alerted 已记），避免一次性
                        # 蹦出一堆积压的提醒。
                        if not skip_once and not self.popup.isVisible():
                            name = s.display_name or friendly_name(s.info)
                            self._show_low_toast(name, r.percent)
                elif r and r.percent is not None and r.percent > threshold + 5:
                    self._alerted.discard(s.key)

    def _show_low_toast(self, name: str, percent: int):
        # percent 传下去：通知左侧的电池图标要和菜单栏同一电量、同一符号
        Toast.notify(self.window.theme, "电量偏低",
                     f"{name} 仅剩 {percent}%，建议充电", percent=percent)

    # ---------------------------------------------------------------- 主题
    def _check_system_theme(self):
        if self.settings.theme != THEME_AUTO:
            return
        want = "dark" if system_is_dark() else "light"
        if want != self.theme_name:
            self.theme_name = want
            self._apply_theme(want)

    def apply_theme(self, theme_name: str):
        self.theme_name = theme_name
        self._apply_theme(theme_name)

    def _apply_theme(self, theme_name: str):
        theme = Theme(theme_name)
        self.window.apply_theme(theme_name)
        self.popup.set_theme(theme)
        if hasattr(self, "_menu"):
            self._menu.apply_theme(theme)
        # 菜单栏图标是模板图，不随主题换色，只需按当前数据重画一遍
        if self._last_states:
            self._update_tray(self._last_states)
        else:
            self._set_tray_icon(dim=True)

    # ---------------------------------------------------------------- 设置变化
    def on_settings_changed(self):
        interval = self.settings.refresh_seconds
        self.scanner.interval = max(15, interval or 60)
        self.apply_theme(resolve_theme(self.settings.theme))

    # ---------------------------------------------------------------- 生命周期
    def run(self):
        self.window.refresh_requested.connect(self._manual_refresh)
        self.window.quit_requested.connect(self._quit)
        self.window.settings_changed.connect(self.on_settings_changed)
        self.window.access_settings_requested.connect(self._open_privacy_settings)
        # 面板是唯一的一级界面：刷新、开主界面、去授权都从面板发起
        self.popup.refresh_requested.connect(self._manual_refresh)
        self.popup.open_main_requested.connect(self._show_window)
        self.popup.access_requested.connect(self._open_privacy_settings)
        # 开机自启（launchd）与实际状态同步
        if self.settings.autostart and not autostart.is_enabled():
            autostart.set_enabled(True)
        # 读 HID 设备要「输入监控」授权。从终端跑时继承终端的授权，打包成
        # .app 后没有授权就会被系统静默拒绝（返回 kIOReturnExclusiveAccess），
        # 表现得像"设备一直休眠"。这里主动申请一次，让系统把本应用登记进
        # 授权列表；用户拒绝过就不会再弹，界面会提示去哪里打开。
        access = input_access()
        log.info("输入监控授权：%s", access)
        if access != "granted":
            request_input_access()
            log.info("已申请输入监控授权，当前状态：%s", input_access())
            # 用户在系统设置里勾选后，运行中的进程不一定立刻可用（实测勾完
            # 仍被拒），所以盯着状态：一变成 granted 就补扫一轮，若这轮还是
            # 「需授权」就自动重启自身，不让用户自己去关再开。
            self._access_timer = QTimer(self)
            self._access_timer.timeout.connect(self._poll_access)
            self._access_timer.start(2000)
        self.scanner.start()
        if self.silent:
            # 开机自启：不弹主窗口，只靠菜单栏图标体现存在感
            # 但仍要建立窗口几何（不显示），保证点「打开主窗口」时尺寸正确
            self.window.ensurePolished()
            log.info("静默启动：主窗口保持隐藏，仅菜单栏驻留图标")
        else:
            self.window.show()

    def _poll_access(self):
        """盯住「输入监控」授权状态，一到位就先补扫、必要时自动重启。"""
        cur = input_access()
        if cur != "granted":
            return
        self._access_timer.stop()
        log.info("已获得「输入监控」授权，补扫一轮")
        self._restart_pending = True
        self.scanner.refresh_now()

    def _maybe_restart_for_access(self, states: list[DeviceState]):
        """授权到手但本轮仍读不到设备 → 说明要重开进程才生效，自动重启。"""
        if not self._restart_pending:
            return
        self._restart_pending = False
        if not any(s.reading is not None and s.reading.status == ST_NO_ACCESS
                   for s in states):
            return
        if not perm.relaunch():
            return
        Toast.notify(self.window.theme, "已获得授权",
                     "应用会重启一次让授权生效，稍等即可读到电量")
        log.info("授权已生效于新进程前，安排自动重启")
        QTimer.singleShot(1500, QApplication.quit)

    def _quit(self):
        if self._access_timer is not None:
            self._access_timer.stop()
        self.scanner.stop()
        QApplication.quit()
