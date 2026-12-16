import AppKit

/// 菜单栏唯一的状态项：自绘电池图标（模板图，系统自动染黑/白）。
/// 左键打开电量面板，右键弹出原生菜单（打开主窗口 / 退出）。
final class StatusBarController: NSObject {
    static let iconWidth: CGFloat = 27

    private let statusItem: NSStatusItem
    private let menu = NSMenu()

    var onTogglePopup: (() -> Void)?
    var onOpenMain: (() -> Void)?
    var onQuit: (() -> Void)?

    override init() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        super.init()
        if let button = statusItem.button {
            button.target = self
            button.action = #selector(clicked(_:))
            button.sendAction(on: [.leftMouseUp, .rightMouseUp])
            button.imagePosition = .imageOnly
            button.setAccessibilityLabel(AppInfo.title)
        }
        menu.autoenablesItems = false
        let open = NSMenuItem(title: "打开主窗口", action: #selector(openMainAction), keyEquivalent: "")
        open.target = self
        open.isEnabled = true
        menu.addItem(open)
        menu.addItem(.separator())
        let quit = NSMenuItem(title: "退出", action: #selector(quitAction), keyEquivalent: "")
        quit.target = self
        quit.isEnabled = true
        menu.addItem(quit)
        setIcon(percent: nil, charging: false, dim: true)
        setTooltip("\(AppInfo.title)\n正在扫描…")
    }

    /// 状态栏按钮在屏幕上的矩形；面板贴着它正下方展开。
    var anchorRect: NSRect? {
        statusItem.button?.window?.frame
    }

    func setIcon(percent: Int?, charging: Bool, dim: Bool) {
        statusItem.button?.image = BatteryGlyph.templateImage(
            percent: percent, charging: charging, width: Self.iconWidth, dim: dim)
    }

    func setTooltip(_ text: String) {
        statusItem.button?.toolTip = text
    }

    @objc private func clicked(_ sender: Any?) {
        let event = NSApp.currentEvent
        let isRight = event?.type == .rightMouseUp || event?.type == .rightMouseDown
            || event?.modifierFlags.contains(.control) == true
        if isRight {
            showMenu()
        } else {
            onTogglePopup?()
        }
    }

    private func showMenu() {
        statusItem.menu = menu
        statusItem.button?.performClick(nil)
        statusItem.menu = nil
    }

    @objc private func openMainAction() { onOpenMain?() }
    @objc private func quitAction() { onQuit?() }
}
