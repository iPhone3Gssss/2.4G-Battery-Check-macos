import CoreGraphics
import Foundation

// ---------------------------------------------------------------- 空闲门控
private let inputEventTypeRaws: [UInt32] = [5, 6, 7, 22, 1, 3, 25, 10]

/// 系统键鼠空闲秒数（CoreGraphics 原生接口）。
public func idleSeconds() -> Double {
    let value = CGEventSource.secondsSinceLastEventType(.hidSystemState, eventType: CGEventType(rawValue: 0xFFFFFFFF)!)
    return max(0.0, value)
}

/// 最近一次真实输入（按键/移动/滚轮/点击）距今的秒数。
///
/// 和 `idleSeconds` 用同一个原生接口，但按事件类型分别取最小值：无线外设只在
/// 「刚被操作」的那一两秒内回电量，扫描器靠这个信号抓住窗口。
public func inputWakeupSince() -> Double {
    var best: Double?
    for raw in inputEventTypeRaws {
        let value = CGEventSource.secondsSinceLastEventType(
            .hidSystemState, eventType: CGEventType(rawValue: raw)!)
        if best == nil || value < best! { best = value }
    }
    return max(0.0, best ?? idleSeconds())
}

public func hexs(_ bytes: Data, _ limit: Int = 24) -> String {
    bytes.prefix(limit).map { String(format: "%02X", $0) }.joined(separator: " ")
}

public func hex32(_ value: Int32) -> String {
    String(format: "0x%08X", UInt32(bitPattern: value))
}

/// 一个 2.4G 电量协议。
///
/// `passive` 表示「只读」：只打开设备读现有报告，绝不往里写任何帧。
/// 扫描器对陌生品牌会先跑只读协议，再去试要写帧的厂商协议。
protocol BatteryProtocol: AnyObject {
    var name: String { get }
    var passive: Bool { get }
    func matches(_ device: DeviceInfo) -> Bool
    func query(_ device: DeviceInfo) -> BatteryReading
}

extension BatteryProtocol {
    var passive: Bool { false }
}

/// 严格按 usage 页 / 用法 / 输出长度筛厂商集合，**不做兜底**。
/// 厂商协议都要往集合里写一条帧；找不到精确匹配就返回空、报「不支持」，
/// 不能把不相干的帧写进结构完全不同的接收器。
func vendorCollections(_ device: DeviceInfo, page: Int, usage: Int? = nil,
                       minOutput: Int = 0) -> [HidInterfaceInfo] {
    device.vendorCollections
        .filter { $0.usagePage == page && (usage == nil || $0.usage == usage!) && $0.outputLen >= minOutput }
        .sorted { a, b in
            if a.outputLen != b.outputLen { return a.outputLen > b.outputLen }
            return a.inputLen > b.inputLen
        }
}

func pickVendor(_ device: DeviceInfo, page: Int, usage: Int? = nil, minOutput: Int = 0) -> HidInterfaceInfo? {
    vendorCollections(device, page: page, usage: usage, minOutput: minOutput).first
}

// ================================================================ Evision
final class EvisionProtocol: BatteryProtocol {
    let name = "Evision (VGN 键盘)"
    static let usagePage = 0xFF1C
    static let frame = Data([4, 32, 0, 26, 6] + [UInt8](repeating: 0, count: 59))
    static let window: TimeInterval = 15.0
    static let frameGap: TimeInterval = 1.5
    static let idleGate: TimeInterval = 0.3

    func matches(_ device: DeviceInfo) -> Bool {
        device.interfaces.contains { $0.usagePage == Self.usagePage && $0.isVendorCollection }
    }

    func query(_ device: DeviceInfo) -> BatteryReading {
        let colls = device.interfaces
            .filter { $0.usagePage == Self.usagePage }
            .sorted { ($0.usage == 0x92 ? 0 : 1) < ($1.usage == 0x92 ? 0 : 1) }
        guard let path = colls.first?.path else {
            return BatteryReading(status: .unsupported, proto: name)
        }
        let dev: HidDevice
        do {
            dev = try HidDevice(path: path)
        } catch {
            logWarning("evision open failed: \(error)")
            return BatteryReading(status: .error, proto: name, detail: "\(error)")
        }
        defer { dev.close() }
        let start = Date().timeIntervalSince1970
        var sent = 0
        var nextSend = 0.0
        dev.flushInput()
        while Date().timeIntervalSince1970 - start < Self.window {
            let now = Date().timeIntervalSince1970
            if now >= nextSend && idleSeconds() >= Self.idleGate {
                if !dev.write(Self.frame) {
                    return BatteryReading(status: .sleeping, proto: name,
                                          detail: "写入被拒绝（键盘可能休眠）")
                }
                sent += 1
                nextSend = Date().timeIntervalSince1970 + Self.frameGap
            }
            if let r = dev.read(size: 65, timeoutMs: 200),
               r.count >= 10, r[0] == 4, r[3] == 26 {
                let percent = Int(r[8])
                let charging = r[9] != 0
                if percent > 0 && percent <= 100 {
                    let elapsed = Date().timeIntervalSince1970 - start
                    return BatteryReading(percent: percent, charging: charging, status: .ok,
                                          proto: name, connection: "2.4G",
                                          detail: "\(sent) 帧 / \(String(format: "%.1f", elapsed))s")
                }
                logInfo("evision implausible payload: \(hexs(r))")
            }
        }
        return BatteryReading(status: .sleeping, proto: name,
                              detail: "窗口内无响应（接收器未插或键盘关机）")
    }
}

// ================================================================ 电压换算
/// 与 VGN HUB 一致的放电曲线表（mV），每档间隔代表 5%。
let batteryVoltageCurve = [3050, 3420, 3480, 3540, 3600, 3660, 3720, 3760, 3800, 3840,
                           3880, 3920, 3940, 3960, 3980, 4000, 4020, 4040, 4060, 4080, 4110]

/// 按 HUB 的 voltageToLevel 算法把电压换算为电量百分比。
public func voltageToLevel(_ voltage: Int, charging: Bool) -> Int {
    var level = 0.0
    if voltage > batteryVoltageCurve.last! {
        level = charging ? 99 : 100
    } else {
        var index = -1
        for (i, value) in batteryVoltageCurve.enumerated() where voltage < value {
            index = i
            break
        }
        if index != -1 {
            if index == 0 {
                level = 0
            } else {
                let interval = Double(batteryVoltageCurve[index] - batteryVoltageCurve[index - 1]) / 5.0
                level = Double(voltage - batteryVoltageCurve[index - 1]) / interval + Double(index - 1) * 5.0
            }
            if level == 0 || level == 15 { level += 1 }
        } else {
            level = 100
        }
    }
    return Int(level.rounded(.toNearestOrEven))
}

// ================================================================ 背赢 Beiying
final class BeiyingProtocol: BatteryProtocol {
    let name = "Beiying (VGN V108)"
    static let reportID = 19
    static let usagePage = 0xFF02
    static let usage = 0x0002

    func matches(_ device: DeviceInfo) -> Bool {
        !vendorCollections(device, page: Self.usagePage, usage: Self.usage, minOutput: 19).isEmpty
    }

    private func buildFrame(cmd: [UInt8], outLen: Int) -> Data {
        var content = [UInt8](repeating: 0, count: max(1, outLen - 1))
        for (i, byte) in cmd.enumerated() where i < content.count {
            content[i] = byte
        }
        let sum = content.dropLast().reduce(0) { $0 + Int($1) }
        content[content.count - 1] = UInt8((Self.reportID + sum) & 0xFF)
        return Data([UInt8(Self.reportID)] + content)
    }

    func query(_ device: DeviceInfo) -> BatteryReading {
        guard let coll = pickVendor(device, page: Self.usagePage, usage: Self.usage, minOutput: 19) else {
            return BatteryReading(status: .unsupported, proto: name)
        }
        let outLen = coll.outputLen
        let frame = buildFrame(cmd: [0x4A, 0x01, 0x00, 0x00, 0x00], outLen: outLen)
        var lastErr: IOReturn = 0
        for attempt in 0..<3 {
            let dev: HidDevice
            do {
                dev = try HidDevice(path: coll.path)
            } catch {
                return BatteryReading(status: .error, proto: name, detail: "\(error)")
            }
            defer { dev.close() }
            dev.flushInput()
            if !dev.write(frame) {
                lastErr = dev.lastError
                Thread.sleep(forTimeInterval: 0.15 * Double(attempt + 1))
                continue
            }
            let deadline = Date().timeIntervalSince1970 + 1.8
            while Date().timeIntervalSince1970 < deadline {
                guard let r = dev.read(size: outLen, timeoutMs: 250),
                      r.count >= 7, Int(r[0]) == Self.reportID else { continue }
                let content = Array(r.dropFirst())
                if content[0] != 0x4A { continue }
                // CRC 校验：content 末字节 = (19 + 之前各字节和) & 0xFF
                let crc = Int(content[content.count - 1])
                let calc = (Self.reportID + content.dropLast().reduce(0) { $0 + Int($1) }) & 0xFF
                if crc != calc {
                    logDebug(String(format: "beiying crc mismatch: %02X != %02X", crc, calc))
                    continue
                }
                let percent = Int(content[4])
                let charging = ((content[5] >> 4) & 0xF) == 1
                if percent <= 100 {
                    return BatteryReading(percent: percent, charging: charging && percent < 100,
                                          status: .ok, proto: name, connection: "2.4G")
                }
                logInfo("beiying implausible battery: \(hexs(r))")
            }
        }
        if reportUnsupported(lastErr) {
            return BatteryReading(status: .noApi, proto: name,
                                  detail: "接收器固件未开放电量接口")
        }
        return BatteryReading(status: .sleeping, proto: name, detail: "无响应")
    }
}

// ================================================================ VGN Ry Feature
final class RyFeatureProtocol: BatteryProtocol {
    let name = "VGN Ry Feature (VGN 无线鼠标)"
    static let usagePage = 0xFFFF
    static let cmdStatus: UInt8 = 0xF7
    static let cmdLink: UInt8 = 0xF6

    private func collection(_ device: DeviceInfo) -> HidInterfaceInfo? {
        device.vendorCollections.first { $0.usagePage == Self.usagePage && $0.featureLen >= 17 }
    }

    func matches(_ device: DeviceInfo) -> Bool {
        collection(device) != nil
    }

    private static func frame(cmd: UInt8, arg: UInt8, size: Int) -> Data {
        var body: [UInt8] = [cmd, arg, 0, 0, 0, 0, 0]
        body[6] = UInt8(255 - (body.prefix(6).reduce(0) { $0 + Int($1) } & 255))
        let pad = max(0, size - 1 - body.count)
        return Data([0x00] + body + [UInt8](repeating: 0, count: pad))
    }

    private static func read(_ dev: HidDevice, size: Int) -> Data? {
        guard let raw = dev.getFeature(reportID: 0x00, size: size), raw.count >= 4 else { return nil }
        return Data(raw.dropFirst())
    }

    func query(_ device: DeviceInfo) -> BatteryReading {
        guard let coll = collection(device) else {
            return BatteryReading(status: .unsupported, proto: name)
        }
        let size = max(coll.featureLen, 17)
        var last = BatteryReading(status: .sleeping, proto: name, detail: "无响应")
        for attempt in 0..<3 {
            if attempt > 0 { Thread.sleep(forTimeInterval: 0.12 * Double(attempt)) }
            let dev: HidDevice
            do {
                dev = try HidDevice(path: coll.path)
            } catch {
                last = BatteryReading(status: .error, proto: name, detail: "\(error)")
                continue
            }
            defer { dev.close() }
            if !dev.setFeature(Self.frame(cmd: Self.cmdStatus, arg: 0, size: size)) {
                last = BatteryReading(status: .sleeping, proto: name,
                                      detail: "写入被拒绝 \(hex32(dev.lastError))")
                continue
            }
            var data = Self.read(dev, size: size)
            if data == nil || data![0] == 0 {
                // 接收器还没和鼠标对上话，补一次链路准备
                _ = dev.setFeature(Self.frame(cmd: Self.cmdLink, arg: 5, size: size))
                _ = dev.setFeature(Self.frame(cmd: Self.cmdStatus, arg: 0, size: size))
                data = Self.read(dev, size: size)
            }
            guard let response = data, response[0] != 0 else {
                last = BatteryReading(status: .sleeping, proto: name, detail: "接收器未同步")
                continue
            }
            let level = Int(response[2])
            if level <= 100 {
                return BatteryReading(percent: level, status: .ok, proto: name, connection: "2.4G")
            }
            last = BatteryReading(status: .error, proto: name,
                                  detail: "异常回包 \(hexs(response, 12))")
            break
        }
        return last
    }
}

// ================================================================ Nordic 52
final class Nordic52Protocol: BatteryProtocol {
    let name = "Compx/Nordic 52 (VGN 鼠标)"
    static let usagePage = 0xFF02
    static let usage = 0x0002

    func matches(_ device: DeviceInfo) -> Bool {
        !vendorCollections(device, page: Self.usagePage, usage: Self.usage, minOutput: 17).isEmpty
    }

    func query(_ device: DeviceInfo) -> BatteryReading {
        guard let coll = pickVendor(device, page: Self.usagePage, usage: Self.usage, minOutput: 17) else {
            return BatteryReading(status: .unsupported, proto: name)
        }
        let size = max(coll.outputLen, coll.inputLen, 17)
        var frame = [UInt8](repeating: 0, count: size)
        frame[0] = 0x08
        frame[1] = 0x04
        frame[size - 1] = 0x49

        var last = BatteryReading(status: .sleeping, proto: name, detail: "无响应")
        var lastErr: IOReturn = 0
        for attempt in 0..<3 {
            if attempt > 0 { Thread.sleep(forTimeInterval: 0.18 * Double(attempt)) }
            let dev: HidDevice
            do {
                dev = try HidDevice(path: coll.path)
            } catch HIDError.accessDenied {
                // 系统没给「输入监控」授权：重试没有意义，直接带出去让界面提示
                return BatteryReading(status: .noAccess, proto: name,
                                      detail: "需要「输入监控」授权")
            } catch {
                last = BatteryReading(status: .error, proto: name, detail: "\(error)")
                continue
            }
            defer { dev.close() }
            var gotAny = false
            dev.flushInput()
            if !dev.write(Data(frame)) {
                lastErr = dev.lastError
                if reportUnsupported(lastErr) {
                    return BatteryReading(status: .noApi, proto: name,
                                          detail: "接收器固件未开放电量查询接口")
                }
                last = BatteryReading(status: .sleeping, proto: name,
                                      detail: "写入被拒绝 \(hex32(dev.lastError))")
                continue
            }
            let deadline = Date().timeIntervalSince1970 + 1.6
            var nextWrite = Date().timeIntervalSince1970 + 0.4
            var finished = false
            while Date().timeIntervalSince1970 < deadline {
                if let r = dev.read(size: size + 1, timeoutMs: 220), !r.isEmpty {
                    gotAny = true
                    if r.count >= 8, r[0] == 0x08, r[1] == 0x04 {
                        let rawPercent = Int(r[6])
                        let charging = r[7] == 1
                        let mv = r.count >= 10 ? (Int(r[8]) << 8) | Int(r[9]) : 0
                        // 与 VGN HUB 一致：优先用电压查表换算（固件原始百分比偏差大）
                        let percent = mv >= 3050 ? voltageToLevel(mv, charging: charging) : rawPercent
                        if percent >= 0 && percent <= 100 {
                            return BatteryReading(
                                percent: percent, charging: charging && percent < 100, status: .ok,
                                proto: name, connection: charging ? "USB" : "2.4G",
                                detail: mv != 0 ? "\(mv) mV" : "")
                        }
                        last = BatteryReading(status: .error, proto: name,
                                              detail: "异常回包 \(hexs(r))")
                        finished = true
                        break
                    }
                }
                // 窗口内补发：设备刚被唤醒时 dongle 手上可能还没有待发帧。纯读取的
                // 状态查询，重复下发没有副作用。
                if Date().timeIntervalSince1970 >= nextWrite {
                    _ = dev.write(Data(frame))
                    nextWrite = Date().timeIntervalSince1970 + 0.4
                }
            }
            if !finished {
                last = BatteryReading(status: .sleeping, proto: name, detail: "无响应")
            }
            // 整整一个窗口一个字节都没收到 = 设备在休眠，再重试也只是干等
            if !gotAny { break }
        }
        if last.status == .sleeping && reportUnsupported(lastErr) {
            return BatteryReading(status: .noApi, proto: name, detail: "接收器不支持电量查询")
        }
        return last
    }
}

// ================================================================ Nordic 54
final class Nordic54Protocol: BatteryProtocol {
    let name = "Compx/Nordic 54"
    static let usagePage = 0xFF05
    static let usage = 0x0001

    /// 必须严格按 usage 页筛：最多放宽到「同一个 usage 页、子用法不同的同方案固件」。
    private func collection(_ device: DeviceInfo) -> HidInterfaceInfo? {
        if let exact = pickVendor(device, page: Self.usagePage, usage: Self.usage, minOutput: 64) {
            return exact
        }
        return pickVendor(device, page: Self.usagePage, usage: nil, minOutput: 64)
    }

    func matches(_ device: DeviceInfo) -> Bool {
        collection(device) != nil
    }

    func query(_ device: DeviceInfo) -> BatteryReading {
        guard let coll = collection(device) else {
            return BatteryReading(status: .unsupported, proto: name)
        }
        let size = max(coll.outputLen, 64)
        var frame = [UInt8](repeating: 0, count: size)
        frame[0] = 0x72
        frame[1] = 0x07
        let dev: HidDevice
        do {
            dev = try HidDevice(path: coll.path)
        } catch {
            return BatteryReading(status: .error, proto: name, detail: "\(error)")
        }
        defer { dev.close() }
        dev.flushInput()
        if !dev.write(Data(frame)) {
            return BatteryReading(status: .sleeping, proto: name, detail: "写入被拒绝")
        }
        let deadline = Date().timeIntervalSince1970 + 2.0
        while Date().timeIntervalSince1970 < deadline {
            if let r = dev.read(size: size + 1, timeoutMs: 250),
               r.count >= 8, r[0] == 0x72, r[1] == 0x07 {
                // 先确认这是对 0x72/0x07 的应答，再在几个候选偏移里找电量；
                // 只认这条应答帧内的字节，绝不在整包里瞎找 0-100 的数。
                for offset in [6, 7, 8, 9, 10] {
                    if r.count > offset, r[offset] > 0, r[offset] <= 100 {
                        return BatteryReading(percent: Int(r[offset]), status: .ok,
                                              proto: name, connection: "2.4G")
                    }
                }
                return BatteryReading(status: .error, proto: name, detail: "异常回包 \(hexs(r))")
            }
        }
        return BatteryReading(status: .sleeping, proto: name, detail: "无响应")
    }
}

// ================================================================ Keychron
final class KeychronProtocol: BatteryProtocol {
    let name = "Keychron Ultra-Link"
    static let vid = 0x3434
    static let pids: Set<Int> = [0xD028, 0xD048]
    static let vendorInterface = 4
    static let reportIDCommand: UInt8 = 0xB3
    static let reportIDResponse: UInt8 = 0xB4
    static let commandStatus: UInt8 = 0x06
    static let batteryOffset = 20
    static let reportSize = 64

    func matches(_ device: DeviceInfo) -> Bool {
        device.vid == Self.vid && Self.pids.contains(device.pid)
    }

    func query(_ device: DeviceInfo) -> BatteryReading {
        let colls = device.vendorCollections
        var coll = colls.first { $0.interfaceNumber == Self.vendorInterface }
        if coll == nil, !colls.isEmpty {
            coll = colls.sorted { $0.outputLen > $1.outputLen }.first
        }
        guard let coll else {
            return BatteryReading(status: .unsupported, proto: name)
        }
        let req = Data([Self.reportIDCommand, Self.commandStatus]
            + [UInt8](repeating: 0, count: Self.reportSize - 2))
        let dev: HidDevice
        do {
            dev = try HidDevice(path: coll.path)
        } catch {
            return BatteryReading(status: .error, proto: name, detail: "\(error)")
        }
        defer { dev.close() }
        for attempt in 0..<3 {
            if attempt > 0 { Thread.sleep(forTimeInterval: 0.1) }
            if !dev.setFeature(req) { continue }
            guard let r = dev.read(size: Self.reportSize + 1, timeoutMs: 500) else { continue }
            if r.count > Self.batteryOffset, r[0] == Self.reportIDResponse, r[1] == Self.commandStatus {
                let level = Int(r[Self.batteryOffset])
                if level <= 100 {
                    return BatteryReading(percent: level, status: .ok,
                                          proto: name, connection: "2.4G")
                }
            }
        }
        return BatteryReading(status: .sleeping, proto: name, detail: "无有效回包")
    }
}

// ================================================================ Logitech HID++
final class LogitechHidppProtocol: BatteryProtocol {
    let name = "Logitech HID++"
    static let vid = 0x046D
    static let receiverPIDs: Set<Int> = [
        0xC548, 0xC52B, 0xC532, 0xC52F, 0xC518, 0xC51A, 0xC51B, 0xC521,
        0xC525, 0xC526, 0xC52E, 0xC531, 0xC534, 0xC535, 0xC537, 0xC539,
        0xC53A, 0xC53D, 0xC53F, 0xC541, 0xC545, 0xC547, 0xC54D,
    ]
    static let swids = [0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F]
    static let featureRoot = 0x0000
    static let featureUnified = 0x1004
    static let featureStatus = 0x1000
    static let featureVoltage = 0x1001
    static let batteryFeatures = [featureUnified, featureStatus, featureVoltage]
    static let registerBatteryCharge = 0x0D
    static let voltageCurve: [(mv: Int, percent: Int)] = [
        (4186, 100), (4067, 90), (3989, 80), (3922, 70), (3859, 60),
        (3811, 50), (3778, 40), (3751, 30), (3717, 20), (3671, 10),
        (3646, 5), (3579, 2), (3500, 0),
    ]
    static let onCharger: Set<Int> = [1, 2, 3, 4]
    static let timeout: TimeInterval = 1.2        // 覆盖无线设备唤醒后的首个回包（实测 ~1.0s）
    static let pingTimeout: TimeInterval = 1.2    // 1 号槽探测
    static let quickPing: TimeInterval = 0.4      // 2~6 号槽、0xFF 兜底
    static let featureName = 0x0005

    /// path#slot -> 设备自报名字。名字不会变，读到一次就一直用。
    private var names: [String: String] = [:]

    func matches(_ device: DeviceInfo) -> Bool {
        if device.vid != Self.vid { return false }
        if Self.receiverPIDs.contains(device.pid) { return true }
        return device.vendorCollections.contains { $0.usagePage == 0xFF00 }
    }

    // ---- 底层通道 ----
    private func openChannel(_ device: DeviceInfo) -> [HidDevice]? {
        var short: HidInterfaceInfo?
        var long: HidInterfaceInfo?
        for item in device.vendorCollections where item.usagePage == 0xFF00 {
            if item.usage == 0x0001 && item.inputLen >= 7 && short == nil { short = item }
            if item.usage == 0x0002 && item.inputLen >= 20 { long = item }
        }
        if long == nil { // 退化：任意 ff00 集合
            let ff = device.vendorCollections.filter { $0.usagePage == 0xFF00 }
            guard !ff.isEmpty else { return nil }
            long = ff.sorted { $0.inputLen > $1.inputLen }.first
        }
        guard let long else { return nil }
        var opened: [HidDevice] = []
        do {
            opened.append(try HidDevice(path: long.path))
        } catch {
            return nil
        }
        if let short, short.path != long.path, let second = try? HidDevice(path: short.path) {
            opened.append(second)
        }
        return opened
    }

    private func request(_ devs: [HidDevice], index: Int, feature: Int, function: Int,
                         params: [Int] = [], timeout: TimeInterval? = nil) -> [Int]? {
        let swid = Self.swids[Int(Date().timeIntervalSince1970 * 10) % Self.swids.count]
        let fn = (function << 4) | swid
        let req = [0x11, index, feature, fn] + params
        let frame = Data((req + [Int](repeating: 0, count: max(0, 20 - req.count))).prefix(20).map { UInt8($0 & 0xFF) })
        _ = devs[0].write(frame)
        let deadline = Date().timeIntervalSince1970 + (timeout ?? Self.timeout)
        while Date().timeIntervalSince1970 < deadline {
            for dev in devs {
                guard let r = dev.read(size: 64, timeoutMs: 60),
                      r.count >= 5, Int(r[1]) == index else { continue }
                if (r[2] == 0x8F || r[2] == 0xFF), r.count >= 6, Int(r[3]) == feature, Int(r[4]) == fn {
                    return nil
                }
                if Int(r[2]) == feature, Int(r[3]) == fn {
                    return Array(r[4...]).map { Int($0) }
                }
            }
            Thread.sleep(forTimeInterval: 0.005)
        }
        return nil
    }

    private func readRegister(_ devs: [HidDevice], index: Int, register: Int,
                              timeout: TimeInterval? = nil) -> [Int]? {
        guard devs.count >= 2 else { return nil }
        _ = devs[1].write(Data([0x10, UInt8(index & 0xFF), 0x81, UInt8(register & 0xFF), 0, 0, 0]))
        let deadline = Date().timeIntervalSince1970 + (timeout ?? Self.timeout)
        while Date().timeIntervalSince1970 < deadline {
            for dev in devs {
                guard let r = dev.read(size: 64, timeoutMs: 60),
                      r.count >= 4, Int(r[1]) == index else { continue }
                if (r[2] == 0x8F || r[2] == 0xFF), r.count >= 6, r[3] == 0x81, Int(r[4]) == register {
                    return nil
                }
                if r[2] == 0x81, Int(r[3]) == register {
                    return Array(r[4...]).map { Int($0) }
                }
            }
            Thread.sleep(forTimeInterval: 0.005)
        }
        return nil
    }

    static func voltageToPercent(_ mv: Int) -> Int {
        let curve = Self.voltageCurve
        if mv >= curve[0].mv { return 100 }
        for index in 0..<(curve.count - 1) {
            let high = curve[index]
            let low = curve[index + 1]
            if mv >= low.mv {
                let value = Double(low.percent)
                    + Double(mv - low.mv) * Double(high.percent - low.percent) / Double(high.mv - low.mv)
                return Int(value.rounded(.toNearestOrEven))
            }
        }
        return 0
    }

    func query(_ device: DeviceInfo) -> BatteryReading {
        guard let devs = openChannel(device) else {
            return BatteryReading(status: .error, proto: name, detail: "无法打开通道")
        }
        defer { devs.forEach { $0.close() } }
        for dev in devs { dev.flushInput() }
        // 1 号槽是绝大多数接收器里那颗设备的槽位（G304 就在这里），先给足超时；
        // 2~6 号槽用短超时扫，空槽位只能靠超时放过。
        for slot in 1...6 {
            let pong = request(devs, index: slot, feature: Self.featureRoot, function: 1,
                               timeout: slot == 1 ? Self.pingTimeout : Self.quickPing)
            if pong == nil { continue }
            if let reading = readSlot(devs, slot: slot) {
                syncDeviceName(devs, slot: slot, device: device)
                return reading
            }
        }
        // 兜底：个别接收器把能力挂在 0xFF（接收器自身），超时给短。
        if let reading = readSlot(devs, slot: 0xFF, timeout: Self.quickPing) {
            return reading
        }
        return BatteryReading(status: .sleeping, proto: name,
                              detail: "接收器在线但无设备响应（设备可能休眠）")
    }

    /// 把设备自报的名字同步到 DeviceInfo（含类型重判），每个设备只读一次。
    private func syncDeviceName(_ devs: [HidDevice], slot: Int, device: DeviceInfo) {
        let key = "\(devs[0].path)#\(slot)"
        if let cached = names[key] {
            _ = applyReportedName(device, cached)
            return
        }
        let name = readName(devs, slot: slot)
        if name.isEmpty { return } // 没读到就下次再试，别把空名字缓存住
        names[key] = name
        _ = applyReportedName(device, name)
    }

    /// 读 HID++ 2.0 DEVICE_NAME：先问长度，再按 16 字符一包取回。
    /// 任何一包没回来就返回空串（宁可下次重读，也不要缓存半截名字）。
    private func readName(_ devs: [HidDevice], slot: Int, timeout: TimeInterval? = nil) -> String {
        guard let featureIndex = request(devs, index: slot, feature: Self.featureRoot, function: 0,
                                         params: [Self.featureName >> 8, Self.featureName & 0xFF],
                                         timeout: timeout)?.first,
              featureIndex != 0 else { return "" }
        guard let head = request(devs, index: slot, feature: featureIndex, function: 0, timeout: timeout),
              let length = head.first, (1...96).contains(length) else { return "" }
        var raw = [UInt8]()
        var offset = 0
        while offset < length {
            guard let chunk = request(devs, index: slot, feature: featureIndex, function: 1,
                                      params: [offset], timeout: timeout), !chunk.isEmpty else { return "" }
            raw.append(contentsOf: chunk.prefix(16).map { UInt8($0 & 0xFF) })
            offset += 16
        }
        if raw.count < length { return "" }
        var bytes = Array(raw.prefix(length))
        if let zero = bytes.firstIndex(of: 0) { bytes = Array(bytes[..<zero]) }
        return String(decoding: bytes, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// 问一个槽位的电量：先 2.0（电量类特性），再 1.0（电量寄存器）。
    private func readSlot(_ devs: [HidDevice], slot: Int, timeout: TimeInterval? = nil) -> BatteryReading? {
        for feature in Self.batteryFeatures {
            // 特性 ID 大端：发成小端设备会回 featureIndex=0，看着像「不支持电量」
            guard let featureIndex = request(devs, index: slot, feature: Self.featureRoot, function: 0,
                                             params: [feature >> 8, feature & 0xFF],
                                             timeout: timeout)?.first,
                  featureIndex != 0 else { continue }
            let function = feature == Self.featureUnified ? 1 : 0
            guard let payload = request(devs, index: slot, feature: featureIndex, function: function, timeout: timeout),
                  !payload.isEmpty else { continue }
            let (percent, charging) = parse(feature, payload)
            if let percent {
                return BatteryReading(percent: percent, charging: charging, status: .ok,
                                      proto: name, connection: "2.4G")
            }
        }
        // HID++ 1.0 退化（老款 Unifying 设备把电量放在寄存器 0x0D）
        if let payload = readRegister(devs, index: slot, register: Self.registerBatteryCharge, timeout: timeout),
           let first = payload.first, first > 0, first <= 100 {
            let high = payload.count > 2 ? (payload[2] & 0xF0) : 0
            let charging = high == 0x50 || high == 0x90
            return BatteryReading(percent: first, charging: charging, status: .ok,
                                  proto: name + " 1.0", connection: "2.4G")
        }
        return nil
    }

    private func parse(_ feature: Int, _ payload: [Int]) -> (Int?, Bool) {
        var percent: Int?
        var charging = false
        if feature == Self.featureUnified {
            if payload.count >= 3 { charging = Self.onCharger.contains(payload[2]) }
            if let first = payload.first, first > 0, first <= 100 { percent = first }
        } else if feature == Self.featureStatus {
            // 0x1000 布局：byte0 = 电量%，byte1 = 充电状态
            // （0 放电 / 1 充电中 / 2 即将充满 / 3 已充满 / 4 慢充 / 5 电池异常）。
            // G304 这类装 AA 电池的设备在这一位回 0x32（不在状态表里），所以只有
            // 落在合法范围内才采信，否则退回看 byte2。
            if let first = payload.first, first > 0, first <= 100 { percent = first }
            if payload.count >= 2 && payload[1] <= 5 {
                charging = Self.onCharger.contains(payload[1])
            } else if payload.count >= 3 {
                charging = Self.onCharger.contains(payload[2])
            }
        } else if feature == Self.featureVoltage {
            if payload.count >= 2 {
                let mv = (payload[0] << 8) | payload[1]
                if mv >= 2500 { percent = Self.voltageToPercent(mv) }
                if payload.count >= 3 { charging = (payload[2] & 0x80) != 0 }
            }
        }
        return (percent, charging)
    }
}

// ================================================================ Realtek 推送
final class RealtekPushProtocol: BatteryProtocol {
    let name = "Realtek 推送"
    let passive = true // 只监听推送，一个字节都不往里写
    static let usagePage = 0xFF01
    static let reportID: UInt8 = 0x13
    static let subtype: UInt8 = 0x1D
    static let watch: TimeInterval = 8.0

    /// 推送通道的判据只留一份，matches 与 query 共用，避免两处筛法漂移。
    private static func collections(_ device: DeviceInfo) -> [HidInterfaceInfo] {
        device.vendorCollections.filter { $0.usagePage == usagePage && $0.inputLen >= 16 }
    }

    func matches(_ device: DeviceInfo) -> Bool {
        !Self.collections(device).isEmpty
    }

    func query(_ device: DeviceInfo) -> BatteryReading {
        let colls = Self.collections(device)
        guard let coll = colls.first else {
            return BatteryReading(status: .unsupported, proto: name)
        }
        let dev: HidDevice
        do {
            dev = try HidDevice(path: coll.path)
        } catch {
            return BatteryReading(status: .error, proto: name, detail: "\(error)")
        }
        defer { dev.close() }
        dev.flushInput()
        let start = Date().timeIntervalSince1970
        while Date().timeIntervalSince1970 - start < Self.watch {
            guard let r = dev.read(size: coll.inputLen + 1, timeoutMs: 300),
                  r.count >= 16, r[0] == Self.reportID, r[1] == Self.subtype else { continue }
            let decoded = r.map { $0 ^ 0xFF }
            let percent = Int(decoded[5])
            let wired = decoded[4] == 1
            if percent <= 100 {
                return BatteryReading(percent: percent, charging: wired && percent < 100,
                                      status: .ok, proto: name,
                                      connection: wired ? "USB" : "2.4G")
            }
        }
        return BatteryReading(status: .sleeping, proto: name, detail: "未收到推送")
    }
}

// ================================================================ 蓝牙 GATT 电池
/// 蓝牙（BLE）HID 设备的电量：走 CoreBluetooth GATT Battery Service（0x180F/0x2A19）。
final class BluetoothBatteryProtocol: BatteryProtocol {
    let name = "蓝牙 GATT 电池服务"
    let passive = true // 只读 GATT 特征，不写设备
    static let timeout: TimeInterval = 4.0

    func matches(_ device: DeviceInfo) -> Bool {
        device.isBluetooth
    }

    func query(_ device: DeviceInfo) -> BatteryReading {
        let result = BluetoothBatteryReader.shared.read(
            identifier: device.bluetoothID ?? "", name: device.dongleName, timeout: Self.timeout)
        switch result {
        case .success(let percent):
            return BatteryReading(percent: percent, charging: false, status: .ok, proto: name,
                                  connection: "蓝牙", detail: "GATT 0x2A19")
        case .noService:
            return BatteryReading(status: .noApi, proto: name, connection: "蓝牙",
                                  detail: "未找到已连接的电池服务（0x180F）")
        case .unavailable(let reason):
            return BatteryReading(status: .unsupported, proto: name, connection: "蓝牙",
                                  detail: reason)
        case .failed(let reason):
            return BatteryReading(status: .sleeping, proto: name, connection: "蓝牙",
                                  detail: reason)
        }
    }
}

// ================================================================ 通用 HID 电池
final class GenericBatteryProtocol: BatteryProtocol {
    let name = "标准 HID 电池"
    let passive = true // 只 GetValue/GetReport，不写设备

    func matches(_ device: DeviceInfo) -> Bool {
        device.interfaces.contains { hasBatteryUsage($0.path) }
    }

    func query(_ device: DeviceInfo) -> BatteryReading {
        for item in device.interfaces where hasBatteryUsage(item.path) {
            if let level = readBatteryStrength(item.path), (0...100).contains(level) {
                // 系统只给电量、不给充电状态；读不到就不猜
                return BatteryReading(percent: level, status: .ok, proto: name,
                                      connection: Self.connection(device))
            }
        }
        return BatteryReading(status: .sleeping, proto: name, detail: "无电池数据")
    }

    /// 带厂商集合的是接收器（2.4G），纯标准 HID 的当有线；蓝牙设备单独标注。
    private static func connection(_ device: DeviceInfo) -> String {
        if device.isBluetooth { return "蓝牙" }
        return device.vendorCollections.isEmpty ? "USB" : "2.4G"
    }
}

// ---------------------------------------------------------------- 注册表
// 顺序就是尝试顺序：先把帧格式特征最强的厂商协议试一遍，标准 HID 电池放最后 ——
// 它是唯一与厂商无关的读法，但对不合规固件最容易给出误导性的值，所以只当兜底。
// 蓝牙 GATT 只匹配蓝牙设备，放在首位让蓝牙设备优先走系统 GATT 电池服务。
// 陌生品牌会被扫描器按 passive 重排成「只读协议优先」。
let HID_PROTOCOLS: [BatteryProtocol] = [
    BluetoothBatteryProtocol(),
    BeiyingProtocol(),
    EvisionProtocol(),
    RyFeatureProtocol(),
    Nordic52Protocol(),
    Nordic54Protocol(),
    KeychronProtocol(),
    LogitechHidppProtocol(),
    RealtekPushProtocol(),
    GenericBatteryProtocol(),
]
