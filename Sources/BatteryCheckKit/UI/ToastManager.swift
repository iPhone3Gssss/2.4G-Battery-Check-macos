import AppKit

/// 低电量通知的排版常量（尺寸对照 macOS 26 系统横幅实测：宽 340 点、图标 30 点）。
enum ToastLayout {
    static let width: CGFloat = 340
    static let pad: CGFloat = 13
    static let icon: CGFloat = 30
    static let iconTop: CGFloat = 11
    static let textGap: CGFloat = 11
    static let lineHeight: CGFloat = 16
    static let nameY: CGFloat = 10
    static let titleY: CGFloat = 24
    static let bodyY: CGFloat = 42
    static let bottom: CGFloat = 11
    static let maxLines = 2
    static let marginX: CGFloat = 20
    static let marginTop: CGFloat = 8
    static let gap: CGFloat = 8
    static let life: TimeInterval = 5.2

    static var textX: CGFloat { pad + icon + textGap }
    static var textWidth: CGFloat { width - textX - pad }

    /// 标题区固定，正文按行数长（1 行 69 点、2 行 85 点）。
    static func height(lines: Int) -> CGFloat {
        bodyY + CGFloat(lines) * lineHeight + bottom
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

/// 通知的语义色板：图标底色与电池符号按提醒的紧急程度取色——低于阈值用告急红，
/// 其余低电量提醒用偏低橙，不带电量数字的信息类通知用强调蓝；通知只用于提醒，不出现绿色。
/// 文字单独给一套对比度足够的颜色，不随玻璃透出的壁纸明暗飘。
private enum ToastPalette {
    static func accent(theme: Theme, percent: Int?) -> NSColor {
        guard let percent else { return theme.accent }
        return percent < theme.lowThreshold ? theme.battLow : theme.battWarn
    }

    /// 图标圆角底板：同一语义色的淡染 + 细描边。
    static func badgeFill(accent: NSColor, theme: Theme) -> NSColor {
        accent.withAlphaComponent(theme.name == ThemeName.dark ? 0.24 : 0.15)
    }

    static func badgeStroke(accent: NSColor, theme: Theme) -> NSColor {
        accent.withAlphaComponent(theme.name == ThemeName.dark ? 0.40 : 0.30)
    }

    static func title(_ theme: Theme) -> NSColor {
        theme.name == ThemeName.dark ? .hex(0xFFFFFF) : .hex(0x1D1D1F)
    }

    static func body(_ theme: Theme) -> NSColor {
        theme.name == ThemeName.dark ? .hex(0xE8E8EE) : .hex(0x3C3C43)
    }

    static func meta(_ theme: Theme) -> NSColor {
        theme.name == ThemeName.dark ? .hex(0xB6B6C0) : .hex(0x6A6A72)
    }
}

/// 屏幕右上角自动消失的通知卡片（Regular 玻璃 + 主题染色，保证小字在任意壁纸上都读得清）。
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
        let W = bounds.width
        let radius: CGFloat = 14

        ctx.saveGState()
        ctx.addPath(CGPath(roundedRect: bounds, cornerWidth: radius, cornerHeight: radius, transform: nil))
        ctx.clip()
        // 通知里是密集小字：在 Regular 玻璃上再压一层偏实的主题染色，让文字衬底始终够稳
        let base: (CGFloat, CGFloat, CGFloat, CGFloat) = t.name == ThemeName.dark
            ? (24, 24, 28, 176) : (255, 255, 255, 150)
        let top = NSColor(srgbRed: base.0 / 255, green: base.1 / 255, blue: base.2 / 255, alpha: base.3 / 255)
        let bottom = NSColor(srgbRed: base.0 / 255, green: base.1 / 255, blue: base.2 / 255, alpha: max(0, base.3 - 16) / 255)
        drawGlassTint(in: bounds, radius: radius, ctx: ctx, top: top, bottom: bottom)
        drawGlassEdge(in: bounds, radius: radius, ctx: ctx, theme: t)
        ctx.restoreGState()

        // 图标：语义色圆角底板 + 同色电池符号，颜色与提醒的紧急程度一致
        let accent = ToastPalette.accent(theme: t, percent: percent)
        let badge = CGRect(x: ToastLayout.pad + 1, y: ToastLayout.iconTop + 1,
                           width: ToastLayout.icon - 2, height: ToastLayout.icon - 2)
        let badgePath = CGPath(roundedRect: badge, cornerWidth: 8, cornerHeight: 8, transform: nil)
        ctx.addPath(badgePath)
        ctx.setFillColor(ToastPalette.badgeFill(accent: accent, theme: t).cgColor)
        ctx.fillPath()
        ctx.addPath(badgePath)
        ctx.setStrokeColor(ToastPalette.badgeStroke(accent: accent, theme: t).cgColor)
        ctx.setLineWidth(1)
        ctx.strokePath()

        let glyphH: CGFloat = 16
        let glyphW = BatteryGlyph.width(forHeight: glyphH)
        let glyphRect = CGRect(x: floor(badge.midX - glyphW / 2), y: floor(badge.midY - glyphH / 2),
                               width: glyphW, height: glyphH)
        BatteryGlyph.draw(in: glyphRect, ctx: ctx, percent: percent, charging: charging, color: accent)

        let tx = ToastLayout.textX
        let tw = ToastLayout.textWidth
        // 第一行：应用名 + 「现在」
        let meta = ToastPalette.meta(t)
        drawTextRow(AppInfo.title, in: CGRect(x: tx, y: ToastLayout.nameY, width: tw - 42, height: 13),
                    font: uiFont(11, weight: .medium), color: meta, alignment: .left)
        drawTextRow("现在", in: CGRect(x: W - ToastLayout.pad - 42, y: ToastLayout.nameY, width: 42, height: 13),
                    font: uiFont(11, weight: .medium), color: meta, alignment: .right)
        // 第二行：标题
        drawTextRow(title, in: CGRect(x: tx, y: ToastLayout.titleY, width: tw, height: 17),
                    font: uiFont(13, weight: .semibold), color: ToastPalette.title(t), alignment: .left)
        // 正文：最多两行
        if !body.isEmpty {
            let bodyRect = CGRect(x: tx, y: ToastLayout.bodyY, width: tw, height: CGFloat(lines) * ToastLayout.lineHeight + 1)
            ctx.saveGState()
            ctx.clip(to: bodyRect)
            let string = NSAttributedString(string: body, attributes: ToastLayout.bodyDrawingAttributes(color: ToastPalette.body(t)))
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
            panel.hasShadow = false
            panel.level = .statusBar
            panel.ignoresMouseEvents = true
            panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
            panel.isReleasedWhenClosed = false
            panel.appearance = Glass.appearance(for: theme)
            self.glass = Glass.make(style: .regular, radius: 14, theme: theme)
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
