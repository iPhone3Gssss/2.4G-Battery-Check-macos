"""穷举探测：确认这块接收器在 macOS 上到底哪条通道能吐出电量。

不改协议、不猜偏移，全部按实测输出。
用法：python3 tools/probe_reports.py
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

for name, res, args in [
    ("CFStringCreateWithCString", c_void_p, [c_void_p, c_char_p, c_uint32]),
    ("CFNumberGetValue", ctypes.c_bool, [c_void_p, c_int32, c_void_p]),
    ("CFGetTypeID", ctypes.c_ulong, [c_void_p]),
    ("CFStringGetTypeID", ctypes.c_ulong, []),
    ("CFNumberGetTypeID", ctypes.c_ulong, []),
    ("CFStringGetCString", ctypes.c_bool, [c_void_p, c_char_p, CFIndex, c_uint32]),
    ("CFRunLoopGetCurrent", c_void_p, []),
    ("CFRunLoopRunInMode", c_int32, [c_void_p, ctypes.c_double, ctypes.c_bool]),
]:
    getattr(cf, name).restype = res
    if args:
        getattr(cf, name).argtypes = args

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
    ("IOHIDDeviceGetReport", IOReturn, [c_void_p, c_int32, CFIndex, ctypes.POINTER(c_uint8),
                                        ctypes.POINTER(CFIndex)]),
    ("IOHIDDeviceRegisterInputReportCallback", None,
     [c_void_p, ctypes.POINTER(c_uint8), CFIndex, c_void_p, c_void_p]),
    ("IOHIDDeviceScheduleWithRunLoop", None, [c_void_p, c_void_p, c_void_p]),
    ("IOHIDDeviceUnscheduleFromRunLoop", None, [c_void_p, c_void_p, c_void_p]),
]:
    getattr(iokit, name).restype = res
    if args:
        getattr(iokit, name).argtypes = args


def cfstr(s: str):
    return cf.CFStringCreateWithCString(None, s.encode(), kCFStringEncodingUTF8)


def pstr(dev, key):
    v = iokit.IOHIDDeviceGetProperty(dev, cfstr(key))
    if not v or cf.CFGetTypeID(v) != cf.CFStringGetTypeID():
        return ""
    b = ctypes.create_string_buffer(512)
    cf.CFStringGetCString(v, b, 512, kCFStringEncodingUTF8)
    return b.value.decode("utf-8", "replace")


def pint(dev, key):
    v = iokit.IOHIDDeviceGetProperty(dev, cfstr(key))
    if not v or cf.CFGetTypeID(v) != cf.CFNumberGetTypeID():
        return 0
    o = c_int32(0)
    cf.CFNumberGetValue(v, kCFNumberSInt32Type, byref(o))
    return o.value


def find_target():
    it = c_uint32()
    iokit.IOServiceGetMatchingServices(0, iokit.IOServiceMatching(b"IOHIDDevice"), byref(it))
    while True:
        svc = iokit.IOIteratorNext(it)
        if not svc:
            break
        ref = iokit.IOHIDDeviceCreate(None, svc)
        if ref and pint(ref, "VendorID") == 0x3554 and pint(ref, "MaxOutputReportSize") >= 17:
            iokit.IOObjectRelease(it)
            return ref
        iokit.IOObjectRelease(svc)
    return None


def main() -> int:
    dev = find_target()
    if not dev:
        print("未找到目标设备")
        return 1
    print(f"设备: {pstr(dev, 'Product')}  in={pint(dev, 'MaxInputReportSize')} "
          f"out={pint(dev, 'MaxOutputReportSize')} feat={pint(dev, 'MaxFeatureReportSize')}")
    print(f"接口号={pint(dev, 'bInterfaceNumber')} 端点={pint(dev, 'bNumEndpoints')} "
          f"location={pint(dev, 'LocationID'):#x}")

    max_in = 65
    rbuf = (c_uint8 * max_in)()
    events = []

    def on_report(ctx, result, sender, rtype, rid, report, length):
        data = bytes(ctypes.cast(report, ctypes.POINTER(c_uint8))[:length]) if length else b""
        events.append((time.time(), rid, data))
        print(f"  ← input id=0x{rid:02X} len={length}: {data.hex(' ')}")

    CB = ctypes.CFUNCTYPE(None, c_void_p, IOReturn, c_void_p, c_int32,
                          c_uint32, ctypes.POINTER(c_uint8), CFIndex)
    cb = CB(on_report)
    mode = cfstr("kCFRunLoopDefaultMode")
    rc = iokit.IOHIDDeviceOpen(dev, 0)
    print(f"open rc=0x{rc & 0xFFFFFFFF:08X}")
    if rc:
        return 2
    iokit.IOHIDDeviceRegisterInputReportCallback(dev, rbuf, max_in, cb, None)
    iokit.IOHIDDeviceScheduleWithRunLoop(dev, cf.CFRunLoopGetCurrent(), mode)
    cf.CFRunLoopRunInMode(mode, 0.3, False)

    print("\n== 扫描 Feature 报告（ID 0x01-0x10）==")
    for rid in range(1, 0x11):
        buf = (c_uint8 * 64)()
        ln = CFIndex(64)
        rc = iokit.IOHIDDeviceGetReport(dev, 2, rid, buf, byref(ln))
        if rc == 0:
            data = bytes(buf[:min(ln.value, 64)])
            print(f"  feat 0x{rid:02X} ok len={ln.value}: {data.hex(' ')}")
        else:
            print(f"  feat 0x{rid:02X} rc=0x{rc & 0xFFFFFFFF:08X}")

    print("\n== 扫描 Input GetReport（ID 0x01-0x10）==")
    for rid in range(1, 0x11):
        buf = (c_uint8 * 64)()
        ln = CFIndex(64)
        rc = iokit.IOHIDDeviceGetReport(dev, 0, rid, buf, byref(ln))
        if rc == 0:
            data = bytes(buf[:min(ln.value, 64)])
            if any(data):
                print(f"  input 0x{rid:02X} ok len={ln.value}: {data.hex(' ')}")

    print("\n== 连发 Nordic52 帧 8 秒（每秒 1 帧），监听所有输入报告 ==")
    payload = bytearray(16)
    payload[0] = 0x04
    payload[15] = 0x49
    t_end = time.time() + 8
    while time.time() < t_end:
        rc = iokit.IOHIDDeviceSetReport(dev, 1, 0x08, bytes(payload), 16)
        cf.CFRunLoopRunInMode(mode, 1.0, False)
    print(f"发送完毕，收到 {len(events)} 个输入报告")

    iokit.IOHIDDeviceRegisterInputReportCallback(dev, rbuf, max_in, CB(), None)
    iokit.IOHIDDeviceUnscheduleFromRunLoop(dev, cf.CFRunLoopGetCurrent(), mode)
    iokit.IOHIDDeviceClose(dev, 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
