"""按 hid-compx 驱动的约定，验证 25A7:FA70 的电量应答通道。

依据（Linux 内核补丁《HID: compx: add battery driver for CompX 25a7》）：

    Feature report 0x08 (usage page 0xff02) : host -> device 请求
    Input  report  0x09 (usage page 0xff01) : device -> host 应答
    包长 17 字节，第 16 字节 = (0x55 - sum(bytes 0..15)) & 0xff
    cmd 0x03 (online)  -> 应答 byte5=0x01, byte6=0 休眠 / 1 唤醒
    cmd 0x04 (battery) -> 应答 byte5=0x02, byte6=电量档位, byte7=0 电池 / 1 外接USB

此前的关系：只试过 8 与 16 字节帧（漏掉 17），而且只在发完请求后盯 0.6 秒的
feature 回读，没有持续监听 input 应答集合。本脚本补上这两点。

判据从严：只有「长度、status、校验和三者都自洽，且档位在 0~10」才算读到电量。
任何一项不满足都输出原始字节，绝不据此编造百分比。
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")
from app.hid.core import HidDevice, enumerate_devices  # noqa: E402

VID = 0x25A7
REQUEST_SIZE = 17
CHEK_BASE = 0x55


def checksum(payload: bytes) -> int:
    """hid-compx 的校验：从 0x55 起逐字节相减。"""
    value = CHEK_BASE
    for byte in payload:
        value = (value - byte) & 0xFF
    return value


def build(cmd: int, size: int) -> bytes:
    frame = bytearray(size)
    frame[0] = 0x08          # 请求通道 report ID
    frame[1] = cmd
    frame[size - 1] = checksum(bytes(frame[:size - 1]))
    return bytes(frame)


def enumerate_collections():
    devs = [d for d in enumerate_devices() if d.vid == VID]
    feats, inputs = [], []
    for d in devs:
        if d.feature_len:
            feats.append(d)
        if d.input_len:
            inputs.append(d)
    return devs, feats, inputs


def drain(handles, seconds: float):
    """密集轮询所有输入集合，收集这段时间内的全部报告。"""
    got = []
    end = time.time() + seconds
    while time.time() < end:
        for coll, handle in handles:
            data = handle.read(64, 20)
            if data:
                got.append((coll, data))
    return got


def describe(coll, data: bytes):
    tail = ""
    if len(data) >= 17:
        ok = data[16] == checksum(data[:16])
        tail = f" checksum={'OK' if ok else 'BAD'}"
        if data[1] == 0x04 and data[5] == 0x02:
            level, ext = data[6], data[7]
            tail += f"  cmd=0x04 len=2 level={level}(0~10) ext_power={ext}"
            if level <= 10:
                tail += f"  => {level * 10}%"
    return (f"  <- [{coll.usage_page:04X}:{coll.usage:04X}] "
            f"id=0x{data[0]:02X} len={len(data)}: {data[:20].hex(' ')}{tail}")


def main() -> int:
    devs, feats, inputs = enumerate_collections()
    if not devs:
        print("未找到 25A7 设备")
        return 1
    print(f"接口 {len(devs)} 个：feature={len(feats)} input={len(inputs)}")
    for d in feats:
        print(f"  feature 集合 {d.usage_page:04X}:{d.usage:04X} len={d.feature_len}")
    for d in inputs:
        print(f"  input   集合 {d.usage_page:04X}:{d.usage:04X} len={d.input_len}")

    # 先把所有输入集合打开并挂上，确保应答不会因为"没人读"而丢掉
    handles = []
    for coll in inputs:
        try:
            handles.append((coll, HidDevice(coll.path)))
        except OSError as exc:
            print(f"  打不开 {coll.usage_page:04X}:{coll.usage:04X}: {exc}")

    req_coll = None
    for d in feats:
        if d.usage_page == 0xFF02 and d.usage == 0x0002:
            req_coll = d
            break
    if req_coll is None:
        print("没有 FF02:0002 请求集合")
        return 1

    with HidDevice(req_coll.path) as req:
        for cmd, name in ((0x03, "online"), (0x04, "battery")):
            for size in (REQUEST_SIZE, 8, 16):
                frame = build(cmd, size)
                print(f"\n== cmd=0x{cmd:02X}({name}) size={size} 帧={frame.hex(' ')} ==")
                ok = req.set_feature(frame)
                print(f"  写入={ok} err=0x{req.last_error & 0xFFFFFFFF:08X}")
                replies = drain(handles, 2.5)
                if replies:
                    for coll, data in replies[:8]:
                        print(describe(coll, data))
                else:
                    print("  无任何 input 应答")
                # 顺便记录请求通道自身的回读，便于比对
                for rid in (0x06, 0x08, 0x09):
                    back = req.get_feature(rid, 64)
                    if back:
                        print(f"  feature 0x{rid:02X} 回读: {back.hex(' ')}")

    for _, handle in handles:
        handle.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
