"""穷举 25A7:FA70（新盟 XM-RF87 2.4G 接收器）的电量读取路径。

此前只试过 CompX 建议的三个命令（0x01/0x03/0x04）且只用 feature 0x06/0x08
读回，结论是"无电量通道"。但那条结论建立在两个未经证明的假设上：

  1. 电量一定以 input 报告回包 —— 而本接收器的 FF02 集合 in=0，根本收不到
     input；回包若走 GetFeature 就读不到。
  2. 请求通道的 report ID 一定是 0x08 —— 那是鼠标款（Compx/Nordic 52，
     17 字节）的约定，键盘款只有 8 字节，ID 未必相同。

所以这里换一种做法：先把 feature 报告 ID 从一个已知值扩展到全表逐个读，
再把「写进去之后能读回不同内容」当作唯一判据。整个过程只读、只发无副作用的
查询帧，不碰配置类命令。
"""
from __future__ import annotations

import sys
import time

sys.path.insert(0, ".")
from app.hid.core import HidDevice, enumerate_devices  # noqa: E402

VID = 0x25A7
SIZE = 64          # 读缓冲开大一点，让驱动返回真实长度而不是被截断


def collect():
    devs = [d for d in enumerate_devices() if d.vid == VID]
    if not devs:
        print("未找到 25A7 设备")
        return None, None, []
    feat = [d for d in devs if d.usage_page == 0xFF02 and d.usage == 0x0002]
    inputs = [d for d in devs if d.input_len and d.usage_page != 0x0001]
    return devs, (feat[0] if feat else None), inputs


def stage_a(dev: HidDevice):
    """A：逐 ID 读 feature，找出「有内容、且随 ID 变化」的报告。"""
    print("== A. 穷举 feature 报告 ID 0x00~0x2F ==")
    seen = {}
    for rid in range(0x00, 0x30):
        data = dev.get_feature(rid, SIZE)
        rc = dev.last_error
        if data is None:
            continue
        seen[rid] = data
        nonid = data[1:] if len(data) > 1 else b""
        interesting = any(b for b in nonid)
        flag = "  <= 有非零数据" if interesting else ""
        print(f"  rid=0x{rid:02X} rc=0x{rc & 0xFFFFFFFF:08X} len={len(data)} "
              f"{data[:16].hex(' ')}{flag}")
    return seen


def stage_b(dev: HidDevice, baseline: dict):
    """B：对每个可读 ID，写入查询帧后立刻读回同一 ID，看内容是否变化。"""
    print("\n== B. 写入查询帧后读回（内容变化即说明有响应）==")
    hits = []
    for rid, before in baseline.items():
        for cmd in (0x04, 0x03):
            frame = bytearray(8)
            frame[0] = rid
            frame[1] = cmd
            ok = dev.set_feature(bytes(frame))
            time.sleep(0.08)
            after = dev.get_feature(rid, SIZE)
            changed = after is not None and after != before
            if changed:
                print(f"  rid=0x{rid:02X} cmd=0x{cmd:02X} 写入={ok} "
                      f"前={before[:10].hex(' ')} 后={after[:10].hex(' ')}  <= 变化")
                hits.append((rid, cmd, after))
    if not hits:
        print("   全部 ID 写入后读回内容未变")
    return hits


def stage_c(dev: HidDevice):
    """C：把「请求通道 ID」当作未知量遍历，命令固定为电量 0x04。

    鼠标款的请求帧是 [08 04 00...49]；键盘款可能用别的通道号。这里保留
    尾字节校验和的大部分约定不变，只改首字节，观察是否出现新的 input 回包
    或 feature 变化。
    """
    print("\n== C. 遍历请求通道 ID（cmd=0x04）==")
    base = {rid: dev.get_feature(rid, SIZE) for rid in range(0x00, 0x10)}
    found = []
    for head in range(0x00, 0x10):
        frame = bytearray(8)
        frame[0] = head
        frame[1] = 0x04
        frame[7] = (0x55 - head - 0x04) & 0xFF      # 与鼠标款同构的校验
        ok = dev.set_feature(bytes(frame))
        time.sleep(0.06)
        for rid, before in base.items():
            after = dev.get_feature(rid, SIZE)
            if after is not None and after != before:
                print(f"  head=0x{head:02X} 写入={ok} -> rid=0x{rid:02X} 变为 "
                      f"{after[:12].hex(' ')}")
                found.append((head, rid, after))
    if not found:
        print("   未观察到任何 feature 内容变化")
    return found


def stage_d(inputs):
    """D：长时间监听所有厂商输入集合，看是否有非键位的推送。

    需要键盘处于唤醒状态：运行后请敲几下键盘。
    """
    print("\n== D. 监听厂商输入集合 20s（请敲几下键盘）==")
    handles = []
    for c in inputs:
        try:
            handles.append((c, HidDevice(c.path)))
        except OSError as exc:
            print(f"  {c.usage_page:04X}:{c.usage:04X} 打不开: {exc}")
    if not handles:
        print("   没有可监听的厂商输入集合")
        return
    for c, _ in handles:
        print(f"  监听 {c.usage_page:04X}:{c.usage:04X} in={c.input_len}")
    counts = {}
    end = time.time() + 20
    while time.time() < end:
        for c, h in handles:
            data = h.read(64, 40)
            if data:
                key = (c.usage_page, c.usage, data[0])
                counts[key] = counts.get(key, 0) + 1
                if counts[key] <= 3:
                    print(f"  <- [{c.usage_page:04X}:{c.usage:04X}] id=0x{data[0]:02X} "
                          f"len={len(data)}: {data[:10].hex(' ')}")
    print("  == 汇总 ==")
    for (page, usage, rid), n in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  [{page:04X}:{usage:04X}] id=0x{rid:02X} × {n}")
    for _, h in handles:
        h.close()


def main() -> int:
    devs, feat, inputs = collect()
    if feat is None:
        print("没有 FF02:0002 集合")
        return 1
    print(f"设备 {len(devs)} 个接口，feature 集合 = FF02:0002 (feat={feat.feature_len})")
    with HidDevice(feat.path) as dev:
        print(f"  基线读取 rc={dev.last_error}")
        base = stage_a(dev)
        if base:
            stage_b(dev, base)
        stage_c(dev)
    stage_d(inputs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
