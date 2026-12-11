"""长时间观察 feature 0x06 的 `1c 23 17`，配合人工改变键盘状态。

用法：运行本脚本，然后在这 90 秒内做两件事：
  1. 敲几下键盘（出现键位报告时会在日志里同步标记，便于对齐时间）
  2. 插上 / 拔掉键盘的充电线

如果这三个字节里有一个是电量，那么充电时它的取值应当明显变化（或直接跳到
100）；如果全程纹丝不动，就说明它是固件/配置信息，与电量无关。

脚本本身只读 0x06 与键位报告，不下发任何命令。
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")
from app.hid.core import HidDevice, enumerate_devices  # noqa: E402

VID = 0x25A7
RID = 0x06
SIZE = 64
SECONDS = 90
INTERVAL = 0.2


def payload(data):
    if data is None:
        return None
    return data[1:] if len(data) == 9 and data[0] == RID else data


def main() -> int:
    colls = [d for d in enumerate_devices() if d.vid == VID]
    feat = next((d for d in colls if d.usage_page == 0xFF02 and d.usage == 0x0002), None)
    keys = [d for d in colls if d.usage_page == 0x0001 and d.usage == 0x0006 and d.input_len]
    if feat is None:
        print("未找到 FF02:0002")
        return 1

    key_dev = None
    if keys:
        try:
            key_dev = HidDevice(keys[0].path)
        except OSError:
            key_dev = None

    with HidDevice(feat.path) as dev:
        base = payload(dev.get_feature(RID, SIZE))
        print(f"基线 {base.hex(' ')}", flush=True)
        print("请在接下来的时间敲键盘 / 插拔充电线，观察字节变化…", flush=True)
        start = time.time()
        last = base
        while time.time() - start < SECONDS:
            cur = payload(dev.get_feature(RID, SIZE))
            stamp = f"t={time.time() - start:6.1f}s"
            if cur != last:
                print(f"{stamp}  0x06 变化: {last.hex(' ') if last else '-'} "
                      f"-> {cur.hex(' ') if cur else '-'}", flush=True)
                last = cur
            if key_dev is not None:
                data = key_dev.read(64, 10)
                if data and (len(data) < 3 or data[2] != 0):
                    print(f"{stamp}  键位报告: {data[:8].hex(' ')}", flush=True)
            time.sleep(INTERVAL)
        print(f"结束，最终 {last.hex(' ') if last else '-'}", flush=True)
        if last == base:
            print("全程无变化：`1c 23 17` 与按键、供电状态都无关。", flush=True)
    if key_dev is not None:
        key_dev.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
