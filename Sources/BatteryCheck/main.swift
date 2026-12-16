import AppKit
import BatteryCheckKit
import Foundation

/// 2.4G Battery Check — Swift / AppKit + IOKit 原生版入口。
///
/// 用法：
///   BatteryCheck          正常启动（菜单栏图标 + 主窗口）
///   BatteryCheck --tray   静默启动：只在菜单栏驻留图标，不弹主窗口（开机自启用）
///   BatteryCheck --demo   演示模式（模拟设备数据，预览界面）
///   BatteryCheck --diag   诊断模式（导出 HID 枚举与协议探测日志）
struct LaunchOptions {
    var demo = false
    var diag = false
    var tray = false
    var debug = false

    init(arguments: [String]) {
        for arg in arguments.dropFirst() {
            switch arg {
            case "--demo": demo = true
            case "--diag": diag = true
            case "--tray": tray = true
            case "--debug": debug = true
            default: continue
            }
        }
    }
}

/// 辅助应用（无 Dock 图标）没有默认应用菜单，这里补最少的「退出 Cmd+Q / 关闭窗口 Cmd+W」。
func makeMainMenu() -> NSMenu {
    let main = NSMenu()

    let appItem = NSMenuItem()
    main.addItem(appItem)
    let appMenu = NSMenu(title: AppInfo.title)
    appItem.submenu = appMenu
    appMenu.addItem(withTitle: "隐藏 \(AppInfo.title)", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
    appMenu.addItem(.separator())
    appMenu.addItem(withTitle: "退出 \(AppInfo.title)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

    let fileItem = NSMenuItem()
    main.addItem(fileItem)
    let fileMenu = NSMenu(title: "文件")
    fileItem.submenu = fileMenu
    fileMenu.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
    return main
}

let options = LaunchOptions(arguments: CommandLine.arguments)
Log.shared.setup(debug: options.debug)

if options.diag {
    let report = Diagnostics.report()
    print(report, terminator: "")
    do {
        let url = try Diagnostics.writeReport(report)
        print("\n（诊断报告已写入 \(url.path)）")
    } catch {
        print("\n（诊断报告写入失败：\(error.localizedDescription)）")
    }
    exit(0)
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
app.mainMenu = makeMainMenu()

var instanceGuard: SingleInstance?
if !options.demo {
    // 单实例：重复双击会多开菜单栏图标和扫描线程，只允许跑一份
    let guardInstance = SingleInstance()
    if !guardInstance.acquire() {
        // 静默启动（开机自启）时不要弹框打扰，直接退出即可
        if !options.tray {
            guardInstance.notifyAlreadyRunning()
        }
        exit(0)
    }
    instanceGuard = guardInstance
}

let controller = AppController(settings: Settings(), silent: options.tray)
if options.demo {
    controller.runDemo()
} else {
    controller.run()
}
app.run()
