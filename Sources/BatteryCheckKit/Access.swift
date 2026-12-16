import AppKit

/// 「输入监控」授权的用户侧操作：打开系统设置、重启应用。
///
/// 勾选与代码签名绑定：重新构建后旧勾选不再生效；勾选后运行中的进程也不一定
/// 立刻可用，所以授权到位且仍读不到设备时由应用自动重启一次。
public enum Access {
    private static let privacyURL = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent")!

    @discardableResult
    public static func openPrivacyPane() -> Bool {
        NSWorkspace.shared.open(privacyURL)
    }

    /// 当前 .app 的路径（未打包运行返回 nil）。
    public static func bundlePath() -> String? {
        let url = Bundle.main.bundleURL
        return url.pathExtension == "app" ? url.path : nil
    }

    @discardableResult
    public static func relaunch() -> Bool {
        guard let app = bundlePath() else {
            logInfo("非打包运行，跳过自动重启")
            return false
        }
        let quoted = "'" + app.replacingOccurrences(of: "'", with: "'\\''") + "'"
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/sh")
        process.arguments = ["-c", "sleep 1; /usr/bin/open -n \(quoted)"]
        do {
            try process.run()
        } catch {
            logWarning("重启应用失败: \(error)")
            return false
        }
        logInfo("已安排重启：\(app)")
        return true
    }
}
