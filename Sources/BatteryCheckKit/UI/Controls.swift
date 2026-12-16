import AppKit

/// macOS 分段控件：整组坐在一条浅色凹槽里，选中项是一块凸起的圆角药丸。
final class SegmentedControl: NSView {
    private let labels: [String]
    private let values: [Any]
    private var selectedIndex = -1
    private var hoverIndex = -1
    private var pressedIndex = -1
    private var theme: Theme
    var onChange: ((Any) -> Void)?

    private static let height: CGFloat = 28
    private static let inset: CGFloat = 2
    private static let segmentHeight: CGFloat = 24

    init<Value>(options: [(label: String, value: Value)], theme: Theme) {
        self.labels = options.map(\.label)
        self.values = options.map { $0.value as Any }
        self.theme = theme
        super.init(frame: .zero)
        autoresizingMask = []
    }

    required init?(coder: NSCoder) { nil }

    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { false }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    /// 按标签宽度算出的固有尺寸（父视图手动布局时读它）。
    var preferredSize: NSSize {
        let font = uiFont(12)
        let widths = labels.map { max(52, textWidth($0, font: font) + 24) }
        return NSSize(width: widths.reduce(0, +) + Self.inset * 2, height: Self.height)
    }

    /// 与标签同序的每段起点。
    private func segmentFrames() -> [CGRect] {
        let font = uiFont(12)
        var x = Self.inset
        var frames: [CGRect] = []
        for label in labels {
            let w = max(52, textWidth(label, font: font) + 24)
            frames.append(CGRect(x: x, y: Self.inset, width: w, height: Self.segmentHeight))
            x += w
        }
        return frames
    }

    func setValue<Value: Equatable>(_ value: Value) {
        if let index = values.firstIndex(where: { ($0 as? Value) == value }) {
            selectedIndex = index
        } else {
            selectedIndex = -1
        }
        needsDisplay = true
    }

    func applyTheme(_ theme: Theme) {
        self.theme = theme
        needsDisplay = true
    }

    // MARK: - 绘制

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        let track = CGPath(roundedRect: bounds, cornerWidth: 7, cornerHeight: 7, transform: nil)
        ctx.addPath(track)
        ctx.setFillColor(theme.segTrack.cgColor)
        ctx.fillPath()
        let frames = segmentFrames()
        for (index, frame) in frames.enumerated() {
            if index == selectedIndex {
                let thumb = CGPath(roundedRect: frame, cornerWidth: 5, cornerHeight: 5, transform: nil)
                ctx.addPath(thumb)
                ctx.setFillColor(theme.segThumb.cgColor)
                ctx.fillPath()
                drawTextRow(labels[index], in: frame, font: uiFont(12, weight: .semibold),
                                 color: theme.segThumbText)
            } else {
                if index == hoverIndex {
                    let hi = CGPath(roundedRect: frame, cornerWidth: 5, cornerHeight: 5, transform: nil)
                    ctx.addPath(hi)
                    ctx.setFillColor(theme.btnHover.cgColor)
                    ctx.fillPath()
                }
                drawTextRow(labels[index], in: frame, font: uiFont(12), color: theme.btnText)
            }
        }
    }

    // MARK: - 交互

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        for area in trackingAreas { removeTrackingArea(area) }
        addTrackingArea(NSTrackingArea(rect: .zero,
                                       options: [.mouseEnteredAndExited, .mouseMoved, .activeAlways, .inVisibleRect],
                                       owner: self, userInfo: nil))
    }

    private func index(at point: CGPoint) -> Int {
        segmentFrames().firstIndex { $0.contains(point) } ?? -1
    }

    override func mouseMoved(with event: NSEvent) {
        let hit = index(at: convert(event.locationInWindow, from: nil))
        if hit != hoverIndex {
            hoverIndex = hit
            needsDisplay = true
        }
    }

    override func mouseExited(with event: NSEvent) {
        if hoverIndex != -1 {
            hoverIndex = -1
            needsDisplay = true
        }
    }

    override func mouseDown(with event: NSEvent) {
        let start = index(at: convert(event.locationInWindow, from: nil))
        guard start >= 0 else { return }
        pressedIndex = start
        needsDisplay = true
        while let next = window?.nextEvent(matching: [.leftMouseDragged, .leftMouseUp]) {
            let point = convert(next.locationInWindow, from: nil)
            let hit = index(at: point)
            if hit != hoverIndex {
                hoverIndex = hit
                needsDisplay = true
            }
            if next.type == .leftMouseUp {
                pressedIndex = -1
                needsDisplay = true
                if hit == start && hit != selectedIndex {
                    selectedIndex = hit
                    needsDisplay = true
                    onChange?(values[hit])
                }
                break
            }
        }
    }
}

/// 胶囊按钮 / 文字链接按钮。`NSButton` 不好画渐变胶囊，这里自绘并自己跟踪悬停与按下。
final class ActionButton: NSControl {
    enum Style {
        case secondary      // 玻璃胶囊：刷新
        case primary        // 强调色渐变胶囊：显示主界面
        case link(NSColor)  // 纯文字：去授权 / 退出程序
    }

    var title: String { didSet { invalidateIntrinsicContentSize(); needsDisplay = true } }
    override var isEnabled: Bool {
        didSet {
            if !isEnabled { isHovered = false; isPressed = false }
            needsDisplay = true
        }
    }
    let style: Style
    var onClick: (() -> Void)?
    private var theme: Theme
    private let labelFont: NSFont
    private let padding: CGFloat
    private let fixedHeight: CGFloat
    private let textAlignment: NSTextAlignment
    private var isHovered = false
    private var isPressed = false
    private var trackingArea: NSTrackingArea?

    init(title: String, style: Style, theme: Theme, fontSize: CGFloat = 12,
         weight: NSFont.Weight = .medium, padding: CGFloat = 14, height: CGFloat = 26,
         alignment: NSTextAlignment = .center) {
        self.title = title
        self.style = style
        self.theme = theme
        self.labelFont = uiFont(fontSize, weight: weight)
        self.padding = padding
        self.fixedHeight = height
        self.textAlignment = alignment
        super.init(frame: .zero)
        setAccessibilityRole(.button)
        setAccessibilityLabel(title)
    }

    required init?(coder: NSCoder) { nil }

    override var isFlipped: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    override var intrinsicContentSize: NSSize {
        NSSize(width: ceil(textWidth(title, font: labelFont) + padding * 2), height: fixedHeight)
    }

    override func setFrameSize(_ newSize: NSSize) {
        super.setFrameSize(newSize)
        needsDisplay = true
    }

    func applyTheme(_ theme: Theme) {
        self.theme = theme
        needsDisplay = true
    }

    private func updateHover(_ inside: Bool) {
        if isHovered != inside {
            isHovered = inside
            needsDisplay = true
        }
    }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let trackingArea { removeTrackingArea(trackingArea) }
        let area = NSTrackingArea(rect: .zero,
                                  options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect],
                                  owner: self, userInfo: nil)
        addTrackingArea(area)
        trackingArea = area
    }

    override func mouseEntered(with event: NSEvent) { updateHover(true) }
    override func mouseExited(with event: NSEvent) {
        updateHover(false)
        if isPressed {
            isPressed = false
            needsDisplay = true
        }
    }

    override func mouseDown(with event: NSEvent) {
        guard isEnabled else { return }
        isPressed = true
        needsDisplay = true
        var inside = true
        while let next = window?.nextEvent(matching: [.leftMouseDragged, .leftMouseUp]) {
            let point = convert(next.locationInWindow, from: nil)
            let nowInside = bounds.contains(point)
            if next.type == .leftMouseUp {
                isPressed = false
                updateHover(nowInside)
                needsDisplay = true
                if nowInside { onClick?() }
                return
            }
            if nowInside != inside {
                inside = nowInside
                isPressed = nowInside
                needsDisplay = true
            }
        }
        isPressed = false
        needsDisplay = true
    }

    override func resetCursorRects() {
        addCursorRect(bounds, cursor: isEnabled ? .pointingHand : .arrow)
    }

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        let t = theme
        if !isEnabled { ctx.saveGState(); ctx.setAlpha(0.55) }
        defer { if !isEnabled { ctx.restoreGState() } }
        switch style {
        case .secondary:
            let bg = isPressed ? t.glassBtnPress : (isHovered ? t.glassBtnHover : t.glassBtnBg)
            let path = CGPath(roundedRect: bounds.insetBy(dx: 0.5, dy: 0.5),
                              cornerWidth: bounds.height / 2, cornerHeight: bounds.height / 2, transform: nil)
            ctx.addPath(path)
            ctx.setFillColor(bg.cgColor)
            ctx.fillPath()
            ctx.addPath(path)
            ctx.setStrokeColor(t.glassBtnBorder.cgColor)
            ctx.setLineWidth(1)
            ctx.strokePath()
            drawTextRow(title, in: bounds, font: labelFont, color: t.btnText, alignment: textAlignment)
        case .primary:
            let path = CGPath(roundedRect: bounds, cornerWidth: bounds.height / 2,
                              cornerHeight: bounds.height / 2, transform: nil)
            fillLinearGradient(ctx, path: path, from: CGPoint(x: bounds.minX, y: bounds.minY),
                               to: CGPoint(x: bounds.minX, y: bounds.maxY),
                               colors: [t.accentTop.cgColor, isHovered ? t.accentTop.cgColor : t.accentBottom.cgColor])
            drawTextRow(title, in: bounds, font: labelFont, color: .white, alignment: textAlignment)
        case .link(let color):
            let style = NSMutableParagraphStyle()
            style.alignment = textAlignment
            style.lineBreakMode = .byTruncatingTail
            var attrs: [NSAttributedString.Key: Any] = [
                .font: labelFont, .foregroundColor: color, .paragraphStyle: style,
            ]
            if isHovered { attrs[.underlineStyle] = NSUnderlineStyle.single.rawValue }
            let string = NSAttributedString(string: title, attributes: attrs)
            let options: NSString.DrawingOptions = [.usesLineFragmentOrigin, .usesFontLeading]
            let height = ceil(string.boundingRect(with: CGSize(width: bounds.width, height: .greatestFiniteMagnitude),
                                                  options: options).height)
            string.draw(with: CGRect(x: bounds.minX, y: floor(bounds.midY - height / 2),
                                     width: bounds.width, height: height),
                        options: options)
        }
    }
}
