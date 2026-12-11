"""验证扫描调度器的几个保护逻辑（不需要真实硬件）。

覆盖：单轮广播、异常不崩、卡死不吃掉下一轮、休眠补扫间隔、
手动刷新不被吞、枚举为空时保留旧设备。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.engine.models import BatteryReading, DeviceInfo, ST_OK, ST_SLEEPING
from app.engine.scanner import BatteryScanner, DeviceState


def make_state(kind, status, pct=None):
    info = DeviceInfo(key=f"TEST:{kind}", vid=0x391D, pid=0x1234, kind=kind)
    st = DeviceState(info)
    st.reading = BatteryReading(percent=pct, status=status, protocol="test")
    return st


class FakeScanner(BatteryScanner):
    """可注入 scan_once 行为的测试用扫描器。"""

    def __init__(self, behavior, states=None):
        super().__init__()
        self.SCAN_TIMEOUT = 0.5
        self._behavior = behavior
        self._states_out = states or []

    def scan_once(self):
        if self._behavior == "raise":
            raise RuntimeError("boom")
        if self._behavior == "hang":
            time.sleep(1.2)
            return []
        return self._states_out


def check(name, cond, detail=""):
    print(f"[{'OK ' if cond else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))
    assert cond, name


# ---------------- 1. 正常一轮：返回 states，_busy 复位 ----------------
evts = []
sc = FakeScanner("ok", [make_state("keyboard", ST_OK, 88)])
sc.subscribe(lambda s: evts.append(s))
r = sc._tick()
check("正常扫描返回并广播", len(evts) == 1 and r is None)
check("正常后 _busy 复位", sc._busy is False)
check("记录 last_scan_at", sc.last_scan_at > 0)

# ---------------- 2. scan_once 抛异常：不崩、_busy 复位 ----------------
sc = FakeScanner("raise")
sc._tick()
check("scan_once 异常后 _busy 复位", sc._busy is False)

# ---------------- 3. 卡死：本轮放弃，但绝不允许两轮并发 ----------------
sc = FakeScanner("hang")
t0 = time.time()
r = sc._tick()
dt = time.time() - t0
check("卡死时按 SCAN_TIMEOUT 超时返回", 0.4 <= dt <= 0.9, f"{dt:.2f}s")
check("超时后 _busy 仍是 True", sc._busy is True)
worker_first = sc._worker
check("worker 仍在运行", worker_first is not None and worker_first.is_alive())

# 立刻再 tick：这一步会等上一轮真正退出再开始新一轮，不会重叠
evts.clear()
sc.subscribe(lambda s: evts.append(s))
sc._behavior = "ok"
sc._states_out = [make_state("mouse", ST_OK, 50)]
r2 = sc._tick()
check("上一轮收尾后才重扫", len(evts) == 1 and sc._busy is False,
      f"广播 {len(evts)} 次")
check("没有并发起第二个 worker", sc._worker is not worker_first)

# ---------------- 4. 休眠设备：快扫窗口 / 长间隔 ----------------
sc = FakeScanner("ok", [make_state("keyboard", ST_SLEEPING, 99)])
check("休眠设备 → 默认较长间隔",
      sc._tick() == sc.SLEEPING_INTERVAL and sc._needing is True)

sc = FakeScanner("ok", [make_state("keyboard", ST_SLEEPING, 99)])
sc._burst_until = time.time() + sc.WAKE_BURST      # 刚检测到外设被唤醒
check("唤醒窗口内 → 快扫", sc._tick() == sc.ACTIVE_INTERVAL)

sc = FakeScanner("ok", [make_state("keyboard", ST_OK, 99)])
check("读到电量后不再补扫", sc._tick() is None and sc._needing is False)

# ---------------- 5. 手动刷新不会被吞 ----------------
sc = FakeScanner("ok", [make_state("mouse", ST_OK, 42)])
evts.clear()
sc.subscribe(lambda s: evts.append(s))
sc.refresh_now()
check("refresh_now 置位待扫标记", sc._pending.is_set())
sc._tick()
check("手动刷新会真的跑一轮", len(evts) == 1 and not sc._pending.is_set())

# ---------------- 6. 枚举返回空时保留旧状态 ----------------
sc = BatteryScanner()          # 用真实 scan_once 验证保护逻辑
old = make_state("keyboard", ST_OK, 77)
sc._states[old.key] = old
sc.enumerate = lambda: []
kept = sc.scan_once()
check("枚举为空时保留旧设备", len(kept) == 1 and kept[0].key == old.key)

print("\n全部通过 ✅")
