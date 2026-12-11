"""验证 25A7:FA70 的 feature 0x06 是否「延迟应答」。

已知：feature 0x06 的内容是 `[cmd] 02 00 00 00 1c 23 17`，只有第一个字节
会随写入回显。此前的探测都是写完 80ms 就读回，如果接收器要先通过 2.4G 去
问键盘、拿到结果后才更新这段缓存，80ms 太短就会漏掉应答。

所以这里：发命令后连续采样 6 秒（每 100ms 一次），把任何字节变化都打出来。
判据依然是「内容真的变了」，没变就如实说没变。
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")
from app.hid.core import HidDevice, enumerate_devices  # noqa: E402

VID = 0x25A7
RID = 0x06
SIZE = 64
SAMPLE_INTERVAL = 0.1
SAMPLE_SECONDS = 6.0


def find_feature():
    for d in enumerate_devices():
        if d.vid == VID and d.usage_page == 0xFF02 and d.usage == 0x0002:
            return d
    return None


def payload(data):
    if data is None:
        return None
    # 设备返回 8 字节（不含 ID），驱动层会补一个 ID 变 9 字节
    return data[1:] if len(data) == 9 and data[0] == RID else data


def command(dev: HidDevice, cmd: int):
    frame = bytearray(8)
    frame[0] = RID
    frame[1] = cmd
    return dev.set_feature(bytes(frame))


def watch(dev: HidDevice, seconds: float):
    """连续采样，返回 [(t, bytes)] 的取值变化序列。"""
    timeline = []
    start = time.time()
    last = None
    while time.time() - start < seconds:
        cur = payload(dev.get_feature(RID, SIZE))
        if cur != last:
            timeline.append((time.time() - start, cur))
            last = cur
        time.sleep(SAMPLE_INTERVAL)
    return timeline


def main() -> int:
    coll = find_feature()
    if coll is None:
        print("未找到 FF02:0002")
        return 1
    with HidDevice(coll.path) as dev:
        base = payload(dev.get_feature(RID, SIZE))
        print(f"基线：{base.hex(' ')}  (len={len(base)})")

        for cmd, name in ((0x04, "battery"), (0x03, "online")):
            print(f"\n== 发 cmd=0x{cmd:02X} ({name})，随后采样 {SAMPLE_SECONDS:.0f}s ==")
            ok = command(dev, cmd)
            print(f"  写入={ok} err=0x{dev.last_error & 0xFFFFFFFF:08X}")
            timeline = watch(dev, SAMPLE_SECONDS)
            for t, value in timeline:
                print(f"  t={t * 1000:6.0f}ms  {value.hex(' ') if value else 'None'}")
            if len(timeline) <= 1:
                print("  整个窗口内取值没有变化")
            tail = timeline[-1][1] if timeline else base
            if tail and len(tail) >= 7:
                print(f"  尾部 3 字节：{tail[5:8].hex(' ')}")

        # 复位命令寄存器
        command(dev, 0x00)
        print(f"\n已复位，当前={payload(dev.get_feature(RID, SIZE)).hex(' ')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
