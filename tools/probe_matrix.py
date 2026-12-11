"""对照矩阵：定位 macOS 上这条查询为什么没有回包。

三个变量：report id、payload 长度、打开方式（普通/独占）。
全程记录三个接口的所有输入报告，标明来自哪个接口。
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
cf.CFStringGetTypeID.restype = ctypes.c_ulong
cf.CFNumberGetTypeID.restype = ctypes.c_ulong
cf.CFStringGetCString.restype = ctypes.c_bool
cf.CFStringGetCString.argtypes = [c_void_p, c_char_p, CFIndex, c_uint32]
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


CB = ctypes.CFUNCTYPE(None, c_void_p, IOReturn, c_void_p, c_int32,
                      c_uint32, ctypes.POINTER(c_uint8), CFIndex)


def main() -> int:
    # 枚举 3554 的所有 IOHIDDevice，按 (usage_page, usage) 打标签
    entries = []
    it = c_uint32()
    iokit.IOServiceGetMatchingServices(0, iokit.IOServiceMatching(b"IOHIDDevice"), byref(it))
    while True:
        svc = iokit.IOIteratorNext(it)
        if not svc:
            break
        ref = iokit.IOHIDDeviceCreate(None, svc)
        if ref and pint(ref, "VendorID") == 0x3554:
            entries.append((ref, pint(ref, "PrimaryUsagePage"), pint(ref, "PrimaryUsage"),
                            pint(ref, "MaxOutputReportSize")))
        iokit.IOObjectRelease(svc)
    iokit.IOObjectRelease(it)
    print("设备:", [(hex(p), hex(u), o) for _, p, u, o in entries])

    mode = cfstr("kCFRunLoopDefaultMode")
    bufs, cbs = {}, {}
    reports = []

    def make_cb(tag):
        def on_report(ctx, result, sender, rtype, rid, report, length):
            data = bytes(ctypes.cast(report, ctypes.POINTER(c_uint8))[:length]) if length else b""
            if tag != "mouse":                      # 鼠标移动报告刷屏，只在最后统计
                print(f"  ← [{tag}] id=0x{rid:02X} len={length}: {data.hex(' ')}", flush=True)
            reports.append((tag, rid, data))
        return on_report

    def open_all(opt):
        opened = []
        for ref, page, usage, out in entries:
            tag = "mouse" if (page, usage) == (1, 2) else f"{page:04x}:{usage:04x}"
            rc = iokit.IOHIDDeviceOpen(ref, opt)
            if rc != 0:
                print(f"  open {tag} opt={opt} rc=0x{rc & 0xFFFFFFFF:08X}", flush=True)
                continue
            buf = (c_uint8 * 65)()
            cb = CB(make_cb(tag))
            bufs[ref], cbs[ref] = buf, cb
            iokit.IOHIDDeviceRegisterInputReportCallback(ref, buf, 65, cb, None)
            iokit.IOHIDDeviceScheduleWithRunLoop(ref, cf.CFRunLoopGetCurrent(), mode)
            opened.append(ref)
        return opened

    def close_all(opened):
        for ref in opened:
            iokit.IOHIDDeviceRegisterInputReportCallback(ref, bufs[ref], 65, CB(), None)
            iokit.IOHIDDeviceUnscheduleFromRunLoop(ref, cf.CFRunLoopGetCurrent(), mode)
            iokit.IOHIDDeviceClose(ref, 0)

    vendor = [r for r, p, u, o in entries if o >= 17]
    if not vendor:
        print("没有可写接口")
        return 1
    dev = vendor[0]

    cases = [
        ("A 普通打开 rid=08 payload=16 (04,0*14,49)", 0, 0x08, bytes([4] + [0] * 14 + [0x49])),
        ("B 普通打开 rid=08 payload=17 (08,04,0*14,49)", 0, 0x08, bytes([8, 4] + [0] * 14 + [0x49])),
        ("C 普通打开 rid=00 payload=17 (08,04,0*14,49)", 0, 0x00, bytes([8, 4] + [0] * 14 + [0x49])),
        ("D 独占打开 rid=08 payload=16", 1, 0x08, bytes([4] + [0] * 14 + [0x49])),
    ]

    for title, opt, rid, payload in cases:
        print(f"\n== {title} ==")
        opened = open_all(opt)
        cf.CFRunLoopRunInMode(mode, 0.4, False)
        before = len(reports)
        rc = iokit.IOHIDDeviceSetReport(dev, 1, rid, payload, len(payload))
        print(f"  SetReport rc=0x{rc & 0xFFFFFFFF:08X} len={len(payload)}", flush=True)
        t_end = time.time() + 3.0
        while time.time() < t_end:
            cf.CFRunLoopRunInMode(mode, 0.3, True)
        hits = [r for r in reports[before:] if r[1] == rid and r[0] != "mouse"]
        print(f"  3 秒内 vendor 接口收到 {len(hits)} 条匹配报告，"
              f"鼠标报告 {len([x for x in reports[before:] if x[0] == 'mouse'])} 条")
        close_all(opened)
        time.sleep(0.5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
