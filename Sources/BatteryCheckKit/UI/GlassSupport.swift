import AppKit

/// macOS 26 Liquid Glass 的最小封装（NSGlassEffectView）。
///
/// 主窗口的卡片、设置面板、菜单栏面板与通知统一用 `.regular`（磨砂、有层次，
/// 不受壁纸明暗影响，小字与电量数字衬底稳定）再叠一层主题薄染色与边缘反光。
enum Glass {
    static func make(style: NSGlassEffectView.Style, radius: CGFloat, theme: Theme) -> NSGlassEffectView {
        let view = NSGlassEffectView()
        view.style = style
        view.cornerRadius = radius
        view.appearance = NSAppearance(named: theme.name == ThemeName.dark ? .darkAqua : .aqua)
        view.autoresizingMask = [.width, .height]
        return view
    }

    static func appearance(for theme: Theme) -> NSAppearance? {
        NSAppearance(named: theme.name == ThemeName.dark ? .darkAqua : .aqua)
    }
}

/// 在玻璃之上叠薄染色（上浅下深）与边缘反光（上亮下暗）。坐标系为翻转后的 y 向下。
func drawGlassTint(in rect: CGRect, radius: CGFloat, ctx: CGContext, top: NSColor, bottom: NSColor) {
    let path = CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)
    fillLinearGradient(ctx, path: path, from: CGPoint(x: rect.minX, y: rect.minY),
                       to: CGPoint(x: rect.minX, y: rect.maxY),
                       colors: [top.cgColor, bottom.cgColor])
}

func drawGlassEdge(in rect: CGRect, radius: CGFloat, ctx: CGContext, theme: Theme) {
    let path = CGPath(roundedRect: rect.insetBy(dx: 0.5, dy: 0.5),
                      cornerWidth: radius, cornerHeight: radius, transform: nil)
    let space = CGColorSpaceCreateDeviceRGB()
    guard let gradient = CGGradient(colorsSpace: space,
                                    colors: [theme.glassEdgeTop.cgColor, theme.glassEdgeSoft.cgColor,
                                             theme.glassEdgeBottom.cgColor] as CFArray,
                                    locations: [0.0, 0.55, 1.0]) else { return }
    ctx.saveGState()
    ctx.setLineWidth(1)
    ctx.addPath(path)
    ctx.replacePathWithStrokedPath()
    ctx.clip()
    ctx.drawLinearGradient(gradient, start: CGPoint(x: rect.minX, y: rect.minY),
                           end: CGPoint(x: rect.minX, y: rect.maxY), options: [])
    ctx.restoreGState()
}
