import AppKit

/// 低电量通知的排版常量（极简两行式卡片：左侧电量符号 + 标题 / 正文）。
enum ToastLayout {
    static let width: CGFloat = 340
    static let radius: CGFloat = 20
    static let pad: CGFloat = 14
    /// 左侧电量符号宽度（高度按 BatteryGlyph 宽高比换算）。
    static let icon: CGFloat = 26
    static let textGap: CGFloat = 11
    static let topPad: CGFloat = 11
    static let titleHeight: CGFloat = 17
    static let titleBodyGap: CGFloat = 2
    static let lineHeight: CGFloat = 16
    static let bottomPad: CGFloat = 12
    static let maxLines = 2
    static let marginX: CGFloat = 20
    static let marginTop: CGFloat = 8
    static let gap: CGFloat = 8
    static let life: TimeInterval = 5.2

    static var textX: CGFloat { pad + icon + textGap }
    static var textWidth: CGFloat { width - textX - pad }
    static var titleY: CGFloat { topPad }
    static var bodyY: CGFloat { topPad + titleHeight + titleBodyGap }

    /// 标题一行 + 正文按行数长（1 行 58 点、2 行 74 点）。
    static func height(lines: Int) -> CGFloat {
        topPad + titleHeight + titleBodyGap + CGFloat(max(1, lines)) * lineHeight + bottomPad
    }

    private static func bodyAttributes() -> [NSAttributedString.Key: Any] {
        let style = NSMutableParagraphStyle()
        style.minimumLineHeight = lineHeight
        style.maximumLineHeight = lineHeight
        style.lineBreakMode = .byWordWrapping
        return [.font: uiFont(12), .paragraphStyle: style]
    }

    /// 正文在可用宽度下真实需要几行（封顶 maxLines + 1，用来判断「放不放得下」）。
    static func wrapCount(_ text: String) -> Int {
        if text.isEmpty { return 1 }
        let storage = NSTextStorage(string: text, attributes: [.font: uiFont(12)])
        let layout = NSLayoutManager()
        let container = NSTextContainer(size: CGSize(width: textWidth, height: .greatestFiniteMagnitude))
        container.lineFragmentPadding = 0
        container.maximumNumberOfLines = 0
        layout.addTextContainer(container)
        storage.addLayoutManager(layout)
        layout.ensureLayout(for: container)
        var count = 0
        var glyph = 0
        let total = layout.numberOfGlyphs
        while glyph < total {
            var range = NSRange()
            layout.lineFragmentRect(forGlyphAt: glyph, effectiveRange: &range)
            if range.length == 0 { break }
            glyph = NSMaxRange(range)
            count += 1
            if count > maxLines { break }
        }
        return max(1, count)
    }

    static func lineCount(_ text: String) -> Int {
        min(maxLines, wrapCount(text))
    }

    /// 把正文裁到最多两行；裁过就补省略号。空文本返回空串。
    static func fitBody(_ text: String) -> String {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { return "" }
        if wrapCount(trimmed) <= maxLines { return trimmed }
        let chars = Array(trimmed)
        var lo = 0, hi = chars.count
        while lo < hi {
            let mid = (lo + hi + 1) / 2
            let candidate = String(chars[0..<mid]) + "…"
            if wrapCount(candidate) <= maxLines { lo = mid } else { hi = mid - 1 }
        }
        return String(chars[0..<lo]).trimmingCharacters(in: .whitespaces) + "…"
    }

    /// 通知使用的正文绘制属性（行高 16 点）。
    static func bodyDrawingAttributes(color: NSColor) -> [NSAttributedString.Key: Any] {
        var attrs = bodyAttributes()
        attrs[.foregroundColor] = color
        return attrs
    }
}

/// 无边框通知浮层：不抢焦点、不接收鼠标。
final class ToastPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

/// 通知的语义色板：图标按提醒紧急程度取色——低于阈值告急红，其余低电量提醒偏低橙，
/// 不带电量数字的信息类通知用强调蓝；通知只用于提醒，不出现绿色。
/// 文字单独给一套对比度足够的颜色，随深浅主题切换，不随玻璃透出的壁纸明暗飘。
private enum ToastPalette {
    static func accent(theme: Theme, percent: Int?) -> NSColor {
        guard let percent else { return theme.accent }
        return percent < theme.lowThreshold ? theme.battLow : theme.battWarn
    }

    static func title(_ theme: Theme) -> NSColor {
        theme.name == ThemeName.dark ? .hex(0xFFFFFF) : .hex(0x1D1D1F)
    }

    static func body(_ theme: Theme) -> NSColor {
        theme.name == ThemeName.dark ? .hex(0xE8E8EE) : .hex(0x3C3C43)
    }

    /// 只叠一层很薄的浅色反光：保留 NSGlassEffectView 的透光层次，
    /// 深色主题下不会像厚底色那样压成一块黑板，浅色主题下让玻璃底更亮更稳。
    static func sheen(theme: Theme) -> (top: NSColor, bottom: NSColor) {
        if theme.name == ThemeName.dark {
            return (NSColor(white: 1, alpha: 0.10), NSColor(white: 1, alpha: 0.015))
        }
        return (NSColor(white: 1, alpha: 0.22), NSColor(white: 1, alpha: 0.04))
    }
}

/// 屏幕右上角自动消失的通知卡片：Regular 玻璃 + 极薄反光，左侧一枚语义色电量符号，
/// 右侧标题与一行/两行正文；不画实底、不加多余装饰，深浅主题下都保持足够对比度。
final class ToastContentView: FlippedView {
    var theme: Theme
    let title: String
    let body: String
    let lines: Int
    let percent: Int?
    let charging: Bool

    init(theme: Theme, title: String, body: String, lines: Int, percent: Int?, charging: Bool) {
        self.theme = theme
        self.title = title
        self.body = body
        self.lines = lines
        self.percent = percent
        self.charging = charging
        let height = ToastLayout.height(lines: lines)
        super.init(frame: NSRect(x: 0, y: 0, width: ToastLayout.width, height: height))
    }

    required init?(coder: NSCoder) { nil }

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        let t = theme
        let radius = ToastLayout.radius

        ctx.saveGState()
        ctx.addPath(CGPath(roundedRect: bounds, cornerWidth: radius, cornerHeight: radius, transform: nil))
        ctx.clip()
        let sheen = ToastPalette.sheen(theme: t)
        drawGlassTint(in: bounds, radius: radius, ctx: ctx, top: sheen.top, bottom: sheen.bottom)
        drawGlassEdge(in: bounds, radius: radius, ctx: ctx, theme: t)
        ctx.restoreGState()

        // 图标：一枚语义色电量符号，不加底板
        let accent = ToastPalette.accent(theme: t, percent: percent)
        let glyphH = ToastLayout.icon * BatteryGlyph.ratio
        let glyphRect = CGRect(x: ToastLayout.pad, y: floor((bounds.height - glyphH) / 2),
                               width: ToastLayout.icon, height: glyphH)
        BatteryGlyph.draw(in: glyphRect, ctx: ctx, percent: percent, charging: charging, color: accent)

        let tx = ToastLayout.textX
        let tw = ToastLayout.textWidth
        drawTextRow(title, in: CGRect(x: tx, y: ToastLayout.titleY, width: tw, height: ToastLayout.titleHeight),
                    font: uiFont(13, weight: .semibold), color: ToastPalette.title(t), alignment: .left)
        if !body.isEmpty {
            let bodyRect = CGRect(x: tx, y: ToastLayout.bodyY, width: tw,
                                  height: CGFloat(lines) * ToastLayout.lineHeight + 1)
            ctx.saveGState()
            ctx.clip(to: bodyRect)
            let string = NSAttributedString(string: body,
                                            attributes: ToastLayout.bodyDrawingAttributes(color: ToastPalette.body(t)))
            string.draw(with: CGRect(x: bodyRect.minX, y: bodyRect.minY, width: bodyRect.width,
                                     height: bodyRect.height + 2),
                        options: [.usesLineFragmentOrigin, .usesFontLeading])
            ctx.restoreGState()
        }
    }
}

/// 通知管理器：统一维护活动通知的排列（贴屏幕右上角，自上而下堆叠）与 5.2 秒寿命。
final class ToastManager {
    static let shared = ToastManager()

    private final class Item {
        let panel: ToastPanel
        let glass: NSGlassEffectView
        let content: ToastContentView
        var timer: DispatchWorkItem?
        var theme: Theme

        init(theme: Theme, title: String, body: String, lines: Int, percent: Int?, charging: Bool) {
            self.theme = theme
            self.content = ToastContentView(theme: theme, title: title, body: body, lines: lines,
                                            percent: percent, charging: charging)
            let height = ToastLayout.height(lines: lines)
            self.panel = ToastPanel(contentRect: NSRect(x: 0, y: 0, width: ToastLayout.width, height: height),
                                    styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
            panel.isOpaque = false
            panel.backgroundColor = .clear
            panel.hasShadow = true
            panel.level = .statusBar
            panel.ignoresMouseEvents = true
            panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
            panel.isReleasedWhenClosed = false
            panel.appearance = Glass.appearance(for: theme)
            self.glass = Glass.make(style: .regular, radius: ToastLayout.radius, theme: theme)
            panel.contentView = glass
            glass.frame = panel.contentView!.bounds
            content.frame = glass.bounds
            content.autoresizingMask = [.width, .height]
            glass.contentView = content
        }
    }

    private var items: [Item] = []
    private init() {}

    var activeCount: Int { items.count }

    @discardableResult
    func show(theme: Theme, title: String, body: String, percent: Int? = nil,
              charging: Bool = false) -> Bool {
        let fitted = ToastLayout.fitBody(body)
        let lines = fitted.isEmpty ? 1 : ToastLayout.lineCount(fitted)
        let item = Item(theme: theme, title: title, body: fitted, lines: lines,
                        percent: percent, charging: charging)
        items.append(item)
        reposition()
        item.panel.orderFrontRegardless()
        let work = DispatchWorkItem { [weak self, weak item] in
            guard let self, let item else { return }
            self.dismiss(item)
        }
        item.timer = work
        DispatchQueue.main.asyncAfter(deadline: .now() + ToastLayout.life, execute: work)
        return true
    }

    /// 打开面板 / 菜单前收掉所有通知：它们都贴在屏幕右上角，同时出现就是两层叠在一起。
    func dismissAll() {
        for item in items {
            item.timer?.cancel()
            item.panel.orderOut(nil)
        }
        items.removeAll()
    }

    private func dismiss(_ item: Item) {
        guard let index = items.firstIndex(where: { $0 === item }) else { return }
        item.timer?.cancel()
        item.panel.orderOut(nil)
        items.remove(at: index)
        reposition()
    }

    /// 主题切换时，仍挂在屏幕上的通知也要跟着换色与外观。
    func refreshTheme(_ theme: Theme) {
        for item in items {
            item.theme = theme
            item.panel.appearance = Glass.appearance(for: theme)
            item.glass.appearance = Glass.appearance(for: theme)
            item.content.theme = theme
            item.content.needsDisplay = true
        }
    }

    private func reposition() {
        let screen = NSScreen.main ?? NSScreen.screens.first
        guard let visible = screen?.visibleFrame else { return }
        let x = visible.maxX - ToastLayout.width - ToastLayout.marginX
        var top = visible.maxY - ToastLayout.marginTop
        for item in items {
            let height = ToastLayout.height(lines: item.content.lines)
            item.panel.setFrame(NSRect(x: x, y: top - height, width: ToastLayout.width, height: height), display: true)
            top -= height + ToastLayout.gap
        }
    }
}
