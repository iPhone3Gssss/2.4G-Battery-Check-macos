import AppKit
import Darwin

/// 单实例保护：`~/Library/Application Support/2.4GBatteryCheck/instance.lock` 上的 flock。
/// 锁句柄在进程生命周期内保持打开，进程退出时由系统释放。
public final class SingleInstance {
    private var fd: Int32 = -1

    public init() {}

    deinit {
        if fd >= 0 { close(fd) }
    }

    /// 返回 true 表示首次启动；false 表示已有实例在运行。
    /// `name` 仅供测试注入独立锁名，避免干扰正在运行的真实实例。
    public func acquire(name: String = "instance") -> Bool {
        let fm = FileManager.default
        do {
            try fm.createDirectory(at: AppInfo.supportDir, withIntermediateDirectories: true)
        } catch {
            logWarning("单实例锁目录不可用（\(error)），继续启动")
            return true
        }
        let path = AppInfo.supportDir.appendingPathComponent("\(name).lock").path
        let descriptor = open(path, O_CREAT | O_RDWR, 0o644)
        guard descriptor >= 0 else {
            logWarning("单实例锁不可用（errno=\(errno)），继续启动")
            return true
        }
        if flock(descriptor, LOCK_EX | LOCK_NB) != 0 {
            close(descriptor)
            return false
        }
        fd = descriptor
        return true
    }

    /// 用系统原生对话框提示用户程序已在菜单栏运行。
    public func notifyAlreadyRunning() {
        let alert = NSAlert()
        alert.messageText = "外设电量监控已在运行"
        alert.informativeText = "请在屏幕右上角的菜单栏查看图标。"
        alert.addButton(withTitle: "好")
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
    }
}
