"""菜单栏图标：自绘的电池符号（栏内、面板、通知共用同一套画法）。

早先取的是 macOS 的 SF Symbol ``battery.*``。问题在档位：系统只有
0/25/50/75/100 五档，9% 只能落到 ``battery.0`` —— 一根全空的轮廓，放在通知里
看着就像图标坏了（用户实拍反馈「不要空心电池图标」）。自绘则可以按真实百分比
填充，并且菜单栏、面板行、通知横幅三处的形状完全一致。

尺寸有两层，别混在一起：

* ``battery_icon()`` 交给 ``QSystemTrayIcon`` 的 QIcon —— Qt 会把它塞进一个
  约 22 点的方框，这是 Qt 的硬上限，给多大都照缩；
* ``apply_status_icon()`` 在 ``setIcon`` 之后直接改 NSStatusBarButton 的
  NSImage —— 这里不受那个方框限制，图标才能真正和旁边的系统图标同尺寸。

后者取不到按钮（未来 macOS 改了视图结构）就什么都不做，画面退回前者那张
22 点图，只是偏小，不会崩、不会空白。
"""
from __future__ import annotations

import ctypes
import logging

from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PySide6.QtGui import (QColor, QIcon, QPainter, QPainterPath, QPen,
                           QPixmap)

from app.core.macos import (_cls, _sel, _send, object_ivar,
                            shared_application)

log = logging.getLogger("ui.icon")

# 两条显示路径的目标宽度（逻辑点）：
#   Qt 那条 22.0 —— Qt 内部就是按 22×22 取图，给更多也是白给；
#   原生按钮 27.0 —— 与旁边的 Wi-Fi（17×12）、控制中心（13×13）同档。
_QT_ICON_WIDTH = 22.0
_STATUS_WIDTH = 27.0

_DPR = 2.0                   # 出图倍率：54×26 像素 → 27×13 点

_image_cache: dict[tuple, int] = {}

# 电池图形**自己画**，不再取 SF Symbols。
# SF 的 battery.* 只有 0/25/50/75/100 五档：9% 只能落到 battery.0 —— 一根全空
# 的轮廓，看着像图标坏了（用户实拍反馈「不要空心电池图标」）。自绘可以按真实
# 百分比填充，而且菜单栏、面板、通知三处共用同一个函数，观感天然一致。
_BATT_RATIO = 25.0 / 53.0    # 高 : 宽（沿用 SF 电池的比例，图标不会变形）
_BATT_NUB = 0.115            # 电极宽度占整个宽度的比例


def battery_glyph_pixmap(percent, charging: bool = False,
                         width_pt: float = 27.0,
                         color: QColor | None = None,
                         dim: bool = False) -> QPixmap:
    """画一个电池：外轮廓 + 电极 + 按真实百分比填充。

    ``percent`` 为 None 表示「还没读到电量」—— 只画轮廓并整体变淡，和 0% 区分。
    ``color`` 不给时用黑色 / 白色模板（菜单栏由系统按 alpha 染色）。
    """
    h = max(4.0, width_pt * _BATT_RATIO)
    pm = QPixmap(max(1, int(round(width_pt * _DPR))),
                 max(1, int(round(h * _DPR))))
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(_DPR, _DPR)

    ink = QColor(color) if color is not None else QColor(0, 0, 0)
    if dim:
        ink.setAlpha(90)
    stroke = max(1.0, width_pt / 19.0)
    nub_w = width_pt * _BATT_NUB
    body = QRectF(stroke / 2, stroke / 2,
                  width_pt - nub_w - stroke / 2, h - stroke)

    p.setPen(QPen(ink, stroke))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(body, h / 4.2, h / 4.2)

    p.setPen(Qt.NoPen)
    p.setBrush(ink)
    p.drawRoundedRect(QRectF(body.right() + stroke / 2, h / 2 - h * 0.17,
                             nub_w, h * 0.34), nub_w / 3, nub_w / 3)

    level = 100.0 if charging else (
        0.0 if percent is None else max(0.0, min(100.0, float(percent))))
    if level > 0:
        inner = body.adjusted(stroke * 1.5, stroke * 1.5,
                              -stroke * 1.5, -stroke * 1.5)
        inner.setWidth(max(0.0, inner.width() * level / 100.0))
        if inner.width() > 0.4:
            p.drawRoundedRect(inner, 1.1, 1.1)

    if charging:
        # 闪电用「挖空」画：清掉填充的一块，模板图里就是一个透明的闪电形
        cx, cy = body.center().x(), body.center().y()
        k = body.height() * 0.40
        bolt = QPainterPath()
        bolt.moveTo(cx + k * 0.28, cy - k)
        bolt.lineTo(cx - k * 0.46, cy + k * 0.12)
        bolt.lineTo(cx - k * 0.04, cy + k * 0.12)
        bolt.lineTo(cx - k * 0.26, cy + k)
        bolt.lineTo(cx + k * 0.48, cy - k * 0.18)
        bolt.lineTo(cx + k * 0.04, cy - k * 0.18)
        bolt.closeSubpath()
        p.setCompositionMode(QPainter.CompositionMode_Clear)
        p.fillPath(bolt, QColor(0, 0, 0))
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)

    p.end()
    pm.setDevicePixelRatio(_DPR)
    return pm


def battery_icon(percent=None, charging: bool = False,
                 dim: bool = False) -> QIcon:
    """交给 ``QSystemTrayIcon`` 的图标（Qt 会再压进 22 点方框）。

    percent 为 None 表示没有电量数据：仍用系统的空电池符号，但把整个图标
    降到 45% 不透明度 —— 这样既保持系统观感，又和「真的是 0%」区分开。
    """
    icon = QIcon(battery_glyph_pixmap(percent, charging,
                                     _QT_ICON_WIDTH, dim=dim))
    icon.setIsMask(True)        # 模板图：系统按 alpha 染成黑/白
    return icon


# ------------------------------------------------------------------ 原生按钮
#
# Qt 的托盘图标不给 NSStatusItem 的句柄，而它转 QIcon→NSImage 时固定按 22 点
# 取图，所以光靠 QIcon 永远做不出「和旁边图标一样大」。这里沿 AppKit 自己的
# 视图树把那个按钮找出来，直接换一张更大的 NSImage。
#
# 只用公开方法（windows / contentView / subviews / setImage: / setSize:），
# 连类名都不比对 —— 只认「同时支持 setImage: 和 setImagePosition: 的视图」，
# 因为本进程里只有状态栏按钮是这个签名（Qt 的视图全是 QNSView，不响应
# 这两个选择器）。找不到就返回 False，调用方退回 Qt 那张 22 点图。

class _NSSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


def _responds(obj: int, selector: str) -> bool:
    if not obj:
        return False
    try:
        ask = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                    restype=ctypes.c_bool)
        return bool(ask(obj, _sel("respondsToSelector:"), _sel(selector)))
    except (OSError, AttributeError, ValueError):
        return False


def _children(ns_view: int) -> list[int]:
    """NSView 的 subviews 列表（拿不到就返回空）。"""
    try:
        get = _send(ctypes.c_void_p, ctypes.c_void_p)
        count_of = _send(ctypes.c_void_p, ctypes.c_void_p, restype=ctypes.c_ulong)
        at = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)
        subs = get(ns_view, _sel("subviews"))
        if not subs:
            return []
        return [at(subs, _sel("objectAtIndex:"), i)
                for i in range(count_of(subs, _sel("count")) or 0)]
    except (OSError, AttributeError, ValueError):
        return []


def _status_button() -> int:
    """找到本进程菜单栏按钮（NSStatusBarButton）；找不到返回 0。"""
    try:
        ns_app = shared_application()
        if not ns_app:
            return 0
        get = _send(ctypes.c_void_p, ctypes.c_void_p)
        count_of = _send(ctypes.c_void_p, ctypes.c_void_p, restype=ctypes.c_ulong)
        at = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)
        windows = get(ns_app, _sel("windows"))
        if not windows:
            return 0
        pending = []
        for i in range(count_of(windows, _sel("count")) or 0):
            window = at(windows, _sel("objectAtIndex:"), i)
            content = get(window, _sel("contentView")) if window else 0
            if content:
                pending.append(content)
        while pending:                      # 广度优先，通常 3 层内就命中
            view = pending.pop(0)
            if _responds(view, "setImage:") and _responds(view, "setImagePosition:"):
                return view
            pending.extend(_children(view))
    except (OSError, AttributeError, ValueError) as exc:
        log.warning("查找菜单栏按钮失败: %s", exc)
    return 0


def _ns_image(key: tuple, pm: QPixmap, width_pt: float) -> int:
    """QPixmap → NSImage，并把 size 设成逻辑点（按电量+充电+变淡缓存）。"""
    hit = _image_cache.get(key)
    if hit:
        return hit
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    pm.save(buf, "PNG")
    data = bytes(buf.data())
    buf.close()
    raw = ctypes.create_string_buffer(data, len(data))
    make_data = _send(ctypes.c_void_p, ctypes.c_void_p,
                      ctypes.c_void_p, ctypes.c_ulong)
    ns_data = make_data(_cls("NSData"), _sel("dataWithBytes:length:"),
                        ctypes.cast(raw, ctypes.c_void_p), len(data))
    alloc = _send(ctypes.c_void_p, ctypes.c_void_p)
    init = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    image = init(alloc(_cls("NSImage"), _sel("alloc")),
                 _sel("initWithData:"), ns_data) if ns_data else 0
    if not image:
        return 0
    # PNG 是 @2x 像素，NSImage 默认按像素算尺寸；这里显式改成逻辑点，
    # 菜单栏那层才会把它画成 27×13 点而不是 54×26 点。
    height_pt = width_pt * pm.height() / max(1, pm.width())
    set_size = _send(ctypes.c_void_p, ctypes.c_void_p, _NSSize)
    set_size(image, _sel("setSize:"), _NSSize(width_pt, height_pt))
    set_template = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool)
    set_template(image, _sel("setTemplate:"), True)
    _image_cache[key] = image
    return image


def _use_variable_length(button: int) -> bool:
    """把状态栏项切成「长度跟随图像」（NSVariableStatusItemLength = -1）。

    Qt 建状态栏项时用的是方形槽：槽宽固定，塞进去的图会被系统等比缩回槽里，
    所以我们 27 点的图在屏幕上还是只有 22 点。NSStatusItem 本身公开 API 拿不到
    （Qt 不暴露句柄），但它的 NSStatusBarWindow 里存着 ``_statusItem`` 这个对象
    型实例变量 —— 用 objc runtime 的公开接口读出来，再 setLength:。
    读不到就跳过：图像仍会被槽缩放，画面只是偏小，不会出错。
    """
    try:
        get_window = _send(ctypes.c_void_p, ctypes.c_void_p)
        window = get_window(button, _sel("window"))
        item = object_ivar(window, "_statusItem")
        if not item:
            return False
        set_length = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_double)
        set_length(item, _sel("setLength:"), -1.0)
        return True
    except (OSError, AttributeError, ValueError) as exc:
        log.warning("切换状态栏变长模式失败: %s", exc)
        return False


def apply_status_icon(percent=None, charging: bool = False,
                      dim: bool = False) -> bool:
    """把菜单栏按钮的图像换成大尺寸版（在 ``QSystemTrayIcon.setIcon`` 之后调）。

    返回 False 表示没找到按钮 / 建图失败，此时 Qt 之前设的那张 22 点图仍在，
    界面不会空。每 30 秒刷新一次才会走一遍，开销可以忽略。
    """
    button = _status_button()
    if not button:
        return False
    try:
        _use_variable_length(button)
        pm = battery_glyph_pixmap(percent, charging, _STATUS_WIDTH, dim=dim)
        image = _ns_image((percent, charging, dim), pm, _STATUS_WIDTH)
        if not image:
            return False
        set_image = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        set_image(button, _sel("setImage:"), image)
        return True
    except (OSError, AttributeError, ValueError) as exc:
        log.warning("设置菜单栏图标失败: %s", exc)
        return False


def battery_pixmap(percent, charging: bool = False, color: QColor | None = None,
                   height: float = 11.0) -> QPixmap | None:
    """面板/通知里用的小电池（可以按电量染色）。

    和菜单栏那张图标是**同一个绘制函数** —— 只是换成按高度反推宽度、并指定
    颜色。这样「菜单栏、面板行、通知横幅」三处的电池形状与填充比例永远一致，
    也不会再出现 9% 被画成空轮廓的问题。
    """
    if height <= 0:
        return None
    width = height / _BATT_RATIO
    return battery_glyph_pixmap(percent, charging, width, color=color)
