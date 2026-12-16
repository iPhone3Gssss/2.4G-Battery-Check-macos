import AppKit

/// 主界面一张设备卡片需要展示的数据。
struct CardData {
    var name: String
    var sub: String
    var conn: String
    var percent: Int?
    var status: DeviceStatus
    var kind: String
    var charging: Bool
}

/// 无边框单行输入框的单元格：默认把文字顶在框上沿，这里让绘制与编辑区域在框内垂直居中。
final class CenteredTextFieldCell: NSTextFieldCell {
    override func drawingRect(forBounds rect: NSRect) -> NSRect {
        let inner = super.drawingRect(forBounds: rect)
        let textH = ceil(cellSize(forBounds: rect).height)
        guard textH > 0, textH < inner.height else { return inner }
        return NSRect(x: inner.minX, y: inner.minY + floor((inner.height - textH) / 2),
                      width: inner.width, height: textH)
    }

    override func edit(withFrame rect: NSRect, in controlView: NSView, editor textObj: NSText,
                       delegate: Any?, event: NSEvent?) {
        super.edit(withFrame: drawingRect(forBounds: rect), in: controlView, editor: textObj,
                   delegate: delegate, event: event)
    }

    override func select(withFrame rect: NSRect, in controlView: NSView, editor textObj: NSText,
                         delegate: Any?, start selStart: Int, length selLength: Int) {
        super.select(withFrame: drawingRect(forBounds: rect), in: controlView, editor: textObj,
                     delegate: delegate, start: selStart, length: selLength)
    }
}

/// 主窗口设备卡片：玻璃底 + 设备插画 + 名称 + ID + 连接方式 + 电量。
/// 左键复制设备信息；右键弹出原生菜单（重命名 / 复制 / 恢复默认名称）。
final class DeviceCardView: NSView, NSTextFieldDelegate {
    static let width: CGFloat = 240
    static let height: CGFloat = 224
    static let iconRect = CGRect(x: 18, y: 14, width: width - 36, height: 92)

    private let glass: NSGlassEffectView
    private let surface: CardSurfaceView
    private var theme: Theme
    private var isHovered = false
    private var trackingArea: NSTrackingArea?
    private var edit: NSTextField?
    private var clickMonitor: Any?

    var onClick: (() -> Void)?
    /// 新名称；空串表示恢复默认名称。
    var onRename: ((String) -> Void)?
    var data: CardData? { surface.data }

    init(theme: Theme) {
        self.theme = theme
        self.surface = CardSurfaceView(theme: theme)
        self.glass = Glass.make(style: .regular, radius: 10, theme: theme)
        super.init(frame: NSRect(x: 0, y: 0, width: Self.width, height: Self.height))
        glass.frame = bounds
        surface.frame = glass.bounds
        surface.autoresizingMask = [.width, .height]
        glass.contentView = surface
        addSubview(glass)
        setAccessibilityRole(.group)
    }

    required init?(coder: NSCoder) { nil }

    override var isFlipped: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override var acceptsFirstResponder: Bool { false }

    var isRenaming: Bool { edit != nil }

    func setData(_ data: CardData) {
        surface.data = data
        surface.needsDisplay = true
        setAccessibilityLabel("\(data.name) \(data.percent.map { "\($0)%" } ?? "")")
    }

    func applyTheme(_ theme: Theme) {
        self.theme = theme
        glass.appearance = Glass.appearance(for: theme)
        surface.theme = theme
        surface.needsDisplay = true
        if let edit {
            edit.textColor = theme.text
            edit.backgroundColor = theme.cardBg
            edit.layer?.borderColor = theme.accent.cgColor
        }
    }

    // MARK: - 悬停

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let trackingArea { removeTrackingArea(trackingArea) }
        let area = NSTrackingArea(rect: .zero,
                                  options: [.mouseEnteredAndExited, .activeInKeyWindow, .inVisibleRect],
                                  owner: self, userInfo: nil)
        addTrackingArea(area)
        trackingArea = area
    }

    override func mouseEntered(with event: NSEvent) {
        isHovered = true
        surface.isHovered = true
    }

    override func mouseExited(with event: NSEvent) {
        isHovered = false
        surface.isHovered = false
    }

    // MARK: - 点击 / 右键菜单

    override func mouseDown(with event: NSEvent) {
        if edit == nil { onClick?() }
    }

    override func menu(for event: NSEvent) -> NSMenu? {
        guard edit == nil else { return nil }
        let menu = NSMenu()
        menu.autoenablesItems = false
        let rename = NSMenuItem(title: "重命名设备…", action: #selector(renameAction), keyEquivalent: "")
        rename.target = self
        rename.isEnabled = true
        menu.addItem(rename)
        let copy = NSMenuItem(title: "复制设备信息", action: #selector(copyAction), keyEquivalent: "")
        copy.target = self
        copy.isEnabled = true
        menu.addItem(copy)
        menu.addItem(.separator())
        let reset = NSMenuItem(title: "恢复默认名称", action: #selector(resetNameAction), keyEquivalent: "")
        reset.target = self
        reset.isEnabled = true
        menu.addItem(reset)
        return menu
    }

    @objc private func renameAction() { startRename() }
    @objc private func copyAction() { onClick?() }
    @objc private func resetNameAction() { onRename?("") }

    // MARK: - 原地改名

    func startRename() {
        if let edit {
            window?.makeFirstResponder(edit)
            return
        }
        guard let data else { return }
        let field = NSTextField(frame: CGRect(x: 9, y: 106, width: Self.width - 18, height: 24))
        let cell = CenteredTextFieldCell(textCell: data.name)
        cell.font = uiFont(12, weight: .medium)
        cell.alignment = .center
        cell.isEditable = true
        cell.isSelectable = true
        cell.isScrollable = true
        cell.wraps = false
        cell.usesSingleLineMode = true
        cell.lineBreakMode = .byTruncatingTail
        field.cell = cell
        field.stringValue = data.name
        field.textColor = theme.text
        field.backgroundColor = theme.cardBg
        field.drawsBackground = true
        field.isBordered = false
        field.focusRingType = .none
        field.isEditable = true
        field.isSelectable = true
        field.wantsLayer = true
        field.layer?.cornerRadius = 6
        field.layer?.borderWidth = 2
        field.layer?.borderColor = theme.accent.cgColor
        field.delegate = self
        addSubview(field)
        edit = field
        surface.isRenaming = true
        clickMonitor = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] event in
            guard let self, let field = self.edit else { return event }
            let point = field.convert(event.locationInWindow, from: nil)
            if !field.bounds.contains(point) {
                self.endRename(commit: true)
            }
            return event
        }
        window?.makeFirstResponder(field)
        field.currentEditor()?.selectAll(nil)
        window?.invalidateCursorRects(for: self)
    }

    private func endRename(commit: Bool) {
        guard let field = edit else { return }
        edit = nil
        if let clickMonitor {
            NSEvent.removeMonitor(clickMonitor)
            self.clickMonitor = nil
        }
        let text = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        let old = surface.data?.name ?? ""
        field.delegate = nil
        field.removeFromSuperview()
        window?.makeFirstResponder(nil)
        surface.isRenaming = false
        window?.invalidateCursorRects(for: self)
        if commit && text != old {
            onRename?(text)
        }
    }

    func controlTextDidChange(_ obj: Notification) {
        guard let field = edit else { return }
        if field.stringValue.count > 40 {
            field.stringValue = String(field.stringValue.prefix(40))
        }
    }

    func control(_ control: NSControl, textView: NSTextView, doCommandBy commandSelector: Selector) -> Bool {
        if commandSelector == #selector(NSResponder.cancelOperation(_:)) {
            endRename(commit: false)
            return true
        }
        if commandSelector == #selector(NSResponder.insertNewline(_:)) {
            endRename(commit: true)
            return true
        }
        return false
    }

    func controlTextDidEndEditing(_ obj: Notification) {
        // 失焦（点了别的应用/窗口）：保存并收尾
        endRename(commit: true)
    }

    override func resetCursorRects() {
        addCursorRect(bounds, cursor: edit != nil ? .iBeam : .pointingHand)
    }
}

/// 卡片玻璃上的内容层：只负责画，不接事件（`hitTest` 返回 nil 交还给卡片容器）。
final class CardSurfaceView: NSView {
    var theme: Theme
    var data: CardData?
    var isHovered = false { didSet { if isHovered != oldValue { needsDisplay = true } } }
    var isRenaming = false { didSet { if isRenaming != oldValue { needsDisplay = true } } }

    init(theme: Theme) {
        self.theme = theme
        super.init(frame: .zero)
    }

    required init?(coder: NSCoder) { nil }

    override var isFlipped: Bool { true }
    override func hitTest(_ point: NSPoint) -> NSView? { nil }

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext, let data else { return }
        let t = theme
        let card = bounds.insetBy(dx: 1, dy: 1)
        let cardPath = CGPath(roundedRect: card, cornerWidth: 10, cornerHeight: 10, transform: nil)

        // 悬停微亮 + 一道细描边：玻璃之上只叠很淡的一层，不遮住玻璃本身的质感
        if isHovered {
            ctx.addPath(cardPath)
            ctx.setFillColor(t.btnHover.withAlphaComponent(0.45).cgColor)
            ctx.fillPath()
        }
        ctx.addPath(cardPath)
        ctx.setStrokeColor(t.cardBorder.withAlphaComponent(0.7).cgColor)
        ctx.setLineWidth(1)
        ctx.strokePath()

        // 设备插画
        DeviceArt.draw(kind: data.kind, in: DeviceCardView.iconRect, ctx: ctx, theme: t)

        // 名称（改名时由输入框接管这一行，避免文字从框后面透出来）
        if !isRenaming {
            drawTextRow(data.name, in: CGRect(x: 8, y: 108, width: bounds.width - 16, height: 22),
                             font: uiFont(12, weight: .semibold), color: t.text)
        }
        // ID 行
        drawTextRow(data.sub, in: CGRect(x: 6, y: 130, width: bounds.width - 12, height: 16),
                         font: uiFont(8), color: t.textFaint)

        // 底部行：圆点 + 连接方式（充电中优先显示）
        let H = bounds.height
        let dotColor = data.status == .ok ? t.batteryColor(percent: data.percent, status: data.status) : t.battUnknown
        ctx.setFillColor(dotColor.cgColor)
        ctx.fillEllipse(in: CGRect(x: 24 - 3.5, y: H - 24 - 3.5, width: 7, height: 7))
        let infoRect = CGRect(x: 32, y: H - 32, width: 110, height: 18)
        if data.status == .ok && data.charging {
            drawTextRow("⚡ 充电中", in: infoRect, font: uiFont(9), color: t.battWarn, alignment: .left)
        } else {
            drawTextRow(data.conn.isEmpty ? "2.4G" : data.conn, in: infoRect, font: uiFont(9),
                             color: t.textDim, alignment: .left)
        }

        // 电量文字 + 电池符号
        var color = t.batteryColor(percent: data.percent, status: data.status)
        if data.status == .ok && data.charging { color = t.chargeOn }
        let pctText: String
        switch data.status {
        case .ok: pctText = data.percent.map { "\($0)%" } ?? "不支持"
        case .sleeping: pctText = data.percent.map { "\($0)%" } ?? "休眠"
        case .noApi: pctText = "未上报"
        case .noAccess: pctText = "需授权"
        case .error: pctText = "无响应"
        case .unsupported: pctText = "不支持"
        }
        drawTextRow(pctText, in: CGRect(x: bounds.width - 122, y: H - 34, width: 68, height: 22),
                         font: uiFont(11, weight: .semibold, tabular: true), color: color, alignment: .right)

        let glyphH: CGFloat = 13
        let glyphW = BatteryGlyph.width(forHeight: glyphH)
        let glyphRect = CGRect(x: bounds.width - 16 - glyphW, y: H - 20 - glyphH / 2,
                               width: glyphW, height: glyphH)
        let known = data.status == .ok || data.status == .sleeping
        BatteryGlyph.draw(in: glyphRect, ctx: ctx, percent: known ? data.percent : nil,
                          charging: data.status == .ok && data.charging, color: color)
    }
}
