import Foundation

public let REFRESH_OPTIONS: [(label: String, value: Int)] = [
    ("15 秒", 15),
    ("30 秒", 30),
    ("1 分钟", 60),
    ("5 分钟", 300),
]

public let LOW_THRESHOLD_OPTIONS = [10, 20, 30]

public let THEME_OPTIONS: [(label: String, value: String)] = [
    ("白天", ThemeName.light),
    ("夜间", ThemeName.dark),
    ("跟随系统", ThemeName.auto),
]

/// 设置持久化（UserDefaults，键名与原版保持一致）。
public final class Settings {
    private let defaults: UserDefaults

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        defaults.register(defaults: [
            "refresh_seconds": 60,
            "theme": ThemeName.light,
            "autostart": false,
            "low_battery_alert": true,
            "low_battery_threshold": 20,
            "hide_unreported": false,
        ])
    }

    public var refreshSeconds: Int {
        get { defaults.integer(forKey: "refresh_seconds") }
        set { defaults.set(newValue, forKey: "refresh_seconds") }
    }

    public var theme: String {
        get { defaults.string(forKey: "theme") ?? ThemeName.light }
        set { defaults.set(newValue, forKey: "theme") }
    }

    public var autostart: Bool {
        get { defaults.bool(forKey: "autostart") }
        set { defaults.set(newValue, forKey: "autostart") }
    }

    public var lowBatteryAlert: Bool {
        get { defaults.bool(forKey: "low_battery_alert") }
        set { defaults.set(newValue, forKey: "low_battery_alert") }
    }

    public var lowBatteryThreshold: Int {
        get { max(1, min(99, defaults.integer(forKey: "low_battery_threshold"))) }
        set { defaults.set(newValue, forKey: "low_battery_threshold") }
    }

    public var customNames: [String: String] {
        get { defaults.dictionary(forKey: "custom_names") as? [String: String] ?? [:] }
        set { defaults.set(newValue, forKey: "custom_names") }
    }

    /// 隐藏「设备未上报电量」（.noApi）的设备：不显示在面板、悬停提示与统计里。
    public var hideUnreported: Bool {
        get { defaults.bool(forKey: "hide_unreported") }
        set { defaults.set(newValue, forKey: "hide_unreported") }
    }

    /// 空串表示恢复默认名称（从表里删掉这一项）。
    public func setCustomName(_ key: String, _ name: String) {
        var names = customNames
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty {
            names.removeValue(forKey: key)
        } else {
            names[key] = trimmed
        }
        customNames = names
    }
}
