import CoreBluetooth
import Foundation

/// 一次蓝牙电量查询的结果。
enum BluetoothBatteryResult: Equatable {
    case success(Int)
    case noService               // 系统当前已连接且带电池服务的蓝牙外设里找不到这台设备
    case unavailable(String)     // 蓝牙已关闭 / 未授权 / 缺少用途说明
    case failed(String)          // 连接或读取失败（多为瞬时问题，交给扫描器重试）
}

/// 通过 CoreBluetooth 的 GATT Battery Service（0x180F / 0x2A19）读取蓝牙外设电量。
///
/// macOS 对部分 BLE 外设不会把电量写进 IORegistry（本机这把 BT5.0 KB 键盘即如此，
/// 但「系统设置 › 蓝牙」能显示电量）。这里走公开的 CoreBluetooth 接口：只查询系统
/// 当前已连接、声明了电池服务的 BLE 外设，按 `PhysicalDeviceUniqueID`（与
/// `CBPeripheral.identifier` 相同）精确匹配；读完立即取消本进程的 GATT 连接，
/// 不碰系统原有的蓝牙 HID 连接。
final class BluetoothBatteryReader: NSObject {
    static let shared = BluetoothBatteryReader()

    /// 缓存有效期：扫描器的快速重试窗口内复用上次读数，不反复建立 GATT 连接。
    static let cacheTTL: TimeInterval = 12
    static let serviceUUID = CBUUID(string: "180F")
    static let levelUUID = CBUUID(string: "2A19")

    private let queue = DispatchQueue(label: "bluetooth-battery")
    private let readLock = NSLock()
    private let stateCondition = NSCondition()
    private let readyLock = NSLock()
    private var central: CBCentralManager?           // 只在 queue 上访问
    private var centralState: CBManagerState?        // 受 stateCondition 保护
    private var readyNotified = false                // 只在 queue 上访问
    private var cache: [String: (percent: Int, at: Date)] = [:]  // 受 readLock 保护
    private var session: Session?                    // 只在 queue 上访问
    private var readyHandler: (() -> Void)?          // 受 readyLock 保护

    /// 首次变为 poweredOn 时在主线程回调一次，供扫描器立刻补扫一轮。
    /// 需在首次读取前设置；读写加锁，允许跨线程访问。
    var onReady: (() -> Void)? {
        get {
            readyLock.lock()
            defer { readyLock.unlock() }
            return readyHandler
        }
        set {
            readyLock.lock()
            readyHandler = newValue
            readyLock.unlock()
        }
    }

    /// 单次读取会话；回调都在 queue 上执行，调用线程通过信号量等待结果。
    private final class Session {
        let peripheral: CBPeripheral
        let semaphore = DispatchSemaphore(value: 0)
        var result: BluetoothBatteryResult?

        init(peripheral: CBPeripheral) {
            self.peripheral = peripheral
        }
    }

    private override init() {
        super.init()
    }

    // MARK: - 对外接口

    /// 同步读取一台蓝牙外设的电量。由扫描线程调用，内部阻塞等待（总耗时 ≤ timeout 秒）。
    func read(identifier: String, name: String, timeout: TimeInterval) -> BluetoothBatteryResult {
        readLock.lock()
        defer { readLock.unlock() }
        let key = Self.cacheKey(identifier: identifier, name: name)
        if let hit = cache[key], Date().timeIntervalSince(hit.at) < Self.cacheTTL {
            return .success(hit.percent)
        }
        guard Self.canUseBluetooth else {
            return .unavailable("需以 .app 方式启动并允许蓝牙（缺少用途说明或非 LaunchServices 启动）")
        }
        let deadline = Date().addingTimeInterval(timeout)
        guard let (central, state) = centralAndState(timeout: min(1.0, timeout)) else {
            return .failed("蓝牙尚未就绪")
        }
        switch state {
        case .poweredOn:
            break
        case .poweredOff, .unauthorized, .unsupported:
            return .unavailable(Self.describe(state))
        default:
            return .failed("蓝牙尚未就绪")
        }

        let connected = queue.sync {
            central.retrieveConnectedPeripherals(withServices: [Self.serviceUUID])
        }
        guard let peripheral = connected.first(where: {
            Self.matches(candidateID: $0.identifier.uuidString, candidateName: $0.name ?? "",
                         identifier: identifier, name: name)
        }) else {
            return .noService
        }

        let sess = Session(peripheral: peripheral)
        queue.async { [weak self] in
            guard let self else { return }
            self.session = sess
            peripheral.delegate = self
            if peripheral.state == .connected {
                peripheral.discoverServices([Self.serviceUUID])
            } else {
                central.connect(peripheral, options: nil)
            }
        }
        var result = BluetoothBatteryResult.failed("等待蓝牙响应超时")
        let wait = max(0.2, deadline.timeIntervalSinceNow)
        if sess.semaphore.wait(timeout: .now() + wait) == .success,
           let finished = sess.result {
            result = finished
        }
        queue.async { [weak self] in
            guard let self else { return }
            if self.session === sess { self.session = nil }
            if peripheral.state != .disconnected {
                central.cancelPeripheralConnection(peripheral)
            }
        }
        if case .success(let percent) = result {
            cache[key] = (percent, Date())
        }
        return result
    }

    // MARK: - 纯函数

    /// 是否具备调用 CoreBluetooth 的前置条件：
    /// 1. Info.plist 里有 `NSBluetoothAlwaysUsageDescription`；
    /// 2. 进程由 launchd / LaunchServices 启动（父进程 PID 为 1）。从终端或 IDE 直接
    ///    执行包内二进制时父进程是 shell / 宿主应用，TCC 会把隐私责任归给父进程，
    ///    而父进程没有用途说明，创建 CBCentralManager 会直接中止本进程 —— 这里提前
    ///    拒绝，保证 `--diag` 等命令行用法不崩溃；Finder、`open`、LaunchAgent 自启
    ///    的父进程都是 launchd，蓝牙功能不受影响。
    static var canUseBluetooth: Bool {
        guard Bundle.main.object(forInfoDictionaryKey: "NSBluetoothAlwaysUsageDescription") != nil else {
            return false
        }
        return getppid() == 1
    }

    /// 预热并等待蓝牙中心就绪（最多 timeout 秒）；供 `--diag` 这类一次性流程使用。
    @discardableResult
    func waitUntilReady(timeout: TimeInterval) -> Bool {
        guard Self.canUseBluetooth else { return false }
        guard let (_, state) = centralAndState(timeout: timeout) else { return false }
        return state == .poweredOn
    }

    static func cacheKey(identifier: String, name: String) -> String {
        identifier.isEmpty ? "name:\(name)" : identifier.uppercased()
    }

    /// 蓝牙外设与 HID 设备的匹配：有 `PhysicalDeviceUniqueID` 时只认 UUID（同名设备
    /// 不会串台）；没有标识才退回按设备名匹配。
    static func matches(candidateID: String, candidateName: String,
                        identifier: String, name: String) -> Bool {
        if !identifier.isEmpty {
            return candidateID.caseInsensitiveCompare(identifier) == .orderedSame
        }
        return !name.isEmpty && candidateName == name
    }

    /// Battery Level（0x2A19）只允许 0–100 的合法百分比。
    static func parseLevel(_ data: Data?) -> Int? {
        guard let value = data?.first, value <= 100 else { return nil }
        return Int(value)
    }

    private static func describe(_ state: CBManagerState) -> String {
        switch state {
        case .poweredOff: return "蓝牙已关闭"
        case .unauthorized: return "蓝牙未授权"
        case .unsupported: return "此 Mac 不支持蓝牙低功耗"
        default: return "蓝牙不可用"
        }
    }

    // MARK: - 中心设备与状态

    /// 懒创建并返回 CBCentralManager，同时等它走出 unknown 状态；超时返回 nil。
    /// `central` 属性只在自己的串行 queue 上读写；manager 创建在调用线程完成，
    /// 委托回调统一投递到 queue。
    private func centralAndState(timeout: TimeInterval)
        -> (central: CBCentralManager, state: CBManagerState)? {
        let existing = queue.sync { self.central }
        let manager: CBCentralManager
        if let existing {
            manager = existing
        } else {
            manager = CBCentralManager(delegate: self, queue: queue)
            queue.sync { self.central = manager }
        }
        stateCondition.lock()
        defer { stateCondition.unlock() }
        let deadline = Date().addingTimeInterval(timeout)
        while true {
            if let state = centralState, state != .unknown {
                return (manager, state)
            }
            if Date() >= deadline { return nil }
            _ = stateCondition.wait(until: deadline)
        }
    }

    // MARK: - 会话收尾（queue 上执行）

    private func finish(_ sess: Session, _ result: BluetoothBatteryResult) {
        guard session === sess, sess.result == nil else { return }
        sess.result = result
        sess.semaphore.signal()
    }
}

// MARK: - CBCentralManagerDelegate

extension BluetoothBatteryReader: CBCentralManagerDelegate {
    func centralManagerDidUpdateState(_ central: CBCentralManager) {
        let state = central.state
        stateCondition.lock()
        centralState = state
        stateCondition.broadcast()
        stateCondition.unlock()
        if state == .poweredOn && !readyNotified {
            readyNotified = true
            if let handler = onReady {
                DispatchQueue.main.async(execute: handler)
            }
        }
    }

    func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
        guard let sess = session, sess.peripheral === peripheral else { return }
        peripheral.discoverServices([Self.serviceUUID])
    }

    func centralManager(_ central: CBCentralManager, didFailToConnect peripheral: CBPeripheral,
                        error: Error?) {
        guard let sess = session, sess.peripheral === peripheral else { return }
        finish(sess, .failed(error?.localizedDescription ?? "连接失败"))
    }

    func centralManager(_ central: CBCentralManager, didDisconnectPeripheral peripheral: CBPeripheral,
                        error: Error?) {
        guard let sess = session, sess.peripheral === peripheral else { return }
        finish(sess, .failed(error?.localizedDescription ?? "连接已断开"))
    }
}

// MARK: - CBPeripheralDelegate

extension BluetoothBatteryReader: CBPeripheralDelegate {
    func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: Error?) {
        guard let sess = session, sess.peripheral === peripheral else { return }
        if let error {
            finish(sess, .failed(error.localizedDescription))
            return
        }
        guard let service = peripheral.services?.first(where: { $0.uuid == Self.serviceUUID }) else {
            finish(sess, .noService)
            return
        }
        peripheral.discoverCharacteristics([Self.levelUUID], for: service)
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverCharacteristicsFor service: CBService,
                    error: Error?) {
        guard let sess = session, sess.peripheral === peripheral else { return }
        if let error {
            finish(sess, .failed(error.localizedDescription))
            return
        }
        guard let level = service.characteristics?.first(where: { $0.uuid == Self.levelUUID }) else {
            finish(sess, .noService)
            return
        }
        peripheral.readValue(for: level)
    }

    func peripheral(_ peripheral: CBPeripheral, didUpdateValueFor characteristic: CBCharacteristic,
                    error: Error?) {
        guard characteristic.uuid == Self.levelUUID,
              let sess = session, sess.peripheral === peripheral else { return }
        if let error {
            finish(sess, .failed(error.localizedDescription))
            return
        }
        guard let percent = Self.parseLevel(characteristic.value) else {
            finish(sess, .failed("电量值无效"))
            return
        }
        finish(sess, .success(percent))
    }
}
