import AppKit

/// 系统 UI 字体。`tabular` 打开等宽数字，电量百分比跳动时数字不会左右抖。
func uiFont(_ size: CGFloat, weight: NSFont.Weight = .regular, tabular: Bool = false) -> NSFont {
    if tabular {
        return NSFont.monospacedDigitSystemFont(ofSize: size, weight: weight)
    }
    return NSFont.systemFont(ofSize: size, weight: weight)
}

/// 单行文字宽度（不截断）。
func textWidth(_ text: String, font: NSFont) -> CGFloat {
    ceil((text as NSString).size(withAttributes: [.font: font]).width)
}

/// 在矩形里垂直居中画一行文字；水平方向按 `alignment` 对齐，超出截断。
func drawTextRow(_ text: String, in rect: CGRect, font: NSFont, color: NSColor,
                      alignment: NSTextAlignment = .center) {
    let style = NSMutableParagraphStyle()
    style.alignment = alignment
    style.lineBreakMode = .byTruncatingTail
    let string = NSAttributedString(string: text, attributes: [
        .font: font, .foregroundColor: color, .paragraphStyle: style,
    ])
    let options: NSString.DrawingOptions = [.usesLineFragmentOrigin, .usesFontLeading]
    let height = ceil(string.boundingRect(with: CGSize(width: rect.width, height: .greatestFiniteMagnitude),
                                          options: options).height)
    let box = CGRect(x: rect.minX, y: floor(rect.midY - height / 2), width: rect.width, height: height)
    string.draw(with: box, options: options)
}

/// 用 CoreGraphics 路径填充竖直渐变。
func fillLinearGradient(_ ctx: CGContext, path: CGPath, from: CGPoint, to: CGPoint,
                        colors: [CGColor], locations: [CGFloat]? = nil) {
    ctx.saveGState()
    ctx.addPath(path)
    ctx.clip()
    let space = CGColorSpaceCreateDeviceRGB()
    if let gradient = CGGradient(colorsSpace: space, colors: colors as CFArray, locations: locations) {
        ctx.drawLinearGradient(gradient, start: from, end: to, options: [])
    }
    ctx.restoreGState()
}
