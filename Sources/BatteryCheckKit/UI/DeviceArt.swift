import AppKit
import CoreText

/// 键盘 / 鼠标 / 耳机插画。主界面卡片与菜单栏面板行共用同一套画法：
/// 上浅下深的深色机身、亮边描边、键帽上沿高光；深色底上把描边与高光提亮一档。
enum DeviceArt {
    private struct Palette {
        let top, bottom, edge, hi, alt, cap, shadow: CGColor
    }

    private static func palette(_ theme: Theme) -> Palette {
        let onDark = lightness(theme.cardBg) < 128
        return Palette(
            top: CGColor.hex(onDark ? 0x34353A : 0x2C2D31),
            bottom: CGColor.hex(onDark ? 0x1B1C20 : 0x17181B),
            edge: CGColor.hex(onDark ? 0x5A5B62 : 0x3B3C41),
            hi: CGColor.hex(onDark ? 0x50525A : 0x45474D),
            alt: CGColor.hex(0x3B3D43),
            cap: CGColor.hex(0x2F3035),
            shadow: CGColor.hex(0x0D0E10))
    }

    /// 与 QColor.lightness() 同口径的 HSL 亮度（0...255）。
    private static func lightness(_ color: NSColor) -> CGFloat {
        guard let c = color.usingColorSpace(.sRGB) else { return 255 }
        let hi = max(c.redComponent, c.greenComponent, c.blueComponent)
        let lo = min(c.redComponent, c.greenComponent, c.blueComponent)
        return (hi + lo) / 2.0 * 255.0
    }

    /// 在翻转坐标系（原点左上、y 向下）里画设备图。
    static func draw(kind: String, in rect: CGRect, ctx: CGContext, theme: Theme) {
        switch kind {
        case "keyboard": drawKeyboard(rect, ctx, palette(theme))
        case "mouse": drawMouse(rect, ctx, palette(theme))
        case "headset": drawHeadset(rect, ctx, palette(theme))
        default: drawOther(rect, ctx, theme)
        }
    }

    // MARK: - 键盘
    private static func drawKeyboard(_ rect: CGRect, _ ctx: CGContext, _ c: Palette) {
        let radius = max(2.0, min(6.0, rect.height * 0.16))
        let body = CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)
        fillLinearGradient(ctx, path: body, from: CGPoint(x: rect.minX, y: rect.minY),
                           to: CGPoint(x: rect.minX, y: rect.maxY), colors: [c.top, c.bottom])
        ctx.setStrokeColor(c.edge)
        ctx.setLineWidth(1)
        ctx.addPath(body)
        ctx.strokePath()

        // 键区：行列数随槽位大小自适应
        let mx = rect.width * 0.045, my = rect.height * 0.17
        let kb = CGRect(x: rect.minX + mx, y: rect.minY + my,
                        width: rect.width - mx * 2, height: rect.height - my * 2)
        let cols = max(6, min(15, Int(kb.width / 11)))
        let rows = max(3, min(5, Int(kb.height / 12)))
        let gap = max(1.0, rect.width * 0.006)
        let kw = (kb.width - gap * CGFloat(cols - 1)) / CGFloat(cols)
        let kh = (kb.height - gap * CGFloat(rows - 1)) / CGFloat(rows)
        let capR = max(0.8, min(2.2, kh * 0.22))
        let hiY = max(0.6, kh * 0.10)
        let capPath = CGPath(roundedRect: CGRect(x: 0, y: 0, width: kw, height: kh * 0.86),
                             cornerWidth: capR, cornerHeight: capR, transform: nil)

        for row in 0..<rows {
            for col in 0..<cols {
                let x = kb.minX + CGFloat(col) * (kw + gap)
                let y = kb.minY + CGFloat(row) * (kh + gap)
                var w = kw
                if row == rows - 1 && col == cols / 2 {
                    w = kw * 1.9 + gap // 空格键占两格
                } else if row == rows - 1 && col == cols / 2 + 1 {
                    continue
                }
                // 键帽下的缝隙
                ctx.setFillColor(c.shadow)
                ctx.addPath(CGPath(roundedRect: CGRect(x: x, y: y + hiY, width: w, height: kh),
                                   cornerWidth: capR, cornerHeight: capR, transform: nil))
                ctx.fillPath()
                // 键帽（Esc / 空格 / 回车略亮一档做点缀）
                let alt = (row == 0 && col == 0)
                    || (row == rows - 1 && col == cols / 2)
                    || (row == rows / 2 && col == cols - 1)
                ctx.setFillColor(alt ? c.alt : c.cap)
                ctx.saveGState()
                ctx.translateBy(x: x, y: y)
                if abs(w - kw) > 0.01 {
                    ctx.scaleBy(x: w / kw, y: 1)
                }
                ctx.addPath(capPath)
                ctx.fillPath()
                ctx.restoreGState()
                // 上沿高光
                ctx.setStrokeColor(c.hi)
                ctx.setLineWidth(hiY)
                ctx.move(to: CGPoint(x: x + capR, y: y + hiY))
                ctx.addLine(to: CGPoint(x: x + w - capR, y: y + hiY))
                ctx.strokePath()
            }
        }
    }

    // MARK: - 鼠标
    private static func drawMouse(_ rect: CGRect, _ ctx: CGContext, _ c: Palette) {
        let cx = rect.midX
        var h = rect.height * 0.98
        var w = h * 0.64
        if w > rect.width * 0.9 {
            w = rect.width * 0.9
            h = min(h, w / 0.64)
        }
        let x = cx - w / 2
        let top = rect.minY + (rect.height - h) / 2

        // 蛋形轮廓
        let body = CGMutablePath()
        body.move(to: CGPoint(x: cx, y: top))
        body.addCurve(to: CGPoint(x: x + w, y: top + h * 0.56),
                      control1: CGPoint(x: cx + w * 0.40, y: top),
                      control2: CGPoint(x: x + w, y: top + h * 0.32))
        body.addCurve(to: CGPoint(x: cx, y: top + h),
                      control1: CGPoint(x: x + w, y: top + h * 0.86),
                      control2: CGPoint(x: cx + w * 0.34, y: top + h))
        body.addCurve(to: CGPoint(x: x, y: top + h * 0.56),
                      control1: CGPoint(x: cx - w * 0.34, y: top + h),
                      control2: CGPoint(x: x, y: top + h * 0.86))
        body.addCurve(to: CGPoint(x: cx, y: top),
                      control1: CGPoint(x: x, y: top + h * 0.32),
                      control2: CGPoint(x: cx - w * 0.40, y: top))
        body.closeSubpath()
        fillLinearGradient(ctx, path: body, from: CGPoint(x: 0, y: top),
                           to: CGPoint(x: 0, y: top + h), colors: [c.top, c.bottom])
        ctx.setStrokeColor(c.edge)
        ctx.setLineWidth(1)
        ctx.addPath(body)
        ctx.strokePath()

        // 滚轮
        ctx.setFillColor(c.alt)
        ctx.addPath(CGPath(roundedRect: CGRect(x: cx - w * 0.07, y: top + h * 0.17, width: w * 0.14, height: h * 0.13),
                           cornerWidth: w * 0.07, cornerHeight: w * 0.07, transform: nil))
        ctx.fillPath()
        // 左右键分隔
        ctx.setStrokeColor(c.hi)
        ctx.setLineWidth(max(0.8, h * 0.012))
        ctx.move(to: CGPoint(x: cx, y: top + h * 0.06))
        ctx.addLine(to: CGPoint(x: cx, y: top + h * 0.30))
        ctx.strokePath()
        // 侧键
        ctx.setFillColor(c.alt)
        ctx.addPath(CGPath(roundedRect: CGRect(x: x - w * 0.06, y: top + h * 0.38, width: w * 0.08, height: h * 0.10),
                           cornerWidth: 2, cornerHeight: 2, transform: nil))
        ctx.fillPath()
        // LOGO 点
        ctx.setFillColor(c.hi)
        ctx.fillEllipse(in: CGRect(x: cx - w * 0.07, y: top + h * 0.51, width: w * 0.14, height: w * 0.14))
    }

    // MARK: - 耳机
    private static func drawHeadset(_ rect: CGRect, _ ctx: CGContext, _ c: Palette) {
        let cx = rect.midX, cy = rect.minY + rect.height * 0.45
        let rx = rect.width / 2, ry = rect.height * 0.45
        let band = CGMutablePath()
        let steps = 24
        for step in 0...steps {
            let theta = CGFloat.pi * CGFloat(step) / CGFloat(steps)
            let point = CGPoint(x: cx + rx * cos(theta), y: cy - ry * sin(theta))
            if step == 0 { band.move(to: point) } else { band.addLine(to: point) }
        }
        ctx.setStrokeColor(c.hi)
        ctx.setLineWidth(max(2, rect.width * 0.06))
        ctx.setLineJoin(.round)
        ctx.addPath(band)
        ctx.strokePath()

        ctx.setFillColor(c.alt)
        for cupX in [rect.minX - rect.width * 0.02, rect.minX + rect.width * 0.88] {
            ctx.addPath(CGPath(roundedRect: CGRect(x: cupX, y: rect.minY + rect.height * 0.42,
                                                   width: rect.width * 0.14, height: rect.height * 0.3),
                               cornerWidth: 3, cornerHeight: 3, transform: nil))
            ctx.fillPath()
        }
    }

    // MARK: - 其他设备
    private static func drawOther(_ rect: CGRect, _ ctx: CGContext, _ theme: Theme) {
        let box = rect.insetBy(dx: 2, dy: 2)
        ctx.setStrokeColor(theme.textDim.cgColor)
        ctx.setLineWidth(2)
        ctx.addPath(CGPath(roundedRect: box, cornerWidth: 8, cornerHeight: 8, transform: nil))
        ctx.strokePath()
        drawCGText("USB", centeredIn: box, font: uiFont(10, weight: .medium),
                   color: theme.textDim, ctx: ctx)
    }

    /// 在翻转坐标系里居中画一行 CoreText（内部翻转回 y 向上，避免文字倒置）。
    private static func drawCGText(_ text: String, centeredIn rect: CGRect, font: NSFont,
                                   color: NSColor, ctx: CGContext) {
        let attributed = NSAttributedString(string: text, attributes: [
            .font: font, .foregroundColor: color,
        ])
        let line = CTLineCreateWithAttributedString(attributed)
        let bounds = CTLineGetBoundsWithOptions(line, .useOpticalBounds)
        ctx.saveGState()
        ctx.textMatrix = .identity
        ctx.translateBy(x: rect.midX, y: rect.midY)
        ctx.scaleBy(x: 1, y: -1)
        ctx.textPosition = CGPoint(x: -bounds.width / 2 - bounds.minX,
                                   y: -bounds.height / 2 - bounds.minY)
        CTLineDraw(line, ctx)
        ctx.restoreGState()
    }
}

extension CGColor {
    static func hex(_ rgb: UInt32) -> CGColor {
        NSColor.hex(rgb).cgColor
    }
}
