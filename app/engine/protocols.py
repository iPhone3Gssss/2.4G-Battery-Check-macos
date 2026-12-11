"""各厂商 2.4G 电量协议实现。

每个协议提供 matches(device) 判定与 query(device) 读取。
协议知识来源（详见 README 致谢）：
- Evision (VGN S99/VXE75/N75 等 320F:5088)：逆向自 WOB 网页驱动，参考 Rainy75Desktop
- Compx/Nordic 52 (VGN 蜻蜓/ATK/VXE/Dareu 等)：参考 mouse_tray / GearPower，本机实测通过
- Nordic 54L15 (ATK Zero)：参考 GearPower
- Keychron Ultra-Link：参考 HaloBattery (csutcliff/keychron-battery-dkms)
- Logitech HID++ 2.0/1.0：参考 HaloBattery / Solaar
- Realtek (MCHOSE)：参考 mouse_tray
"""
from __future__ import annotations

import ctypes
import logging
import time
from typing import List, Optional

from app.engine.models import (BatteryReading, DeviceInfo, ST_OK, ST_SLEEPING,
                               ST_UNSUPPORTED, ST_ERROR, ST_NO_API, ST_NO_ACCESS,
                               apply_reported_name)
from app.hid.core import (HidAccessDenied, HidDevice, has_battery_usage,
                          read_battery_strength, report_unsupported)

log = logging.getLogger("engine.protocols")


# ---------------------------------------------------------------- 空闲门控
_as = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
_as.CGEventSourceSecondsSinceLastEventType.restype = ctypes.c_double
_as.CGEventSourceSecondsSinceLastEventType.argtypes = [ctypes.c_int32, ctypes.c_uint32]

_kCGEventSourceStateHIDSystemState = 1
_kCGAnyInputEventType = 0xFFFFFFFF
# 真机输入事件类型（CGEventTypes.h）：鼠标移动/拖拽/滚轮/按键按下、键盘按下。
# 用它们而不是「任意输入」来判断「外设刚被唤醒」，键盘和鼠标都能覆盖。
_INPUT_EVENT_TYPES = (5, 6, 7, 22, 1, 3, 25, 10)


def idle_seconds() -> float:
    """系统键鼠空闲秒数（CoreGraphics 原生接口，失败返回 999 表示放行）。"""
    try:
        return max(0.0, _as.CGEventSourceSecondsSinceLastEventType(
            _kCGEventSourceStateHIDSystemState, _kCGAnyInputEventType))
    except Exception:
        return 999.0


def input_wakeup_since() -> float:
    """最近一次真实输入（按键/移动/滚轮/点击）距今的秒数。

    和 idle_seconds 用同一个原生接口，但按事件类型分别取最小值：无线外设
    只在「刚被操作」的那一两秒内回电量，扫描器要靠这个信号抓住窗口。
    拿不到任何一个值时退回 idle_seconds。
    """
    best = None
    for event_type in _INPUT_EVENT_TYPES:
        try:
            v = _as.CGEventSourceSecondsSinceLastEventType(
                _kCGEventSourceStateHIDSystemState, event_type)
        except Exception:
            continue
        if best is None or v < best:
            best = v
    if best is None:
        return idle_seconds()
    return max(0.0, best)


def hexs(b: bytes, n: int = 24) -> str:
    return " ".join(f"{x:02X}" for x in b[:n])


class Protocol:
    """一个 2.4G 电量协议的实现骨架。

    ``passive`` 表示"只读"：只打开设备读现有报告，绝不往里写任何帧。
    扫描器对**陌生品牌**会先跑只读协议（读不到也不打扰设备），再去试要写帧的
    厂商协议 —— 别人的接收器不该被当靶子先试一轮。
    """
    name = "base"
    passive = False

    def matches(self, device: DeviceInfo) -> bool:
        raise NotImplementedError

    def query(self, device: DeviceInfo) -> BatteryReading:
        raise NotImplementedError


def vendor_collections(device: DeviceInfo, page: int, usage: int | None = None,
                       min_output: int = 0) -> List:
    """严格按 usage 页 / 用法 / 输出长度筛厂商集合，**不做兜底**。

    为什么不兜底：厂商协议都要往集合里写一条帧。兜底（"找不到精确匹配就随便给
    一个"）会把只有 8 字节 feature 的陌生接收器也交出去，然后一个不相干的帧写进
    别人的设备 —— 既打扰设备，回包还可能被误读成电量。宁可返回空、报"不支持"。
    """
    out = [i for i in device.vendor_collections
           if i.usage_page == page
           and (usage is None or i.usage == usage)
           and i.output_len >= min_output]
    out.sort(key=lambda i: (i.output_len, i.input_len), reverse=True)
    return out


def pick_vendor(device: DeviceInfo, page: int, usage: int | None = None,
                min_output: int = 0):
    """``vendor_collections`` 的第一项；没有则 None。"""
    found = vendor_collections(device, page, usage, min_output)
    return found[0] if found else None


# ================================================================ Evision
class EvisionProtocol(Protocol):
    """Evision 方案的 2.4G 键盘（VGN S99 / VXE75 / N75 V2 等）。

    不锁 VID：这是方案商的固件协议，其它品牌用同一方案一样能读。

    通道：vendor collection usagePage 0xFF1C，reportId 4
    查询帧：[4, 32, 0, 26, 6] + 补零到 64 字节（校验和=后续字节求和）
    响应：回显帧，第 8 字节=电量百分比，第 9 字节=充电状态
    2.4G 回包约 5s 一班，首包可能 5~12s，监听窗口需 ≥15s。
    """
    name = "Evision (VGN 键盘)"

    USAGE_PAGE = 0xFF1C
    FRAME = bytes([4, 32, 0, 26, 6] + [0] * 59)
    WINDOW = 15.0
    FRAME_GAP = 1.5
    IDLE_GATE = 0.3

    def matches(self, device: DeviceInfo) -> bool:
        # 不锁 VID：Evision 是键盘方案商，用同一套固件的品牌不止 VGN 一家。
        # 只认通道（vendor page 0xFF1C）+ 回包校验，读不到就当没这功能。
        return any(i.usage_page == self.USAGE_PAGE and i.is_vendor_collection
                   for i in device.interfaces)

    def query(self, device: DeviceInfo) -> BatteryReading:
        colls = [i for i in device.interfaces if i.usage_page == self.USAGE_PAGE]
        colls.sort(key=lambda i: i.usage == 0x92, reverse=True)
        path = colls[0].path if colls else None
        if not path:
            return BatteryReading(status=ST_UNSUPPORTED, protocol=self.name)
        t0 = time.time()
        sent = 0
        next_send = 0.0
        try:
            dev = HidDevice(path)
        except OSError as e:
            log.warning("evision open failed: %s", e)
            return BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
        try:
            dev.flush_input()
            while time.time() - t0 < self.WINDOW:
                if time.time() >= next_send and idle_seconds() >= self.IDLE_GATE:
                    if not dev.write(self.FRAME):
                        return BatteryReading(status=ST_SLEEPING, protocol=self.name,
                                              detail="写入被拒绝（键盘可能休眠）")
                    sent += 1
                    next_send = time.time() + self.FRAME_GAP
                r = dev.read(65, 200)
                if r and len(r) >= 10 and r[0] == 4 and r[3] == 26:
                    percent, status = r[8], r[9]
                    if 0 < percent <= 100:
                        return BatteryReading(percent=percent, status=ST_OK,
                                              protocol=self.name,
                                              charging=bool(status),
                                              connection="2.4G",
                                              detail=f"{sent} 帧 / {time.time()-t0:.1f}s")
                    log.info("evision implausible payload: %s", hexs(r))
            return BatteryReading(status=ST_SLEEPING, protocol=self.name,
                                  detail="窗口内无响应（接收器未插或键盘关机）")
        except OSError as e:
            return BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
        finally:
            dev.close()


# ================================================================ 电压换算
# 与 VGN HUB 一致的放电曲线表（mV），每档间隔代表 5%
_VOLTAGES = [3050, 3420, 3480, 3540, 3600, 3660, 3720, 3760, 3800, 3840,
             3880, 3920, 3940, 3960, 3980, 4000, 4020, 4040, 4060, 4080, 4110]


def voltage_to_level(voltage: int, charging: bool) -> int:
    """按 HUB 的 voltageToLevel 算法把电压换算为电量百分比。"""
    level = 0.0
    if voltage > _VOLTAGES[-1]:
        level = 99 if charging else 100
    else:
        index = -1
        for i, v in enumerate(_VOLTAGES):
            if voltage < v:
                index = i
                break
        if index != -1:
            if index == 0:
                level = 0
            else:
                interval = (_VOLTAGES[index] - _VOLTAGES[index - 1]) / 5
                level = (voltage - _VOLTAGES[index - 1]) / interval + (index - 1) * 5
            if level in (0, 15):
                level += 1
        else:
            level = 100
    return round(level)


# ================================================================ 背赢 Beiying
class BeiyingProtocol(Protocol):
    """背赢（Beiying）方案键盘 dongle，VGN V108 等（从 VGN HUB 逆向）。

    通道：vendor collection usagePage 0xFF02 usage 0x0002（in/out 各 20 字节）
    写输出报告 id 19：负载 19 字节 = [0x4A, 0x01, 0, ...]，
    末字节 CRC = (19 + 负载前段之和) & 0xFF。
    电量查询命令 [0x4A, 0x01, 0, 0, 0]，设备以输入报告（rid 19）异步应答：
    content[0]=0x4A 回显，content[4]=电量%，content[5] 高 4 位=1 表示充电中。
    实测：VGN V108 2.4G dongle，回包 TX=13 4A 01 ... 5E → RX=13 4A 01 00 02 64 01 ... C5。
    """
    name = "Beiying (VGN V108)"

    REPORT_ID = 19
    USAGE_PAGE = 0xFF02
    USAGE = 0x0002

    def matches(self, device: DeviceInfo) -> bool:
        # 不锁 VID：这是背赢方案的帧格式，别的品牌同方案也能用。
        # 必须是 20 字节及以上的输出集合（键盘 dongle）；鼠标 dongle 是 17 字节，排除。
        return bool(vendor_collections(device, self.USAGE_PAGE, self.USAGE,
                                       min_output=19))

    def _build_frame(self, cmd: bytes, out_len: int) -> bytes:
        content = bytearray(out_len - 1)
        content[:len(cmd)] = cmd
        content[-1] = (self.REPORT_ID + sum(content[:-1])) & 0xFF
        return bytes([self.REPORT_ID]) + bytes(content)

    def query(self, device: DeviceInfo) -> BatteryReading:
        coll = pick_vendor(device, self.USAGE_PAGE, self.USAGE, min_output=19)
        if coll is None:
            return BatteryReading(status=ST_UNSUPPORTED, protocol=self.name)
        out_len = coll.output_len
        frame = self._build_frame(bytes([0x4A, 0x01, 0x00, 0x00, 0x00]), out_len)
        last_err = 0
        for attempt in range(3):
            try:
                dev = HidDevice(coll.path)
            except OSError as e:
                return BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
            try:
                dev.flush_input()
                if not dev.write(frame):
                    last_err = dev.last_error
                    time.sleep(0.15 * (attempt + 1))
                    continue
                deadline = time.time() + 1.8
                while time.time() < deadline:
                    r = dev.read(out_len, 250)
                    if not r or len(r) < 7 or r[0] != self.REPORT_ID:
                        continue
                    content = r[1:]
                    if content[0] != 0x4A:
                        continue
                    # CRC 校验：content 末字节 = (19 + 之前各字节和) & 0xFF
                    crc = content[-1]
                    calc = (self.REPORT_ID + sum(content[:-1])) & 0xFF
                    if crc != calc:
                        log.debug("beiying crc mismatch: %02X != %02X", crc, calc)
                        continue
                    percent = content[4]
                    charging = ((content[5] >> 4) & 0xF) == 1
                    if 0 <= percent <= 100:
                        return BatteryReading(
                            percent=percent, status=ST_OK, protocol=self.name,
                            charging=charging and percent < 100,
                            connection="2.4G", detail="")
                    log.info("beiying implausible battery: %s", hexs(r))
            except OSError as e:
                return BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
            finally:
                dev.close()
        if report_unsupported(last_err):
            return BatteryReading(status=ST_NO_API, protocol=self.name,
                                  detail="接收器固件未开放电量接口")
        # 写入成功但无应答：设备休眠或 dongle 无设备配对
        return BatteryReading(status=ST_SLEEPING, protocol=self.name, detail="无响应")


# ================================================================ VGN Ry Feature
class RyFeatureProtocol(Protocol):
    """VGN Ry 方案无线鼠标（Dragonfly 3 Ultra 等，FFFF:0002 feature 通道）。

    这一代接收器和 Nordic 52 完全不同：只有 feature 报告、没有 output 报告，
    所以老协议「写 output report」的路径一律失败（表现为 no_api）。

    协议逆向自 VGN VHUB 的 RyMsServe：
      下发  64 字节： [0]=命令字 [1]=参数 [6]=校验(255 - 前 6 字节和) 其余补 0
      回包  64 字节： [0]=响应标志(1=接收器已同步) [2]=电量百分比

    实测 Dragonfly 3 Ultra（391D:1A25）发 0xF7 后回包 `01 00 64 01 01 01 02`，
    即 100%；不发命令时回包首字节为 0（接收器尚未同步），此时补一条链路
    准备命令（0xF6 arg=5）再读一次。
    """
    name = "VGN Ry Feature (VGN 无线鼠标)"

    USAGE_PAGE = 0xFFFF
    CMD_STATUS = 0xF7         # 接收器状态块（含电量）
    CMD_LINK = 0xF6           # 链路准备

    def _collection(self, device: DeviceInfo):
        for i in device.vendor_collections:
            if i.usage_page == self.USAGE_PAGE and i.feature_len >= 17:
                return i
        return None

    def matches(self, device: DeviceInfo) -> bool:
        # 不锁 VID：认 FFFF:0002 的 feature 通道形状即可，回包首字节不为 1 就不认
        return self._collection(device) is not None

    @staticmethod
    def _frame(cmd: int, arg: int, size: int) -> bytes:
        body = [cmd, arg, 0, 0, 0, 0, 0]
        body[6] = 255 - (sum(body[:6]) & 255)
        pad = max(0, size - 1 - len(body))
        return bytes([0x00] + body + [0] * pad)     # 首字节是 report id

    @staticmethod
    def _read(dev: HidDevice, size: int) -> Optional[bytes]:
        raw = dev.get_feature(0x00, size)
        if not raw or len(raw) < 4:
            return None
        return raw[1:]                              # 去掉 report id

    def query(self, device: DeviceInfo) -> BatteryReading:
        coll = self._collection(device)
        if coll is None:
            return BatteryReading(status=ST_UNSUPPORTED, protocol=self.name)
        size = max(coll.feature_len, 17)
        last = BatteryReading(status=ST_SLEEPING, protocol=self.name, detail="无响应")

        for attempt in range(3):
            if attempt:
                time.sleep(0.12 * attempt)
            try:
                dev = HidDevice(coll.path)
            except OSError as e:
                last = BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
                continue
            try:
                if not dev.set_feature(self._frame(self.CMD_STATUS, 0, size)):
                    last = BatteryReading(status=ST_SLEEPING, protocol=self.name,
                                          detail=f"写入被拒绝 0x{dev.last_error & 0xFFFFFFFF:08X}")
                    continue
                data = self._read(dev, size)
                if data is None or data[0] == 0:
                    # 接收器还没和鼠标对上话，补一次链路准备
                    dev.set_feature(self._frame(self.CMD_LINK, 5, size))
                    dev.set_feature(self._frame(self.CMD_STATUS, 0, size))
                    data = self._read(dev, size)
                if data is None or data[0] == 0:
                    last = BatteryReading(status=ST_SLEEPING, protocol=self.name,
                                          detail="接收器未同步")
                    continue
                level = data[2]
                if 0 <= level <= 100:
                    return BatteryReading(percent=level, status=ST_OK,
                                          protocol=self.name, connection="2.4G")
                last = BatteryReading(status=ST_ERROR, protocol=self.name,
                                      detail=f"异常回包 {hexs(data, 12)}")
                break
            finally:
                dev.close()
        return last


# ================================================================ Nordic 52
class Nordic52Protocol(Protocol):
    """Compx/Nordic 52840 方案（VGN 蜻蜓、ATK、VXE、Dareu、G-Wolves 等）。

    17 字节报告 id 0x08，子命令 0x04：
      write  08 04 00*15 49
      read   08 04 00 00 00 <st> <%> <wired> <mV:2> ... <cksum>
    电量在 offset 6，offset 7 为有线/充电标志。本机 VGN Dragonfly 实测通过。
    """
    name = "Compx/Nordic 52 (VGN 鼠标)"

    USAGE_PAGE = 0xFF02
    USAGE = 0x0002

    def matches(self, device: DeviceInfo) -> bool:
        # 不锁 VID：Compx/Nordic 52 是芯片方案，用它的品牌远不止 VGN/VXE/ATK。
        # 必须真有 FF02:0002 出报告集合，且装得下 17 字节帧 —— 不能兜底，
        # 否则只有 feature 接口的新一代接收器（Dragonfly 3 Ultra）会被误判进来，
        # 表现为写入报错、误报「接收器固件未开放电量接口」。
        return bool(vendor_collections(device, self.USAGE_PAGE, self.USAGE,
                                       min_output=17))

    def query(self, device: DeviceInfo) -> BatteryReading:
        coll = pick_vendor(device, self.USAGE_PAGE, self.USAGE, min_output=17)
        if coll is None:
            return BatteryReading(status=ST_UNSUPPORTED, protocol=self.name)
        size = max(coll.output_len, coll.input_len, 17)
        frame = bytearray(size)
        frame[0] = 0x08
        frame[1] = 0x04
        frame[size - 1] = 0x49

        last = BatteryReading(status=ST_SLEEPING, protocol=self.name, detail="无响应")
        # dongle 偶尔会短暂 busy（尤其多接收器并存时），重试几次再判定
        last_err = 0            # 最后一次写入失败的返回码（dev 出循环后可能已被 close）
        for attempt in range(3):
            if attempt:
                time.sleep(0.18 * attempt)
            try:
                dev = HidDevice(coll.path)
            except HidAccessDenied:
                # 系统没给「输入监控」授权。这是唯一需要用户动手的状态，
                # 重试没有任何意义，直接带出去让界面提示。
                return BatteryReading(status=ST_NO_ACCESS, protocol=self.name,
                                      detail="需要「输入监控」授权")
            except OSError as e:
                last = BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
                continue
            got_any = False
            try:
                dev.flush_input()
                if not dev.write(bytes(frame)):
                    last_err = dev.last_error
                    if report_unsupported(last_err):
                        # 集合存在但固件不认这条报告：不是休眠，
                        # 是接收器没有开放电量查询接口
                        return BatteryReading(status=ST_NO_API, protocol=self.name,
                                              detail="接收器固件未开放电量接口")
                    last = BatteryReading(status=ST_SLEEPING, protocol=self.name,
                                          detail=f"写入被拒绝 0x{dev.last_error & 0xFFFFFFFF:08X}")
                    continue
                deadline = time.time() + 1.6
                next_write = time.time() + 0.4
                while time.time() < deadline:
                    r = dev.read(size + 1, 220)
                    if r:
                        got_any = True
                        if len(r) >= 8 and r[0] == 0x08 and r[1] == 0x04:
                            raw_percent = r[6]
                            charging = (r[7] == 1)
                            mv = (r[8] << 8) | r[9] if len(r) >= 10 else 0
                            # 与 VGN HUB 一致：优先用电压查表换算（固件原始百分比偏差大）
                            if mv >= 3050:
                                percent = voltage_to_level(mv, charging)
                            else:
                                percent = raw_percent
                            if 0 <= percent <= 100:
                                return BatteryReading(
                                    percent=percent, status=ST_OK, protocol=self.name,
                                    charging=charging and percent < 100,
                                    connection="USB" if charging else "2.4G",
                                    detail=f"{mv} mV" if mv else "")
                            last = BatteryReading(status=ST_ERROR, protocol=self.name,
                                                  detail=f"异常回包 {hexs(r)}")
                            break
                    # 窗口内补发：设备刚被唤醒时，dongle 手上可能还没有待发帧，
                    # 只写一次容易整轮落空（实测就是这样漏掉唤醒瞬间的）。
                    # 这是纯读取的状态查询，重复下发没有副作用。
                    if time.time() >= next_write:
                        dev.write(bytes(frame))
                        next_write = time.time() + 0.4
                else:
                    last = BatteryReading(status=ST_SLEEPING, protocol=self.name,
                                          detail="无响应")
            except OSError as e:
                last = BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
                dev = None
                continue
            finally:
                if dev is not None:
                    dev.close()
            # 整整一个窗口一个字节都没收到 = 设备在休眠。再重试两轮也只是干等
            # 4 秒，扫描器就抓不住「唤醒后的那几秒」了，所以直接收尾。
            if not got_any:
                break
        # 连续重试都写不进，且返回码表示「报告不被该集合支持」→ 固件无此功能
        if last.status == ST_SLEEPING and report_unsupported(last_err):
            return BatteryReading(status=ST_NO_API, protocol=self.name,
                                  detail="接收器不支持电量查询")
        return last


# ================================================================ Nordic 54
class Nordic54Protocol(Protocol):
    """Compx/Nordic 54L15 方案（ATK Zero 等）：64 字节报告，命令 0x72 子命令 7。"""
    name = "Compx/Nordic 54"

    USAGE_PAGE = 0xFF05
    USAGE = 0x0001

    def _coll(self, device: DeviceInfo):
        """挑 64 字节输出集合。

        必须严格按 usage 页筛：上一版在找不到精确匹配时会退回"任意 64 字节厂商
        集合"，一个结构完全不同的接收器就会收到 0x72/0x07 这条帧。这里最多只
        放宽到"同一个 usage 页、子用法不同的同方案固件"，绝不去碰别的页面。
        """
        exact = pick_vendor(device, self.USAGE_PAGE, self.USAGE, min_output=64)
        if exact is not None:
            return exact
        return pick_vendor(device, self.USAGE_PAGE, None, min_output=64)

    def matches(self, device: DeviceInfo) -> bool:
        # 不锁 VID：同样是芯片方案（Nordic 54L15），认 64 字节输出通道
        return self._coll(device) is not None

    def query(self, device: DeviceInfo) -> BatteryReading:
        coll = self._coll(device)
        if coll is None:
            return BatteryReading(status=ST_UNSUPPORTED, protocol=self.name)
        size = max(coll.output_len, 64)
        frame = bytearray(size)
        frame[0] = 0x72
        frame[1] = 0x07
        try:
            dev = HidDevice(coll.path)
        except OSError as e:
            return BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
        try:
            dev.flush_input()
            if not dev.write(bytes(frame)):
                return BatteryReading(status=ST_SLEEPING, protocol=self.name,
                                      detail="写入被拒绝")
            deadline = time.time() + 2.0
            while time.time() < deadline:
                r = dev.read(size + 1, 250)
                if r and len(r) >= 8 and r[0] == 0x72 and r[1] == 0x07:
                    # 先确认这是对 0x72/0x07 的应答，再在几个候选偏移里找电量。
                    # 偏移位置是从 ATK Zero 的抓包里得到的、本机没有对应硬件可复核，
                    # 所以只认这条应答帧内的字节，绝不在整包里瞎找 0-100 的数。
                    for off in (6, 7, 8, 9, 10):
                        if len(r) > off and 0 < r[off] <= 100:
                            return BatteryReading(percent=r[off], status=ST_OK,
                                                  protocol=self.name, connection="2.4G")
                    return BatteryReading(status=ST_ERROR, protocol=self.name,
                                          detail=f"异常回包 {hexs(r)}")
            return BatteryReading(status=ST_SLEEPING, protocol=self.name, detail="无响应")
        except OSError as e:
            return BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
        finally:
            dev.close()


# ================================================================ Keychron
class KeychronProtocol(Protocol):
    """Keychron Ultra-Link 8K / M5：vendor collection 接口4，
    请求 feature 报告 b3 06，回包输入报告 b4 06，电量在 byte 20。"""
    name = "Keychron Ultra-Link"

    VID = 0x3434
    PIDS = {0xD028: "Keychron Ultra-Link 8K", 0xD048: "Keychron M5"}
    VENDOR_INTERFACE = 4
    REPORT_ID_CMD = 0xB3
    REPORT_ID_RESP = 0xB4
    CMD_STATUS = 0x06
    BATTERY_OFFSET = 20
    REPORT_SIZE = 64

    def matches(self, device: DeviceInfo) -> bool:
        return device.vid == self.VID and device.pid in self.PIDS

    def query(self, device: DeviceInfo) -> BatteryReading:
        colls = device.vendor_collections
        coll = None
        for i in colls:
            if getattr(i, "interface_number", None) == self.VENDOR_INTERFACE:
                coll = i
                break
        if coll is None and colls:
            coll = sorted(colls, key=lambda i: i.output_len, reverse=True)[0]
        if coll is None:
            return BatteryReading(status=ST_UNSUPPORTED, protocol=self.name)
        req = [self.REPORT_ID_CMD, self.CMD_STATUS] + [0] * (self.REPORT_SIZE - 2)
        try:
            dev = HidDevice(coll.path)
        except OSError as e:
            return BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
        try:
            for attempt in range(3):
                if attempt:
                    time.sleep(0.1)
                try:
                    dev.set_feature(bytes(req))
                except OSError:
                    continue
                r = dev.read(self.REPORT_SIZE + 1, 500)
                if not r:
                    continue
                if (len(r) > self.BATTERY_OFFSET and r[0] == self.REPORT_ID_RESP
                        and r[1] == self.CMD_STATUS):
                    level = r[self.BATTERY_OFFSET]
                    if 0 <= level <= 100:
                        return BatteryReading(percent=level, status=ST_OK,
                                              protocol=self.name, connection="2.4G")
            return BatteryReading(status=ST_SLEEPING, protocol=self.name, detail="无有效回包")
        except OSError as e:
            return BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
        finally:
            dev.close()


# ================================================================ Logitech HID++
class LogitechHidppProtocol(Protocol):
    """罗技 Unifying/Lightspeed/Bolt 接收器：HID++ 2.0/1.0 电量查询。

    参考 HaloBattery / Solaar 实现。short=ff00:0001(7B) long=ff00:0002(20B)。

    实机（G304 + 046D:C53F Lightspeed 接收器）校准出来的三条要点：
    * HID++ 2.0 的 16 位数值一律**高字节在前**：getFeature 的实参是
      ``[featureId >> 8, featureId & 0xFF]``。发成小端时设备不报错，只是老老实实
      回 featureIndex=0（"没有这个特性"），看起来像"设备不支持电量"。
    * 无线设备休眠后回包很慢：新开通道后的第一个回包实测约 1.0 s，之后 ~0.05 s。
      所以超时不能按"有线设备 0.2 s"来给，否则每个新会话都会误判成休眠。
    * 空槽位（接收器里没配设备的位置）**完全不回包**，只能等超时。所以探测顺序是
      「先 ping 1 号槽（给足超时）→ 有设备才问特性 → 2~6 号槽用短超时扫」，
      这样插着接收器但没开鼠标时，一轮扫描也只多花 2 秒多。
    """
    name = "Logitech HID++"

    VID = 0x046D
    RECEIVER_PIDS = {
        0xC548, 0xC52B, 0xC532, 0xC52F, 0xC518, 0xC51A, 0xC51B, 0xC521,
        0xC525, 0xC526, 0xC52E, 0xC531, 0xC534, 0xC535, 0xC537, 0xC539,
        0xC53A, 0xC53D, 0xC53F, 0xC541, 0xC545, 0xC547, 0xC54D,
    }
    SWIDS = (0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F)
    F_ROOT = 0x0000
    F_UNIFIED, F_STATUS, F_VOLTAGE = 0x1004, 0x1000, 0x1001
    BATTERY_FEATURES = (F_UNIFIED, F_STATUS, F_VOLTAGE)
    REG_BATTERY_CHARGE = 0x0D
    VOLTAGE_CURVE = ((4186, 100), (4067, 90), (3989, 80), (3922, 70), (3859, 60),
                     (3811, 50), (3778, 40), (3751, 30), (3717, 20), (3671, 10),
                     (3646, 5), (3579, 2), (3500, 0))
    ON_CHARGER = (1, 2, 3, 4)
    TIMEOUT = 1.2          # 数据请求：覆盖无线设备唤醒后的首个回包（实测 ~1.0 s）
    PING_TIMEOUT = 1.2     # 1 号槽探测
    QUICK_PING = 0.4       # 2~6 号槽、以及 0xFF 兜底：空槽位只能靠超时放过，给短一点
    F_NAME = 0x0005        # DEVICE_NAME：设备自报名字（会带型号与类型关键词）

    def __init__(self):
        # path#slot -> 设备自报名字。名字不会变，读到一次就一直用，
        # 否则每轮扫描都要多花 4 个请求（无线设备每个回包 ~50 ms 起）。
        self._names: dict[str, str] = {}

    def matches(self, device: DeviceInfo) -> bool:
        if device.vid != self.VID:
            return False
        if device.pid in self.RECEIVER_PIDS:
            return True
        return any(i.usage_page == 0xFF00 for i in device.vendor_collections)

    # ---- 底层通道 ----
    def _open_channel(self, device: DeviceInfo):
        short = long_ = None
        for i in device.vendor_collections:
            if i.usage_page == 0xFF00:
                if i.usage == 0x0001 and i.input_len >= 7 and not short:
                    short = i
                if i.usage == 0x0002 and i.input_len >= 20:
                    long_ = i
        if long_ is None:  # 退化：任意 ff00 集合
            ff = [i for i in device.vendor_collections if i.usage_page == 0xFF00]
            if not ff:
                return None
            long_ = sorted(ff, key=lambda i: i.input_len, reverse=True)[0]
        devs = []
        try:
            dl = HidDevice(long_.path)
            devs.append(dl)
            if short is not None and short.path != long_.path:
                try:
                    devs.append(HidDevice(short.path))
                except OSError:
                    pass
        except OSError:
            for d in devs:
                d.close()
            return None
        return devs

    def _request(self, devs, idx: int, feat: int, func: int, params=(),
                 timeout: float | None = None):
        """发送 HID++ 请求并等待回包，返回 params 列表或 None。"""
        swid = self.SWIDS[int(time.time() * 10) % len(self.SWIDS)]
        fn = (func << 4) | swid
        req = [0x11, idx, feat, fn] + list(params)
        frame = bytes(req + [0] * (20 - len(req)))
        try:
            devs[0].write(frame)
        except OSError:
            return None
        deadline = time.time() + (self.TIMEOUT if timeout is None else timeout)
        while time.time() < deadline:
            for d in devs:
                r = d.read(64, 60)
                if not r or len(r) < 5 or r[1] != idx:
                    continue
                if r[2] in (0x8F, 0xFF) and len(r) >= 6 and r[3] == feat and r[4] == fn:
                    return None
                if r[2] == feat and r[3] == fn:
                    return list(r[4:])
            time.sleep(0.005)
        return None

    def _read_register(self, devs, idx: int, reg: int,
                       timeout: float | None = None):
        if len(devs) < 2:
            return None
        try:
            devs[1].write(bytes([0x10, idx, 0x81, reg, 0, 0, 0]))
        except OSError:
            return None
        deadline = time.time() + (self.TIMEOUT if timeout is None else timeout)
        while time.time() < deadline:
            for d in devs:
                r = d.read(64, 60)
                if not r or len(r) < 4 or r[1] != idx:
                    continue
                if r[2] in (0x8F, 0xFF) and len(r) >= 6 and r[3] == 0x81 and r[4] == reg:
                    return None
                if r[2] == 0x81 and r[3] == reg:
                    return list(r[4:])
            time.sleep(0.005)
        return None

    def _voltage_to_percent(self, mv: int) -> int:
        if mv >= self.VOLTAGE_CURVE[0][0]:
            return 100
        curve = self.VOLTAGE_CURVE
        for (hi_mv, hi_p), (lo_mv, lo_p) in zip(curve, curve[1:]):
            if mv >= lo_mv:
                return round(lo_p + (mv - lo_mv) * (hi_p - lo_p) / (hi_mv - lo_mv))
        return 0

    def query(self, device: DeviceInfo) -> BatteryReading:
        devs = self._open_channel(device)
        if not devs:
            return BatteryReading(status=ST_ERROR, protocol=self.name, detail="无法打开通道")
        try:
            for d in devs:
                d.flush_input()
            # 1 号槽是绝大多数接收器里那颗设备的槽位（G304 就在这里），先给足超时；
            # 2~6 号槽用短超时扫，空槽位只能靠超时放过，不然一轮扫描要十几秒。
            for slot in range(1, 7):
                pong = self._request(devs, slot, self.F_ROOT, 1,
                                     timeout=self.PING_TIMEOUT if slot == 1
                                     else self.QUICK_PING)
                if pong is None:
                    continue
                reading = self._read_slot(devs, slot)
                if reading is not None:
                    self._sync_device_name(devs, slot, device)
                    return reading
            # 兜底：个别接收器把能力挂在 0xFF（接收器自身）。它不是真设备，超时给短。
            reading = self._read_slot(devs, 0xFF, timeout=self.QUICK_PING)
            if reading is not None:
                return reading
            return BatteryReading(status=ST_SLEEPING, protocol=self.name,
                                  detail="接收器在线但无设备响应（设备可能休眠）")
        except OSError as e:
            return BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
        finally:
            for d in devs:
                d.close()

    def _sync_device_name(self, devs, slot: int, device: DeviceInfo) -> None:
        """把设备自报的名字同步到 DeviceInfo（含类型重判），每个设备只读一次。

        为什么值得花这几个请求：罗技接收器的产品串是 "USB Receiver"，而它同时
        挂着键盘和鼠标两个接口 —— 只看描述符判类型，插着的鼠标会被画成键盘图标。
        设备自报的名字（"G304 Lightspeed Wireless Gaming Mouse"）两者都能解决。
        """
        key = f"{devs[0].path}#{slot}"     # DeviceInfo 没有 path，用通道句柄的
        name = self._names.get(key)
        if name is None:
            name = self._read_name(devs, slot)
            if not name:
                return              # 没读到就下次再试，别把空名字缓存住
            self._names[key] = name
        apply_reported_name(device, name)

    def _read_name(self, devs, slot: int, timeout: float | None = None) -> str:
        """读 HID++ 2.0 DEVICE_NAME：先问长度，再按 16 字符一包取回。

        G304 实测：长度 37，三包拼起来是 "G304 Lightspeed Wireless Gaming Mouse"。
        任何一包没回来就返回空串（宁可下次重读，也不要缓存半截名字）。
        """
        fidx = self._request(devs, slot, self.F_ROOT, 0,
                             [self.F_NAME >> 8, self.F_NAME & 0xFF],
                             timeout=timeout)
        if not fidx or fidx[0] == 0:
            return ""
        fidx = fidx[0]
        head = self._request(devs, slot, fidx, 0, timeout=timeout)
        if not head or not 1 <= head[0] <= 96:
            return ""
        length = head[0]
        raw = bytearray()
        for offset in range(0, length, 16):
            chunk = self._request(devs, slot, fidx, 1, [offset], timeout=timeout)
            if not chunk:
                return ""
            raw.extend(b & 0xFF for b in chunk[:16])
        if len(raw) < length:
            return ""
        return raw.split(b"\x00")[0][:length].decode("utf-8", "replace").strip()

    def _read_slot(self, devs, slot: int,
                   timeout: float | None = None) -> BatteryReading | None:
        """问一个槽位的电量：先 2.0（电量类特性），再 1.0（电量寄存器）。"""
        for feat in self.BATTERY_FEATURES:
            # 特性 ID 大端：发成小端设备会回 featureIndex=0，看着像"不支持电量"
            fidx = self._request(devs, slot, self.F_ROOT, 0,
                                 [feat >> 8, feat & 0xFF], timeout=timeout)
            if not fidx or fidx[0] == 0:
                continue
            fn = 1 if feat == self.F_UNIFIED else 0
            p = self._request(devs, slot, fidx[0], fn, timeout=timeout)
            if not p:
                continue
            percent, charging = self._parse(feat, p)
            if percent is not None:
                return BatteryReading(percent=percent, status=ST_OK,
                                      protocol=self.name, charging=charging,
                                      connection="2.4G")
        # HID++ 1.0 退化（老款 Unifying 设备把电量放在寄存器 0x0D）
        p = self._read_register(devs, slot, self.REG_BATTERY_CHARGE, timeout=timeout)
        if p and 0 < p[0] <= 100:
            charging = len(p) > 2 and (p[2] & 0xF0) in (0x50, 0x90)
            return BatteryReading(percent=p[0], status=ST_OK,
                                  protocol=self.name + " 1.0",
                                  charging=charging, connection="2.4G")
        return None

    def _parse(self, feat: int, p: List[int]):
        percent, charging = None, False
        if feat == self.F_UNIFIED:
            if len(p) >= 3:
                charging = p[2] in self.ON_CHARGER
            if p and 0 < p[0] <= 100:
                percent = p[0]
        elif feat == self.F_STATUS:
            # 0x1000 的布局：byte0 = 电量%，byte1 = 充电状态
            # （0 放电 / 1 充电中 / 2 即将充满 / 3 已充满 / 4 慢充 / 5 电池异常）。
            # G304 这类装 AA 电池的设备在这一位回 0x32（不在状态表里），
            # 所以只有落在合法范围内才采信，否则退回看 byte2。
            if p and 0 < p[0] <= 100:
                percent = p[0]
            if len(p) >= 2 and p[1] <= 5:
                charging = p[1] in self.ON_CHARGER
            elif len(p) >= 3:
                charging = p[2] in self.ON_CHARGER
        elif feat == self.F_VOLTAGE:
            if len(p) >= 2:
                mv = (p[0] << 8) | p[1]
                if mv >= 2500:
                    percent = self._voltage_to_percent(mv)
                if len(p) >= 3:
                    charging = bool(p[2] & 0x80)
        return percent, charging


# ================================================================ Realtek 推送
class RealtekPushProtocol(Protocol):
    """MCHOSE 等 Realtek 方案：设备周期性推送 report id 0x13，
    负载 XOR 0xFF 混淆，电量在解码后 offset 5。需被动监听。"""
    name = "Realtek 推送"
    passive = True                # 只监听推送，一个字节都不往里写

    USAGE_PAGE = 0xFF01
    REPORT_ID = 0x13
    SUBTYPE = 0x1D
    WATCH = 8.0

    @classmethod
    def _collections(cls, device: DeviceInfo) -> List:
        """推送通道的判据只留一份，matches 与 query 共用，避免两处筛法漂移。"""
        return [i for i in device.vendor_collections
                if i.usage_page == cls.USAGE_PAGE and i.input_len >= 16]

    def matches(self, device: DeviceInfo) -> bool:
        # 不锁 VID：Realtek 推送是芯片自带的行为，认 vendor page 0xFF01 的推送通道
        return bool(self._collections(device))

    def query(self, device: DeviceInfo) -> BatteryReading:
        colls = self._collections(device)
        if not colls:
            return BatteryReading(status=ST_UNSUPPORTED, protocol=self.name)
        try:
            dev = HidDevice(colls[0].path)
        except OSError as e:
            return BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
        try:
            dev.flush_input()
            t0 = time.time()
            while time.time() - t0 < self.WATCH:
                r = dev.read(colls[0].input_len + 1, 300)
                if not r or len(r) < 16 or r[0] != self.REPORT_ID:
                    continue
                if r[1] != self.SUBTYPE:
                    continue
                dec = bytes(b ^ 0xFF for b in r)
                percent = dec[5]
                wired = len(dec) > 4 and dec[4] == 1
                if 0 <= percent <= 100:
                    return BatteryReading(percent=percent, status=ST_OK,
                                          protocol=self.name,
                                          charging=wired and percent < 100,
                                          connection="USB" if wired else "2.4G")
            return BatteryReading(status=ST_SLEEPING, protocol=self.name, detail="未收到推送")
        except OSError as e:
            return BatteryReading(status=ST_ERROR, protocol=self.name, detail=str(e))
        finally:
            dev.close()


# ================================================================ 通用 HID 电池
class GenericBatteryProtocol(Protocol):
    """标准 HID 电池用法（UsagePage 0x06 / 0x20，以及 0x85 / 0x84 上的电量用法）。

    这是唯一与厂商无关的读法：只要接收器/设备在报告描述符里按 HID 规范声明了
    电量用量，系统（IOHIDDeviceGetValue）就能按描述符把值解析出来 —— 元素是
    Input 还是 Feature、位宽多少、有没有 report ID、逻辑范围是 0~100 还是
    0~255，全由描述符决定。所以别的品牌的 2.4G 键盘鼠标，只要它肯按规范上报，
    这里就能读到真数，不需要为它写协议。

    认的三种落点见 ``app.hid.core.BATTERY_USAGES``。

    不用「在报告字节里找 0~100 的数」这种猜法：那种做法遇到不合规的固件会把
    任意字节当成电量，属于编造数据。宁可报「无电池数据」。
    """
    name = "标准 HID 电池"
    passive = True                # 只 GetValue/GetReport，不写设备

    def matches(self, device: DeviceInfo) -> bool:
        return any(has_battery_usage(i.path) for i in device.interfaces)

    def query(self, device: DeviceInfo) -> BatteryReading:
        for i in device.interfaces:
            if not has_battery_usage(i.path):
                continue
            level = read_battery_strength(i.path)
            if level is not None and 0 <= level <= 100:
                # 系统只给电量、不给充电状态；读不到就不猜，避免自己编一个状态出来
                return BatteryReading(percent=level, status=ST_OK,
                                      protocol=self.name,
                                      connection=self._connection(device))
        return BatteryReading(status=ST_SLEEPING, protocol=self.name,
                              detail="无电池数据")

    @staticmethod
    def _connection(device: DeviceInfo) -> str:
        """连接方式：带厂商集合的是接收器（2.4G），纯标准 HID 的当有线。

        只按接口事实判，不看品牌 —— 有线鼠标同样会声明 Battery Strength，
        一律写 "2.4G" 会让界面上冒出一台"2.4G 有线鼠标"。
        """
        return "2.4G" if device.vendor_collections else "USB"


# ---------------------------------------------------------------- 注册表
# 顺序就是尝试顺序（原先每个类上的 priority 数字从未被任何代码读取，已删）：
# 先把帧格式特征最强的厂商协议试一遍，标准 HID 电池放最后 —— 它是唯一与厂商
# 无关的读法，但对不合规固件最容易给出误导性的值，所以只当兜底。
# 陌生品牌会被扫描器按 ``passive`` 重排成「只读协议优先」，见 query_device：
# 标准 HID 电池与 Realtek 被动监听都不会往设备里写帧。
PROTOCOLS: List[Protocol] = [
    BeiyingProtocol(),
    EvisionProtocol(),
    RyFeatureProtocol(),
    Nordic52Protocol(),
    Nordic54Protocol(),
    KeychronProtocol(),
    LogitechHidppProtocol(),
    RealtekPushProtocol(),
    GenericBatteryProtocol(),
]
