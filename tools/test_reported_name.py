"""验证「设备自报名字」的记忆与回填（不需要真实硬件）。

背景：罗技接收器插着鼠标时，描述符里同时挂着键盘接口，兜底判据会得出
"keyboard"。真正准确的类型来自 HID++ DEVICE_NAME，但那只有读电量成功的
那一轮才拿得到；设备一休眠就退回兜底值，界面上的鼠标图标会跳回键盘、
标题也会跳回 "USB Receiver"。这个测试守住「学到一次就一直用」。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.engine.models import (DeviceInfo, HidInterfaceInfo, apply_learned_name,
                               apply_reported_name, friendly_name, guess_kind)

FULL = "G304 Lightspeed Wireless Gaming Mouse"
KEY = "046D:C53F"


def dongle() -> DeviceInfo:
    """模拟枚举出来的接收器：泛化产品名 + 键盘接口在前。"""
    dev = DeviceInfo(key=KEY, vid=0x046D, pid=0xC53F)
    dev.dongle_name = "USB Receiver"
    dev.interfaces.append(HidInterfaceInfo(path="/dev/fake1", usage_page=0x01, usage=0x06))
    dev.interfaces.append(HidInterfaceInfo(path="/dev/fake2", usage_page=0x01, usage=0x02))
    dev.kind = guess_kind(dev)
    return dev


def check(name, cond, detail=""):
    print(f"[{'OK ' if cond else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))
    assert cond, name


# ---- 1. 兜底判据先把接收器判成键盘（前提成立才谈得上修复）----
first = dongle()
check("兜底判据：接收器先被判成键盘", first.kind == "keyboard", first.kind)
check("兜底判据：名字是泛化的 USB Receiver",
      friendly_name(first) == "USB Receiver", friendly_name(first))

# ---- 2. 读到自报名字：类型与显示名一起对上 ----
check("应用自报名字成功", apply_reported_name(first, FULL) is True)
check("类型改为鼠标", first.kind == "mouse", first.kind)
check("显示名收成型号 + 技术代次",
      first.dongle_name == "G304 Lightspeed", first.dongle_name)

# ---- 3. 下一轮枚举（设备休眠、读不到名字）：名字仍要回填 ----
second = dongle()
check("新枚举出来的仍是键盘（前提）", second.kind == "keyboard", second.kind)
check("回填上次学到的名字", apply_learned_name(second) is True)
check("回填后类型仍是鼠标", second.kind == "mouse", second.kind)
check("回填后名字仍是 G304 Lightspeed",
      second.dongle_name == "G304 Lightspeed", second.dongle_name)

# ---- 4. 没学到过的设备不受影响 ----
other = DeviceInfo(key="3554:FB3E", vid=0x3554, pid=0xFB3E, kind="mouse")
other.dongle_name = "VGN DragonFly F2 Pro Max"
check("陌生设备不被回填", apply_learned_name(other) is False)
check("陌生设备显示名不变",
      friendly_name(other) == "VGN DragonFly F2 Pro Max", friendly_name(other))

# ---- 5. 已有具体型号名的不被自报名覆盖（USB 直连设备的产品串更准）----
wired = DeviceInfo(key="046D:C547", vid=0x046D, pid=0xC547)
wired.dongle_name = "PRO X SUPERLIGHT 2"
wired.kind = "mouse"
check("具体型号名不被覆盖", apply_reported_name(wired, FULL) is False)
check("类型与名字都保持原样",
      wired.kind == "mouse" and wired.dongle_name == "PRO X SUPERLIGHT 2")

# ---- 6. 空名字不缓存 ----
blank = DeviceInfo(key="AAAA:BBBB", vid=0xAAAA, pid=0xBBBB)
blank.dongle_name = "USB Receiver"
blank.kind = "keyboard"
check("空名字直接拒绝", apply_reported_name(blank, "   ") is False)
check("被拒绝后不会被回填", apply_learned_name(dongle()) is True
      and apply_learned_name(blank) is False)

print("\n全部通过 ✅")
