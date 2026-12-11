"""实机验证：后台扫描循环持续工作，回调不断（检查新看门狗模型不会停摆）。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging
logging.basicConfig(level=logging.WARNING)

from app.engine.scanner import BatteryScanner

hits = []


def main(seconds=75, interval=10):
    sc = BatteryScanner()
    sc.interval = interval
    sc.subscribe(lambda states: hits.append((time.time(), len(states))))
    sc.start()
    print(f"启动扫描线程，间隔 {interval}s，观察 {seconds}s ...")
    time.sleep(seconds)
    alive = sc._thread.is_alive() if sc._thread else False
    sc.stop()
    time.sleep(0.5)

    print(f"回调次数 = {len(hits)} | 扫描线程存活 = {alive}")
    if not hits:
        print("FAIL: 没有任何回调")
        return 1
    gaps = [b[0] - a[0] for a, b in zip(hits, hits[1:])]
    if gaps:
        print(f"回调间隔: min={min(gaps):.1f}s max={max(gaps):.1f}s "
              f"avg={sum(gaps)/len(gaps):.1f}s")
    # 扫描器在有设备休眠时会把下一轮等待改成 SLEEPING_INTERVAL（20s），
    # 不再遵守 interval，所以这里按「有效周期」判：实际周期 = 扫描耗时 + 等待。
    eff = max(interval, BatteryScanner.SLEEPING_INTERVAL)
    print(f"有效周期上限参考 = {eff:.0f}s（含裸间隔与休眠提示）")
    ok = len(hits) >= max(2, seconds // eff)
    ok = ok and alive and (not gaps or max(gaps) <= eff * 2.5)
    print("PASS ✅ 扫描循环持续运行" if ok else "FAIL ❌ 扫描循环异常")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 75))
