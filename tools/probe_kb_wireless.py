"""无线模式下的完整验证：feature 0x06 逐命令 -> input 0x02 收应答。

为什么必须在无线模式下跑：有线连接时键盘本体是另一个设备（258A:002A），
它的描述符里根本没有电池元素；25A7:FA70 接收器虽然仍在总线上，但此时没有
配对的无线键盘，命令自然不会有人应答。

通道来自元素表（不是猜的）：
    FF02:0002 feature 0x06（7 字节数据）
    FF01:0000 input   0x02（7 字节数据）

本脚本把命令 0x00~0x0F 逐个发一遍、每条等 1.5 秒，只认 report ID 0x02 的
输入报告；收到就打印原始字节，不做任何猜测性换算。
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")
from app.hid.core import HidDevice, enumerate_devices  # noqa: E402

VID = 0x25A7
REQ_RID = 0x06
ANS_RID = 0x02
PER_CMD = 1.5


def main() -> int:
    colls = [d for d in enumerate_devices() if d.vid == VID]
    if not colls:
        print("没有 25A7 接收器（键盘可能还在有线模式）")
        return 1
    feat = next((d for d in colls if d.usage_page == 0xFF02 and d.usage == 0x0002), None)
    ans = next((d for d in colls if d.usage_page == 0xFF01), None)
    if feat is None or ans is None:
        print("接收器在，但缺少 0x06 / 0x02 通道")
        return 1

    ans_dev = HidDevice(ans.path)
    hits = 0
    with HidDevice(feat.path) as req:
        req.flush_input()
        for cmd in range(0x10):
            frame = bytearray(8)
            frame[0] = REQ_RID
            frame[1] = cmd
            ok = req.set_feature(bytes(frame))
            end = time.time() + PER_CMD
            got_any = False
            while time.time() < end:
                data = ans_dev.read(64, 40)
                if not data:
                    continue
                got_any = True
                hits += 1
                tag = "  <<< report 0x02 应答" if data[0] == ANS_RID else ""
                print(f"  cmd=0x{cmd:02X} <- {data[:12].hex(' ')}{tag}")
                if data[0] == ANS_RID and len(data) >= 7:
                    body = data[1:]
                    print(f"       数据 7B = {body.hex(' ')}  "
                          f"(byte0=0x{body[0]:02X} byte1=0x{body[1]:02X} "
                          f"byte5=0x{body[5]:02X})")
            if not got_any:
                print(f"  cmd=0x{cmd:02X} 写入={ok}  无应答")
        # 复位
        end_frame = bytearray(8)
        end_frame[0] = REQ_RID
        req.set_feature(bytes(end_frame))

    ans_dev.close()
    print(f"\n共收到 {hits} 条输入报告")
    return 0


if __name__ == "__main__":
    sys.exit(main())
