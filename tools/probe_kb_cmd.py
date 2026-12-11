"""探测 25A7:FA70 键盘接收器：按 CompX 的只读命令（0x03 链路 / 0x04 电量）试探。

依据：Linux 内核 hid-compx 补丁（CompX VID 0x25a7）——feature 报告下发请求，
input 报告回包，命令 0x03 = 链路状态、0x04 = 电量与外部供电。两者都是只读。
本机这块是 FA70 键盘接收器，报告长度只有 8 字节（鼠标款是 17 字节），
所以同时试 8 字节与 16 字节两种帧长，并只发 0x01/0x03/0x04 三个只读命令。
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")
from app.hid.core import HidDevice, enumerate_devices

VID = 0x25A7
FEATURE_PATHS = [(0xFF02, 0x0002, 0x08), (0xFF02, 0x0002, 0x06)]
INPUT_PATHS = [(0xFF01, 0x0000), (0xFF02, 0x0002)]


def pick(cols, page, usage):
    for c in cols:
        if c.usage_page == page and c.usage == usage:
            return c
    return None


def main() -> int:
    cols = [i for i in enumerate_devices() if i.vid == VID]
    if not cols:
        print("未找到 25A7 设备")
        return 1

    listeners = []
    for page, usage in INPUT_PATHS:
        c = pick(cols, page, usage)
        if not c:
            continue
        try:
            listeners.append((c, HidDevice(c.path)))
        except OSError as exc:
            print(f"  监听 {page:04X}:{usage:04X} 打不开: {exc}")

    feature_coll = pick(cols, 0xFF02, 0x0002)
    if not feature_coll:
        print("没有 FF02:0002 feature 集合")
        return 1
    fdev = HidDevice(feature_coll.path)

    def drain(seconds):
        out = []
        t_end = time.time() + seconds
        while time.time() < t_end:
            for c, d in listeners:
                data = d.read(64, 30)
                if data:
                    out.append((c.usage_page, c.usage, data))
        return out

    print("== 基线：读 feature 0x06 / 0x08 ==")
    for rid in (0x06, 0x08):
        print(f"  feat 0x{rid:02X}: {fdev.get_feature(rid, 8).hex(' ')}")

    for cmd in (0x01, 0x03, 0x04):
        for size in (8, 16):
            frame = bytearray(size)
            frame[0] = 0x08                  # 请求通道 report ID
            frame[1] = cmd
            if size >= 16:
                frame[size - 1] = (0x55 - 0x08 - cmd) & 0xFF
            print(f"\n== cmd=0x{cmd:02X} size={size} 帧={frame.hex(' ')} ==")
            for attempt in range(3):
                ok = fdev.set_feature(bytes(frame))
                time.sleep(0.2)
                replies = drain(0.6)
                back6 = fdev.get_feature(0x06, 8)
                back8 = fdev.get_feature(0x08, 8)
                tag = f"    第{attempt+1}次 写入={ok} err={fdev.last_error}"
                if replies:
                    for page, usage, data in replies[:3]:
                        tag += f"\n      ← [{page:04X}:{usage:04X}] {data.hex(' ')}"
                print(f"{tag}  feat06={back6.hex(' ') if back6 else '-'} "
                      f"feat08={back8.hex(' ') if back8 else '-'}", flush=True)
                if replies:
                    break

    for _, d in listeners:
        d.close()
    fdev.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
