"""按 BatteryHarbor 的 macOS 实测约定，复现 Compx 命令 3/4 的收发。

关键约定（来自 BatteryHarbor Sources/BatteryHarborCore/HID.swift + Protocols.swift）：
- 缓冲区第 0 字节 = report ID，同时把 reportID 作为 SetReport 的第 3 个参数
- payload 16 字节：payload[0]=命令，payload[15]=0x55-8-命令
- 有些接收器要第二次 OUT 才吐出上一次的回包 → 发两次再等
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


def main() -> int:
    target = None
    it = c_uint32()
    iokit.IOServiceGetMatchingServices(0, iokit.IOServiceMatching(b"IOHIDDevice"), byref(it))
    while True:
        svc = iokit.IOIteratorNext(it)
        if not svc:
            break
        ref = iokit.IOHIDDeviceCreate(None, svc)
        if ref and pint(ref, "VendorID") == 0x3554 and pint(ref, "MaxOutputReportSize") >= 17:
            target = ref
        iokit.IOObjectRelease(svc)
    iokit.IOObjectRelease(it)
    if not target:
        print("未找到目标")
        return 1
    dev = target

    mode = cfstr("kCFRunLoopDefaultMode")
    got = []
    buf = (c_uint8 * 65)()

    def on_report(ctx, result, sender, rtype, rid, report, length):
        data = bytes(ctypes.cast(report, ctypes.POINTER(c_uint8))[:length]) if length else b""
        got.append((rid, data))

    CB = ctypes.CFUNCTYPE(None, c_void_p, IOReturn, c_void_p, c_int32,
                          c_uint32, ctypes.POINTER(c_uint8), CFIndex)
    cb = CB(on_report)
    iokit.IOHIDDeviceRegisterInputReportCallback(dev, buf, 65, cb, None)
    iokit.IOHIDDeviceScheduleWithRunLoop(dev, cf.CFRunLoopGetCurrent(), mode)
    print(f"open rc=0x{iokit.IOHIDDeviceOpen(dev, 0) & 0xFFFFFFFF:08X}")
    cf.CFRunLoopRunInMode(mode, 0.3, False)

    def send(cmd: int, with_id: bool, subtype: int = 0):
        payload = bytearray(16)
        payload[0] = cmd
        payload[4] = subtype
        payload[15] = (0x55 - 8 - cmd - subtype) & 0xFF
        packet = (bytes([0x08]) + bytes(payload)) if with_id else bytes(payload)
        return iokit.IOHIDDeviceSetReport(dev, 1, 0x08, packet, len(packet))

    def probe(cmd: int, subtype: int = 0, rounds: int = 3, window: float = 2.0):
        """连发 rounds 次（间隔 250ms），期间持续泵运行循环收集所有报告。"""
        got.clear()
        rcs = []
        t0 = time.time()
        t_end = t0 + window
        next_send = 0.0
        sent = 0
        first = None
        while time.time() < t_end:
            if time.time() >= next_send and sent < rounds:
                rcs.append(send(cmd, True, subtype))
                sent += 1
                next_send = time.time() + 0.25
            cf.CFRunLoopRunInMode(mode, 0.02, False)
            if first is None:
                hit = next((g for g in got if g[0] == 0x08), None)
                if hit:
                    first = (time.time() - t0, sent, hit[1])
        tag = f"cmd=0x{cmd:02X} sub={subtype}"
        if first:
            dt, at, d = first
            print(f"  {tag} 第 {at} 帧回包（{dt:.2f}s）len={len(d)}: {d.hex(' ')}")
            return d
        print(f"  {tag} 发{sent}帧 无回包（其它报告 {len(got)} 条）")
        return None

    if len(sys.argv) > 1 and sys.argv[1] == "battery":
        secs = float(sys.argv[2]) if len(sys.argv) > 2 else 25.0
        print(f"\n== 电量命令长窗口（{secs:.0f}s，每 250ms 一帧，请持续晃动鼠标）==")
        probe(0x04, rounds=int(secs * 4), window=secs)
        print(f"  期间收到全部报告 {len(got)} 条")
        return 0

    print("\n== 命令扫描 ==")
    for cmd in (0x01, 0x03, 0x04, 0x05, 0x06, 0x08, 0x09, 0x0A):
        probe(cmd)
    print("\n== 命令 4 换 subtype / 加长等待 ==")
    probe(0x04, subtype=2, rounds=4, window=3.0)
    probe(0x04, subtype=1, rounds=4, window=3.0)


    iokit.IOHIDDeviceRegisterInputReportCallback(dev, buf, 65, CB(), None)
    iokit.IOHIDDeviceUnscheduleFromRunLoop(dev, cf.CFRunLoopGetCurrent(), mode)
    iokit.IOHIDDeviceClose(dev, 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
