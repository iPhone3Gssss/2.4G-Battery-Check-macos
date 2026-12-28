import AppKit

/// 主窗口：原生标题栏 + 不透明内容区；卡片与设置面板用 Liquid Glass（Regular）。
final class MainWindowController: NSObject, NSWindowDelegate {
    let window: NSWindow
    let root: MainContentView

    var onRefresh: (() -> Void)?
    var onQuit: (() -> Void)?
    var onSettingsChanged: (() -> Void)?
    var onAccess: (() -> Void)?
    var onRename: ((String, String) -> Void)?

    init(settings: Settings, themeName: String) {
        var theme = Theme(name: themeName)
        theme.lowThreshold = settings.lowBatteryThreshold
        self.root = MainContentView(settings: settings, theme: theme)
        self.window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 660, height: 600),
                               styleMask: [.titled, .closable, .miniaturizable, .resizable],
                               backing: .buffered, defer: false)
        super.init()
        window.title = AppInfo.title
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 560, height: 420)
        window.backgroundColor = theme.windowBg
        window.appearance = Glass.appearance(for: theme)
        window.contentView = root
        window.delegate = self
        window.center()
        wire()
    }

    private func wire() {
        root.settingsPanel.onRefresh = { [weak self] in self?.onRefresh?() }
        root.settingsPanel.onQuit = { [weak self] in self?.onQuit?() }
        root.settingsPanel.onSettingsChanged = { [weak self] in self?.onSettingsChanged?() }
        root.onAccess = { [weak self] in self?.onAccess?() }
        root.onCopy = { [weak self] key in self?.root.copyInfo(for: key) }
        root.onRename = { [weak self] key, name in self?.onRename?(key, name) }
    }

    func showWindow() {
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func hideWindow() {
        window.orderOut(nil)
    }

    func updateDevices(_ states: [DeviceState]) {
        root.updateDevices(states)
    }

    func showRefreshing() {
        root.showRefreshing()
    }

    func applyTheme(_ themeName: String, lowThreshold: Int) {
        var theme = Theme(name: themeName)
        theme.lowThreshold = lowThreshold
        window.backgroundColor = theme.windowBg
        window.appearance = Glass.appearance(for: theme)
        root.applyTheme(theme)
    }

    func windowDidResize(_ notification: Notification) {
        root.windowDidResize()
    }
}

/// 主窗口内容：摘要 + 可滚动卡片网格 + 设置面板 + 底部状态栏。
final class MainContentView: FlippedView {
    let settings: Settings
    private(set) var theme: Theme
    private(set) var allStates: [DeviceState] = []
    private(set) var shownStates: [DeviceState] = []

    let subtitle = NSTextField(labelWithString: "正在扫描设备…")
    let footer = NSTextField(labelWithString: "等待扫描…")
    let versionLabel = NSTextField(labelWithString: "v\(AppInfo.version)")
    let accessButton: ActionButton
    let settingsPanel: SettingsPanelView
    let scrollView = NSScrollView()
    let canvas = FlippedView()

    var onAccess: (() -> Void)?
    var onCopy: ((String) -> Void)?
    var onRename: ((String, String) -> Void)?

    private var cards: [String: DeviceCardView] = [:]
    private var cardOrder: [String] = []
    private var lastUpdate = Date()
    private var userResized = false
    private(set) var autoResizing = false
    private static let cardGap: CGFloat = 12
    private static let sideMargin: CGFloat = 20

    init(settings: Settings, theme: Theme) {
        self.settings = settings
        self.theme = theme
        self.settingsPanel = SettingsPanelView(settings: settings, theme: theme)
        self.accessButton = ActionButton(title: "去授权", style: .link(theme.link), theme: theme,
                                         fontSize: 11, padding: 2, height: 16, alignment: .right)
        super.init(frame: NSRect(x: 0, y: 0, width: 660, height: 600))
        subtitle.font = uiFont(12)
        subtitle.lineBreakMode = .byTruncatingTail
        footer.font = uiFont(11)
        footer.lineBreakMode = .byTruncatingTail
        versionLabel.font = uiFont(11)
        accessButton.isHidden = true
        accessButton.onClick = { [weak self] in self?.onAccess?() }

        scrollView.drawsBackground = false
        scrollView.hasVerticalScroller = true
        scrollView.hasHorizontalScroller = false
        scrollView.autohidesScrollers = true
        scrollView.scrollerStyle = .overlay
        scrollView.borderType = .noBorder
        scrollView.documentView = canvas
        scrollView.isHidden = true

        for view in [subtitle, scrollView, settingsPanel, footer, accessButton, versionLabel] as [NSView] {
            addSubview(view)
        }
        applyLabelColors()
        needsLayout = true
    }

    required init?(coder: NSCoder) { nil }

    // MARK: - 外观

    private func applyLabelColors() {
        subtitle.textColor = theme.textDim
        footer.textColor = theme.textFaint
        versionLabel.textColor = theme.textFaint
    }

    func applyTheme(_ theme: Theme) {
        self.theme = theme
        applyLabelColors()
        accessButton.applyTheme(theme)
        settingsPanel.applyTheme(theme)
        for card in cards.values { card.applyTheme(theme) }
        needsDisplay = true
        if !allStates.isEmpty { updateDevices(allStates) }
    }

    // MARK: - 数据

    func showRefreshing() {
        settingsPanel.setRefreshing(true)
        footer.stringValue = "正在刷新…"
    }

    private static func displayName(_ state: DeviceState) -> String {
        state.displayName ?? friendlyName(state.info)
    }

    private static func hasReading(_ state: DeviceState) -> Bool {
        state.reading?.percent != nil
    }

    func updateDevices(_ states: [DeviceState]) {
        let all = states
        let shown = states.filter { Self.hasReading($0) }
        allStates = all
        shownStates = shown
        lastUpdate = Date()
        settingsPanel.setRefreshing(false)

        // 增删卡片（保留既有顺序）
        let shownKeys = shown.map(\.key)
        let shownSet = Set(shownKeys)
        for key in cardOrder where !shownSet.contains(key) {
            cards.removeValue(forKey: key)?.removeFromSuperview()
        }
        cardOrder.removeAll { !shownSet.contains($0) }
        for key in shownKeys where cards[key] == nil {
            let card = DeviceCardView(theme: theme)
            card.onClick = { [weak self] in self?.onCopy?(key) }
            card.onRename = { [weak self] name in self?.onRename?(key, name) }
            cards[key] = card
            cardOrder.append(key)
            canvas.addSubview(card)
        }

        for state in shown {
            guard let card = cards[state.key], let reading = state.reading else { continue }
            let conn = reading.connection.isEmpty ? "2.4G" : reading.connection
            let infoName = state.info.dongleName.isEmpty ? friendlyName(state.info) : state.info.dongleName
            card.setData(CardData(name: Self.displayName(state), sub: "\(state.info.key) · \(infoName)",
                                  conn: conn, percent: reading.percent, status: reading.status,
                                  kind: state.info.kind, charging: reading.charging))
        }

        // 摘要
        let names = shown.map(Self.displayName)
        if !names.isEmpty {
            var text = names.prefix(3).joined(separator: " + ")
            if names.count > 3 { text += " 等 \(names.count) 个" }
            subtitle.stringValue = text
        } else if !all.isEmpty {
            subtitle.stringValue = "\(all.count) 个设备暂无可读电量数据"
        } else {
            subtitle.stringValue = "未检测到 2.4G / 蓝牙设备"
        }

        // 底部状态：授权与「有没有设备」按全部设备统计，其余按有读数的设备统计
        let ok = shown.filter { $0.reading?.ok == true }.count
        let sleeping = shown.filter { $0.reading?.status == .sleeping }.count
        let noAccess = all.filter { $0.reading?.status == .noAccess }.count
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "HH:mm:ss"
        let t = formatter.string(from: lastUpdate)
        accessButton.isHidden = noAccess == 0
        if noAccess > 0 {
            footer.stringValue = "未获得「输入监控」授权（设置里找不到本应用时点「+」添加）· 更新于 \(t)"
        } else if shown.isEmpty && !all.isEmpty {
            footer.stringValue = "\(all.count) 个设备暂无可读电量（固件未上报或休眠中）· 更新于 \(t)"
        } else if sleeping > 0 {
            footer.stringValue = "更新于 \(t) · \(ok) 个在线，\(sleeping) 个休眠（用一下设备即可唤醒）"
        } else if all.isEmpty {
            footer.stringValue = "未检测到 2.4G / 蓝牙设备 · 更新于 \(t)"
        } else {
            footer.stringValue = "更新于 \(t) · 成功读取 \(ok)/\(all.count) 个设备"
        }

        scrollView.isHidden = cards.isEmpty
        relayoutCards()
        autoHeight()
    }

    // MARK: - 布局

    private func columns(for width: CGFloat) -> Int {
        let usable = width > 0 ? width : max(1, bounds.width - 40)
        let count = Int((usable + Self.cardGap) / (DeviceCardView.width + Self.cardGap))
        return max(1, min(4, count))
    }

    private var cardsRect: CGRect {
        let W = bounds.width, H = bounds.height
        let footerY = H - 14 - 16
        let panelY = footerY - 12 - SettingsPanelView.height
        let top: CGFloat = 16 + 16 + 12
        let bottom: CGFloat = panelY - 12
        return CGRect(x: Self.sideMargin, y: top, width: W - Self.sideMargin * 2, height: max(0, bottom - top))
    }

    private func relayoutCards() {
        guard !cards.isEmpty else { return }
        let rect = cardsRect
        scrollView.frame = rect
        let usable = rect.width
        // 只有一张卡时按 1 列居中；多张时按可用列数从左到右排
        let cols = max(1, min(columns(for: usable), cardOrder.count))
        let totalW = CGFloat(cols) * DeviceCardView.width + CGFloat(cols - 1) * Self.cardGap
        let left = max(0, floor((usable - totalW) / 2))
        let rows = (cardOrder.count + cols - 1) / cols
        let contentH = CGFloat(rows) * DeviceCardView.height + CGFloat(max(0, rows - 1)) * Self.cardGap
        canvas.frame = CGRect(x: 0, y: 0, width: usable, height: max(contentH, scrollView.contentSize.height))
        for (index, key) in cardOrder.enumerated() {
            guard let card = cards[key] else { continue }
            let row = index / cols, col = index % cols
            card.frame = CGRect(x: left + CGFloat(col) * (DeviceCardView.width + Self.cardGap),
                                y: CGFloat(row) * (DeviceCardView.height + Self.cardGap),
                                width: DeviceCardView.width, height: DeviceCardView.height)
        }
    }

    /// 按内容自适应窗口高度（用户手动缩放过则不打扰；卡片区超出屏幕时自己滚动）。
    func autoHeight() {
        guard let window else { return }
        if userResized || window.isZoomed { return }
        let hasCards = !cards.isEmpty
        let cols = columns(for: bounds.width - Self.sideMargin * 2)
        let rows = hasCards ? (cardOrder.count + cols - 1) / cols : 0
        let cardsH = hasCards ? CGFloat(rows) * DeviceCardView.height + CGFloat(max(0, rows - 1)) * Self.cardGap : 0
        let fixed: CGFloat = 16 + 16 + 12 + SettingsPanelView.height + 12 + 16 + 14
        let needed = fixed + (hasCards ? cardsH + 12 : 12)
        let titlebar = window.frame.height - window.contentLayoutRect.height
        let maxFrame = (window.screen ?? NSScreen.main)?.visibleFrame.height ?? 900
        let contentH = min(needed, maxFrame - 16 - titlebar)
        let current = window.contentLayoutRect.size
        guard abs(current.height - contentH) > 4 || abs(current.width - bounds.width) > 1 else { return }
        let newFrame = window.frameRect(forContentRect: NSRect(x: 0, y: 0, width: current.width, height: contentH))
        let origin = NSPoint(x: window.frame.minX, y: window.frame.maxY - newFrame.height)
        autoResizing = true
        window.setFrame(NSRect(origin: origin, size: newFrame.size), display: true)
        autoResizing = false
    }

    /// 窗口可见后的尺寸变化、且不是自动调高触发的 = 用户手动缩放。
    func windowDidResize() {
        if window?.isVisible == true && !autoResizing { userResized = true }
        needsLayout = true
    }

    override func setFrameSize(_ newSize: NSSize) {
        super.setFrameSize(newSize)
        needsLayout = true
    }

    override func layout() {
        super.layout()
        let W = bounds.width, H = bounds.height
        let footerY = H - 14 - 16
        let panelY = footerY - 12 - SettingsPanelView.height
        let cardArea = cardsRect

        subtitle.frame = CGRect(x: Self.sideMargin, y: 16, width: W - Self.sideMargin * 2, height: 16)
        settingsPanel.frame = CGRect(x: Self.sideMargin, y: panelY,
                                     width: W - Self.sideMargin * 2, height: SettingsPanelView.height)
        footer.frame = CGRect(x: Self.sideMargin, y: footerY, width: max(10, W - Self.sideMargin * 2), height: 16)

        let versionW = textWidth(versionLabel.stringValue, font: versionLabel.font ?? uiFont(11)) + 4
        versionLabel.frame = CGRect(x: W - Self.sideMargin - versionW, y: footerY, width: versionW, height: 16)
        let accessW = accessButton.intrinsicContentSize.width
        accessButton.frame = CGRect(x: versionLabel.frame.minX - 8 - accessW, y: footerY,
                                    width: accessW, height: 16)
        footer.frame = CGRect(x: Self.sideMargin, y: footerY,
                              width: max(10, accessButton.frame.minX - 8 - Self.sideMargin), height: 16)

        scrollView.isHidden = cards.isEmpty
        if !cards.isEmpty {
            scrollView.frame = cardArea
        }
        relayoutCards()
    }

    // MARK: - 复制设备信息（卡片左键 / 右键菜单）

    func copyInfo(for key: String) {
        guard let state = shownStates.first(where: { $0.key == key }) else { return }
        let reading = state.reading
        let pct = reading?.percent.map { "\($0)%" } ?? "-"
        let proto = reading.map { $0.proto.isEmpty ? "-" : $0.proto } ?? "-"
        let sets = state.info.vendorCollections
            .map { String(format: "%04X:%04X", $0.usagePage, $0.usage) }
            .joined(separator: ", ")
        let text = "\(Self.displayName(state))\n\(state.info.key)\n协议: \(proto)\n电量: \(pct)\n集合: [\(sets)]"
        let pasteboard = NSPasteboard.general
        pasteboard.clearContents()
        pasteboard.setString(text, forType: .string)
    }
}
