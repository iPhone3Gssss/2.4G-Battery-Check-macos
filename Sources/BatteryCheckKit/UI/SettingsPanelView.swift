import AppKit

/// 翻转坐标系容器（子视图 frame 以左上角为原点）。
class FlippedView: NSView {
    override var isFlipped: Bool { true }
}

/// 主窗口里的设置面板：玻璃底（Regular）+ 左标签 + 分段控件，macOS 系统设置风格。
final class SettingsPanelView: NSView {
    static let height: CGFloat = 302

    private let settings: Settings
    private var theme: Theme
    private let glass: NSGlassEffectView
    private let content = FlippedView()

    let lblTitle = NSTextField(labelWithString: "设置")
    private let lblRefresh = NSTextField(labelWithString: "刷新间隔")
    private let lblAlert = NSTextField(labelWithString: "低电量提醒")
    private let lblHide = NSTextField(labelWithString: "隐藏设备未上报电量")
    private let lblAutostart = NSTextField(labelWithString: "开机自启")
    private let lblTheme = NSTextField(labelWithString: "主题")
    private let lblHint = NSTextField(labelWithString: "菜单栏图标：左键打开电量面板（面板里可回到本界面）；重命名设备：右键设备卡片")

    let segRefresh: SegmentedControl
    let segAlert: SegmentedControl
    let segLow: SegmentedControl
    let segHide: SegmentedControl
    let segAutostart: SegmentedControl
    let segTheme: SegmentedControl
    let btnRefresh: ActionButton
    let btnQuit: ActionButton

    var onRefresh: (() -> Void)?
    var onQuit: (() -> Void)?
    var onSettingsChanged: (() -> Void)?

    private static let padX: CGFloat = 16
    private static let labelWidth: CGFloat = 150
    private static let gridX: CGFloat = padX + labelWidth + 18

    init(settings: Settings, theme: Theme) {
        self.settings = settings
        self.theme = theme
        self.glass = Glass.make(style: .regular, radius: 12, theme: theme)
        self.segRefresh = SegmentedControl(options: REFRESH_OPTIONS, theme: theme)
        self.segAlert = SegmentedControl(options: [("开", true), ("关", false)], theme: theme)
        self.segLow = SegmentedControl(options: LOW_THRESHOLD_OPTIONS.map { ("\($0)%", $0) }, theme: theme)
        self.segHide = SegmentedControl(options: [("开", true), ("关", false)], theme: theme)
        self.segAutostart = SegmentedControl(options: [("开", true), ("关", false)], theme: theme)
        self.segTheme = SegmentedControl(options: THEME_OPTIONS, theme: theme)
        self.btnRefresh = ActionButton(title: "立即刷新", style: .secondary, theme: theme, padding: 14, height: 26)
        self.btnQuit = ActionButton(title: "退出程序", style: .link(theme.battLow), theme: theme,
                                    fontSize: 12, padding: 6, height: 22)
        super.init(frame: NSRect(x: 0, y: 0, width: 480, height: Self.height))
        glass.frame = bounds
        glass.autoresizingMask = [.width, .height]
        addSubview(glass)
        content.frame = glass.bounds
        content.autoresizingMask = [.width, .height]
        glass.contentView = content

        lblTitle.font = uiFont(13, weight: .semibold)
        for label in [lblRefresh, lblAlert, lblHide, lblAutostart, lblTheme] {
            label.font = uiFont(12)
            label.lineBreakMode = .byTruncatingTail
        }
        lblHint.font = uiFont(11)
        lblHint.lineBreakMode = .byTruncatingTail
        for view in [lblTitle, lblRefresh, lblAlert, lblHide, lblAutostart, lblTheme, lblHint,
                     segRefresh, segAlert, segLow, segHide, segAutostart, segTheme,
                     btnRefresh, btnQuit] as [NSView] {
            content.addSubview(view)
        }

        // 初始值
        let refreshValues = REFRESH_OPTIONS.map(\.value)
        let initialRefresh = refreshValues.contains(settings.refreshSeconds) ? settings.refreshSeconds : 60
        segRefresh.setValue(initialRefresh)
        segAlert.setValue(settings.lowBatteryAlert)
        let low = settings.lowBatteryThreshold
        let nearestLow = LOW_THRESHOLD_OPTIONS.min { abs($0 - low) < abs($1 - low) } ?? 20
        segLow.setValue(nearestLow)
        segHide.setValue(settings.hideUnreported)
        let realAutostart = Autostart.isEnabled()
        settings.autostart = realAutostart
        segAutostart.setValue(realAutostart)
        segTheme.setValue(settings.theme)
        applyTheme(theme)
        wire()
        needsLayout = true
    }

    required init?(coder: NSCoder) { nil }

    private func wire() {
        segRefresh.onChange = { [weak self] value in
            guard let self, let seconds = value as? Int else { return }
            self.settings.refreshSeconds = seconds
            self.onSettingsChanged?()
        }
        segAlert.onChange = { [weak self] value in
            guard let self, let on = value as? Bool else { return }
            self.settings.lowBatteryAlert = on
        }
        segLow.onChange = { [weak self] value in
            guard let self, let threshold = value as? Int else { return }
            self.settings.lowBatteryThreshold = threshold
            self.onSettingsChanged?()
        }
        segHide.onChange = { [weak self] value in
            guard let self, let on = value as? Bool else { return }
            self.settings.hideUnreported = on
            self.onSettingsChanged?()
        }
        segAutostart.onChange = { [weak self] value in
            guard let self, let on = value as? Bool else { return }
            if Autostart.setEnabled(on) {
                self.settings.autostart = on
            } else {
                self.segAutostart.setValue(Autostart.isEnabled())
            }
        }
        segTheme.onChange = { [weak self] value in
            guard let self, let name = value as? String else { return }
            self.settings.theme = name
            self.onSettingsChanged?()
        }
        btnRefresh.onClick = { [weak self] in self?.onRefresh?() }
        btnQuit.onClick = { [weak self] in self?.onQuit?() }
    }

    func applyTheme(_ theme: Theme) {
        self.theme = theme
        glass.appearance = Glass.appearance(for: theme)
        lblTitle.textColor = theme.text
        for label in [lblRefresh, lblAlert, lblHide, lblAutostart, lblTheme] { label.textColor = theme.textDim }
        lblHint.textColor = theme.textFaint
        for seg in [segRefresh, segAlert, segLow, segHide, segAutostart, segTheme] { seg.applyTheme(theme) }
        btnRefresh.applyTheme(theme)
        btnQuit.applyTheme(theme)
        needsLayout = true
    }

    /// 立即刷新按钮在「刷新中」时禁用并换文案；结果到达后恢复。
    func setRefreshing(_ refreshing: Bool) {
        btnRefresh.isEnabled = !refreshing
        btnRefresh.title = refreshing ? "刷新中…" : "立即刷新"
    }

    override func setFrameSize(_ newSize: NSSize) {
        super.setFrameSize(newSize)
        needsLayout = true
    }

    override func layout() {
        super.layout()
        glass.frame = bounds
        content.frame = glass.bounds
        let W = bounds.width
        let rowH: CGFloat = 28
        let rowGap: CGFloat = 14
        var y: CGFloat = 12
        lblTitle.frame = CGRect(x: Self.padX, y: y, width: 120, height: 16)
        y += 16 + 10

        func placeLabel(_ label: NSTextField, _ rowY: CGFloat) {
            label.frame = CGRect(x: Self.padX, y: rowY + (rowH - 16) / 2, width: Self.labelWidth, height: 16)
        }
        // 刷新间隔 + 立即刷新
        placeLabel(lblRefresh, y)
        let refreshSize = segRefresh.preferredSize
        segRefresh.frame = CGRect(x: Self.gridX, y: y, width: refreshSize.width, height: refreshSize.height)
        let btnSize = btnRefresh.intrinsicContentSize
        btnRefresh.frame = CGRect(x: segRefresh.frame.maxX + 16, y: y + 1,
                                  width: btnSize.width, height: btnSize.height)
        y += rowH + rowGap

        // 低电量提醒：开/关 + 阈值
        placeLabel(lblAlert, y)
        let alertSize = segAlert.preferredSize
        segAlert.frame = CGRect(x: Self.gridX, y: y, width: alertSize.width, height: alertSize.height)
        let lowSize = segLow.preferredSize
        segLow.frame = CGRect(x: segAlert.frame.maxX + 14, y: y, width: lowSize.width, height: lowSize.height)
        y += rowH + rowGap

        // 隐藏设备未上报电量
        placeLabel(lblHide, y)
        let hideSize = segHide.preferredSize
        segHide.frame = CGRect(x: Self.gridX, y: y, width: hideSize.width, height: hideSize.height)
        y += rowH + rowGap

        // 开机自启
        placeLabel(lblAutostart, y)
        let autoSize = segAutostart.preferredSize
        segAutostart.frame = CGRect(x: Self.gridX, y: y, width: autoSize.width, height: autoSize.height)
        y += rowH + rowGap

        // 主题
        placeLabel(lblTheme, y)
        let themeSize = segTheme.preferredSize
        segTheme.frame = CGRect(x: Self.gridX, y: y, width: themeSize.width, height: themeSize.height)
        y += rowH + 12

        lblHint.frame = CGRect(x: Self.padX, y: y, width: W - Self.padX * 2, height: 14)
        y += 14 + 8
        let quitSize = btnQuit.intrinsicContentSize
        btnQuit.frame = CGRect(x: W - Self.padX - quitSize.width, y: y, width: quitSize.width, height: quitSize.height)
    }
}
