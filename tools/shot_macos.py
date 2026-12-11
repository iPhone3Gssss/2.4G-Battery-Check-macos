"""macOS 实机验证：用真实扫描结果渲染界面，并抓「真屏幕」截图。

不 mock 任何数据 —— 截图里看到的就是 2.4G 接收器当前的真实读数。
截图走 screencapture 抓窗口矩形（含系统标题栏/交通灯按钮），所以能看到
窗口服务器真正画出来的样子，而不是 QWidget.grab() 的内容区。
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QTimer                       # noqa: E402
from PySide6.QtWidgets import QApplication              # noqa: E402

from app.core.settings import AppSettings               # noqa: E402
from app.engine.models import friendly_name             # noqa: E402
from app.core.macos import (activate_window,            # noqa: E402
                            set_window_level,
                            NS_WINDOW_LEVEL_FLOATING,
                            NS_WINDOW_LEVEL_NORMAL)
from app.ui.app import BatteryApp                       # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")


def float_up(window):
    """把窗口抬到浮动层级，保证 screencapture 抓到的是它本身而不是别的窗口。"""
    set_window_level(int(window.winId()), NS_WINDOW_LEVEL_FLOATING)


def float_down(window):
    set_window_level(int(window.winId()), NS_WINDOW_LEVEL_NORMAL)


def capture_rect(x, y, w, h, name: str) -> bool:
    path = os.path.join(OUT, name)
    r = subprocess.run(["screencapture", "-x", "-o", "-t", "png",
                        "-R", f"{int(x)},{int(y)},{int(w)},{int(h)}", path],
                       capture_output=True)
    if r.returncode != 0:
        print("screencapture 失败:", r.stderr.decode()[:200])
        return False
    return os.path.exists(path)


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    qt = QApplication(sys.argv)
    qt.setQuitOnLastWindowClosed(False)
    app = BatteryApp(AppSettings())
    app.run()

    def dump(tag: str):
        print(f"--- {tag}: {len(app._last_states)} 个设备")
        for s in app._last_states:
            r = s.reading
            print(f"  {s.key} | {friendly_name(s.info)} | {s.info.kind} | "
                  f"status={r.status if r else None} pct={r.percent if r else None} "
                  f"chg={r.charging if r else None} proto={getattr(r, 'protocol', '')!r} "
                  f"detail={getattr(r, 'detail', '')!r}")

    def has_percent() -> bool:
        return any(s.reading and s.reading.percent is not None
                   for s in app._last_states)

    waited = {"ms": 0}

    def wait_ready():
        """等 2.4G 鼠标醒过来再抓图（静置几秒它就休眠，写进去不回包）。"""
        waited["ms"] += 1000
        if has_percent() or waited["ms"] >= 90000:
            print(f"等待 {waited['ms']} ms，拿到电量={has_percent()}")
            if not has_percent():
                print("注意：设备仍在休眠，截图里会显示「休眠」——动一下鼠标再跑一次")
            shot_light()
            return
        if waited["ms"] % 10000 == 0:
            print("等待设备唤醒……动一下鼠标")
        app.scanner.refresh_now()
        QTimer.singleShot(1000, wait_ready)

    def win_rect():
        g = app.window.frameGeometry()      # 含系统标题栏
        return g.x(), g.y(), g.width(), g.height()

    def shot_light():
        float_up(app.window)
        app.window.raise_()
        app.window.activateWindow()
        activate_window(int(app.window.winId()))
        QTimer.singleShot(400, capture_light)

    def capture_light():
        capture_rect(*win_rect(), "main_light.png")
        shot_menubar()
        app.apply_theme("dark")
        QTimer.singleShot(600, shot_dark)

    def shot_menubar():
        """抓状态栏图标所在的一小段菜单栏，确认图标在顶部菜单栏里。"""
        g = app.tray.geometry()
        x = max(0, g.x() - 30) if g.width() else 950
        capture_rect(x, 0, max(200, 200), 26, "menubar.png")

    def shot_dark():
        activate_window(int(app.window.winId()))
        QTimer.singleShot(400, finish_dark)

    def finish_dark():
        capture_rect(*win_rect(), "main_dark.png")
        app.popup.set_states(app._last_states)
        # 与生产路径一致：贴着菜单栏图标往下展开
        geo = app.tray.geometry()
        app.popup.anchor_rect = geo if geo.width() else None
        app.popup.show_panel()
        QTimer.singleShot(500, shot_popup)

    def shot_popup():
        app.popup.grab().save(os.path.join(OUT, "popup_dark.png"))
        from app.ui.toast import Toast
        cands = [(s, s.reading.percent if (s.reading and s.reading.percent is not None)
                  else s.last_percent) for s in app._last_states]
        cands = [(s, p) for s, p in cands if p is not None]
        if not cands:
            finish()
            return
        lowest, pct = min(cands, key=lambda x: x[1])
        toast = Toast(app.window.theme, "电量偏低",
                      f"{friendly_name(lowest.info)} 仅剩 {pct}%，建议充电")
        toast.show()
        QTimer.singleShot(500, lambda: shot_toast(toast))

    def shot_toast(toast):
        # 通知在右上角：连屏幕右上角一起截，确认位置对
        float_up(toast)
        QTimer.singleShot(300, lambda: capture_toast(toast))

    def capture_toast(toast):
        g = toast.geometry()
        capture_rect(g.x() - 10, 0, g.width() + 20, g.y() + g.height() + 10,
                     "toast_dark.png")
        finish()

    def finish():
        float_down(app.window)
        dump("最终")
        print("SHOTS SAVED ->", OUT)
        qt.quit()

    QTimer.singleShot(3000, wait_ready)
    return qt.exec()


if __name__ == "__main__":
    sys.exit(main())
