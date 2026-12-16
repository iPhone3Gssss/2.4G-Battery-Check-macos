import AppKit

/// 自绘电池符号：菜单栏图标、面板行、通知横幅、设备卡片共用同一套画法。
///
/// 不取 SF Symbol：系统电池只有 0/25/50/75/100 五档，9% 只能落到「全空」。
/// 自绘按真实百分比填充，充电时填充拉满并挖空一个透明闪电。
enum BatteryGlyph {
    /// 高 : 宽（沿用 SF 电池比例）。
    static let ratio: CGFloat = 25.0 / 53.0
    private static let nubRatio: CGFloat = 0.115

    static func height(forWidth width: CGFloat) -> CGFloat {
        max(4.0, width * ratio)
    }

    static func width(forHeight height: CGFloat) -> CGFloat {
        height / ratio
    }

    /// 菜单栏模板图：`color == nil` 用黑色，系统按 alpha 自动染成黑/白。
    static func templateImage(percent: Int?, charging: Bool, width: CGFloat, dim: Bool) -> NSImage {
        let w = max(1.0, width)
        let h = height(forWidth: w)
        let image = NSImage(size: NSSize(width: w, height: h), flipped: true) { rect in
            guard let ctx = NSGraphicsContext.current?.cgContext else { return false }
            draw(in: rect, ctx: ctx, percent: percent, charging: charging, color: nil, dim: dim)
            return true
        }
        image.isTemplate = true
        return image
    }

    /// 在翻转坐标系（原点左上、y 向下）里画电池，占满 `rect`（宽高比自动按 `rect`）。
    static func draw(in rect: CGRect, ctx: CGContext, percent: Int?, charging: Bool,
                     color: NSColor?, dim: Bool = false) {
        let w = rect.width
        let h = rect.height
        guard w > 0, h > 0 else { return }
        var ink = color ?? .black
        if dim { ink = ink.withAlphaComponent(90.0 / 255.0) }
        let stroke = max(1.0, w / 19.0)
        let nubW = w * nubRatio
        let body = CGRect(x: rect.minX + stroke / 2, y: rect.minY + stroke / 2,
                          width: w - nubW - stroke / 2, height: h - stroke)

        // 外轮廓
        ctx.setStrokeColor(ink.cgColor)
        ctx.setLineWidth(stroke)
        ctx.addPath(CGPath(roundedRect: body, cornerWidth: h / 4.2, cornerHeight: h / 4.2, transform: nil))
        ctx.strokePath()

        // 电极
        ctx.setFillColor(ink.cgColor)
        let nub = CGRect(x: body.maxX + stroke / 2, y: rect.midY - h * 0.17,
                         width: nubW, height: h * 0.34)
        ctx.addPath(CGPath(roundedRect: nub, cornerWidth: nubW / 3, cornerHeight: nubW / 3, transform: nil))
        ctx.fillPath()

        // 按真实百分比填充
        let level: CGFloat
        if charging {
            level = 100.0
        } else if let percent {
            level = CGFloat(min(100, max(0, percent)))
        } else {
            level = 0.0
        }
        if level > 0 {
            let inset = stroke * 1.5
            var inner = body.insetBy(dx: inset, dy: inset)
            inner.size.width = max(0, inner.width * level / 100.0)
            if inner.width > 0.4 {
                ctx.addPath(CGPath(roundedRect: inner, cornerWidth: 1.1, cornerHeight: 1.1, transform: nil))
                ctx.fillPath()
            }
        }

        // 闪电：用透明混合挖空，模板图里就是一个透明的闪电形
        if charging {
            let cx = body.midX, cy = body.midY
            let k = body.height * 0.40
            let bolt = CGMutablePath()
            bolt.move(to: CGPoint(x: cx + k * 0.28, y: cy - k))
            bolt.addLine(to: CGPoint(x: cx - k * 0.46, y: cy + k * 0.12))
            bolt.addLine(to: CGPoint(x: cx - k * 0.04, y: cy + k * 0.12))
            bolt.addLine(to: CGPoint(x: cx - k * 0.26, y: cy + k))
            bolt.addLine(to: CGPoint(x: cx + k * 0.48, y: cy - k * 0.18))
            bolt.addLine(to: CGPoint(x: cx + k * 0.04, y: cy - k * 0.18))
            bolt.closeSubpath()
            ctx.saveGState()
            ctx.setBlendMode(.clear)
            ctx.addPath(bolt)
            ctx.fillPath()
            ctx.restoreGState()
        }
    }
}
