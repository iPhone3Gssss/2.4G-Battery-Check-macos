import AppKit

public enum ThemeName {
    public static let light = "light"
    public static let dark = "dark"
    public static let auto = "auto"
}

/// 读 GlobalDomain 的 AppleInterfaceStyle 判断系统深浅色（与 Python 版同一数据源）。
public func systemIsDark() -> Bool {
    let value = CFPreferencesCopyAppValue("AppleInterfaceStyle" as CFString, "NSGlobalDomain" as CFString)
    return (value as? String) == "Dark"
}

public func resolveTheme(_ setting: String) -> String {
    if setting == ThemeName.auto {
        return systemIsDark() ? ThemeName.dark : ThemeName.light
    }
    return setting == ThemeName.dark ? ThemeName.dark : ThemeName.light
}

extension NSColor {
    /// 0xRRGGBB + 可选 alpha。
    static func hex(_ rgb: UInt32, alpha: CGFloat = 1.0) -> NSColor {
        NSColor(srgbRed: CGFloat((rgb >> 16) & 0xFF) / 255.0,
                green: CGFloat((rgb >> 8) & 0xFF) / 255.0,
                blue: CGFloat(rgb & 0xFF) / 255.0,
                alpha: alpha)
    }
}

/// 一套完整的界面颜色（浅色 / 深色）。
///
/// 主窗口沿用不改色相的策略：原生标题栏 + 实色底，卡片与设置面板用
/// `NSGlassEffectView`（Regular）做出 macOS 26 的玻璃层次；菜单栏面板与
/// 低电量通知同样用 `.regular` 磨砂玻璃再叠主题染色，保证任何壁纸下文字可读。
public struct Theme {
    public let name: String
    public var lowThreshold: Int = 20

    public let windowBg: NSColor
    public let cardBg: NSColor
    public let cardBorder: NSColor
    public let text: NSColor
    public let textDim: NSColor
    public let textFaint: NSColor
    public let btnHover: NSColor
    public let btnText: NSColor
    public let segTrack: NSColor
    public let segThumb: NSColor
    public let segThumbText: NSColor
    public let divider: NSColor
    public let glassTintTop: NSColor
    public let glassTintBottom: NSColor
    public let glassEdgeTop: NSColor
    public let glassEdgeSoft: NSColor
    public let glassEdgeBottom: NSColor
    public let glassBtnBg: NSColor
    public let glassBtnHover: NSColor
    public let glassBtnPress: NSColor
    public let glassBtnBorder: NSColor
    public let glassText: NSColor
    public let glassTextDim: NSColor
    public let glassTextFaint: NSColor
    public let accent: NSColor
    public let accentTop: NSColor
    public let accentBottom: NSColor
    public let battOk: NSColor
    public let battWarn: NSColor
    public let battLow: NSColor
    public let battUnknown: NSColor
    public let chargeOn: NSColor
    public let link: NSColor

    public init(name: String) {
        self.name = name == ThemeName.dark ? ThemeName.dark : ThemeName.light
        if self.name == ThemeName.dark {
            windowBg = .hex(0x1E1E1E)
            cardBg = .hex(0x2C2C2E)
            cardBorder = .hex(0x3A3A3C)
            text = .hex(0xF5F5F7)
            textDim = .hex(0xA1A1A6)
            textFaint = .hex(0x7C7C80)
            btnHover = .hex(0x48484A)
            btnText = .hex(0xF5F5F7)
            segTrack = .hex(0x3A3A3C)
            segThumb = .hex(0x636366)
            segThumbText = .hex(0xFFFFFF)
            divider = .hex(0x3A3A3C)
            glassTintTop = NSColor(srgbRed: 46 / 255, green: 46 / 255, blue: 50 / 255, alpha: 158 / 255)
            glassTintBottom = NSColor(srgbRed: 28 / 255, green: 28 / 255, blue: 32 / 255, alpha: 140 / 255)
            glassEdgeTop = NSColor(white: 1, alpha: 82 / 255)
            glassEdgeSoft = NSColor(white: 1, alpha: 30 / 255)
            glassEdgeBottom = NSColor(white: 1, alpha: 16 / 255)
            glassBtnBg = NSColor(white: 1, alpha: 30 / 255)
            glassBtnHover = NSColor(white: 1, alpha: 52 / 255)
            glassBtnPress = NSColor(white: 1, alpha: 72 / 255)
            glassBtnBorder = NSColor(white: 1, alpha: 40 / 255)
            glassText = .hex(0xFFFFFF)
            glassTextDim = .hex(0xDCDCE2)
            glassTextFaint = .hex(0xB4B4BC)
            accent = .hex(0x0A84FF)
            accentTop = .hex(0x2E9BFF)
            accentBottom = .hex(0x0060DF)
            // 电量语义色在深色玻璃上保持明亮，保证小字号也可读
            battOk = .hex(0x32D74B)
            battUnknown = .hex(0x8E8E93)
            battWarn = .hex(0xFF9F0A)
            battLow = .hex(0xFF453A)
            chargeOn = .hex(0x32D74B)
            link = .hex(0x0A84FF)
        } else {
            windowBg = .hex(0xECECEC)
            cardBg = .hex(0xFFFFFF)
            cardBorder = .hex(0xD9D9DC)
            text = .hex(0x1D1D1F)
            textDim = .hex(0x55555A)
            textFaint = .hex(0x6E6E73)
            btnHover = .hex(0xF4F4F6)
            btnText = .hex(0x1D1D1F)
            segTrack = .hex(0xE3E3E5)
            segThumb = .hex(0xFFFFFF)
            segThumbText = .hex(0x1D1D1F)
            divider = .hex(0xE5E5E7)
            // 浅色面板需要足够实的白底：太透时桌面颜色会透上来，深色字和电量数字就糊在一起
            glassTintTop = NSColor(srgbRed: 1, green: 1, blue: 1, alpha: 196 / 255)
            glassTintBottom = NSColor(srgbRed: 248 / 255, green: 249 / 255, blue: 252 / 255, alpha: 178 / 255)
            glassEdgeTop = NSColor(white: 1, alpha: 235 / 255)
            glassEdgeSoft = NSColor(white: 1, alpha: 110 / 255)
            glassEdgeBottom = NSColor(white: 0, alpha: 30 / 255)
            glassBtnBg = NSColor(white: 1, alpha: 120 / 255)
            glassBtnHover = NSColor(white: 1, alpha: 185 / 255)
            glassBtnPress = NSColor(white: 0, alpha: 22 / 255)
            glassBtnBorder = NSColor(white: 0, alpha: 28 / 255)
            glassText = .hex(0x1D1D1F)
            glassTextDim = .hex(0x444449)
            glassTextFaint = .hex(0x626267)
            accent = .hex(0x007AFF)
            accentTop = .hex(0x0A84FF)
            accentBottom = .hex(0x0062CC)
            // 浅色底上系统亮色（#34C759 / #FF9F0A / #FF3B30）对比度不足，
            // 换成同色相深一档的高对比版本，电量数字 13pt 小字才看得清
            battOk = .hex(0x1B7A34)
            battUnknown = .hex(0x636366)
            battWarn = .hex(0xC93400)
            battLow = .hex(0xD70015)
            chargeOn = .hex(0x1B7A34)
            link = .hex(0x007AFF)
        }
    }

    public func batteryColor(percent: Int?, status: DeviceStatus) -> NSColor {
        guard status == .ok, let percent else { return battUnknown }
        if percent >= 50 { return battOk }
        if percent >= lowThreshold { return battWarn }
        return battLow
    }
}
