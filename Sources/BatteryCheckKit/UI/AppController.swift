import AppKit

/// 应用总控：扫描器接线、菜单栏图标、面板、主窗口、通知、授权轮询与主题同步。
public final class AppController: NSObject {
    private let settings: Settings
    private let silent: Bool
    private let scanner: BatteryScanner
    private let windowController: MainWindowController
    private let popup: TrayPopupController
    private let statusBar = StatusBarController()
    private var theme: Theme
    private var themeName: String
    private var lastStates: [DeviceState] = []
    private var alerted = Set<String>()
    private var silentSkipAlert: Bool
    private var accessTimer: Timer?
    private var themeTimer: Timer?
    private var restartPending = false
    private var demoMode = false

    public init(settings: Settings = Settings(), silent: Bool = false) {
        self.settings = settings
        self.silent = silent
        self.silentSkipAlert = silent
        let resolved = resolveTheme(settings.theme)
        var initial = Theme(name: resolved)
        initial.lowThreshold = settings.lowBatteryThreshold
        self.themeName = resolved
        self.theme = initial
        self.scanner = BatteryScanner()
        self.windowController = MainWindowController(settings: settings, themeName: resolved)
        self.popup = TrayPopupController(theme: initial)
        super.init()
        scanner.interval = TimeInterval(max(15, settings.refreshSeconds))
    }

    // MARK: - 装配与启动

    private func setup() {
        scanner.subscribe { [weak self] states in
            DispatchQueue.main.async { self?.handleStates(states) }
        }

        windowController.onRefresh = { [weak self] in self?.manualRefresh() }
        windowController.onQuit = { [weak self] in self?.quit() }
        windowController.onSettingsChanged = { [weak self] in self?.settingsChanged() }
        windowController.onAccess = { [weak self] in self?.openPrivacySettings() }
        windowController.onRename = { [weak self] key, name in self?.renameDevice(key: key, name: name) }

        popup.onRefresh = { [weak self] in self?.manualRefresh() }
        popup.onOpenMain = { [weak self] in self?.showWindow() }
        popup.onAccess = { [weak self] in self?.openPrivacySettings() }

        statusBar.onTogglePopup = { [weak self] in self?.togglePopup() }
        statusBar.onOpenMain = { [weak self] in self?.showWindow() }
        statusBar.onQuit = { [weak self] in self?.quit() }

        let timer = Timer(timeInterval: 5.0, repeats: true) { [weak self] _ in
            self?.checkSystemTheme()
        }
        RunLoop.main.add(timer, forMode: .common)
        themeTimer = timer
    }

    /// 正常启动：申请授权、启动扫描线程、显示主窗口（静默启动除外）。
    public func run() {
        setup()
        // 自启路径自愈：程序挪过位置时自动改写 LaunchAgent 里的参数（演示模式不碰自启配置）
        Autostart.syncPath()
        if settings.autostart && !Autostart.isEnabled() {
            Autostart.setEnabled(true)
        }
        // 读 HID 设备要「输入监控」授权：主动申请一次让系统把本应用登记进列表
        let access = inputAccess()
        logInfo("输入监控授权：\(access.rawValue)")
        if access != .granted {
            requestInputAccess()
            logInfo("已申请输入监控授权，当前状态：\(inputAccess().rawValue)")
            let timer = Timer(timeInterval: 2.0, repeats: true) { [weak self] _ in
                self?.pollAccess()
            }
            RunLoop.main.add(timer, forMode: .common)
            accessTimer = timer
        }
        // 蓝牙中心设备异步就绪（或用户刚点允许）后立刻补扫一轮，蓝牙电量无需等下一个周期
        BluetoothBatteryReader.shared.onReady = { [weak self] in self?.scanner.refreshNow() }
        scanner.start()
        if silent {
            logInfo("静默启动：主窗口保持隐藏，仅菜单栏驻留图标")
        } else {
            windowController.showWindow()
        }
    }

    /// 演示模式：不访问真实硬件，用两台模拟设备展示界面。
    public func runDemo() {
        demoMode = true
        setup()
        let demo: [(key: String, name: String, kind: String, percent: Int, conn: String)] = [
            ("320F:5088", "VGN S99 2.4G Dongle", "keyboard", 78, "2.4G"),
            ("046D:C547", "Logitech Pro X Superlight", "mouse", 94, "2.4G"),
        ]
        var states: [DeviceState] = []
        for item in demo {
            let vid = Int(item.key.prefix(4), radix: 16) ?? 0
            let pid = Int(item.key.suffix(4), radix: 16) ?? 0
            let info = DeviceInfo(key: item.key, vid: vid, pid: pid,
                                  dongleName: item.name, kind: item.kind)
            let state = DeviceState(info: info)
            state.reading = BatteryReading(percent: item.percent, status: .ok,
                                           proto: "演示", connection: item.conn)
            states.append(state)
        }
        handleStates(states)
        windowController.showWindow()
    }

    // MARK: - 数据

    func handleStates(_ states: [DeviceState]) {
        lastStates = states
        // 自定义设备名注入
        for state in states {
            let custom = settings.customNames[state.key]
            state.displayName = (custom?.isEmpty == false) ? custom : nil
        }
        presentStates(states)
        maybeRestartForAccess(states)
        checkLowBattery(Self.visibleStates(states, hideUnreported: settings.hideUnreported))
    }

    /// 按「隐藏未上报设备」设置过滤后，把同一份可见列表交给主窗口、面板与菜单栏提示。
    static func visibleStates(_ states: [DeviceState], hideUnreported: Bool) -> [DeviceState] {
        guard hideUnreported else { return states }
        return states.filter { $0.reading?.status != .noApi }
    }

    private func presentStates(_ states: [DeviceState]) {
        let visible = Self.visibleStates(states, hideUnreported: settings.hideUnreported)
        windowController.updateDevices(visible)
        popup.setStates(visible)
        updateTray(visible)
    }

    private func checkLowBattery(_ states: [DeviceState]) {
        // 静默启动（开机自启）时首轮不弹提示：这一轮里已经低电的设备记为「已知」，
        // 之后不再补弹；之后新增的低电设备仍正常提醒。
        let skipOnce = silentSkipAlert
        if skipOnce { silentSkipAlert = false }
        guard settings.lowBatteryAlert else { return }
        let threshold = settings.lowBatteryThreshold
        for state in states {
            guard let r = state.reading else { continue }
            if r.status == .ok, let percent = r.percent, !r.charging, percent <= threshold {
                if !alerted.contains(state.key) {
                    alerted.insert(state.key)
                    // 面板开着时用户正在直接看电量：记为已阅但不再弹通知，避免两层重叠
                    if !skipOnce && !popup.isVisible {
                        let name = state.displayName ?? friendlyName(state.info)
                        ToastManager.shared.show(theme: theme, title: "电量偏低",
                                                 body: "\(name) 仅剩 \(percent)%，建议充电",
                                                 percent: percent)
                    }
                }
            } else if let percent = r.percent, percent > threshold + 5 {
                alerted.remove(state.key)
            }
        }
    }

    private func renameDevice(key: String, name: String) {
        settings.setCustomName(key, name)
        for state in lastStates {
            let custom = settings.customNames[state.key]
            state.displayName = (custom?.isEmpty == false) ? custom : nil
        }
        presentStates(lastStates)
    }

    // MARK: - 菜单栏

    private func levelOf(_ state: DeviceState) -> (percent: Int?, charging: Bool) {
        guard let r = state.reading else { return (nil, false) }
        if let percent = r.percent, r.status == .ok || r.status == .sleeping {
            return (percent, r.charging)
        }
        if r.status == .sleeping, let last = state.lastPercent {
            // 休眠时拿不到新读数，沿用最后一次有效值 —— 否则设备一睡图标就跳成空电池
            return (last, false)
        }
        return (nil, false)
    }

    private func trayTooltip(_ states: [DeviceState]) -> String {
        var lines = [AppInfo.title]
        for state in states {
            let name = state.displayName ?? friendlyName(state.info)
            let (pct, charging) = levelOf(state)
            guard let r = state.reading else {
                lines.append("\(name)：等待扫描")
                continue
            }
            if let pct {
                var text = charging ? "\(pct)%（充电中）" : "\(pct)%"
                if r.status == .sleeping { text += "（休眠，上次读数）" }
                lines.append("\(name)：\(text)")
            } else if r.status == .noAccess {
                lines.append("\(name)：需要「输入监控」授权")
            } else if r.status == .noApi {
                lines.append("\(name)：设备未上报电量")
            } else {
                lines.append("\(name)：无电量数据")
            }
        }
        return lines.joined(separator: "\n")
    }

    /// 菜单栏只有一个图标：取所有设备里最低的那档电量；完全没有读数时画半透明空电池。
    private func updateTray(_ states: [DeviceState]) {
        var lowest: (percent: Int, charging: Bool)?
        for state in states {
            let (pct, charging) = levelOf(state)
            guard let pct else { continue }
            if lowest == nil || pct < lowest!.percent {
                lowest = (pct, charging)
            }
        }
        if let lowest {
            statusBar.setIcon(percent: lowest.percent, charging: lowest.charging, dim: false)
        } else {
            statusBar.setIcon(percent: nil, charging: false, dim: true)
        }
        statusBar.setTooltip(states.isEmpty ? "\(AppInfo.title)\n未检测到设备" : trayTooltip(states))
    }

    // MARK: - 面板 / 主窗口

    private func togglePopup() {
        if popup.isVisible {
            popup.hide()
            logInfo("收起电量面板")
            return
        }
        // 同一时刻只留一个窗口：主窗口正开着先收起，通知也一并收掉。
        // 面板直接用扫描线程的最新结果：点击图标不额外触发扫描，避免连点时电量读数被
        // 设备负载波动带着跳（需要立刻重读有「立即刷新」按钮）。
        windowController.hideWindow()
        ToastManager.shared.dismissAll()
        let visible = Self.visibleStates(lastStates, hideUnreported: settings.hideUnreported)
        popup.show(states: visible, anchorRect: statusBar.anchorRect)
        logInfo("打开电量面板")
    }

    private func showWindow() {
        popup.hide()
        logInfo("打开主界面")
        windowController.showWindow()
    }

    private func manualRefresh() {
        windowController.showRefreshing()
        popup.setRefreshing()
        if !demoMode { scanner.refreshNow() }
    }

    private func openPrivacySettings() {
        requestInputAccess()
        Access.openPrivacyPane()
        ToastManager.shared.show(
            theme: theme, title: "在「输入监控」里勾选本应用",
            body: "列表里没有它时，点列表下方的「+」选中本应用（本应用在 /Applications 里，可直接拖进去）")
    }

    // MARK: - 授权

    private func pollAccess() {
        let current = inputAccess()
        if current != .granted { return }
        accessTimer?.invalidate()
        accessTimer = nil
        logInfo("已获得「输入监控」授权，补扫一轮")
        restartPending = true
        scanner.refreshNow()
    }

    /// 授权到手但本轮仍读不到设备 → 需要重开进程才生效，自动重启一次。
    private func maybeRestartForAccess(_ states: [DeviceState]) {
        if !restartPending { return }
        restartPending = false
        let blocked = states.contains { $0.reading?.status == .noAccess }
        if !blocked { return }
        if !Access.relaunch() { return }
        ToastManager.shared.show(theme: theme, title: "已获得授权",
                                 body: "应用会重启一次让授权生效，稍等即可读到电量")
        logInfo("授权已生效于新进程前，安排自动重启")
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in
            self?.quit()
        }
    }

    // MARK: - 设置与主题

    private func settingsChanged() {
        scanner.interval = TimeInterval(max(15, settings.refreshSeconds))
        applyTheme(resolveTheme(settings.theme))
        // 「隐藏未上报设备」等开关立即生效，不用等下一轮扫描
        presentStates(lastStates)
    }

    private func checkSystemTheme() {
        guard settings.theme == ThemeName.auto else { return }
        let want = systemIsDark() ? ThemeName.dark : ThemeName.light
        if want != themeName { applyTheme(want) }
    }

    private func applyTheme(_ name: String) {
        themeName = name
        var next = Theme(name: name)
        next.lowThreshold = settings.lowBatteryThreshold
        theme = next
        windowController.applyTheme(name, lowThreshold: settings.lowBatteryThreshold)
        popup.applyTheme(next)
        ToastManager.shared.refreshTheme(next)
        // 菜单栏图标是模板图，不随主题换色，只需按当前数据重画一遍
        if lastStates.isEmpty {
            statusBar.setIcon(percent: nil, charging: false, dim: true)
        } else {
            updateTray(Self.visibleStates(lastStates, hideUnreported: settings.hideUnreported))
        }
    }

    // MARK: - 退出

    private func quit() {
        accessTimer?.invalidate()
        accessTimer = nil
        themeTimer?.invalidate()
        themeTimer = nil
        scanner.stop()
        NSApp.terminate(nil)
    }
}
