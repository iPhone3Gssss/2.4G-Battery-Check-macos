"""监听模式：持续发查询帧，把所有输入报告原样打出来。

用法：python3 tools/probe_listen.py <秒数>
配合操作：运行期间请晃动鼠标，用来区分「设备休眠不回包」与「macOS 收不到回包」。
"""
from __future__ import annotations

import ctypes
import sys
import time
from ctypes import byref, c_int32, c_uint32, c_uint8, c_void_p, c_char_p

iokit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

IOReturn = c_int32
CFIndex = ctypes.c_long
kCFStringEncodingUTF8 = 0x08000100
kCFNumberSInt32Type = 3

cf.CFStringCreateWithCString.restype = c_void_p
cf.CFStringCreateWithCString.argtypes = [c_void_p, c_char_p, c_uint32]
cf.CFNumberGetValue.restype = ctypes.c_bool
cf.CFNumberGetValue.argtypes = [c_void_p, c_int32, c_void_p]
cf.CFGetTypeID.restype = ctypes.c_ulong
cf.CFGetTypeID.argtypes = [c_void_p]
cf.CFNumberGetTypeID.restype = ctypes.c_ulong
cf.CFRunLoopGetCurrent.restype = c_void_p
cf.CFRunLoopRunInMode.restype = c_int32
cf.CFRunLoopRunInMode.argtypes = [c_void_p, ctypes.c_double, ctypes.c_bool]

for name, res, args in [
    ("IOServiceGetMatchingServices", IOReturn, [c_uint32, c_void_p, ctypes.POINTER(c_uint32)]),
    ("IOIteratorNext", c_uint32, [c_uint32]),
    ("IOObjectRelease", IOReturn, [c_uint32]),
    ("IOServiceMatching", c_void_p, [c_char_p]),
    ("IOHIDDeviceCreate", c_void_p, [c_void_p, c_uint32]),
    ("IOHIDDeviceGetProperty", c_void_p, [c_void_p, c_void_p]),
    ("IOHIDDeviceOpen", IOReturn, [c_void_p, c_uint32]),
    ("IOHIDDeviceClose", IOReturn, [c_void_p, c_uint32]),
    ("IOHIDDeviceSetReport", IOReturn, [c_void_p, c_int32, CFIndex, c_char_p, CFIndex]),
    ("IOHIDDeviceRegisterInputReportCallback", None,
     [c_void_p, ctypes.POINTER(c_uint8), CFIndex, c_void_p, c_void_p]),
    ("IOHIDDeviceScheduleWithRunLoop", None, [c_void_p, c_void_p, c_void_p]),
    ("IOHIDDeviceUnscheduleFromRunLoop", None, [c_void_p, c_void_p, c_void_p]),
]:
    getattr(iokit, name).restype = res
    if args:
        getattr(iokit, name).argtypes = args


def cfstr(s):
    return cf.CFStringCreateWithCString(None, s.encode(), kCFStringEncodingUTF8)


def pint(dev, key):
    v = iokit.IOHIDDeviceGetProperty(dev, cfstr(key))
    if not v or cf.CFGetTypeID(v) != cf.CFNumberGetTypeID():
        return 0
    o = c_int32(0)
    cf.CFNumberGetValue(v, kCFNumberSInt32Type, byref(o))
    return o.value


def open_targets():
    """返回该接收器所有可打开的接口（VID 0x3554）。"""
    out = []
    it = c_uint32()
    iokit.IOServiceGetMatchingServices(0, iokit.IOServiceMatching(b"IOHIDDevice"), byref(it))
    while True:
        svc = iokit.IOIteratorNext(it)
        if not svc:
            break
        ref = iokit.IOHIDDeviceCreate(None, svc)
        if ref and pint(ref, "VendorID") == 0x3554:
            rc = iokit.IOHIDDeviceOpen(ref, 0)
            out.append((ref, pint(ref, "PrimaryUsagePage"), pint(ref, "MaxOutputReportSize"), rc))
        iokit.IOObjectRelease(svc)
    iokit.IOObjectRelease(it)
    return out


def main() -> int:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 30.0
    devs = open_targets()
    print(f"打开 {len(devs)} 个接口: {[(hex(p), o, hex(rc & 0xFFFFFFFF)) for _, p, o, rc in devs]}")
    mode = cfstr("kCFRunLoopDefaultMode")
    bufs, cbs = {}, {}

    def make_cb(page):
        def on_report(ctx, result, sender, rtype, rid, report, length):
            data = bytes(ctypes.cast(report, ctypes.POINTER(c_uint8))[:length]) if length else b""
            print(f"  ← [{page:#06x}] input id=0x{rid:02X} len={length}: {data.hex(' ')}", flush=True)
        return on_report

    CB = ctypes.CFUNCTYPE(None, c_void_p, IOReturn, c_void_p, c_int32,
                          c_uint32, ctypes.POINTER(c_uint8), CFIndex)
    for ref, page, out_len, rc in devs:
        if out_len < 17:
            # 没有可写报告集合的接口只监听
            pass
        buf = (c_uint8 * 65)()
        cb = CB(make_cb(page))
        bufs[ref], cbs[ref] = buf, cb
        iokit.IOHIDDeviceRegisterInputReportCallback(ref, buf, 65, cb, None)
        iokit.IOHIDDeviceScheduleWithRunLoop(ref, cf.CFRunLoopGetCurrent(), mode)
    cf.CFRunLoopRunInMode(mode, 0.5, False)

    payload = bytearray(16)
    payload[0] = 0x04
    payload[15] = 0x49
    target = [r for r, p, o, rc in devs if o >= 17]
    print(f"开始监听 {seconds:.0f}s，每秒发 1 帧，当收到 id=0x08 时用 '⬤' 标注\n", flush=True)
    t_end = time.time() + seconds
    sent = 0
    while time.time() < t_end:
        for ref in target:
            rc = iokit.IOHIDDeviceSetReport(ref, 1, 0x08, bytes(payload), 16)
            sent += 1
            if rc != 0:
                print(f"  SetReport rc=0x{rc & 0xFFFFFFFF:08X}", flush=True)
        cf.CFRunLoopRunInMode(mode, 1.0, True)
    print(f"\n结束：发出 {sent} 帧", flush=True)

    for ref, page, out_len, rc in devs:
        iokit.IOHIDDeviceRegisterInputReportCallback(ref, bufs[ref], 65, CB(), None)
        iokit.IOHIDDeviceUnscheduleFromRunLoop(ref, cf.CFRunLoopGetCurrent(), mode)
        iokit.IOHIDDeviceClose(ref, 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
