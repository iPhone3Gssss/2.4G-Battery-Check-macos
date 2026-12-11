"""最后一类未试过的通道：键盘接口的 Output 报告。

25A7:FA70 上唯一带输出能力的是 0001:0006（out=2），其余厂商集合都只有
feature 或纯 input。有些国产键盘把查询命令放在键盘 Output 报告的扩展字节里，
所以这里把 0x00~0x0F 各写一遍，同时监听所有 input 集合，看是否有非键位回包。

只写 2 字节（报告本身的上限），不碰 LED 之外的语义；写完后把 LED 报告复原。
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")
from app.hid.core import HidDevice, enumerate_devices  # noqa: E402

VID = 0x25A7


def pick_outputs():
    out = []
    for d in enumerate_devices():
        if d.vid == VID and d.output_len > 0:
            out.append(d)
    return out


def pick_inputs():
    return [d for d in enumerate_devices() if d.vid == VID and d.input_len > 0]


def main() -> int:
    outs = pick_outputs()
    ins = pick_inputs()
    print(f"可输出集合 {len(outs)} 个，可监听集合 {len(ins)} 个")
    for d in outs:
        print(f"  out: {d.usage_page:04X}:{d.usage:04X} out_len={d.output_len} "
              f"in_len={d.input_len} ids={getattr(d, 'report_ids', None)}")

    handles = []
    for coll in ins:
        try:
            handles.append((coll, HidDevice(coll.path)))
        except OSError:
            pass

    hits = 0
    for coll in outs:
        try:
            dev = HidDevice(coll.path)
        except OSError as exc:
            print(f"  打不开 {coll.usage_page:04X}:{coll.usage:04X}: {exc}")
            continue
        size = max(coll.output_len, 2)
        print(f"\n== {coll.usage_page:04X}:{coll.usage:04X} out_len={size} ==")
        for cmd in range(0x10):
            frame = bytearray(size + 1)     # 第 0 字节留给 report ID
            frame[0] = 0x00
            frame[1] = cmd
            ok = dev.write(bytes(frame))
            # 监听 0.4 秒
            end = time.time() + 0.4
            while time.time() < end:
                for c, h in handles:
                    data = h.read(64, 15)
                    if data:
                        # 键位报告的第三字节非零；其它内容才值得看
                        interesting = not (data[2] in (0x00,) and len(data) <= 8)
                        tag = "  <= 非键位" if interesting else ""
                        print(f"  cmd=0x{cmd:02X} 写入={ok} '<- "
                              f"[{c.usage_page:04X}:{c.usage:04X}] "
                              f"{data[:10].hex(' ')}{tag}")
                        hits += 1
            if not ok:
                print(f"  cmd=0x{cmd:02X} 写入失败 err=0x{dev.last_error & 0xFFFFFFFF:08X}")
        # 复原 LED 报告
        restore = bytearray(size + 1)
        dev.write(bytes(restore))
        dev.close()

    print(f"\n收到 {hits} 条报告（含键位）")
    for _, h in handles:
        h.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
