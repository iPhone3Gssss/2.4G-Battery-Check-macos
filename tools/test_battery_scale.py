"""离线验证「标准 HID 电池」那条通用通道的百分比换算。

为什么单独测这一段：本机三台设备都不声明标准电量用法（它们走厂商协议），
所以真实硬件覆盖不到这条兜底通道 —— 而这恰恰是**别人的设备**唯一能自动
读到电量的路径。一旦换算写错，表现是"别人装上一看是 30%，其实是 90%"
或者把 mV 当百分比，比崩溃更难发现。

不需要硬件：把 `_iokit` 换成只回答 logicalMin/Max 的桩，直接喂原始值。
"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app.hid.core as core

FAILS = []


def check(name, cond, detail=""):
    print(f"[{'OK ' if cond else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


def with_range(lo, hi):
    """把 _iokit 换成只认 logicalMin/Max 的桩，返回可调用对象。"""
    stub = types.SimpleNamespace(
        IOHIDElementGetLogicalMin=lambda element: lo,
        IOHIDElementGetLogicalMax=lambda element: hi,
    )
    core._iokit = stub
    return lambda raw: core._percent_of(object(), raw)


real = core._iokit
try:
    # 1. 规范写法 0~100：原值就是百分比
    f = with_range(0, 100)
    for raw in (0, 1, 9, 50, 99, 100):
        check(f"0~100 原值 {raw} → {raw}", f(raw) == raw, str(f(raw)))

    # 2. 常见的不合规写法 0~255：按逻辑范围折算，不能直接当百分比
    f = with_range(0, 255)
    check("0~255 的 255 → 100", f(255) == 100, str(f(255)))
    check("0~255 的 128 → 50", f(128) == 50, str(f(128)))
    check("0~255 的 0 → 0", f(0) == 0, str(f(0)))

    # 3. 电压之类的超大范围：不硬算，只认 0~100 的原值
    f = with_range(0, 5000)
    check("0~5000 的 3600（mV）不折算", f(3600) is None, str(f(3600)))
    check("0~5000 的 90 仍按原值取", f(90) == 90, str(f(90)))

    # 4. 逻辑范围非 0 起（例如 1~100）
    f = with_range(1, 100)
    check("1~100 的 1 → 0", f(1) == 0, str(f(1)))
    check("1~100 的 100 → 100", f(100) == 100, str(f(100)))

    # 5. 越界值不猜
    f = with_range(0, 100)
    check("0~100 的 200 判为无效", f(200) is None, str(f(200)))
    check("0~100 的 70000 判为无效", f(70000) is None, str(f(70000)))

    # 6. 认的电量用法要覆盖三族页面
    for pair in ((0x06, 0x20), (0x85, 0x66), (0x84, 0x65), (0x84, 0x66)):
        check(f"声明了 {pair[0]:02X}:{pair[1]:02X}", pair in core.BATTERY_USAGES)

    # 7. Feature 元素常量（时间戳豁免用到它）
    check("Feature 元素类型 = 0x101", core.kIOHIDElementTypeFeature == 0x101)
finally:
    core._iokit = real

print()
if FAILS:
    print(f"失败 {len(FAILS)} 项：{FAILS}")
    sys.exit(1)
print("全部通过 ✅")
