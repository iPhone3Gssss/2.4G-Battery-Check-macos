"""主题与配色（浅色 / 深色 / 跟随系统）。"""
from __future__ import annotations

import ctypes

from PySide6.QtGui import QColor, QFont


def ui_font(size: float = 0, bold: bool = False,
            weight: QFont.Weight | None = None,
            tabular: bool = False) -> QFont:
    """取系统 UI 字体并指定字号。

    不能用 QFont("Segoe UI")：macOS 没有该字体，Qt 会退到 Helvetica，
    中文字形的回退链也随之变得不可控。留空族名即继承 QApplication 的系统
    字体（实测 family 为 ``.AppleSystemUIFont``，即 SF Pro，中文自动回退
    到苹方），中英文都正确。

    ``weight`` 用于 macOS 26 那套字重层级（标题 Semibold 600、正文 Medium
    500）—— ``bold=True`` 只能给到 700，用在 13 点上会比系统弹窗重一档。
    ``tabular`` 打开等宽数字，电量百分比跳动时数字不会左右抖。
    """
    f = QFont()
    if size:
        f.setPointSizeF(size)
    if weight is not None:
        f.setWeight(weight)
    else:
        f.setBold(bold)
    if tabular:
        try:
            f.setFeature(QFont.Tag("tnum"), 1)
        except (AttributeError, TypeError):     # Qt < 6.7 没有 font feature
            pass
    return f

THEME_LIGHT = "light"
THEME_DARK = "dark"
THEME_AUTO = "auto"

_cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
_cf.CFPreferencesCopyAppValue.restype = ctypes.c_void_p
_cf.CFPreferencesCopyAppValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_cf.CFStringCreateWithCString.restype = ctypes.c_void_p
_cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
_cf.CFStringGetCString.restype = ctypes.c_bool
_cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long,
                                   ctypes.c_uint32]
_cf.CFGetTypeID.restype = ctypes.c_ulong
_cf.CFStringGetTypeID.restype = ctypes.c_ulong
_cf.CFRelease.argtypes = [ctypes.c_void_p]


def _cfstr(text: str) -> ctypes.c_void_p:
    return _cf.CFStringCreateWithCString(None, text.encode(), 0x08000100)


def system_is_dark() -> bool:
    """读 GlobalDomain 的 AppleInterfaceStyle 判断系统深色模式（原生 CoreFoundation）。"""
    value = None
    try:
        key = _cfstr("AppleInterfaceStyle")
        value = _cf.CFPreferencesCopyAppValue(key, _cfstr("NSGlobalDomain"))
        if not value or _cf.CFGetTypeID(value) != _cf.CFStringGetTypeID():
            return False
        buf = ctypes.create_string_buffer(64)
        if not _cf.CFStringGetCString(value, buf, 64, 0x08000100):
            return False
        return buf.value.decode("utf-8", "replace") == "Dark"
    except Exception:
        return False
    finally:
        if value:
            _cf.CFRelease(value)


def resolve_theme(setting: str) -> str:
    if setting == THEME_AUTO:
        return THEME_DARK if system_is_dark() else THEME_LIGHT
    return setting


class Theme:
    """一套完整的界面颜色（macOS 系统配色）。

    主窗口仍是**不透明**的：原生标题栏 + 实色底，卡片/面板各自实色。
    菜单栏下拉面板是唯一例外 —— 它背后挂系统原生材质
    （``NSGlassEffectView`` / ``NSVisualEffectView``，见 ``app/core/vibrancy.py``），
    所以下面额外备了一组**带 alpha** 的玻璃薄色与边缘反光色；Qt 只叠这层薄色，
    真正的模糊由系统画，并按窗口 appearance 自动挑明暗。用 QPainter 自己叠
    alpha 假装玻璃是行不通的：既采不到窗口背后的画面，深色文字落在浅色桌面上
    也会糊成一片。
    """

    def __init__(self, name: str):
        self.name = name
        if name == THEME_DARK:
            self.window_bg = QColor("#1E1E1E")       # 窗口底
            self.card_bg = QColor("#2C2C2E")         # 设备卡片
            self.panel_bg = QColor("#2A2A2C")        # 设置面板
            self.card_border = QColor("#3A3A3C")
            self.text = QColor("#F5F5F7")
            self.text_dim = QColor("#A1A1A6")
            self.text_faint = QColor("#7C7C80")
            self.btn_bg = QColor("#3A3A3C")
            self.btn_hover = QColor("#48484A")
            self.btn_text = QColor("#F5F5F7")
            self.seg_track = QColor("#3A3A3C")       # 分段控件底槽
            self.seg_thumb = QColor("#636366")       # 选中段
            self.seg_thumb_text = QColor("#FFFFFF")
            self.tray_bg = QColor("#2C2C2E")         # 菜单栏面板 / 通知
            self.tray_border = QColor("#3F3F42")
            self.divider = QColor("#3A3A3C")
            # ---- 液态玻璃（面板背后有系统材质时叠在这层之上）----
            # 用 NSGlassEffectView 的 **Clear** 样式，所以这层染色必须很淡：
            # alpha 一高就把「看得清背后」变成「磨砂白底」了
            self.glass_tint_top = QColor(46, 46, 50, 158)
            self.glass_tint_bottom = QColor(28, 28, 32, 140)
            self.glass_edge_top = QColor(255, 255, 255, 82)
            self.glass_edge_soft = QColor(255, 255, 255, 30)
            self.glass_edge_bottom = QColor(255, 255, 255, 16)
            self.glass_btn_bg = QColor(255, 255, 255, 30)
            self.glass_btn_hover = QColor(255, 255, 255, 52)
            self.glass_btn_press = QColor(255, 255, 255, 72)
            self.glass_btn_border = QColor(255, 255, 255, 40)
            self.glass_text = QColor("#FFFFFF")
            self.glass_text_dim = QColor("#DCDCE2")
            self.glass_text_faint = QColor("#B4B4BC")
        else:
            self.window_bg = QColor("#ECECEC")       # macOS 窗口灰
            self.card_bg = QColor("#FFFFFF")
            self.panel_bg = QColor("#FFFFFF")
            self.card_border = QColor("#D9D9DC")
            self.text = QColor("#1D1D1F")
            self.text_dim = QColor("#6E6E73")
            self.text_faint = QColor("#8A8A8E")
            self.btn_bg = QColor("#FFFFFF")
            self.btn_hover = QColor("#F4F4F6")
            self.btn_text = QColor("#1D1D1F")
            self.seg_track = QColor("#E3E3E5")
            self.seg_thumb = QColor("#FFFFFF")
            self.seg_thumb_text = QColor("#1D1D1F")
            self.tray_bg = QColor("#FFFFFF")
            self.tray_border = QColor("#D6D6D8")
            self.divider = QColor("#E5E5E7")
            # ---- 液态玻璃（面板背后有系统材质时叠在这层之上）----
            # Clear 玻璃：白色只留一层薄薄的反光，透出背后画面
            self.glass_tint_top = QColor(255, 255, 255, 58)
            self.glass_tint_bottom = QColor(248, 249, 252, 40)
            self.glass_edge_top = QColor(255, 255, 255, 235)
            self.glass_edge_soft = QColor(255, 255, 255, 110)
            self.glass_edge_bottom = QColor(0, 0, 0, 30)
            self.glass_btn_bg = QColor(255, 255, 255, 120)
            self.glass_btn_hover = QColor(255, 255, 255, 185)
            self.glass_btn_press = QColor(0, 0, 0, 22)
            self.glass_btn_border = QColor(0, 0, 0, 28)
            self.glass_text = QColor("#1D1D1F")
            self.glass_text_dim = QColor("#55555A")
            self.glass_text_faint = QColor("#7A7A80")

        # 电量颜色：macOS 系统色（绿 / 橙 / 红）
        # 菜单/列表选中态：macOS 的 accent blue（浅色 #007AFF、深色 #0A84FF）
        self.accent = QColor("#007AFF" if name == THEME_LIGHT else "#0A84FF")
        self.batt_ok = QColor("#34C759" if name == THEME_LIGHT else "#32D74B")
        self.batt_warn = QColor("#FF9F0A")
        self.batt_low = QColor("#FF3B30")
        self.batt_unknown = QColor("#AEAEB2" if name == THEME_LIGHT else "#636366")
        self.charge_on = QColor("#34C759" if name == THEME_LIGHT else "#32D74B")
        self.low_threshold = 20   # 可由设置覆盖（颜色分级与报警用同一定值）

    def battery_color(self, percent, status: str = "ok") -> QColor:
        if status != "ok" or percent is None:
            return self.batt_unknown
        if percent >= 50:
            return self.batt_ok
        if percent >= self.low_threshold:
            return self.batt_warn
        return self.batt_low

    def _c(self, color: QColor) -> str:
        """带 alpha 的颜色串（半透明色 name() 会丢 alpha 变纯色）。"""
        return color.name(QColor.HexArgb)

    def stylesheet(self) -> str:
        """主窗口的全局样式。

        只保留真正存在的控件：设置项全部用自绘的 SegmentedControl，应用里没有
        QComboBox / QSpinBox / QCheckBox，也没有任何 QToolTip（悬停气泡在深色
        主题下和系统观感对不上，已按用户要求去掉）—— 给不存在的控件写规则只会
        让下一处改动误以为「这些控件某处还在用」。
        """
        return f"""
        QWidget {{ color: {self.text.name()}; }}
        QPushButton {{ background: {self._c(self.btn_bg)}; color: {self.btn_text.name()};
                    border: 1px solid {self._c(self.card_border)}; border-radius: 7px;
                    padding: 5px 14px; font-size: 12px; }}
        QPushButton:hover {{ background: {self._c(self.btn_hover)}; }}
        QPushButton:pressed {{ background: {self._c(self.seg_track)}; }}
        """
