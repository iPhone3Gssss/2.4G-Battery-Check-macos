"""AppKit 相关的小工具（ctypes 直调 Objective-C 运行时，不依赖 pyobjc）。

只有三件事：
1. 把进程切换成「仅菜单栏」的辅助应用 —— 常驻菜单栏的工具不该占 Dock 图标；
2. 让窗口跟随应用内主题切到深色/浅色外观 —— 否则自绘内容变深了，系统标题栏
   和交通灯按钮还是浅色的，一眼就露馅；
3. 按名字读一个对象型实例变量 —— 菜单栏图标的尺寸修正要用（Qt 把状态栏项做成
   方形槽，只有拿到它内部的 NSStatusItem 才能改成「长度跟随图像」）。

前两个是 NSApplication / NSWindow 的标准 API，第三个是 objc runtime 的公开
接口，都用 libobjc 的 objc_msgSend 调用即可。
"""
from __future__ import annotations

import ctypes
import logging

log = logging.getLogger("core.macos")

NS_ACTIVATION_POLICY_ACCESSORY = 1

_objc = None


def _runtime():
    """懒加载 libobjc 并配置好 objc_msgSend 的签名。"""
    global _objc
    if _objc is None:
        lib = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        lib.objc_getClass.restype = ctypes.c_void_p
        lib.objc_getClass.argtypes = [ctypes.c_char_p]
        lib.sel_registerName.restype = ctypes.c_void_p
        lib.sel_registerName.argtypes = [ctypes.c_char_p]
        lib.object_getClass.restype = ctypes.c_void_p
        lib.object_getClass.argtypes = [ctypes.c_void_p]
        lib.object_getIvar.restype = ctypes.c_void_p
        lib.object_getIvar.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.class_copyIvarList.restype = ctypes.POINTER(ctypes.c_void_p)
        lib.class_copyIvarList.argtypes = [ctypes.c_void_p,
                                           ctypes.POINTER(ctypes.c_uint)]
        lib.ivar_getName.restype = ctypes.c_char_p
        lib.ivar_getName.argtypes = [ctypes.c_void_p]
        lib.ivar_getTypeEncoding.restype = ctypes.c_char_p
        lib.ivar_getTypeEncoding.argtypes = [ctypes.c_void_p]
        _objc = lib
    return _objc


def _send(*argtypes, restype=ctypes.c_void_p):
    """按本次调用的签名取一个 objc_msgSend 函数指针。

    同一个符号在不同调用里参数个数不同，argtypes 必须逐次设置；直接复用
    同一个函数对象会互相覆盖签名，这里用 cast 取独立的指针，避免踩这个坑。
    """
    lib = _runtime()
    proto = ctypes.CFUNCTYPE(restype, *argtypes)
    return proto(("objc_msgSend", lib))


def _cls(name: str) -> int:
    return _runtime().objc_getClass(name.encode()) or 0


def _sel(name: str) -> int:
    return _runtime().sel_registerName(name.encode()) or 0


def _nsstring(text: str) -> int:
    """NSString stringWithUTF8String: → 返回 +1 引用的字符串对象。"""
    send = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p)
    return send(_cls("NSString"), _sel("stringWithUTF8String:"),
                text.encode("utf-8")) or 0


def shared_application() -> int:
    send = _send(ctypes.c_void_p, ctypes.c_void_p)
    return send(_cls("NSApplication"), _sel("sharedApplication")) or 0


def become_accessory_app() -> bool:
    """切到 NSApplicationActivationPolicyAccessory（仅菜单栏，无 Dock 图标）。"""
    try:
        ns_app = shared_application()
        if not ns_app:
            return False
        # Info.plist 里已经写了 LSUIElement=true，系统启动时就是 Accessory，
        # 这时再 setActivationPolicy 会返回 NO —— 那不是失败，先读一次判断。
        # 注意 _send 的 restype 是 keyword-only：位置参数全是 argtypes。
        # 这里第一参必须是 c_void_p（self 指针）；写成 c_long 在 64 位上
        # 只是「宽度碰巧相同」才没出事。
        policy = _send(ctypes.c_void_p, ctypes.c_void_p, restype=ctypes.c_long)
        if policy(ns_app, _sel("activationPolicy")) == NS_ACTIVATION_POLICY_ACCESSORY:
            return True
        send = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long,
                     restype=ctypes.c_bool)
        return bool(send(ns_app, _sel("setActivationPolicy:"),
                         NS_ACTIVATION_POLICY_ACCESSORY))
    except (OSError, AttributeError, ValueError) as exc:
        log.warning("切换为菜单栏应用失败: %s", exc)
        return False


def object_ivar(obj: int, name: str) -> int:
    """按名字取一个**对象型**实例变量（拿不到返回 0）。

    用 objc runtime 的公开接口（object_getClass / class_copyIvarList /
    object_getIvar），不走 KVC —— ``valueForKey:`` 碰到不存在的键会抛
    NSUnknownKeyException 直接终止进程，而这里只是「找不到就返回 0」。
    另外只接受类型编码以 ``@`` 开头的 ivar：object_getIvar 对非对象型
    ivar 的行为未定义，会把偏移当指针用。

    目前只用于菜单栏图标的尺寸修正：Qt 把状态栏项建成「方形槽」，图像会被
    缩回槽里，只有拿到它内部的 _statusItem 才能切成长度跟随图像的变长模式。
    """
    if not obj:
        return 0
    try:
        lib = _runtime()
        cls = lib.object_getClass(obj)
        if not cls:
            return 0
        count = ctypes.c_uint(0)
        ivars = lib.class_copyIvarList(cls, ctypes.byref(count))
        if not ivars:
            return 0
        found = 0
        try:
            for i in range(count.value):
                ivar = ivars[i]
                raw = lib.ivar_getName(ivar)
                if not raw or raw.decode("utf-8", "replace") != name:
                    continue
                enc = lib.ivar_getTypeEncoding(ivar)
                if not enc or not enc.startswith(b"@"):
                    continue
                found = lib.object_getIvar(obj, ivar) or 0
                break
        finally:
            libc = ctypes.CDLL(None)
            libc.free.argtypes = [ctypes.c_void_p]
            libc.free(ivars)      # class_copyIvarList 的返回值要由调用方 free
        return found
    except (OSError, AttributeError, ValueError) as exc:
        log.warning("读取实例变量 %s 失败: %s", name, exc)
        return 0


def _window_of(ns_view: int) -> int:
    """NSView* → 它所属的 NSWindow*；拿不到返回 0。

    必须先问 ``respondsToSelector:``：Qt 在某些平台插件（离屏、尚未创建原生
    窗口）下给出的 winId 并不是真正的 NSView，直接发 ``window`` 会让 objc 抛
    NSInvalidArgumentException 并**终止进程** —— 那不是 Python 异常，
    try/except 拦不住。先问一句就能退化成「什么都不做」。
    """
    if not ns_view:
        return 0
    try:
        # 注意 _send 的 restype 是 keyword-only：三个位置参数都是 argtypes
        # （self、_cmd、selector），返回值 BOOL 必须写成 restype=c_bool。
        responds = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                         restype=ctypes.c_bool)
        if not responds(ns_view, _sel("respondsToSelector:"), _sel("window")):
            return 0
        get_window = _send(ctypes.c_void_p, ctypes.c_void_p)
        return get_window(ns_view, _sel("window")) or 0
    except (OSError, AttributeError, ValueError):
        return 0


def set_window_appearance(ns_view: int, dark: bool) -> bool:
    """把某个窗口的外观设成深色/浅色（``ns_view`` 是 Qt 的 winId，即 NSView*）。

    设置后标题栏、交通灯按钮、菜单高亮都会跟着变，和自绘内容保持一致。
    """
    ns_window = _window_of(ns_view)
    if not ns_window:
        return False
    try:
        name = "NSAppearanceNameDarkAqua" if dark else "NSAppearanceNameAqua"
        make = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        appearance = make(_cls("NSAppearance"), _sel("appearanceNamed:"),
                          _nsstring(name))
        if not appearance:
            return False
        set_appearance = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        set_appearance(ns_window, _sel("setAppearance:"), appearance)
        return True
    except (OSError, AttributeError, ValueError) as exc:
        log.warning("设置窗口外观失败: %s", exc)
        return False


NS_WINDOW_LEVEL_NORMAL = 0
NS_WINDOW_LEVEL_FLOATING = 3          # NSFloatingWindowLevel


def set_window_level(ns_view: int, level: int) -> bool:
    """调整窗口层级（0=普通，3=浮动）。

    生产流程不用它；截图工具需要：常驻应用在被别的窗口盖住时抓不到自己的
    画面，临时把层级抬到浮动再抓，抓完复原。
    """
    ns_window = _window_of(ns_view)
    if not ns_window:
        return False
    try:
        set_level = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long)
        set_level(ns_window, _sel("setLevel:"), level)
        return True
    except (OSError, AttributeError, ValueError) as exc:
        log.warning("设置窗口层级失败: %s", exc)
        return False


def activate_window(ns_view: int) -> bool:
    """把窗口提到最前并激活应用。

    accessory 应用（无 Dock 图标）不会自动抢焦点：从菜单栏点「打开主窗口」时，
    窗口很容易被别的应用盖住。所以显式 makeKeyAndOrderFront + 激活一次。
    """
    ns_window = _window_of(ns_view)
    if not ns_window:
        return False
    try:
        front = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        front(ns_window, _sel("makeKeyAndOrderFront:"), 0)
        ns_app = shared_application()
        if ns_app:
            # macOS 14 起有 -[NSApplication activate]；老签名作为兜底
            activate = _send(ctypes.c_void_p, ctypes.c_void_p)
            activate(ns_app, _sel("activate"))
            activate_bool = _send(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool)
            activate_bool(ns_app, _sel("activateIgnoringOtherApps:"), True)
        return True
    except (OSError, AttributeError, ValueError) as exc:
        log.warning("激活窗口失败: %s", exc)
        return False
