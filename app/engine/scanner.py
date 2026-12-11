"""电量扫描调度器：枚举设备、分组、分发协议、后台刷新。"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Dict, List, Optional

from app.engine.models import (BatteryReading, DeviceInfo, ST_OK, ST_SLEEPING,
                               ST_UNSUPPORTED, ST_ERROR, ST_NO_API, ST_NO_ACCESS,
                               apply_learned_name, guess_kind, KNOWN_DEVICES,
                               VENDOR_NAMES)
from app.engine.protocols import PROTOCOLS, Protocol, input_wakeup_since
from app.hid.core import enumerate_devices, has_battery_usage, input_access

log = logging.getLogger("engine.scanner")


class DeviceState:
    """运行时设备状态。"""

    def __init__(self, info: DeviceInfo):
        self.info = info
        self.reading: Optional[BatteryReading] = None
        self.protocol: Optional[Protocol] = None     # 上次成功的协议
        # 用户自定义的设备名（由 UI 按 settings 注入）。声明在这里而不是靠
        # 运行时动态挂属性，读取方就不用 getattr 兜底，名字也不会拼错。
        self.display_name: Optional[str] = None
        # 最后一次读到的有效电量。不能直接用 reading.percent 当缓存：
        # 每轮都会用新读数覆盖 reading，一旦某轮读不到（休眠 -> None），
        # 缓存就断了，之后菜单栏图标会一直灰着（用户反馈过的「绿环变灰」）。
        self.last_percent: Optional[int] = None
        # 连续多少轮「什么都没读到」。用来区分「设备在休眠」和「这个固件根本
        # 没有电量通道」——后者不能一直挂个「休眠」骗人。
        self.misses: int = 0

    @property
    def key(self) -> str:
        return self.info.key


class BatteryScanner:
    """扫描调度器（线程安全）。UI 通过 subscribe 获取结果回调。"""

    # 单轮扫描硬超时：超过就放弃本轮（HID 打开/读取偶尔会被系统挂起卡住）
    SCAN_TIMEOUT = 45.0
    # 输入活动采样间隔（只读系统空闲计数，几乎零开销）
    INPUT_POLL = 0.25
    # 空闲小于这个秒数 = 外设很可能刚被操作过（无线外设此刻才回电量）
    ACTIVE_IDLE = 1.2
    # 从静止被操作的那一下：视为「外设刚被唤醒」，立刻补扫，并在接下来的
    # WAKE_BURST 秒里按 ACTIVE_INTERVAL 连补几次
    WAKE_BURST = 4.0
    ACTIVE_INTERVAL = 1.5
    # 设备休眠但用户不在：仍用较短间隔，保证回来动一下就能很快恢复显示
    SLEEPING_INTERVAL = 20.0
    # 连续多少轮读不到就把「休眠」改判为「未开放」（只对陌生型号）
    NO_DATA_ROUNDS = 5

    def __init__(self):
        self._lock = threading.RLock()
        self._states: Dict[str, DeviceState] = {}
        self._callbacks: List[Callable[[List[DeviceState]], None]] = []
        self._stop = threading.Event()
        self._wake = threading.Event()
        # 用户按下「立即刷新」但当前这一轮还没结束：标记下来，轮询结束后立刻
        # 再补一轮，绝不静默丢弃（旧实现只 set(_wake)，正赶上扫描就会被吞掉，
        # 表现就是「点刷新没反应」）。
        self._pending = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._worker: Optional[threading.Thread] = None
        self._watcher: Optional[threading.Thread] = None
        self._burst_until = 0.0
        self._needing = False
        self.interval = 60.0
        self._busy = False
        self.last_scan_at = 0.0

    # ---- 订阅 ----
    def subscribe(self, cb: Callable[[List[DeviceState]], None]) -> None:
        self._callbacks.append(cb)

    def _emit(self, states: List[DeviceState] = None) -> None:
        if states is None:
            with self._lock:
                states = list(self._states.values())
        for cb in self._callbacks:
            try:
                cb(states)
            except Exception:
                log.exception("callback error")

    # ---- 设备枚举与分组 ----
    def enumerate(self) -> List[DeviceInfo]:
        """枚举并按 VID/PID 分组为物理设备。"""
        groups: Dict[str, DeviceInfo] = {}
        for iface in enumerate_devices():
            key = f"{iface.vid:04X}:{iface.pid:04X}"
            if key not in groups:
                groups[key] = DeviceInfo(key=key, vid=iface.vid, pid=iface.pid)
            dev = groups[key]
            dev.interfaces.append(iface)
            if iface.product and not dev.dongle_name:
                dev.dongle_name = iface.product
        result = []
        for dev in groups.values():
            dev.kind = guess_kind(dev)
            # 上次读到过设备自报名字的话，这里立刻套回去 —— 否则设备休眠那几轮
            # 会退回「有键盘接口就算键盘」的兜底，图标和标题来回跳。
            apply_learned_name(dev)
            result.append(dev)
        return [d for d in result if self._is_candidate(d)]

    @staticmethod
    def _is_candidate(dev: DeviceInfo) -> bool:
        """可能是 2.4G 外设的候选设备。

        判据尽量与品牌无关：
        1. 声明了标准 HID 电池用量 —— 任何厂商按规范上报都能读；
        2. 型号表里的已知型号；
        3. 长得像外设（键盘/鼠标/耳机/手柄），并且带厂商集合；
        4. 产品名里写着 2.4G / 接收器 / dongle 之类的，即使只暴露厂商集合。

        反例（要被排除的）：主板 RGB 控制器这类只有 LED/厂商页、既不是外设
        也没有电池用量的设备 —— 放进来只会让列表变成垃圾场。
        """
        if (dev.vid, dev.pid) in KNOWN_DEVICES:
            return True
        if dev.kind in ("keyboard", "mouse", "headset", "controller"):
            if dev.vendor_collections or any(
                    (i.usage_page, i.usage) in ((0x01, 0x02), (0x01, 0x06))
                    for i in dev.interfaces):
                return True
        if any(has_battery_usage(i.path) for i in dev.interfaces):
            return True
        words = ("2.4g", "receiver", "dongle", "wireless", "无线", "接收器")
        name = (dev.dongle_name or "").lower()
        return bool(dev.vendor_collections) and any(w in name for w in words)

    # ---- 单设备查询 ----
    def query_device(self, dev: DeviceInfo) -> BatteryReading:
        """按协议优先级查询；缓存成功的协议优先重试。"""
        with self._lock:
            state = self._states.get(dev.key)
            cached_proto = state.protocol if state else None
            last_percent = state.last_percent if state else None
        known = (dev.vid, dev.pid) in KNOWN_DEVICES or dev.vid in VENDOR_NAMES
        order = list(PROTOCOLS)
        if not known:
            # 陌生品牌：先跑**只读**协议（标准 HID 电池、Realtek 被动监听）——
            # 读不到也不往设备里写任何东西；确认这两个都没戏，才轮到要下帧的
            # 厂商协议。顺序反过来等于拿别人的设备当靶子试协议。
            order.sort(key=lambda p: 0 if p.passive else 1)
        if cached_proto is not None:
            order.sort(key=lambda p: 0 if p is cached_proto else 1)
        first_reading = None
        for proto in order:
            try:
                if not proto.matches(dev):
                    continue
                reading = proto.query(dev)
            except Exception as e:
                log.warning("protocol %s error: %s", proto.name, e)
                reading = BatteryReading(status=ST_ERROR, protocol=proto.name, detail=str(e))
            if first_reading is None:
                first_reading = reading
            if reading.ok:
                with self._lock:
                    if dev.key in self._states:
                        self._states[dev.key].protocol = proto
                return reading
        # 设备休眠时 IOHIDDeviceOpen 会直接失败（2.4G 鼠标静置几秒就睡），
        # 这是常态而不是协议错误：动一下设备即可恢复，扫描器下一轮会重试。
        # 这类"打不开"统一按休眠呈现，避免把休眠显示成故障；真正的读写出错
        # 仍保持 error，由界面显示「无响应」。
        if (first_reading is not None and first_reading.status == ST_ERROR
                and "IOHIDDeviceOpen" in (first_reading.detail or "")):
            first_reading = BatteryReading(
                status=ST_SLEEPING, protocol=first_reading.protocol,
                connection=first_reading.connection,
                detail=f"设备未就绪（{first_reading.detail}）")
        # 休眠时保留上次电量读数（灰色展示）
        if (first_reading is not None and first_reading.status == ST_SLEEPING
                and last_percent is not None):
            first_reading.percent = last_percent
        if first_reading is not None:
            # 兜底归因：各厂商协议都是自己 open 设备，失败时的说法五花八门
            # （休眠 / 无响应 / 打不开）。只要系统没给「输入监控」授权，就一律
            # 说清真正的原因 —— 否则用户会一直等一个永远不会自己好的状态。
            if not first_reading.ok and input_access() != "granted":
                first_reading = BatteryReading(
                    status=ST_NO_ACCESS, protocol=first_reading.protocol,
                    connection=first_reading.connection,
                    detail="需要「输入监控」授权")
            return first_reading
        # 没有任何协议匹配：区分「已知型号但无电量通道」与「完全未知」
        if (dev.vid, dev.pid) in KNOWN_DEVICES:
            return BatteryReading(status=ST_NO_API, protocol="—",
                                  connection="USB" if dev.kind == "headset" else "2.4G",
                                  detail="设备无电量上报通道")
        return BatteryReading(status=ST_UNSUPPORTED)

    # ---- 全量扫描 ----
    def scan_once(self) -> List[DeviceState]:
        t0 = time.time()
        devices = self.enumerate()
        if not devices and self._states:
            # 枚举偶尔会因 USB 挂起/驱动重启瞬时返回空，此时不要清空设备列表
            log.warning("本轮未枚举到任何设备，保留上次结果")
            with self._lock:
                return list(self._states.values())
        states: List[DeviceState] = []
        with self._lock:
            for dev in devices:
                if dev.key not in self._states:
                    self._states[dev.key] = DeviceState(dev)
            # 移除已断开
            live = {d.key for d in devices}
            for key in list(self._states.keys()):
                if key not in live:
                    del self._states[key]
        for dev in devices:
            state = self._states[dev.key]
            # 每轮都用最新的枚举结果刷新 info：枚举每次都新建 DeviceInfo，
            # 而 state 只在首次出现时创建 —— 不刷新的话，协议阶段补上的信息
            # （比如罗技设备自报的名字、按名字重判的类型）永远到不了界面。
            state.info = dev
            _t_dev = time.time()
            reading = self.query_device(dev)
            # 每台设备一行：排查「界面显示休眠但设备其实醒着」这类问题时，
            # 只有这一行能区分「打不开句柄」「写不进」「写了没人回」。
            log.info("  %s %s -> %s pct=%s %.2fs %s", dev.key, dev.kind,
                     reading.status, reading.percent, time.time() - _t_dev,
                     reading.detail or "")
            if reading.ok:
                state.last_percent = reading.percent   # 记住最后一次有效电量
                state.misses = 0
            else:
                state.misses += 1
                # 只有「陌生品牌 + 从没读到过 + 已经匹配到协议」才升级成
                # 「未收到回包」。已知型号（比如自己的鼠标）静置休眠是正常的，
                # 连续几轮没回包就改判成"协议不匹配"等于骗人。
                if (state.last_percent is None
                        and state.misses >= self.NO_DATA_ROUNDS
                        and (dev.vid, dev.pid) not in KNOWN_DEVICES
                        and reading.status in (ST_SLEEPING, ST_UNSUPPORTED, ST_ERROR)):
                    reading = BatteryReading(
                        status=ST_NO_API, protocol=reading.protocol,
                        connection=reading.connection,
                        detail="未收到电量回包（协议不匹配或固件未开放）")
            state.reading = reading
            # 枚举阶段已经筛过「像 2.4G 外设」的设备，这里不按品牌二次筛：
            # 用户插一个别的牌子，看不到条目比看到「未识别协议」更让人困惑。
            states.append(state)
        states = self._merge_duplicates(states)
        log.info("scan_once: %d devices (%d shown) in %.1fs",
                 len(devices), len(states), time.time() - t0)
        return states

    @staticmethod
    def _merge_duplicates(states: List[DeviceState]) -> List[DeviceState]:
        """同一物理设备的合并：鼠标插线充电/有线使用时走 USB 直连接口，
        其 2.4G 接收器会显示"休眠"——此时隐藏休眠的 dongle 条目，避免一鼠标两卡片。
        规则：同 vid 同 kind，存在 USB 直连且读数 ok 的条目时，
        剔除该 vid+kind 下处于 sleeping 的 2.4G 条目。"""
        wired_ok = {(s.info.vid, s.info.kind) for s in states
                    if s.reading and s.reading.status == ST_OK
                    and (s.reading.connection or "").upper() == "USB"}
        if not wired_ok:
            return states
        out = []
        for s in states:
            r = s.reading
            if ((s.info.vid, s.info.kind) in wired_ok
                    and r and r.status == ST_SLEEPING
                    and (r.connection or "").upper() != "USB"):
                log.info("merge: hide sleeping dongle %s (same device wired online)", s.info.key)
                continue
            out.append(s)
        return out

    # ---- 后台线程 ----
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="battery-scanner",
                                        daemon=True)
        self._thread.start()
        self._watcher = threading.Thread(target=self._watch_input, name="input-watch",
                                         daemon=True)
        self._watcher.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        # 活动监测线程每 0.25 秒醒一次，退出很快；等它收尾，避免退出应用时
        # 还留着线程去读系统事件状态。
        watcher = self._watcher
        if watcher is not None and watcher.is_alive():
            watcher.join(0.5)

    def refresh_now(self) -> None:
        """用户手动刷新：保证一定再扫一轮（正在扫描也不会被吞掉）。"""
        self._pending.set()
        self._wake.set()

    def _watch_input(self) -> None:
        """盯住「外设刚被唤醒」的那一瞬间。

        2.4G 鼠标/键盘静止两三秒就进休眠，休眠状态下接收器根本拿不到电量，
        只有被操作后的那一两秒里才回包。按固定间隔（60 秒、甚至 20 秒）去撞
        这个窗口基本撞不上，界面就会一直停在「休眠/无响应」。这里用系统的
        输入事件计数采样：一旦从静止转为有操作，立刻叫醒扫描线程。
        """
        last = input_wakeup_since()
        while not self._stop.is_set():
            if self._stop.wait(self.INPUT_POLL):
                return
            try:
                cur = input_wakeup_since()
            except Exception:
                continue
            now = time.time()
            if cur < self.ACTIVE_IDLE:
                if last >= 1.0:                 # 静止 -> 操作：设备刚被唤醒
                    self._burst_until = now + self.WAKE_BURST
                    self._wake.set()
                elif self._needing and now >= self._burst_until:
                    # 用户一直在操作、可电量始终没读到：把快扫窗口续上，下一轮
                    # 间隔仍是 ACTIVE_INTERVAL。这里只顺延窗口、不强行唤醒扫描
                    # 线程 —— 否则会变成一停不停地开关设备。
                    self._burst_until = now + self.ACTIVE_INTERVAL
            last = cur

    def _loop(self) -> None:
        while not self._stop.is_set():
            t0 = time.time()
            hint = None
            try:
                hint = self._tick()
            except Exception:
                log.exception("scan loop error")
            elapsed = time.time() - t0
            if self._pending.is_set() and not self._busy:
                continue                        # 手动刷新：马上补一轮，不进入等待
            if hint is not None:
                # 设备休眠：按提示的短间隔重扫，尽快捕捉唤醒
                wait = hint
            else:
                # 间隔从本轮**开始**计时，避免「扫描耗时 + 间隔」叠加成超长周期
                wait = max(1.0, self.interval - elapsed)
            self._wake.wait(timeout=wait)
            self._wake.clear()

    def _tick(self) -> Optional[float]:
        """跑一轮扫描。返回下一轮建议的等待秒数（None 表示沿用默认间隔）。"""
        if self._busy:
            # 上一轮没收尾（超时后 worker 仍在跑）：等它真正退出，绝不并发开始
            # 第二轮 —— 两个线程同时开关同一个 HID 设备会让 open/close 失去配对，
            # 设备会一直挂在 run loop 上，既读不准也拖慢界面。
            worker = self._worker
            if worker is not None and worker.is_alive():
                worker.join(10.0)
                if worker.is_alive():
                    log.debug("上一轮扫描仍在收尾，本轮跳过")
                    return None
            self._busy = False

        self._busy = True
        self._pending.clear()                   # 本轮已包含这次刷新意图
        box: dict = {}
        done = threading.Event()

        def work():
            try:
                box["states"] = self.scan_once()
            except Exception:
                log.exception("scan worker error")
            finally:
                done.set()

        self._worker = threading.Thread(target=work, name="battery-scan", daemon=True)
        self._worker.start()
        if not done.wait(self.SCAN_TIMEOUT):
            # 本轮放弃；worker 仍然活着，_busy 保持 True，下一次 _tick 会等它退出
            log.warning("扫描超时（%.1f 秒），本轮放弃", self.SCAN_TIMEOUT)
            return None

        self._busy = False
        states = box.get("states")
        if states is None:
            return None
        self.last_scan_at = time.time()
        self._emit(states)
        return self._next_wait_hint(states)

    def _next_wait_hint(self, states: List[DeviceState]) -> Optional[float]:
        """有设备读不到电量时缩短重扫间隔，抓住「刚被唤醒」的窗口。"""
        waiting = [s for s in states
                   if s.reading is None or s.reading.status in (ST_SLEEPING, ST_ERROR)]
        self._needing = bool(waiting)
        if not waiting:
            return None
        if time.time() < self._burst_until:
            return self.ACTIVE_INTERVAL
        # 用户已离开：不必高频，但仍比正常间隔短，回来一动就能尽快刷新
        return self.SLEEPING_INTERVAL
