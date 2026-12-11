"""2.4G Battery Check — 入口。

用法：
    python main.py          正常启动（菜单栏图标 + 主窗口）
    python main.py --tray   静默启动：只在菜单栏驻留图标，不弹主窗口（开机自启用）
    python main.py --demo   演示模式（模拟设备数据，预览界面）
    python main.py --diag   诊断模式（导出 HID 枚举与协议探测日志）
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

# macOS 约定：应用日志放 ~/Library/Logs/<应用名>/
LOG_DIR = os.path.expanduser("~/Library/Logs/2.4GBatteryCheck")


def setup_logging(debug: bool = False):
    level = logging.DEBUG if debug else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)])
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        fh = logging.FileHandler(os.path.join(LOG_DIR, "app.log"), encoding="utf-8")
        # 落盘级别跟控制台一致：打包成 .app 后没有终端，日志文件是唯一线索。
        # 每轮扫描只写 3 行，不设轮转也不会撑大。
        fh.setLevel(logging.DEBUG if debug else logging.INFO)
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logging.getLogger().addHandler(fh)
    except Exception:
        pass


def run_demo():
    """演示模式：不访问真实硬件，展示 UI。"""
    from PySide6.QtWidgets import QApplication
    from app.core.settings import AppSettings
    from app.engine.models import BatteryReading, DeviceInfo
    from app.engine.scanner import DeviceState
    from app.ui.app import BatteryApp

    # QApplication 必须先于任何 QWidget 创建，否则 Qt 直接 abort
    app_qt = QApplication(sys.argv)
    app_qt.setQuitOnLastWindowClosed(False)
    settings = AppSettings()
    app = BatteryApp(settings)
    demo = [
        ("320F:5088", "VGN S99 2.4G Dongle", "keyboard", 78, "2.4G"),
        ("046D:C547", "Logitech Pro X Superlight", "mouse", 94, "2.4G"),
    ]
    states = []
    for key, name, kind, pct, conn in demo:
        info = DeviceInfo(key=key, vid=int(key[:4], 16), pid=int(key[5:], 16),
                          dongle_name=name, kind=kind)
        st = DeviceState(info)
        st.reading = BatteryReading(percent=pct, status="ok", protocol="演示",
                                    connection=conn)
        states.append(st)
    app._on_states(states)
    app.scanner.stop()
    app.window.show()
    return app_qt.exec()


def run_diag():
    """诊断模式：枚举设备并逐个跑协议探测，结果同时打印和落盘。"""
    from app.engine.scanner import BatteryScanner
    from app.engine.models import friendly_name

    lines: list[str] = []

    def out(text: str = ""):
        lines.append(text)
        print(text)

    out("=" * 70)
    out("2.4G Battery Check 诊断报告")
    out("=" * 70)
    scanner = BatteryScanner()
    devices = scanner.enumerate()
    out(f"\n发现 {len(devices)} 个候选设备：\n")
    for dev in devices:
        out(f"[{dev.key}] {friendly_name(dev)} ({dev.kind})")
        out(f"  产品字符串: {dev.dongle_name}")
        for i in dev.interfaces:
            out(f"    接口 {i.usage_page:04X}:{i.usage:04X} in={i.input_len} "
                f"out={i.output_len} feat={i.feature_len} vendor={i.is_vendor_collection}")
        r = scanner.query_device(dev)
        out(f"  => status={r.status} percent={r.percent} proto={r.protocol} "
            f"detail={r.detail}")
        out()
    out("\n提示：键盘类设备在休眠时会拒绝查询，请先按任意键唤醒后再运行诊断。")

    path = os.path.join(LOG_DIR, "diagnostics.txt")
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        print(f"\n（诊断报告已写入 {path}）")
    except OSError as exc:
        print(f"\n（诊断报告写入失败：{exc}）")


def main():
    parser = argparse.ArgumentParser(description="2.4G 外设电量监控")
    parser.add_argument("--demo", action="store_true", help="演示模式")
    parser.add_argument("--diag", action="store_true", help="诊断模式")
    parser.add_argument("--tray", action="store_true",
                        help="静默启动：只在菜单栏驻留图标，不弹出主窗口（开机自启使用）")
    parser.add_argument("--debug", action="store_true", help="调试日志")
    args = parser.parse_args()
    setup_logging(args.debug)

    if args.diag:
        run_diag()
        return 0
    if args.demo:
        return run_demo()

    from PySide6.QtWidgets import QApplication
    from app.core.settings import AppSettings
    from app.ui.app import BatteryApp

    # 单实例：重复双击会多开菜单栏图标和扫描线程，只允许跑一份
    from app.core import single_instance
    if not single_instance.acquire():
        # 静默启动（开机自启）时不要弹框打扰，直接退出即可
        if not args.tray:
            single_instance.notify_already_running()
        return 0

    app_qt = QApplication(sys.argv)
    app_qt.setQuitOnLastWindowClosed(False)  # 菜单栏常驻
    settings = AppSettings()
    controller = BatteryApp(settings, silent=args.tray)
    controller.run()
    return app_qt.exec()


if __name__ == "__main__":
    sys.exit(main())
