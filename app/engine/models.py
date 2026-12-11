"""引擎数据模型。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from app.hid.core import HidInterfaceInfo

# 设备状态
ST_OK = "ok"                # 正常读到电量
ST_SLEEPING = "sleeping"    # 设备休眠/链路断开（写不进去）
ST_UNSUPPORTED = "unsupported"  # 未识别协议
ST_ERROR = "error"          # 读取失败
ST_NO_API = "no_api"        # 接收器固件未开放电量接口（可写通道存在但无电量数据）
ST_NO_ACCESS = "no_access"  # 系统没给「输入监控」授权，HID 设备打不开


@dataclass
class DeviceInfo:
    """一个物理设备（同一 VID/PID 的多个 HID 接口合并）。"""
    key: str                       # "391D:2A02"
    vid: int
    pid: int
    dongle_name: str = ""          # 产品字符串，如 "VGN S99 2.4G Dongle"
    interfaces: List[HidInterfaceInfo] = field(default_factory=list)
    kind: str = "other"

    @property
    def vendor_collections(self) -> List[HidInterfaceInfo]:
        """带厂商 usage 页（>=0xFF00）的集合。

        挑选集合的活交给 ``protocols.vendor_collections``：它要求「页 + 用法 +
        输出长度」三者精确匹配，找不到就返回空。设备级不再提供"随便挑一个"
        的兜底方法 —— 那种兜底会把不相干的集合交给厂商协议去写帧。
        """
        return [i for i in self.interfaces if i.is_vendor_collection]


@dataclass
class BatteryReading:
    """一次电量读取结果。

    只保留界面与日志真正会用到的字段：``ts`` / ``full`` 这类从未被读取的
    字段一并删掉，免得读代码时以为「充满」另有逻辑分支。
    """
    percent: Optional[int] = None
    charging: bool = False
    status: str = ST_OK
    protocol: str = ""
    connection: str = "2.4G"       # 2.4G / USB
    detail: str = ""               # 附加信息（电压、耗时等，只进日志与诊断）

    @property
    def ok(self) -> bool:
        return self.status == ST_OK and self.percent is not None


# ---------------------------------------------------------------- 设备识别
# 已知 VGN / 常见设备型号表（PID -> 名称/类型）
KNOWN_DEVICES = {
    # VGN 键盘（Evision 方案）
    (0x320F, 0x5088): ("VGN S99 2.4G Dongle", "keyboard"),
    (0x320F, 0x5055): ("VGN S99 有线", "keyboard"),
    # VGN 鼠标（Compx/Nordic 方案）
    (0x3554, 0xF503): ("VGN F1 Pro 接收器", "mouse"),
    (0x3554, 0xF502): ("VGN F1 Pro 有线", "mouse"),
    (0x3554, 0xFB3E): ("VGN F2 Pro Max 接收器", "mouse"),
    (0x3554, 0xFB3D): ("VGN F2 Pro Max 有线", "mouse"),
    (0x3554, 0xFB49): ("VGN 蜻蜓 F2 Ultra+ 接收器", "mouse"),
    (0x3554, 0xF58A): ("VXE R1 Pro Max 接收器", "mouse"),
    (0x3554, 0xF58E): ("VXE R1 SE+ 接收器", "mouse"),
    # VGN 蜻蜓系列（391D）
    (0x391D, 0x1A05): ("Dragonfly 3 Master+ 2.4G Dongle", "mouse"),
    (0x391D, 0x1A25): ("Dragonfly 3 Ultra 2.4G Dongle", "mouse"),
    (0x391D, 0x1028): ("Dragonfly 3 Ultra（有线）", "mouse"),
    # VGN V108 键盘（391D）
    (0x391D, 0x2A02): ("VGN V108 2.4G Dongle", "keyboard"),
    # 新盟（SUNSONG）XM-RF87 2.4G 键盘接收器
    # 实测：FF02 集合只有 8 字节 feature，SetFeature 下发的 0x01/0x03/0x04 命令
    # 全部 rc=0 但无任何回包，键入时只有 0x01:0x06 按键报告，拔插接收器也无
    # 厂商推送 —— 该固件不提供电量通道（外部证据：ferloom/Wireless-Device-
    # Battery-Monitor issue #562、#137，同一 VID/PID 亦无文档化读法）。
    # 因此这里只登记型号，让界面如实显示「未开放」，不猜数值。
    (0x25A7, 0xFA70): ("新盟 XM-RF87 2.4G 接收器", "keyboard"),
    # Keychron
    (0x3434, 0xD028): ("Keychron Ultra-Link 8K 接收器", "keyboard"),
    (0x3434, 0xD048): ("Keychron M5", "keyboard"),
    # 金运 KINYO GX-01 2.4G 耳机（THI Headphone）
    (0x4C4A, 0x4155): ("金运 GX-01 2.4G 耳机", "headset"),
    # 罗技 Lightspeed（示例）
    (0x046D, 0xC547): ("Logitech USB Receiver", "mouse"),
}

VENDOR_NAMES = {
    0x320F: "VGN",
    0x3554: "VGN/VXE",
    0x391D: "VGN",
    0x373B: "ATK/VXE",
    0x3434: "Keychron",
    0x046D: "Logitech",
    0x260D: "Dareu",
    0x33E4: "G-Wolves",
    0x4C4A: "金运 KINYO",
}


def kind_from_name(name: str) -> Optional[str]:
    """按产品名/设备自报名字里的关键词判类型；判不出来返回 None。"""
    text = (name or "").lower()
    for words, kind in (
        (("headset", "headphone", "earbud", "耳机"), "headset"),
        # 蜻蜓 / 猎鹰系列只出鼠标，产品名里并不会出现 "mouse" 字样
        (("mouse", "鼠标", "dragonfly", "蜻蜓", "falcon", "猎鹰"), "mouse"),
        (("keyboard", "键盘"), "keyboard"),
    ):
        if any(w in text for w in words):
            return kind
    return None


def guess_kind(device: DeviceInfo) -> str:
    """判断设备类型。

    坑：2.4G 接收器几乎都是复合设备，同一份描述符里同时挂着键盘接口
    （0x01:0x06）和鼠标接口（0x01:0x02），且两者的先后顺序由固件决定、
    并不固定。VGN V108 键盘和 Dragonfly 鼠标都出现过这种情况：

    - 早期实现「取第一个命中的 0x01 接口」→ V108 先命中鼠标接口，被判成鼠标，
      于是和真鼠标归成同一类，菜单栏按类合并后只剩一个图标（键盘图标消失）。
    - 改成「有键盘接口就算键盘」→ 反过来把 Dragonfly 判成了键盘。

    所以这里有明确的判据顺序：型号表 → 产品名关键词 → 接口能力兜底。
    接口兜底天然不可靠（罗技接收器两个接口都有，实际插的是鼠标），
    能读到设备自报名字时优先用 ``apply_reported_name`` 覆盖。
    """
    known = KNOWN_DEVICES.get((device.vid, device.pid))
    if known:
        return known[1]

    kind = kind_from_name(device.dongle_name)
    if kind:
        return kind

    usages = {(i.usage_page, i.usage) for i in device.interfaces}
    if (0x01, 0x06) in usages:
        return "keyboard"
    if (0x01, 0x02) in usages:
        return "mouse"
    return "other"


GENERIC_DONGLE_NAMES = frozenset({
    "2.4g wireless receiver", "usb receiver", "2.4g receiver",
    "wireless receiver", "receiver", "2.4g dongle",
})

# 显示名在这些营销词上收尾：设备自报的正式名常常是
# "G304 Lightspeed Wireless Gaming Mouse"，卡片只有 240 点宽，
# 整串会被省略成"G304 Lightspeed Wirel…"，不如截到型号 + 技术代次。
_NAME_TAIL_WORDS = (
    " wireless gaming mouse", " lightspeed wireless mouse",
    " wireless gaming keyboard", " wireless keyboard", " gaming mouse",
    " gaming keyboard", " wireless mouse", " wireless keyboard",
)


def short_device_name(name: str) -> str:
    """把设备自报的长名字收成「型号 + 技术代次」；收不动就原样返回。"""
    text = (name or "").strip()
    low = text.lower()
    for tail in _NAME_TAIL_WORDS:
        if low.endswith(tail):
            head = text[: len(text) - len(tail)].strip()
            if len(head) >= 4:          # 别把 "G304" 之外的怪东西截成空串
                return head
            break
    return text


# 学到的设备自报名字：device.key -> 全名。
# 枚举每轮都新建 DeviceInfo，而自报名字只有「读电量成功」那一轮才拿得到。
# 不记住的话，设备一休眠就退回兜底判据，插着的鼠标会被画回键盘图标、
# 标题也从 "G304 Lightspeed" 变回 "USB Receiver"（实机日志里来回跳的正是它）。
_LEARNED_NAMES: Dict[str, str] = {}


def _apply_name(device: DeviceInfo, full_name: str) -> None:
    kind = kind_from_name(full_name)
    if kind:
        device.kind = kind
    device.dongle_name = short_device_name(full_name)


def apply_reported_name(device: DeviceInfo, full_name: str) -> bool:
    """用设备自报的名字（HID++ 的 DEVICE_NAME）替换泛化的接收器名。

    接收器产品串统一是 "USB Receiver"，既看不出是鼠标还是键盘，界面上也只能
    画通用图标。设备自己报的名字（如 "G304 Lightspeed Wireless Gaming Mouse"）
    带型号也带类型关键词，拿它当显示名、并按关键词重判一次类型，图标和标题就
    都对上了。

    已经有具体型号名的不覆盖 —— 那通常是 USB 直连设备的产品串，比自报名更准。
    记住这次结果，后续枚举用 ``apply_learned_name`` 回填。
    """
    name = (full_name or "").strip()
    if not name:
        return False
    current = (device.dongle_name or "").strip()
    if current and current.lower() not in GENERIC_DONGLE_NAMES:
        return False
    _LEARNED_NAMES[device.key] = name
    _apply_name(device, name)
    return True


def apply_learned_name(device: DeviceInfo) -> bool:
    """把上次学到的自报名字套回新枚举出来的 DeviceInfo；没学过返回 False。

    枚举阶段调用（在 guess_kind 之后）。设备休眠那几轮读不到名字，靠这一步
    保住图标和标题不闪回。
    """
    name = _LEARNED_NAMES.get(device.key)
    if not name:
        return False
    _apply_name(device, name)
    return True


def friendly_name(device: DeviceInfo) -> str:
    """设备的显示名称。

    厂商常把一堆不同型号的接收器都报成同一句泛化产品名（"2.4G Wireless
    Receiver" / "USB Receiver"），这种名字对用户毫无信息量，反而会盖掉型号表
    里更准确的名称。所以泛化名一律让位给型号表。
    """
    name = (device.dongle_name or "").strip()
    known = KNOWN_DEVICES.get((device.vid, device.pid))
    if name and not (known and name.lower() in GENERIC_DONGLE_NAMES):
        return name
    if known:
        return known[0]
    vendor = VENDOR_NAMES.get(device.vid)
    if vendor:
        return f"{vendor} 设备"
    return f"USB 设备 {device.key}"
