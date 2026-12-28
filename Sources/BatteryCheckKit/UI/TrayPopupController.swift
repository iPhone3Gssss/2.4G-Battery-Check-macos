import AppKit

/// 无边框、可成为 key window 的浮层（菜单栏面板用）。
final class PopupPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

/// 菜单栏下拉面板：点击菜单栏图标后贴着图标下方展开的唯一一级界面。
/// 背景和通知一样用 `.regular` 磨砂玻璃，再叠一层主题染色与边缘反光：
/// 浅色主题下无论桌面是什么颜色都保持浅底深字，电量数字和状态文字才读得清。
final class TrayPopupController: NSObject, NSWindowDelegate {
    static let width: CGFloat = 322
    static let rowHeight: CGFloat = 56
    static let headerHeight: CGFloat = 32
    static let footerHeight: CGFloat = 40
    static let buttonHeight: CGFloat = 26
    static let topPadding: CGFloat = 8
    static let bottomPadding: CGFloat = 10
    static let accessHeight: CGFloat = 36
    static let padX: CGFloat = 14

    let panel: PopupPanel
    let glass: NSGlassEffectView
    let root: TrayPopupContentView
    private var theme: Theme
    private var states: [DeviceState] = []
    private var anchorRect: NSRect?

    var onRefresh: (() -> Void)?
    var onOpenMain: (() -> Void)?
    var onAccess: (() -> Void)?

    init(theme: Theme) {
        self.theme = theme
        self.root = TrayPopupContentView(theme: theme)
        self.glass = Glass.make(style: .regular, radius: 16, theme: theme)
        self.panel = PopupPanel(contentRect: NSRect(x: 0, y: 0, width: Self.width, height: 120),
                                styleMask: [.borderless], backing: .buffered, defer: false)
        super.init()
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.level = .statusBar
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient]
        panel.isReleasedWhenClosed = false
        panel.appearance = Glass.appearance(for: theme)
        panel.delegate = self
        panel.contentView = glass
        glass.frame = panel.contentView!.bounds
        root.frame = glass.bounds
        root.autoresizingMask = [.width, .height]
        glass.contentView = root
        root.onRefresh = { [weak self] in self?.onRefresh?() }
        root.onOpenMain = { [weak self] in self?.onOpenMain?() }
        root.onAccess = { [weak self] in self?.onAccess?() }
    }

    var isVisible: Bool { panel.isVisible }

    func applyTheme(_ theme: Theme) {
        self.theme = theme
        panel.appearance = Glass.appearance(for: theme)
        glass.appearance = Glass.appearance(for: theme)
        root.applyTheme(theme)
        if panel.isVisible { position() }
    }

    /// 新数据到达：重建行、按内容撑开高度；面板开着时就地更新并保持顶边不动。
    func setStates(_ states: [DeviceState]) {
        self.states = states
        root.update(states: states)
        if panel.isVisible { position() }
    }

    func setRefreshing() {
        root.setRefreshing()
    }

    func show(states: [DeviceState], anchorRect: NSRect?) {
        self.anchorRect = anchorRect
        self.states = states
        root.update(states: states)
        position()
        panel.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func hide() {
        panel.orderOut(nil)
    }

    private func position() {
        let height = root.contentHeight
        let screen = (anchorRect.flatMap { rect in NSScreen.screens.first { $0.frame.intersects(rect) } }
            ?? NSScreen.main ?? NSScreen.screens.first)
        guard let visible = screen?.visibleFrame else { return }
        let cx = anchorRect?.midX ?? NSEvent.mouseLocation.x
        let x = min(max(visible.minX + 8, cx - Self.width / 2), visible.maxX - Self.width - 8)
        let top = visible.maxY - 6
        panel.setFrame(NSRect(x: floor(x), y: top - height, width: Self.width, height: height), display: true)
    }

    func windowDidResignKey(_ notification: Notification) {
        if panel.isVisible { panel.orderOut(nil) }
    }
}

/// 面板内容层：玻璃之上叠主题染色与边缘反光，并承载标题、设备行与按钮。
final class TrayPopupContentView: FlippedView {
    private var theme: Theme
    private let titleLabel = NSTextField(labelWithString: AppInfo.title)
    private let timeLabel = NSTextField(labelWithString: "")
    private let emptyLabel = NSTextField(labelWithString: "未检测到 2.4G / 蓝牙设备")
    private var rows: [PopupRowView] = []
    let refreshButton: ActionButton
    let mainButton: ActionButton
    let accessButton: ActionButton

    var onRefresh: (() -> Void)?
    var onOpenMain: (() -> Void)?
    var onAccess: (() -> Void)?

    init(theme: Theme) {
        self.theme = theme
        self.refreshButton = ActionButton(title: "立即刷新", style: .secondary, theme: theme,
                                          fontSize: 12, weight: .medium, padding: 14, height: TrayPopupController.buttonHeight)
        self.mainButton = ActionButton(title: "显示主界面", style: .primary, theme: theme,
                                       fontSize: 12, weight: .semibold, padding: 16, height: TrayPopupController.buttonHeight)
        self.accessButton = ActionButton(title: "去「输入监控」授权", style: .link(theme.battWarn), theme: theme,
                                         fontSize: 11, weight: .medium, padding: 4, height: 28, alignment: .left)
        super.init(frame: NSRect(x: 0, y: 0, width: TrayPopupController.width, height: 120))
        titleLabel.font = uiFont(13, weight: .semibold)
        timeLabel.font = uiFont(11)
        timeLabel.alignment = .right
        emptyLabel.font = uiFont(11)
        emptyLabel.alignment = .center
        refreshButton.onClick = { [weak self] in self?.onRefresh?() }
        mainButton.onClick = { [weak self] in self?.onOpenMain?() }
        accessButton.onClick = { [weak self] in self?.onAccess?() }
        for view in [titleLabel, timeLabel, emptyLabel, accessButton, refreshButton, mainButton] as [NSView] {
            addSubview(view)
        }
        applyTheme(theme)
    }

    required init?(coder: NSCoder) { nil }

    private var accessDenied: Bool {
        rows.contains { $0.state?.reading?.status == .noAccess }
    }

    var contentHeight: CGFloat {
        let count = rows.count
        let body = count == 0 ? TrayPopupController.rowHeight
            : CGFloat(count) * TrayPopupController.rowHeight
        return TrayPopupController.topPadding + TrayPopupController.headerHeight + body
            + (accessDenied ? TrayPopupController.accessHeight : 0)
            + TrayPopupController.footerHeight + TrayPopupController.bottomPadding
    }

    func applyTheme(_ theme: Theme) {
        self.theme = theme
        titleLabel.textColor = theme.glassText
        timeLabel.textColor = theme.glassTextDim
        emptyLabel.textColor = theme.glassTextDim
        refreshButton.applyTheme(theme)
        mainButton.applyTheme(theme)
        accessButton.applyTheme(theme)
        for row in rows { row.applyTheme(theme) }
        needsDisplay = true
        needsLayout = true
    }

    func update(states: [DeviceState]) {
        for row in rows { row.removeFromSuperview() }
        rows = []
        for (index, state) in states.enumerated() {
            let row = PopupRowView(theme: theme, state: state, isLast: index == states.count - 1)
            rows.append(row)
            addSubview(row)
        }
        emptyLabel.isHidden = !states.isEmpty
        accessButton.isHidden = !accessDenied
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "HH:mm"
        timeLabel.stringValue = formatter.string(from: Date())
        needsLayout = true
        needsDisplay = true
    }

    func setRefreshing() {
        timeLabel.stringValue = "正在刷新…"
    }

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        ctx.saveGState()
        ctx.addPath(CGPath(roundedRect: bounds, cornerWidth: 16, cornerHeight: 16, transform: nil))
        ctx.clip()
        drawGlassTint(in: bounds, radius: 16, ctx: ctx,
                      top: theme.glassTintTop, bottom: theme.glassTintBottom)
        drawGlassEdge(in: bounds, radius: 16, ctx: ctx, theme: theme)
        ctx.restoreGState()
    }

    override func layout() {
        super.layout()
        let W = bounds.width
        let pad = TrayPopupController.padX
        let top = TrayPopupController.topPadding
        titleLabel.frame = CGRect(x: pad, y: top + (TrayPopupController.headerHeight - 16) / 2, width: 160, height: 16)
        timeLabel.frame = CGRect(x: W - pad - 120, y: top + (TrayPopupController.headerHeight - 14) / 2, width: 120, height: 14)

        var y = top + TrayPopupController.headerHeight
        for row in rows {
            row.frame = CGRect(x: 0, y: y, width: W, height: TrayPopupController.rowHeight)
            y += TrayPopupController.rowHeight
        }
        if rows.isEmpty {
            emptyLabel.frame = CGRect(x: 0, y: y + (TrayPopupController.rowHeight - 16) / 2, width: W, height: 16)
            y += TrayPopupController.rowHeight
        }
        if accessDenied {
            accessButton.frame = CGRect(x: pad - 4, y: y + 2, width: accessButton.intrinsicContentSize.width + 8, height: 28)
            y += TrayPopupController.accessHeight
        }
        let refreshSize = refreshButton.intrinsicContentSize
        refreshButton.frame = CGRect(x: pad, y: y + 4, width: refreshSize.width, height: refreshSize.height)
        let mainSize = mainButton.intrinsicContentSize
        mainButton.frame = CGRect(x: W - pad - mainSize.width, y: y + 4, width: mainSize.width, height: mainSize.height)
    }
}

/// 一台设备一行：图标 + 名称/状态 + 电池符号 + 电量数字。
final class PopupRowView: FlippedView {
    let state: DeviceState?
    private var theme: Theme
    private let isLast: Bool

    init(theme: Theme, state: DeviceState?, isLast: Bool) {
        self.theme = theme
        self.state = state
        self.isLast = isLast
        super.init(frame: .zero)
        autoresizingMask = []
    }

    required init?(coder: NSCoder) { nil }

    func applyTheme(_ theme: Theme) {
        self.theme = theme
        needsDisplay = true
    }

    private func stateText(_ state: DeviceState) -> String {
        guard let r = state.reading else { return "等待扫描" }
        if r.status == .ok && r.charging { return "充电中" }
        if r.status == .sleeping { return "休眠 · 动一下唤醒" }
        if r.status == .noApi { return "设备未上报电量" }
        if r.status == .noAccess { return "系统未授权" }
        return r.connection.isEmpty ? "2.4G" : r.connection
    }

    private func percentText(_ state: DeviceState) -> String {
        guard let r = state.reading, let percent = r.percent,
              r.status == .ok || r.status == .sleeping else { return "—" }
        return "\(percent)%"
    }

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext, let state else { return }
        let t = theme
        let W = bounds.width
        let H = bounds.height
        let pad = TrayPopupController.padX

        // 设备图：键盘与鼠标统一落在 34×26 的图标框里
        let iconRect = CGRect(x: pad, y: (H - 26) / 2, width: 34, height: 26)
        DeviceArt.draw(kind: state.info.kind, in: iconRect, ctx: ctx, theme: t)

        // 名称 / 状态
        let txtX = pad + 42
        let pctText = percentText(state)
        let pctFont = uiFont(13, weight: .semibold, tabular: true)
        let pctW = textWidth(pctText, font: pctFont)
        let textW = max(40, W - txtX - pad - pctW - 26 - 12)
        let name = state.displayName ?? friendlyName(state.info)
        drawTextRow(name, in: CGRect(x: txtX, y: 8, width: textW, height: 19),
                    font: uiFont(13, weight: .medium), color: t.glassText, alignment: .left)
        drawTextRow("\(state.info.key) · \(stateText(state))", in: CGRect(x: txtX, y: 28, width: textW, height: 16),
                    font: uiFont(11), color: t.glassTextDim, alignment: .left)

        // 电量：数字 + 染色小电池
        let r = state.reading
        let known = r != nil && r?.percent != nil && (r?.status == .ok || r?.status == .sleeping)
        let color: NSColor
        if known, let r {
            color = (r.status == .ok && r.charging) ? t.chargeOn : t.batteryColor(percent: r.percent, status: r.status)
        } else {
            color = t.battUnknown
        }
        drawTextRow(pctText, in: CGRect(x: W - pad - pctW - 2, y: 0, width: pctW + 2, height: H),
                    font: pctFont, color: color, alignment: .right)

        let glyphH: CGFloat = 11
        let glyphW = BatteryGlyph.width(forHeight: glyphH)
        let glyphRect = CGRect(x: W - pad - pctW - 7 - glyphW, y: (H - glyphH) / 2, width: glyphW, height: glyphH)
        BatteryGlyph.draw(in: glyphRect, ctx: ctx, percent: known ? r?.percent : nil,
                          charging: known && (r?.charging ?? false), color: color)

        // 行间分隔线（最后一行不画）
        if !isLast {
            ctx.setStrokeColor(t.divider.cgColor)
            ctx.setLineWidth(1)
            ctx.move(to: CGPoint(x: pad, y: H - 0.5))
            ctx.addLine(to: CGPoint(x: W - pad, y: H - 0.5))
            ctx.strokePath()
        }
    }
}
