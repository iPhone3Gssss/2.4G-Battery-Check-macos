import Foundation

/// 开机自启：~/Library/LaunchAgents 下的 launchd 代理（macOS 原生机制）。
/// plist 里的参数必须与当前可执行文件路径一致；路径变了视为未启用并自愈。
public enum Autostart {
    public static var plistURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/\(AppInfo.bundleID).plist")
    }

    private static func programArguments() -> [String] {
        let exe = Bundle.main.executablePath ?? CommandLine.arguments[0]
        return [exe, "--tray"]
    }

    private static func read() -> [String: Any]? {
        guard let data = try? Data(contentsOf: plistURL) else { return nil }
        return (try? PropertyListSerialization.propertyList(from: data, format: nil)) as? [String: Any]
    }

    /// launchctl 在 macOS 上位于 /bin/launchctl（老版本在 /usr/bin），按存在者取用。
    private static func launchctlURL() -> (url: URL, leading: [String]) {
        for path in ["/bin/launchctl", "/usr/bin/launchctl"]
        where FileManager.default.isExecutableFile(atPath: path) {
            return (URL(fileURLWithPath: path), [])
        }
        return (URL(fileURLWithPath: "/usr/bin/env"), ["launchctl"])
    }

    @discardableResult
    private static func launchctl(_ arguments: String...) -> Bool {
        let process = Process()
        let tool = launchctlURL()
        process.executableURL = tool.url
        process.arguments = tool.leading + arguments
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        do {
            try process.run()
            process.waitUntilExit()
            return process.terminationStatus == 0
        } catch {
            logWarning("launchctl \(arguments.joined(separator: " ")) 失败: \(error)")
            return false
        }
    }

    /// plist 存在且参数与当前可执行文件一致。
    public static func isEnabled() -> Bool {
        guard let data = read(), let args = data["ProgramArguments"] as? [String] else { return false }
        return args == programArguments()
    }

    @discardableResult
    public static func setEnabled(_ enabled: Bool) -> Bool {
        let domain = "gui/\(getuid())"
        _ = launchctl("bootout", domain, plistURL.path)
        let fm = FileManager.default
        if !enabled {
            do {
                if fm.fileExists(atPath: plistURL.path) {
                    try fm.removeItem(at: plistURL)
                }
                return true
            } catch {
                logWarning("删除 LaunchAgent 失败: \(error)")
                return false
            }
        }
        let logs = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs", isDirectory: true)
        let payload: [String: Any] = [
            "Label": AppInfo.bundleID,
            "ProgramArguments": programArguments(),
            "RunAtLoad": true,
            "KeepAlive": false,
            "ProcessType": "Interactive",
            "StandardOutPath": logs.appendingPathComponent("2.4GBatteryCheck.out.log").path,
            "StandardErrorPath": logs.appendingPathComponent("2.4GBatteryCheck.err.log").path,
        ]
        do {
            try fm.createDirectory(at: plistURL.deletingLastPathComponent(), withIntermediateDirectories: true)
            try fm.createDirectory(at: logs, withIntermediateDirectories: true)
            let data = try PropertyListSerialization.data(fromPropertyList: payload, format: .xml, options: 0)
            try data.write(to: plistURL, options: .atomic)
        } catch {
            logWarning("写入 LaunchAgent 失败: \(error)")
            return false
        }
        return launchctl("bootstrap", domain, plistURL.path)
    }

    /// plist 存在但指向旧路径/旧参数时改写并重新装载。
    @discardableResult
    public static func syncPath() -> Bool {
        guard let data = read(), let args = data["ProgramArguments"] as? [String] else { return false }
        if args == programArguments() { return false }
        return setEnabled(true)
    }
}
