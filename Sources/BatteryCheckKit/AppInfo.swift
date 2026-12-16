import Foundation

/// 全应用共享的常量与路径。版本号只在这里出现一次：
/// 界面右下角读它，`scripts/build_app.sh` 生成 Info.plist 时也读它。
public enum AppInfo {
    public static let version = "1.0.18"
    public static let title = "外设电量监控"
    public static let bundleID = "com.vgn.2gbatterychk"

    public static var logDir: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/2.4GBatteryCheck", isDirectory: true)
    }

    public static var supportDir: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/2.4GBatteryCheck", isDirectory: true)
    }
}
