"""窗口背后的系统玻璃（ctypes 直调 AppKit，不依赖 pyobjc）。

「透亮的玻璃」只能让系统画：它得采样窗口背后的画面、实时模糊、还要按
桌面亮度调整底色的明暗。用 QPainter 叠半透明色只是画一层白雾 —— 桌面越
花，字越糊，而且永远不会「透」得像系统那样。

做法：把一个系统材质视图插到 Qt contentView 的**下面**（同一父视图里
``addSubview:positioned:NSWindowBelow``）。Qt 的窗口本来就是透明底，于是
Qt 画的内容盖在玻璃上，玻璃透出桌面。

材质选择：
* macOS 26 起有 ``NSGlassEffectView``（Liquid Glass），优先用它。它有两种
  样式：``Regular``（磨砂，偏不透明）和 ``Clear``（透明玻璃，能看清背后的
  画面）—— 界面统一用 **Clear**，这才是系统菜单/弹窗那种「透亮的玻璃」；
* 老系统退回 ``NSVisualEffectView`` 的 popover 材质（磨砂，没有 Clear）。

两者都失败（比如非 macOS）时 ``attach()`` 返回 None，面板自己退回不透明
底色 —— 宁可不好看，也不能把字糊在桌面上。
"""
from __future__ import annotations

import ctypes
import logging

from app.core.macos import _cls, _sel, _send

log = logging.getLogger("core.vibrancy")

_MATERIAL_POPOVER = 6           # NSVisualEffectMaterialPopover
_BLEND_BEHIND_WINDOW = 0        # NSVisualEffectBlendingModeBehindWindow
_STATE_ACTIVE = 1               # NSVisualEffectStateActive（不随窗口失焦变灰）
_AUTORESIZE_W_H = 2 | 16        # NSViewWidthSizable | NSViewHeightSizable
_ORDER_BELOW = -1               # NSWindowBelow（插到 contentView 之下）

# NSGlassEffectViewStyle（头文件 NSGlassEffectView.h，macOS 26 起）：
# 0 = Regular（磨砂、偏不透明），1 = Clear（透明玻璃）。界面统一用 Clear；
# 不显式设这句默认是 Regular，当初那圈黑晕就是这么来的。
_GLASS_CLEAR = 1


class _NSRect(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double),
                ("w", ctypes.c_double), ("h", ctypes.c_double)]


# 每个 objc_msgSend 调用都必须声明**完整**的参数个数与类型（含 self 与 _cmd）。
# 少写一个 argtype 时 ctypes 会把该参数按默认的 32 位 int 传进去，selector
# 指针被截断 → 直接 SIGSEGV（实测：`[view superview]` 少了 _cmd 就会崩）。
# 所以下面按签名分类，各自只留一个入口，不给"漏填"留机会：

def _getId(obj: int, sel: str):
    """返回 void* 的无参方法。"""
    return _send(ctypes.c_void_p, ctypes.c_void_p)(obj, _sel(sel))


def _setInt(obj: int, sel: str, value: int):
    _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long)(
        obj, _sel(sel), int(value))


def _setFloat(obj: int, sel: str, value: float):
    _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_double)(
        obj, _sel(sel), float(value))


def _allocInitFrame(cls_name: str, frame: _NSRect):
    cls = _cls(cls_name)
    if not cls:
        return 0
    view = _send(ctypes.c_void_p, ctypes.c_void_p)(cls, _sel("alloc"))
    if not view:
        return 0
    view = _send(ctypes.c_void_p, ctypes.c_void_p, _NSRect)(
        view, _sel("initWithFrame:"), frame)
    return view or 0


def _insert_below(parent: int, view: int, sibling: int):
    _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p)(
        parent, _sel("addSubview:positioned:relativeTo:"),
        view, _ORDER_BELOW, sibling)


class Backdrop:
    """一块贴在窗口内容下面、随窗口尺寸自适应的玻璃。"""

    def __init__(self, inset: int = 0, radius: float = 16.0):
        self.inset = inset
        self.radius = radius
        self.kind: str | None = None     # "glass" | "blur" | None
        self._view = 0
        self._ns_view = 0

    # ---------------------------------------------------------------- 内部
    def _build(self, width: float, height: float):
        """返回 (view, kind)；建不出来时 (0, None)。"""
        frame = _NSRect(self.inset, self.inset,
                        max(1.0, width - 2 * self.inset),
                        max(1.0, height - 2 * self.inset))

        view = _allocInitFrame("NSGlassEffectView", frame)
        if view:
            _setFloat(view, "setCornerRadius:", self.radius)
            _setInt(view, "setClipsToBounds:", 1)
            # 不加这句默认是 Regular（磨砂）；要「透明玻璃」必须显式设 Clear
            _setInt(view, "setStyle:", _GLASS_CLEAR)
            return view, "glass"

        view = _allocInitFrame("NSVisualEffectView", frame)
        if view:
            _setInt(view, "setMaterial:", _MATERIAL_POPOVER)
            _setInt(view, "setBlendingMode:", _BLEND_BEHIND_WINDOW)
            _setInt(view, "setState:", _STATE_ACTIVE)
            _setInt(view, "setWantsLayer:", 1)
            layer = _getId(view, "layer")
            if layer:
                # 圆角只能靠 layer 裁：模糊是 effect view 自己那个图层画的，
                # 不裁的话四个方角会露在圆角面板外面
                _setFloat(layer, "setCornerRadius:", self.radius)
                _setInt(layer, "setMasksToBounds:", 1)
            return view, "blur"
        return 0, None

    # ---------------------------------------------------------------- 对外
    def attach(self, widget) -> str | None:
        """把玻璃贴到 ``widget`` 所属窗口上；返回实际用的材质名。

        可重复调用：玻璃还在就复用，被系统摘掉／窗口重建才重做。
        """
        ns_view = int(widget.winId()) if widget is not None else 0
        if not ns_view:
            return None
        if self._view and self._ns_view == ns_view and _getId(self._view, "superview"):
            return self.kind
        self.detach()
        parent = _getId(ns_view, "superview")
        if not parent:
            return None

        view, kind = self._build(widget.width(), widget.height())
        if not view:
            log.info("没有可用的系统玻璃材质，面板使用不透明底色")
            return None

        _setInt(view, "setAutoresizingMask:", _AUTORESIZE_W_H)
        _insert_below(parent, view, ns_view)
        self._view, self._ns_view, self.kind = view, ns_view, kind
        log.info("面板背景：%s", "透明玻璃" if self.clear
                 else ("液态玻璃（磨砂）" if kind == "glass" else "毛玻璃"))
        return kind

    def detach(self):
        if self._view:
            try:
                _getId(self._view, "removeFromSuperview")
                # alloc 拿到的 +1 由我们释放；父视图那份在移除时已经放掉
                _getId(self._view, "release")
            except (OSError, AttributeError, ValueError) as exc:
                log.warning("移除玻璃视图失败: %s", exc)
        self._view = 0
        self._ns_view = 0
        self.kind = None

    @property
    def active(self) -> bool:
        """窗口背后有没有真的挂上系统材质。"""
        return self.kind is not None

    @property
    def clear(self) -> bool:
        """是否真的是「透明玻璃」。

        老系统只会退到 ``NSVisualEffectView``（磨砂），这时 ``kind == "blur"``，
        调用方要按磨砂的对比度多补一点底色，否则字会糊。
        """
        return self.kind == "glass"
