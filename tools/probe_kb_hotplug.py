"""热插拔监听：拔插接收器时，接收器通常会推一次状态帧。

持续枚举 + 监听 25A7 的所有集合，把收到的每个报告（除按键）原样打印。
用法：python3 tools/probe_kb_hotplug.py [秒数]
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")
from app.hid.core import HidDevice, enumerate_devices

VID = 0x25A7


def main() -> int:
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 45.0
    print(f"监听 {secs:.0f}s，请在第 5 秒左右拔下接收器、等 2 秒再插回，然后敲几个键\n", flush=True)
    deadline = time.time() + secs
    handles: dict = {}
    last_refresh = 0.0
    seen = {}
    while time.time() < deadline:
        now = time.time()
        if now - last_refresh > 1.0:
            last_refresh = now
            try:
                cols = [i for i in enumerate_devices() if i.vid == VID]
            except Exception as exc:
                print(f"枚举失败: {exc}", flush=True)
                cols = []
            live = {c.path for c in cols}
            for path in list(handles):
                if path not in live:
                    handles.pop(path).close()
                    print(f"  [移除] {path}", flush=True)
            for c in cols:
                if c.path in handles:
                    continue
                try:
                    handles[c.path] = HidDevice(c.path)
                    print(f"  [打开] {c.usage_page:04X}:{c.usage:04X} "
                          f"in={c.input_len} feat={c.feature_len}", flush=True)
                except OSError as exc:
                    print(f"  [打不开] {c.usage_page:04X}:{c.usage:04X}: {exc}", flush=True)
        for path, dev in list(handles.items()):
            data = dev.read(256, 30)
            if not data:
                continue
            key = (path.split(":")[-2], path.split(":")[-1], data[0])
            seen[key] = seen.get(key, 0) + 1
            if not (data[0] == 0 and len(data) == 8):
                print(f"  ← [{key[0]}:{key[1]}] id=0x{data[0]:02X} len={len(data)}: "
                      f"{data.hex(' ')}", flush=True)
    print("\n== 汇总（非按键报告）==")
    for (page, usage, rid), count in sorted(seen.items()):
        if rid == 0 and count:
            continue
        print(f"  {page}:{usage} id=0x{rid:02X} × {count}")
    print(f"  按键报告 0x00 × {sum(v for k, v in seen.items() if k[2] == 0)}")
    for dev in handles.values():
        dev.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
