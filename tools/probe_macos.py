"""macOS IOKit 探测：验证原生 API 能否枚举 HID 并读出 2.4G 接收器电量。

只用 macOS 原生框架（IOKit + CoreFoundation），不依赖 hidapi / pyobjc。
用法：python3 tools/probe_macos.py
"""
from __future__ import annotations

import ctypes
import sys
import time
from ctypes import byref, c_int32, c_uint32, c_uint8, c_void_p, c_char_p

iokit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

IOReturn = c_int32
io_object_t = c_uint32
io_iterator_t = c_uint32
io_service_t = c_uint32
CFTypeRef = c_void_p
CFStringRef = c_void_p
CFIndex = ctypes.c_long

kCFStringEncodingUTF8 = 0x08000100
kCFNumberSInt32Type = 3
kCFNumberSInt64Type = 4
kIOHIDReportTypeInput = 0
kIOHIDReportTypeOutput = 1
kIOHIDReportTypeFeature = 2

cf.CFStringCreateWithCString.restype = CFStringRef
cf.CFStringCreateWithCString.argtypes = [c_void_p, c_char_p, c_uint32]
cf.CFStringGetCString.restype = ctypes.c_bool
cf.CFStringGetCString.argtypes = [CFStringRef, c_char_p, CFIndex, c_uint32]
cf.CFNumberGetValue.restype = ctypes.c_bool
cf.CFNumberGetValue.argtypes = [CFTypeRef, c_int32, c_void_p]
cf.CFRelease.restype = None
cf.CFRelease.argtypes = [CFTypeRef]
cf.CFGetTypeID.restype = ctypes.c_ulong
cf.CFGetTypeID.argtypes = [CFTypeRef]
cf.CFStringGetTypeID.restype = ctypes.c_ulong
cf.CFNumberGetTypeID.restype = ctypes.c_ulong
cf.CFRunLoopGetCurrent.restype = c_void_p
cf.CFRunLoopRunInMode.restype = c_int32
cf.CFRunLoopRunInMode.argtypes = [CFStringRef, ctypes.c_double, ctypes.c_bool]

iokit.IOServiceGetMatchingServices.restype = IOReturn
iokit.IOServiceGetMatchingServices.argtypes = [io_object_t, CFTypeRef, ctypes.POINTER(io_iterator_t)]
iokit.IOIteratorNext.restype = io_object_t
iokit.IOIteratorNext.argtypes = [io_iterator_t]
iokit.IOObjectRelease.restype = IOReturn
iokit.IOObjectRelease.argtypes = [io_object_t]
iokit.IOServiceMatching.restype = CFTypeRef
iokit.IOServiceMatching.argtypes = [c_char_p]
iokit.IOHIDDeviceCreate.restype = c_void_p
iokit.IOHIDDeviceCreate.argtypes = [c_void_p, io_service_t]
iokit.IOHIDDeviceGetProperty.restype = CFTypeRef
iokit.IOHIDDeviceGetProperty.argtypes = [c_void_p, CFStringRef]
iokit.IOHIDDeviceOpen.restype = IOReturn
iokit.IOHIDDeviceOpen.argtypes = [c_void_p, c_uint32]
iokit.IOHIDDeviceSetReport.restype = IOReturn
iokit.IOHIDDeviceSetReport.argtypes = [c_void_p, c_int32, CFIndex, c_char_p, CFIndex]
iokit.IOHIDDeviceGetReport.restype = IOReturn
iokit.IOHIDDeviceGetReport.argtypes = [c_void_p, c_int32, CFIndex, ctypes.POINTER(c_uint8),
                                       ctypes.POINTER(CFIndex)]
iokit.IOHIDDeviceRegisterInputReportCallback.restype = None
iokit.IOHIDDeviceRegisterInputReportCallback.argtypes = [
    c_void_p, ctypes.POINTER(c_uint8), CFIndex, c_void_p, c_void_p]
iokit.IOHIDDeviceScheduleWithRunLoop.restype = None
iokit.IOHIDDeviceScheduleWithRunLoop.argtypes = [c_void_p, c_void_p, CFStringRef]


def cfstr(s: str) -> CFStringRef:
    return cf.CFStringCreateWithCString(None, s.encode(), kCFStringEncodingUTF8)


def prop_str(dev: c_void_p, key: str) -> str:
    v = iokit.IOHIDDeviceGetProperty(dev, cfstr(key))
    if not v or cf.CFGetTypeID(v) != cf.CFStringGetTypeID():
        return ""
    buf = ctypes.create_string_buffer(512)
    cf.CFStringGetCString(v, buf, 512, kCFStringEncodingUTF8)
    return buf.value.decode("utf-8", "replace")


def prop_int(dev: c_void_p, key: str) -> int:
    v = iokit.IOHIDDeviceGetProperty(dev, cfstr(key))
    if not v or cf.CFGetTypeID(v) != cf.CFNumberGetTypeID():
        return 0
    out = c_int32(0)
    cf.CFNumberGetValue(v, kCFNumberSInt32Type, byref(out))
    return out.value


def enumerate():
    """枚举所有 IOHIDDevice 服务 → [(ref, props)]。"""
    it = io_iterator_t()
    rc = iokit.IOServiceGetMatchingServices(0, iokit.IOServiceMatching(b"IOHIDDevice"), byref(it))
    if rc != 0:
        print(f"IOServiceGetMatchingServices rc={rc}")
        return []
    out = []
    while True:
        svc = iokit.IOIteratorNext(it)
        if not svc:
            break
        ref = iokit.IOHIDDeviceCreate(None, svc)
        if ref:
            out.append((ref, dict(
                vid=prop_int(ref, "VendorID"), pid=prop_int(ref, "ProductID"),
                product=prop_str(ref, "Product"), transport=prop_str(ref, "Transport"),
                page=prop_int(ref, "PrimaryUsagePage"), usage=prop_int(ref, "PrimaryUsage"),
                in_len=prop_int(ref, "MaxInputReportSize"),
                out_len=prop_int(ref, "MaxOutputReportSize"),
                feat_len=prop_int(ref, "MaxFeatureReportSize"),
                location=prop_int(ref, "LocationID"),
            )))
        iokit.IOObjectRelease(svc)
    iokit.IOObjectRelease(it)
    return out


def main() -> int:
    devs = enumerate()
    print(f"共 {len(devs)} 个 IOHIDDevice\n")
    target = None
    for ref, p in devs:
        if p["page"] >= 0xFF00 or p["vid"] == 0x3554:
            print(f"  {p['vid']:04X}:{p['pid']:04X} page={p['page']:04X} usage={p['usage']:04X} "
                  f"in={p['in_len']} out={p['out_len']} feat={p['feat_len']} "
                  f"transport={p['transport']} '{p['product']}'")
        # macOS 把同一接口内的多个顶层 collection 合并成一个 IOHIDDevice，
        # 这里按「有 17 字节输出报告」来定位，而不是按 usage page
        if p["vid"] == 0x3554 and p["page"] >= 0xFF00 and p["out_len"] >= 17:
            target = (ref, p)
    if not target:
        print("\n未找到 FF02:0002 且 out>=17 的集合 → 无法用 Nordic 52 协议")
        return 1

    ref, p = target
    print(f"\n== 目标集合 {p['vid']:04X}:{p['pid']:04X} FF02:0002 ==")

    # 1) 先打开设备（GetReport/SetReport 都要求已 open，否则返回 kIOReturnNotOpen）
    max_in = max(p["in_len"], 65)
    report_buf = (c_uint8 * max_in)()

    got = []

    def on_report(ctx, result, sender, rtype, report_id, report, length):
        data = bytes(ctypes.cast(report, ctypes.POINTER(c_uint8))[:length]) if length else b""
        got.append((report_id, data))
        print(f"  ← input id=0x{report_id:02X} len={length} type={rtype}: {data[:24].hex(' ')}")

    CB = ctypes.CFUNCTYPE(None, c_void_p, IOReturn, c_void_p, c_int32,
                          c_uint32, ctypes.POINTER(c_uint8), CFIndex)
    cb = CB(on_report)
    iokit.IOHIDDeviceRegisterInputReportCallback(ref, report_buf, max_in, cb, None)
    mode = cfstr("kCFRunLoopDefaultMode")
    iokit.IOHIDDeviceScheduleWithRunLoop(ref, cf.CFRunLoopGetCurrent(), mode)

    rc = iokit.IOHIDDeviceOpen(ref, 0)
    print(f"IOHIDDeviceOpen: rc=0x{rc & 0xFFFFFFFF:08X}")
    if rc != 0:
        return 2
    cf.CFRunLoopRunInMode(mode, 0.3, False)

    # 2) Feature 报告探测（FF04:0002 report 0x06，7 字节 payload）
    fbuf = (c_uint8 * 8)()
    ln = CFIndex(8)
    rc = iokit.IOHIDDeviceGetReport(ref, kIOHIDReportTypeFeature, 0x06, fbuf, byref(ln))
    print(f"Feature GetReport(0x06): rc=0x{rc & 0xFFFFFFFF:08X} len={ln.value} "
          f"{bytes(fbuf[:min(ln.value, 8)]).hex(' ')}")

    # 3) 发 Nordic 52 查询帧：payload = 04 00*14 49（16 字节，report id 单独传 0x08）
    payload = bytearray(16)
    payload[0] = 0x04
    payload[15] = 0x49
    rc = iokit.IOHIDDeviceSetReport(ref, kIOHIDReportTypeOutput, 0x08, bytes(payload), len(payload))
    print(f"SetReport(0x08, 16B payload): rc=0x{rc & 0xFFFFFFFF:08X}")

    deadline = time.time() + 2.0
    while time.time() < deadline and not any(r[0] == 0x08 for r in got):
        cf.CFRunLoopRunInMode(mode, 0.2, False)

    hit = [r for r in got if r[0] == 0x08]
    if hit:
        d = hit[0][1]
        print(f"\n✅ 收到回包 id=0x08 len={len(d)}")
        print(f"   offset6={d[6] if len(d) > 6 else '-'} (电量)  "
              f"offset7={d[7] if len(d) > 7 else '-'} (充电)")
        if len(d) >= 10:
            print(f"   mV={(d[8] << 8) | d[9]}")
    else:
        print("\n❌ 2 秒内没有收到 report 0x08 回包")
        print(f"   期间共收到 {len(got)} 个输入报告")
        # 补一次同步 GetReport(Input) 做交叉验证
        ibuf = (c_uint8 * 17)()
        ln = CFIndex(17)
        rc = iokit.IOHIDDeviceGetReport(ref, kIOHIDReportTypeInput, 0x08, ibuf, byref(ln))
        print(f"   GetReport(Input 0x08): rc=0x{rc & 0xFFFFFFFF:08X} len={ln.value} "
              f"{bytes(ibuf[:min(ln.value, 17)]).hex(' ')}")

    # 干净收尾：先取消调度再释放，否则回调在解释器退出时野指针崩溃
    iokit.IOHIDDeviceRegisterInputReportCallback(ref, report_buf, max_in, CB(), None)
    iokit.IOHIDDeviceUnscheduleFromRunLoop(ref, cf.CFRunLoopGetCurrent(), mode)
    iokit.IOHIDDeviceClose(ref, 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
