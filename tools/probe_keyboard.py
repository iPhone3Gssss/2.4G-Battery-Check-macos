"""只读探测 25A7:FA70「2.4G Wireless Receiver」：先不写任何帧。

1. 列出它所有集合的 usage/报告长度/报告 ID
2. 逐个 GetReport(Feature) 读 1..16 号报告（只读，不写设备）
3. 打开每个集合监听 8 秒，看有没有周期推送的输入报告
用法：python3 tools/probe_keyboard.py [秒数]
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")
from app.hid.core import HidDevice, enumerate_devices

VID = 0x25A7


def main() -> int:
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 8.0
    cols = [i for i in enumerate_devices() if i.vid == VID]
    if not cols:
        print(f"未找到 VID {VID:04X} 的设备")
        return 1
    print(f"共 {len(cols)} 个集合\n")
    for i in cols:
        print(f"  {i.usage_page:04X}:{i.usage:04X} in={i.input_len} out={i.output_len} "
              f"feat={i.feature_len} ids={sorted(i.report_ids)} path={i.path}")

    print("\n== 只读 Feature 报告（ID 1..16）==")
    for i in cols:
        if not i.feature_len:
            continue
        try:
            dev = HidDevice(i.path)
        except OSError as exc:
            print(f"  {i.usage_page:04X}:{i.usage:04X} 打不开: {exc}")
            continue
        try:
            for rid in range(1, 17):
                buf = dev.get_feature(rid, max(i.feature_len, 8))
                if buf:
                    print(f"  [{i.usage_page:04X}:{i.usage:04X}] feat 0x{rid:02X} "
                          f"len={len(buf)}: {buf.hex(' ')}")
        finally:
            dev.close()

    print(f"\n== 打开各集合监听 {secs:.0f}s（看是否有推送）==")
    handles = []
    for i in cols:
        try:
            dev = HidDevice(i.path)
            handles.append((i, dev))
        except OSError as exc:
            print(f"  {i.usage_page:04X}:{i.usage:04X} 打不开: {exc}")
    print(f"  已打开 {len(handles)} 个")
    deadline = time.time() + secs
    seen = {}
    while time.time() < deadline:
        for i, dev in handles:
            data = dev.read(256, 100)
            if data:
                key = (i.usage_page, i.usage, data[0])
                seen[key] = seen.get(key, 0) + 1
                if seen[key] <= 3:
                    print(f"  ← [{i.usage_page:04X}:{i.usage:04X}] id=0x{data[0]:02X} "
                          f"len={len(data)}: {data.hex(' ')}", flush=True)
    print("\n== 汇总（每个集合/报告 ID 的条数）==")
    for (page, usage, rid), count in sorted(seen.items()):
        print(f"  {page:04X}:{usage:04X} id=0x{rid:02X} × {count}")
    for _, dev in handles:
        dev.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
