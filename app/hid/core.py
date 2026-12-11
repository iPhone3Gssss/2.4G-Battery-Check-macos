"""macOS 原生 HID 底层封装（ctypes 直调 IOKit + CoreFoundation，零第三方依赖）。

对外接口与 Windows 版一致（enumerate_devices / HidDevice / has_battery_usage /
read_battery_strength），这样 `app/engine/protocols.py` 里的帧格式与解析逻辑可以
一行不改地沿用。后两个是**与厂商无关**的读法：只要设备按 HID 规范在描述符里
声明了电量用法，系统就能解析，不需要知道它是哪个牌子。

macOS 与 Windows 的差异与处理：

1. 设备粒度：Windows 一个顶层 collection 一个设备路径，macOS 一个 USB 接口一个
   IOHIDDevice。这里用 `report_descriptor` 按描述符还原出集合视图。
2. 报告缓冲区：`IOHIDDeviceSetReport` 的缓冲区**必须把 report ID 放在第 0 字节**，
   同时把 reportID 作为单独参数传入（BatteryHarbor 在 macOS 上的实测约定）。
   本机实测：不带 ID 的 16 字节缓冲区写进去，接收器完全不回包；带上 ID 的 17 字节
   立刻回包。输入报告回调给回的缓冲区同样含 report ID，与 Windows 语义一致。
3. 读取：没有同步 ReadFile。设备调度到本模块自带的 CFRunLoop 线程上，
   输入报告进各集合的队列，`read()` 在队列上按超时等待。
4. 打开/关闭/调度必须在同一个 run loop 线程执行，因此统一走 `_Runtime.call()`。
"""
from __future__ import annotations

import collections
import ctypes
import threading
import time
from ctypes import (CFUNCTYPE, POINTER, byref, c_bool, c_char_p, c_double, c_int32,
                    c_int64, c_long, c_ubyte, c_uint32, c_ulong, c_void_p,
                    create_string_buffer)
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from app.hid.report_descriptor import parse_collections

# ---------------------------------------------------------------- 框架与常量
_iokit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
_cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

IOReturn = c_int32
CFIndex = c_long

kIOReturnSuccess = 0
# IOReturn.h: sys_iokit(0x38<<26) | sub_iokit_common(0) | code
kIOReturnBadArgument = 0xE00002C2
kIOReturnUnsupported = 0xE00002C7
kIOHIDReportTypeOutput = 1
kIOHIDReportTypeFeature = 2
kIOHIDOptionsTypeNone = 0
kCFStringEncodingUTF8 = 0x08000100
kCFNumberSInt64Type = 4


def report_unsupported(err: int) -> bool:
    """写入失败是否表示「这个集合不支持这条报告」（而不是设备休眠）。

    Windows 原版靠 WriteFile 的 err=1 (ERROR_INVALID_FUNCTION) 与
    err=87 (ERROR_INVALID_PARAMETER) 区分这两种情况；macOS 上
    IOHIDDeviceSetReport 的对应语义是 kIOReturnUnsupported /
    kIOReturnBadArgument。

    坑：实测 macOS 上有些接收器（如 25A7:FA70 的 FF02 集合）对根本不存在的
    report ID 也返回 kIOReturnSuccess，只是永远不回包。那种情况没法靠返回码
    区分，只能靠「写入成功 + 超时无回包」并结合型号表判定，所以本函数不能
    当成唯一判据。
    """
    return err in (kIOReturnUnsupported, kIOReturnBadArgument)


# ------------------------------------------------ 「输入监控」授权（TCC）
# macOS 15 起，没有「输入监控」授权的进程打开 HID 设备会被系统拒绝。实测：
# 同一个 FF02:0002 集合，终端里的 python 能打开（IOHIDCheckAccess=granted），
# 而打包成 .app 后再打开返回 0xE00002E2。这个名字是 kIOReturnExclusiveAccess
# （"设备已被独占"），很容易被误读成「设备休眠」或「被别的进程占着」——
# 实际是系统事件系统替用户握着设备，等应用拿到授权才会放手。
kIOReturnExclusiveAccess = 0xE00002E2
kIOReturnNotPermitted = 0xE00002D6

_kIOHIDRequestTypeListenEvent = 1
_ACCESS_NAMES = {0: "granted", 1: "denied", 2: "unknown"}


class HidAccessDenied(OSError):
    """缺少「输入监控」授权，打不开 HID 设备（与设备休眠无关）。"""


def access_denied(err: int) -> bool:
    """打开失败的返回码是否表示「没授权」而非设备状态。"""
    return err in (kIOReturnExclusiveAccess, kIOReturnNotPermitted)


def input_access() -> str:
    """当前进程的「输入监控」授权状态：granted / denied / unknown。"""
    try:
        fn = _iokit.IOHIDCheckAccess
        fn.restype = c_int32
        fn.argtypes = [c_int32]
        return _ACCESS_NAMES.get(fn(_kIOHIDRequestTypeListenEvent), "unknown")
    except Exception:
        return "unknown"


def request_input_access() -> bool:
    """向系统申请「输入监控」授权（首会弹一次系统对话框，之后只在设置里改）。"""
    try:
        fn = _iokit.IOHIDRequestAccess
        fn.restype = c_bool
        fn.argtypes = [c_int32]
        return bool(fn(_kIOHIDRequestTypeListenEvent))
    except Exception:
        return False

_iokit.IOHIDDeviceGetValue.restype = IOReturn
_iokit.IOHIDDeviceGetValue.argtypes = [c_void_p, c_void_p, ctypes.POINTER(c_void_p)]
_iokit.IOHIDValueGetIntegerValue.restype = c_long
_iokit.IOHIDValueGetIntegerValue.argtypes = [c_void_p]
_iokit.IOHIDValueGetTimeStamp.restype = ctypes.c_uint64
_iokit.IOHIDValueGetTimeStamp.argtypes = [c_void_p]

_REPORT_BUF = 256          # 单条报告缓冲上限（含 report ID），覆盖 64/90 字节协议

# IOHIDElementType（IOHIDKeys.h）：Feature 元素 0x101，其余是 Input 系列 0x02~0x0B
kIOHIDElementTypeFeature = 0x101

# 标准 HID 里能表示「电量百分比」的用法。这三族是不同方案商按规范声明时最常用的
# 落点，把它们都认下来，别的品牌的 2.4G 键盘鼠标就有更多机会被直接读到：
#   0x06/0x20  Generic Device Controls › Battery Strength（最常见）
#   0x85/0x66  Battery System › Relative State of Charge
#   0x84/0x65  Power Device › Absolute State of Charge
#   0x84/0x66  Power Device › Relative State of Charge
BATTERY_USAGES = ((0x06, 0x20), (0x85, 0x66), (0x84, 0x65), (0x84, 0x66))


def _decl(lib, pairs):
    for name, restype, argtypes in pairs:
        fn = getattr(lib, name)
        fn.restype = restype
        if argtypes:
            fn.argtypes = argtypes


_decl(_cf, [
    ("CFStringCreateWithCString", c_void_p, [c_void_p, c_char_p, c_uint32]),
    ("CFStringGetCString", c_bool, [c_void_p, c_char_p, CFIndex, c_uint32]),
    ("CFNumberGetValue", c_bool, [c_void_p, c_int32, c_void_p]),
    ("CFGetTypeID", c_ulong, [c_void_p]),
    ("CFStringGetTypeID", c_ulong, []),
    ("CFNumberGetTypeID", c_ulong, []),
    ("CFDataGetTypeID", c_ulong, []),
    ("CFDataGetLength", CFIndex, [c_void_p]),
    ("CFDataGetBytePtr", POINTER(c_ubyte), [c_void_p]),
    ("CFArrayGetCount", CFIndex, [c_void_p]),
    ("CFArrayGetValueAtIndex", c_void_p, [c_void_p, CFIndex]),
    ("CFRelease", None, [c_void_p]),
    ("CFRunLoopGetCurrent", c_void_p, []),
    ("CFRunLoopRunInMode", c_int32, [c_void_p, c_double, c_bool]),
    ("CFRunLoopWakeUp", None, [c_void_p]),
])

_decl(_iokit, [
    ("IOServiceMatching", c_void_p, [c_char_p]),
    ("IOServiceGetMatchingServices", IOReturn, [c_uint32, c_void_p, POINTER(c_uint32)]),
    ("IOIteratorNext", c_uint32, [c_uint32]),
    ("IOObjectRelease", IOReturn, [c_uint32]),
    ("IOHIDDeviceCreate", c_void_p, [c_void_p, c_uint32]),
    ("IOHIDDeviceGetProperty", c_void_p, [c_void_p, c_void_p]),
    ("IOHIDDeviceOpen", IOReturn, [c_void_p, c_uint32]),
    ("IOHIDDeviceClose", IOReturn, [c_void_p, c_uint32]),
    ("IOHIDDeviceScheduleWithRunLoop", None, [c_void_p, c_void_p, c_void_p]),
    ("IOHIDDeviceUnscheduleFromRunLoop", None, [c_void_p, c_void_p, c_void_p]),
    ("IOHIDDeviceRegisterInputReportCallback", None,
     [c_void_p, POINTER(c_ubyte), CFIndex, c_void_p, c_void_p]),
    ("IOHIDDeviceSetReport", IOReturn, [c_void_p, c_int32, CFIndex, c_char_p, CFIndex]),
    ("IOHIDDeviceGetReport", IOReturn, [c_void_p, c_int32, CFIndex,
                                        POINTER(c_ubyte), POINTER(CFIndex)]),
    ("IOHIDDeviceCopyMatchingElements", c_void_p, [c_void_p, c_void_p, c_uint32]),
    ("IOHIDElementGetUsagePage", c_uint32, [c_void_p]),
    ("IOHIDElementGetUsage", c_uint32, [c_void_p]),
    ("IOHIDElementGetType", c_uint32, [c_void_p]),
    ("IOHIDElementGetLogicalMin", CFIndex, [c_void_p]),
    ("IOHIDElementGetLogicalMax", CFIndex, [c_void_p]),
])

_REPORT_CALLBACK = CFUNCTYPE(None, c_void_p, IOReturn, c_void_p, c_int32,
                             c_uint32, POINTER(c_ubyte), CFIndex)


# ---------------------------------------------------------------- 字符串/属性
_CFSTR_CACHE: Dict[str, c_void_p] = {}


def _cfstr(text: str) -> c_void_p:
    ref = _CFSTR_CACHE.get(text)
    if ref is None:
        ref = _cf.CFStringCreateWithCString(None, text.encode("utf-8"), kCFStringEncodingUTF8)
        _CFSTR_CACHE[text] = ref
    return ref


def _prop_str(device: c_void_p, key: str) -> str:
    value = _iokit.IOHIDDeviceGetProperty(device, _cfstr(key))
    if not value or _cf.CFGetTypeID(value) != _cf.CFStringGetTypeID():
        return ""
    buf = create_string_buffer(512)
    if not _cf.CFStringGetCString(value, buf, 512, kCFStringEncodingUTF8):
        return ""
    return buf.value.decode("utf-8", "replace")


def _prop_int(device: c_void_p, key: str) -> int:
    value = _iokit.IOHIDDeviceGetProperty(device, _cfstr(key))
    if not value or _cf.CFGetTypeID(value) != _cf.CFNumberGetTypeID():
        return 0
    out = c_int64(0)
    if not _cf.CFNumberGetValue(value, kCFNumberSInt64Type, byref(out)):
        return 0
    return int(out.value)


def _prop_bytes(device: c_void_p, key: str) -> bytes:
    value = _iokit.IOHIDDeviceGetProperty(device, _cfstr(key))
    if not value or _cf.CFGetTypeID(value) != _cf.CFDataGetTypeID():
        return b""
    length = _cf.CFDataGetLength(value)
    if length <= 0:
        return b""
    ptr = _cf.CFDataGetBytePtr(value)
    return bytes(ptr[:length])


# ---------------------------------------------------------------- 数据结构
@dataclass
class HidInterfaceInfo:
    """一个可通信的集合（与 Windows 的设备接口路径一一对应）。"""
    path: str
    vid: int = 0
    pid: int = 0
    product: str = ""
    usage_page: int = 0
    usage: int = 0
    input_len: int = 0          # 含 report ID 字节，同 Windows InputReportByteLength
    output_len: int = 0
    feature_len: int = 0
    instance_id: str = ""       # 物理设备稳定标识
    container_id: str = ""
    interface_number: int = -1
    report_ids: Set[int] = field(default_factory=set)

    @property
    def is_vendor_collection(self) -> bool:
        return self.usage_page >= 0xFF00


class _Collection:
    """集合运行时：输入报告队列。"""

    def __init__(self, info: HidInterfaceInfo):
        self.info = info
        self.ids = frozenset(info.report_ids)
        self.frames: collections.deque = collections.deque(maxlen=64)
        self.cond = threading.Condition()

    def matches(self, report_id: int) -> bool:
        if self.ids:
            return report_id in self.ids
        return report_id == 0

    def push(self, data: bytes) -> None:
        with self.cond:
            self.frames.append(data)
            self.cond.notify_all()

    def pop(self, timeout: float) -> Optional[bytes]:
        with self.cond:
            if not self.frames:
                self.cond.wait(timeout)
            return self.frames.popleft() if self.frames else None

    def drain(self) -> None:
        with self.cond:
            self.frames.clear()


class _Device:
    """一个 USB 接口对应的 IOHIDDevice。"""

    def __init__(self, ref: c_void_p):
        self.ref = ref
        self.collections: List[_Collection] = []
        self.buffer = None
        self.callback = None
        # 同一接口会被多个集合并发/先后打开（一个接口里的 FF02 与 FF04 也可能
        # 同时被查询）。open/close 必须成对计数：只关一次的话设备会一直挂在
        # run loop 上，输入报告持续唤醒 run loop —— 既不省电，也会让厂商软件
        # 打不开设备。
        self.open_count = 0

    def on_report(self, context, result, sender, report_type, report_id, report, length):
        if result != kIOReturnSuccess or length <= 0:
            return
        try:
            data = bytes(report[:length])
            # 个别驱动不给缓冲区带回 report ID，归一化成 Windows 语义（r[0] == report id）
            if report_id and (not data or data[0] != report_id):
                data = bytes([report_id]) + data
            for coll in self.collections:
                if coll.matches(report_id):
                    coll.push(data)
        except Exception:            # 回调里不能把异常抛回 ctypes
            pass


# ---------------------------------------------------------------- 运行时
class _Runtime:
    """统一的 IOHIDDevice 管理：枚举、打开、输入报告分发。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._devices: Dict[str, _Device] = {}       # 物理设备键 -> _Device
        self._paths: Dict[str, _Collection] = {}     # 集合路径 -> _Collection
        self._retired: List[c_void_p] = []           # 已拔出但不敢释放的句柄
        self._loop = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._jobs: collections.deque = collections.deque()
        self._jobs_lock = threading.Lock()

    # ---- run loop 线程 ----
    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._ready.clear()
            self._thread = threading.Thread(target=self._run_loop, name="iokit-runloop",
                                            daemon=True)
            self._thread.start()
            self._ready.wait(3.0)

    def _run_loop(self) -> None:
        mode = _cfstr("kCFRunLoopDefaultMode")
        self._loop = _cf.CFRunLoopGetCurrent()
        self._ready.set()
        while True:
            job = None
            with self._jobs_lock:
                if self._jobs:
                    job = self._jobs.popleft()
            if job is not None:
                job()
                continue
            # 泵 run loop：设备调度在本线程上，输入报告靠这一步投递。
            #
            # 坑（本机 macOS 26 实测）：在 Python 创建的线程里，
            # CFRunLoopRunInMode(mode, 0.05, False) 并不按超时阻塞，而是立刻返回
            # kCFRunLoopRunHandledSource —— 30 秒内被调用了 1400 万次，单线程
            # 吃满一个核（top 里 95% CPU），GUI 线程抢不到 GIL，表现就是
            # 「点刷新按钮没有任何反应」。所以必须自己补足节拍：这一跳如果
            # 没有真正等到东西，就主动睡一小会儿。5ms 对 200ms 级别的报告读取
            # 完全够用（IOHIDDevice 会缓存未投递的报告）。
            t0 = time.perf_counter()
            _cf.CFRunLoopRunInMode(mode, 0.05, False)
            if time.perf_counter() - t0 < 0.005:
                time.sleep(0.005)

    def _call(self, fn, timeout: float = 3.0):
        """在 run loop 线程上执行（打开/调度/关闭必须与调度线程一致）。"""
        self._ensure_thread()
        box: dict = {}
        done = threading.Event()

        def job():
            try:
                box["value"] = fn()
            except Exception as exc:                      # 透传给调用方
                box["error"] = exc
            finally:
                done.set()

        with self._jobs_lock:
            self._jobs.append(job)
        if self._loop:
            _cf.CFRunLoopWakeUp(self._loop)
        if not done.wait(timeout):
            raise OSError("IOKit run loop 无响应")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    # ---- 枚举 ----
    def refresh(self) -> None:
        iterator = c_uint32(0)
        # IOServiceGetMatchingServices 会消费掉 matching 字典的引用，不能再 CFRelease
        matching = _iokit.IOServiceMatching(b"IOHIDDevice")
        if _iokit.IOServiceGetMatchingServices(0, matching, byref(iterator)) != kIOReturnSuccess:
            return

        seen: Set[str] = set()
        try:
            while True:
                service = _iokit.IOIteratorNext(iterator)
                if not service:
                    break
                try:
                    self._collect(service, seen)
                finally:
                    _iokit.IOObjectRelease(service)
        finally:
            _iokit.IOObjectRelease(iterator)

        with self._lock:
            for key in [k for k in self._devices if k not in seen]:
                device = self._devices.pop(key)
                for coll in device.collections:
                    self._paths.pop(coll.info.path, None)
                self._retire(device)

    def _retire(self, device: _Device) -> None:
        """设备被拔掉：先取消调度与回调，再回收引用。

        引用本身不 CFRelease：拔插与正在进行的查询可能并发，run loop 线程上
        仍在飞的回调一旦碰到已释放的句柄就是 use-after-free（实测会直接段错误）。
        这里只把句柄挪进 retired 列表，代价是每次拔插残留一个极小的 ref，
        换取热插拔期间绝不崩溃。
        """
        try:
            # 设备已物理移除：把引用计数压到 1，保证这一次 close 真的收尾，
            # 不能因为还有别的集合并发持有而把调度留在 run loop 上。
            device.open_count = min(device.open_count, 1)
            self.close(device)
        except OSError:
            pass
        with self._lock:
            self._retired.append(device.ref)

    def _collect(self, service: int, seen: Set[str]) -> None:
        ref = _iokit.IOHIDDeviceCreate(None, service)
        if not ref:
            return
        vid = _prop_int(ref, "VendorID")
        pid = _prop_int(ref, "ProductID")
        interface = _prop_int(ref, "bInterfaceNumber")
        location = _prop_int(ref, "LocationID")
        key = f"{vid:04X}:{pid:04X}:{interface:02X}:{location:08X}"
        seen.add(key)

        with self._lock:
            device = self._devices.get(key)
            if device is None:
                device = _Device(ref)
                self._devices[key] = device
            else:
                _cf.CFRelease(ref)          # 复用已有句柄，释放新建的这个
                return                       # 集合视图已建过

        product = _prop_str(device.ref, "Product")
        descriptor = _prop_bytes(device.ref, "ReportDescriptor")
        collections = parse_collections(descriptor) if descriptor else []
        if not collections:
            # 描述符缺失时的兜底：按接口级属性造一个集合
            page = _prop_int(device.ref, "PrimaryUsagePage")
            usage = _prop_int(device.ref, "PrimaryUsage")
            info = HidInterfaceInfo(
                path=f"{key}:{page:04X}:{usage:04X}",
                vid=vid, pid=pid, product=product,
                usage_page=page, usage=usage,
                input_len=_prop_int(device.ref, "MaxInputReportSize"),
                output_len=_prop_int(device.ref, "MaxOutputReportSize"),
                feature_len=_prop_int(device.ref, "MaxFeatureReportSize"),
                instance_id=key, interface_number=interface)
            coll = _Collection(info)
            device.collections.append(coll)
            self._paths[info.path] = coll
            return

        for parsed in collections:
            info = HidInterfaceInfo(
                path=f"{key}:{parsed.usage_page:04X}:{parsed.usage:04X}",
                vid=vid, pid=pid, product=product,
                usage_page=parsed.usage_page, usage=parsed.usage,
                input_len=parsed.length("in"), output_len=parsed.length("out"),
                feature_len=parsed.length("feat"),
                instance_id=key, interface_number=interface,
                report_ids=set(parsed.report_ids))
            coll = _Collection(info)
            device.collections.append(coll)
            self._paths[info.path] = coll

    def resolve(self, path: str) -> _Device:
        with self._lock:
            coll = self._paths.get(path)
        if coll is None:
            self.refresh()
            with self._lock:
                coll = self._paths.get(path)
        if coll is None:
            raise OSError(f"未找到 HID 集合: {path}")
        with self._lock:
            for device in self._devices.values():
                if coll in device.collections:
                    return device
        raise OSError(f"未找到 HID 集合: {path}")

    def collection(self, path: str) -> _Collection:
        with self._lock:
            coll = self._paths.get(path)
        if coll is not None:
            return coll
        self.refresh()
        with self._lock:
            coll = self._paths.get(path)
        if coll is None:
            raise OSError(f"未找到 HID 集合: {path}")
        return coll

    # ---- 按描述符读取元素当前值 ----
    def read_battery(self, path: str) -> Optional[int]:
        """用 IOHIDDeviceGetValue 读电池用法（UsagePage 0x06 / Usage 0x20）。

        为什么不自己按字节偏移抠数据：GetValue 由系统按报告描述符解析，
        元素是 Input 还是 Feature、位宽多少、有无 report ID 全由描述符决定，
        换一个厂商的接收器照样能读对。手写偏移量只能覆盖已见过的设备。
        """
        try:
            device = self.resolve(path)
        except OSError:
            return None
        if self.open(device) != kIOReturnSuccess:
            return None
        try:
            return self._call(lambda: self._battery_of(device))
        finally:
            self.close(device)

    @staticmethod
    def _battery_of(device: _Device) -> Optional[int]:
        for element in _battery_elements(device.ref):
            value = c_void_p()
            rc = _iokit.IOHIDDeviceGetValue(device.ref, element, byref(value))
            if rc != kIOReturnSuccess or not value:
                continue
            # 时间戳为 0 = 这个元素还没被上报过，此时的 0 不是真实电量。
            # Feature 元素是例外：GetValue 会真的下发一次 GetReport 去取，
            # 取回来的就是设备当前值（时间戳通常仍为 0），不能按"没上报"丢掉。
            feature = _iokit.IOHIDElementGetType(element) == kIOHIDElementTypeFeature
            if not feature and _iokit.IOHIDValueGetTimeStamp(value) == 0:
                continue
            percent = _percent_of(element, _iokit.IOHIDValueGetIntegerValue(value))
            if percent is not None:
                return percent
        return None

    # ---- 打开 / 关闭 ----
    def open(self, device: _Device) -> int:
        def job():
            if device.open_count > 0:              # 已打开：只加计数，重复注册回调无意义
                device.open_count += 1
                return kIOReturnSuccess
            rc = _iokit.IOHIDDeviceOpen(device.ref, kIOHIDOptionsTypeNone)
            if rc != kIOReturnSuccess:
                return rc
            device.buffer = (c_ubyte * _REPORT_BUF)()
            device.callback = _REPORT_CALLBACK(device.on_report)
            _iokit.IOHIDDeviceRegisterInputReportCallback(
                device.ref, device.buffer, _REPORT_BUF, device.callback, None)
            _iokit.IOHIDDeviceScheduleWithRunLoop(
                device.ref, self._loop, _cfstr("kCFRunLoopDefaultMode"))
            device.open_count = 1
            return kIOReturnSuccess

        return self._call(job)

    def close(self, device: _Device) -> None:
        def job():
            if device.open_count <= 0:
                return
            device.open_count -= 1
            if device.open_count > 0:
                return
            if device.callback is not None:
                _iokit.IOHIDDeviceRegisterInputReportCallback(
                    device.ref, device.buffer, _REPORT_BUF, _REPORT_CALLBACK(), None)
                device.callback = None
            _iokit.IOHIDDeviceUnscheduleFromRunLoop(
                device.ref, self._loop, _cfstr("kCFRunLoopDefaultMode"))
            _iokit.IOHIDDeviceClose(device.ref, kIOHIDOptionsTypeNone)

        try:
            self._call(job)
        except OSError:
            pass


_RUNTIME = _Runtime()


# ---------------------------------------------------------------- 对外接口
def enumerate_devices() -> List[HidInterfaceInfo]:
    """枚举当前所有 HID 集合（与 Windows 路径粒度一致）。"""
    _RUNTIME.refresh()
    with _RUNTIME._lock:
        return [coll.info for coll in _RUNTIME._paths.values()]


class HidDevice:
    """一个集合的读写句柄（对外接口与 Windows 版一致）。"""

    def __init__(self, path: str):
        self.path = path
        self.last_error = 0
        self._device = _RUNTIME.resolve(path)
        self._collection = _RUNTIME.collection(path)
        self._numbered = bool(self._collection.ids)
        self._closed = False
        self.last_error = _RUNTIME.open(self._device)
        if self.last_error != kIOReturnSuccess:
            self._closed = True
            # 没授权与「设备没响应」必须分开：前者重试一万次也打不开，
            # 强行归一化成「休眠」会让用户一直等一个永远不会自己好的状态。
            if access_denied(self.last_error):
                raise HidAccessDenied(
                    f"未获得「输入监控」授权，无法打开设备"
                    f"（0x{self.last_error & 0xFFFFFFFF:08X}）")
            raise OSError(f"IOHIDDeviceOpen 失败: 0x{self.last_error & 0xFFFFFFFF:08X}")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        _RUNTIME.close(self._device)

    def __enter__(self) -> "HidDevice":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- 读 ----
    def read(self, size: int, timeout_ms: int) -> Optional[bytes]:
        data = self._collection.pop(max(0.0, timeout_ms / 1000.0))
        if data is not None and size and len(data) > size:
            return data[:size]
        return data

    def flush_input(self) -> None:
        """丢掉队列里残留的旧报告（每次查询开头调用，避免读到上一轮的包）。"""
        self._collection.drain()

    # ---- 写 ----
    def _set_report(self, report_type: int, data: bytes) -> bool:
        if self._closed or not data:
            self.last_error = -1 if self._closed else -2
            return False
        # macOS 约定：缓冲区第 0 字节即 report ID，同时单独传 reportID
        report_id = data[0] if self._numbered else 0
        rc = _iokit.IOHIDDeviceSetReport(self._device.ref, report_type, report_id,
                                         bytes(data), len(data))
        self.last_error = rc
        return rc == kIOReturnSuccess

    def write(self, data: bytes) -> bool:
        """写一条输出报告（data[0] 为 report ID，与 Windows 版一致）。

        没有 timeout 参数：IOHIDDeviceSetReport 是同步调用，失败与否只看返回值。
        （旧签名带 ``timeout_ms`` 却从未使用，调用方会以为写入是带超时的。）
        """
        return self._set_report(kIOHIDReportTypeOutput, data)

    def set_feature(self, data: bytes) -> bool:
        return self._set_report(kIOHIDReportTypeFeature, data)

    # ---- Feature / Input 报告 ----
    def _get_report(self, report_type: int, report_id: int, size: int) -> Optional[bytes]:
        if self._closed or size <= 0:
            return None
        buf = (c_ubyte * size)()
        length = CFIndex(size)
        rc = _iokit.IOHIDDeviceGetReport(self._device.ref, report_type, report_id,
                                         buf, byref(length))
        self.last_error = rc
        if rc != kIOReturnSuccess or length.value <= 0:
            return None
        data = bytes(buf[:min(length.value, size)])
        if report_id and (not data or data[0] != report_id):
            data = bytes([report_id]) + data
        return data

    def get_feature(self, report_id: int, size: int) -> Optional[bytes]:
        return self._get_report(kIOHIDReportTypeFeature, report_id, size)


def read_battery_strength(path: str) -> Optional[int]:
    """按描述符读这个集合的电池百分比（0~100），读不到返回 None。"""
    return _RUNTIME.read_battery(path)


def _battery_elements(device_ref: int) -> list:
    """该设备上所有「电量用法」的元素（含 Input / Feature 两种）。

    把元素扫描收在一处：判据（有哪些页面算电池）与读取（怎么把原始值折成百分比）
    都从这里出发，`has_battery_usage` 与 `_battery_of` 才不会各写一套、各漏一页。
    返回的指针归设备所有，释放数组不影响它们。
    """
    array = _iokit.IOHIDDeviceCopyMatchingElements(device_ref, None, 0)
    if not array:
        return []
    found = []
    try:
        for index in range(_cf.CFArrayGetCount(array)):
            element = _cf.CFArrayGetValueAtIndex(array, index)
            if not element:
                continue
            page = _iokit.IOHIDElementGetUsagePage(element)
            usage = _iokit.IOHIDElementGetUsage(element)
            if (page, usage) in BATTERY_USAGES:
                found.append(element)
    finally:
        _cf.CFRelease(array)
    return found


def _percent_of(element: int, raw: int) -> Optional[int]:
    """原始值 → 百分比。

    不能一律当 0~100 用：同样声明了 Battery Strength，有的固件按逻辑范围
    0~255 上报。这里按描述符声明的 logicalMin/logicalMax 折算，范围大得离谱
    （例如把 mV 塞进这个元素）时只认 0~100 的原值，绝不硬算出一个数字。
    """
    lo = _iokit.IOHIDElementGetLogicalMin(element)
    hi = _iokit.IOHIDElementGetLogicalMax(element)
    span = hi - lo
    if 0 < span <= 1000 and lo <= raw <= hi:
        percent = round((raw - lo) * 100 / span)
        return percent if 0 <= percent <= 100 else None
    return raw if 0 <= raw <= 100 else None


def has_battery_usage(path: str) -> bool:
    """这个集合是否暴露了标准 HID 电量用法（与厂商无关的判据）。"""
    try:
        device = _RUNTIME.resolve(path)
    except OSError:
        return False
    return bool(_battery_elements(device.ref))
