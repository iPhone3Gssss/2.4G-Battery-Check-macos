import Foundation

/// 设备状态（rawValue 与诊断输出 / 日志保持一致）。
public enum DeviceStatus: String {
    case ok                 // 正常读到电量
    case sleeping           // 设备休眠/链路断开（写不进去）
    case unsupported        // 未识别协议
    case error              // 读取失败
    case noApi = "no_api"   // 设备/固件未开放电量接口（含蓝牙未提供电池服务）
    case noAccess = "no_access" // 系统没给「输入监控」授权，HID 设备打不开
}

/// 一次电量读取结果。
public struct BatteryReading {
    public var percent: Int?
    public var charging: Bool
    public var status: DeviceStatus
    public var proto: String
    public var connection: String   // "2.4G" / "USB" / "蓝牙"
    public var detail: String       // 附加信息（电压、耗时等，只进日志与诊断）

    public var ok: Bool { status == .ok && percent != nil }

    public init(percent: Int? = nil, charging: Bool = false, status: DeviceStatus = .ok,
                proto: String = "", connection: String = "2.4G", detail: String = "") {
        self.percent = percent
        self.charging = charging
        self.status = status
        self.proto = proto
        self.connection = connection
        self.detail = detail
    }
}

/// 一个物理设备（同一 VID/PID 的多个 HID 接口合并）。
public final class DeviceInfo {
    public let key: String
    public let vid: Int
    public let pid: Int
    public var dongleName: String
    public var interfaces: [HidInterfaceInfo]
    public var kind: String

    public init(key: String, vid: Int, pid: Int, dongleName: String = "",
                interfaces: [HidInterfaceInfo] = [], kind: String = "other") {
        self.key = key
        self.vid = vid
        self.pid = pid
        self.dongleName = dongleName
        self.interfaces = interfaces
        self.kind = kind
    }

    /// 带厂商 usage 页（>=0xFF00）的集合。
    /// 挑选集合的活交给 `vendorCollections`：它要求「页 + 用法 + 输出长度」三者
    /// 精确匹配，找不到就返回空，设备级不提供「随便挑一个」的兜底。
    public var vendorCollections: [HidInterfaceInfo] {
        interfaces.filter(\.isVendorCollection)
    }

    /// 是否为蓝牙 HID 设备（任一接口的 Transport 以 Bluetooth 开头）。
    public var isBluetooth: Bool {
        interfaces.contains(where: \.isBluetooth)
    }

    /// 蓝牙外设唯一标识：与 CoreBluetooth 的 `CBPeripheral.identifier` 相同；
    /// 个别设备没有这个属性时返回 nil，读取端会退回按产品名匹配。
    public var bluetoothID: String? {
        interfaces.first(where: { $0.isBluetooth && !$0.physicalDeviceID.isEmpty })?.physicalDeviceID
    }
}

public func deviceTableKey(vid: Int, pid: Int) -> Int {
    ((vid & 0xFFFF) << 16) | (pid & 0xFFFF)
}

/// 已知 VGN / 常见设备型号表（型号 -> (名称, 类型)）。
public let KNOWN_DEVICES: [Int: (name: String, kind: String)] = {
    var table: [Int: (name: String, kind: String)] = [:]
    func add(_ vid: Int, _ pid: Int, _ name: String, _ kind: String) {
        table[deviceTableKey(vid: vid, pid: pid)] = (name, kind)
    }
    // VGN 键盘（Evision 方案）
    add(0x320F, 0x5088, "VGN S99 2.4G Dongle", "keyboard")
    add(0x320F, 0x5055, "VGN S99 有线", "keyboard")
    // VGN 鼠标（Compx/Nordic 方案）
    add(0x3554, 0xF503, "VGN F1 Pro 接收器", "mouse")
    add(0x3554, 0xF502, "VGN F1 Pro 有线", "mouse")
    add(0x3554, 0xFB3E, "VGN F2 Pro Max 接收器", "mouse")
    add(0x3554, 0xFB3D, "VGN F2 Pro Max 有线", "mouse")
    add(0x3554, 0xFB49, "VGN 蜻蜓 F2 Ultra+ 接收器", "mouse")
    add(0x3554, 0xF58A, "VXE R1 Pro Max 接收器", "mouse")
    add(0x3554, 0xF58E, "VXE R1 SE+ 接收器", "mouse")
    // VGN 蜻蜓系列（391D）
    add(0x391D, 0x1A05, "Dragonfly 3 Master+ 2.4G Dongle", "mouse")
    add(0x391D, 0x1A25, "Dragonfly 3 Ultra 2.4G Dongle", "mouse")
    add(0x391D, 0x1028, "Dragonfly 3 Ultra（有线）", "mouse")
    // VGN V108 键盘（391D）
    add(0x391D, 0x2A02, "VGN V108 2.4G Dongle", "keyboard")
    // 新盟（SUNSONG）XM-RF87 2.4G 键盘接收器：固件不提供电量通道，只登记型号，
    // 让界面如实显示「未开放」，不猜数值。
    add(0x25A7, 0xFA70, "新盟 XM-RF87 2.4G 接收器", "keyboard")
    // Keychron
    add(0x3434, 0xD028, "Keychron Ultra-Link 8K 接收器", "keyboard")
    add(0x3434, 0xD048, "Keychron M5", "keyboard")
    // 金运 KINYO GX-01 2.4G 耳机（THI Headphone）
    add(0x4C4A, 0x4155, "金运 GX-01 2.4G 耳机", "headset")
    // 罗技 Lightspeed
    add(0x046D, 0xC547, "Logitech USB Receiver", "mouse")
    return table
}()

public let VENDOR_NAMES: [Int: String] = [
    0x320F: "VGN",
    0x3554: "VGN/VXE",
    0x391D: "VGN",
    0x373B: "ATK/VXE",
    0x3434: "Keychron",
    0x046D: "Logitech",
    0x260D: "Dareu",
    0x33E4: "G-Wolves",
    0x4C4A: "金运 KINYO",
]

/// 按产品名/设备自报名字里的关键词判类型；判不出来返回 nil。
public func kindFromName(_ name: String) -> String? {
    let text = name.lowercased()
    let rules: [([String], String)] = [
        (["headset", "headphone", "earbud", "耳机"], "headset"),
        // 蜻蜓 / 猎鹰系列只出鼠标，产品名里并不会出现 "mouse" 字样
        (["mouse", "鼠标", "dragonfly", "蜻蜓", "falcon", "猎鹰"], "mouse"),
        (["keyboard", "键盘"], "keyboard"),
    ]
    for (words, kind) in rules where words.contains(where: { text.contains($0) }) {
        return kind
    }
    return nil
}

/// 判断设备类型：型号表 -> 产品名关键词 -> 接口能力兜底。
///
/// 2.4G 接收器几乎都是复合设备，同一份描述符里同时挂着键盘接口（0x01:0x06）和
/// 鼠标接口（0x01:0x02），先后顺序由固件决定。兜底判据天然不可靠（罗技接收器两个
/// 接口都有，实际插的是鼠标），能读到设备自报名字时优先用 `applyReportedName` 覆盖。
public func guessKind(_ device: DeviceInfo) -> String {
    if let known = KNOWN_DEVICES[deviceTableKey(vid: device.vid, pid: device.pid)] {
        return known.kind
    }
    if let kind = kindFromName(device.dongleName) {
        return kind
    }
    let usages = Set(device.interfaces.map { "\($0.usagePage):\($0.usage)" })
    if usages.contains("1:6") { return "keyboard" }
    if usages.contains("1:2") { return "mouse" }
    return "other"
}

private let genericDongleNames: Set<String> = [
    "2.4g wireless receiver", "usb receiver", "2.4g receiver",
    "wireless receiver", "receiver", "2.4g dongle",
]

private let nameTailWords = [
    " wireless gaming mouse", " lightspeed wireless mouse",
    " wireless gaming keyboard", " wireless keyboard", " gaming mouse",
    " gaming keyboard", " wireless mouse", " wireless keyboard",
]

/// 把设备自报的长名字收成「型号 + 技术代次」；收不动就原样返回。
public func shortDeviceName(_ name: String) -> String {
    let text = name.trimmingCharacters(in: .whitespacesAndNewlines)
    let low = text.lowercased()
    for tail in nameTailWords where low.hasSuffix(tail) {
        let head = String(text.prefix(text.count - tail.count)).trimmingCharacters(in: .whitespaces)
        if head.count >= 4 {
            return head
        }
        break
    }
    return text
}

/// 学到的设备自报名字记忆表：device.key -> 全名。
///
/// 枚举每轮都新建 DeviceInfo，而自报名字只有「读电量成功」那一轮才拿得到。
/// 不记住的话，设备一休眠就退回兜底判据，插着的鼠标会被画回键盘图标、标题也从
/// "G304 Lightspeed" 变回 "USB Receiver"。用锁保护，扫描器与测试都可访问。
public final class DeviceNamer {
    public static let shared = DeviceNamer()
    private let lock = NSLock()
    private var learned: [String: String] = [:]

    private init() {}

    private func applyName(_ device: DeviceInfo, fullName: String) {
        if let kind = kindFromName(fullName) {
            device.kind = kind
        }
        device.dongleName = shortDeviceName(fullName)
    }

    /// 用设备自报的名字（HID++ 的 DEVICE_NAME）替换泛化的接收器名。
    /// 已经有具体型号名的不覆盖（USB 直连设备的产品串比自报名更准）。
    public func applyReportedName(_ device: DeviceInfo, _ fullName: String) -> Bool {
        let name = fullName.trimmingCharacters(in: .whitespacesAndNewlines)
        if name.isEmpty { return false }
        let current = device.dongleName.trimmingCharacters(in: .whitespacesAndNewlines)
        if !current.isEmpty && !genericDongleNames.contains(current.lowercased()) {
            return false
        }
        lock.lock()
        learned[device.key] = name
        lock.unlock()
        applyName(device, fullName: name)
        return true
    }

    /// 把上次学到的自报名字套回新枚举出来的 DeviceInfo；没学过返回 false。
    public func applyLearnedName(_ device: DeviceInfo) -> Bool {
        lock.lock()
        let name = learned[device.key]
        lock.unlock()
        guard let name else { return false }
        applyName(device, fullName: name)
        return true
    }

    /// 仅供测试清空记忆表。
    public func reset() {
        lock.lock()
        learned.removeAll()
        lock.unlock()
    }
}

public func applyReportedName(_ device: DeviceInfo, _ fullName: String) -> Bool {
    DeviceNamer.shared.applyReportedName(device, fullName)
}

public func applyLearnedName(_ device: DeviceInfo) -> Bool {
    DeviceNamer.shared.applyLearnedName(device)
}

/// 设备的显示名称：泛化接收器名让位给型号表，型号表没有再看厂商名。
public func friendlyName(_ device: DeviceInfo) -> String {
    let name = device.dongleName.trimmingCharacters(in: .whitespacesAndNewlines)
    let known = KNOWN_DEVICES[deviceTableKey(vid: device.vid, pid: device.pid)]
    if !name.isEmpty && !(known != nil && genericDongleNames.contains(name.lowercased())) {
        return name
    }
    if let known { return known.name }
    if let vendor = VENDOR_NAMES[device.vid] {
        return "\(vendor) 设备"
    }
    return "USB 设备 \(device.key)"
}
