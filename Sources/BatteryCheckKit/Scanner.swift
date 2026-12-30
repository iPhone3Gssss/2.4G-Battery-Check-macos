import Foundation

/// 运行时设备状态。
final class DeviceState {
    var info: DeviceInfo
    var reading: BatteryReading?
    var proto: BatteryProtocol?     // 上次成功的协议
    /// 用户自定义的设备名（由 UI 按 settings 注入）。
    var displayName: String?
    /// 最后一次读到的有效电量。不能直接用 reading.percent 当缓存：每轮新读数会
    /// 覆盖 reading，一旦某轮读不到（休眠 -> None），缓存就断了。
    var lastPercent: Int?
    /// 连续多少轮「什么都没读到」，用来区分「设备在休眠」和「固件根本没有电量通道」。
    var misses: Int = 0
    /// 显示用电量平滑器：平滑掉电压采样的短时抖动。
    var stabilizer = PercentStabilizer()

    var key: String { info.key }

    init(info: DeviceInfo) {
        self.info = info
    }
}

/// 电量百分比平滑器。
///
/// 由电压换算的电量对小电压波动极敏感（VGN 鼠标约 4mV 对应 1%，设备一动负载
/// 就会把电压拉低几十毫伏），直接显示会看到 82/86/90 快速跳动。这里做两件事：
/// 1. 按时间衰减的指数平滑（单次采样权重封顶 20%，连点产生的密集样本压不动结果）；
/// 2. 新值必须持续一段时间才写进显示：差 2% 以上保持 15 秒，1% 的缓慢漂移保持 60 秒；
///    中途样本回来或候选变化就重新计时，单次毛刺不会改变显示。
struct PercentStabilizer {
    private(set) var displayed: Int?
    private var filtered: Double?
    private var lastSampleAt: TimeInterval = 0
    private var pendingDirection: Int?
    private var pendingSince: TimeInterval = 0

    static let timeConstant: TimeInterval = 20
    static let maxAlpha: Double = 0.2
    static let fastHold: TimeInterval = 15
    static let slowHold: TimeInterval = 60

    mutating func feed(_ sample: Int, at time: TimeInterval) -> Int {
        let clamped = min(100, max(0, sample))
        guard let current = displayed, let oldFiltered = filtered else {
            displayed = clamped
            filtered = Double(clamped)
            lastSampleAt = time
            return clamped
        }
        let dt = max(0, time - lastSampleAt)
        lastSampleAt = time
        let alpha = min(Self.maxAlpha, 1 - exp(-dt / Self.timeConstant))
        let smoothed = oldFiltered + alpha * (Double(clamped) - oldFiltered)
        filtered = smoothed
        if clamped == current {
            pendingDirection = nil
            return current
        }
        let candidate = Int(smoothed.rounded())
        if candidate == current {
            pendingDirection = nil
            return current
        }
        let direction = candidate < current ? -1 : 1
        if pendingDirection != direction {
            pendingDirection = direction
            pendingSince = time
        }
        let hold = abs(candidate - current) >= 2 ? Self.fastHold : Self.slowHold
        if time - pendingSince >= hold {
            displayed = candidate
            pendingDirection = nil
        }
        return displayed ?? current
    }
}

private final class ScanResultBox {
    var states: [DeviceState]?
}

/// 扫描调度器（线程安全）。UI 通过 subscribe 获取结果回调。
class BatteryScanner {
    /// 单轮扫描硬超时：超过就放弃本轮（HID 打开/读取偶尔会被系统挂起卡住）。
    /// 实例属性便于测试注入更短的超时。
    var scanTimeout: TimeInterval = 45.0
    /// 输入活动采样间隔（只读系统空闲计数，几乎零开销）。
    static let inputPoll: TimeInterval = 0.25
    /// 空闲小于这个秒数 = 外设很可能刚被操作过（无线外设此刻才回电量）。
    static let activeIdle: TimeInterval = 1.2
    /// 从静止被操作的那一下：视为「外设刚被唤醒」，立刻补扫并在窗口内按快间隔连补。
    static let wakeBurst: TimeInterval = 4.0
    static let activeInterval: TimeInterval = 1.5
    /// 设备休眠但用户不在：仍用较短间隔，保证回来动一下就能很快恢复显示。
    static let sleepingInterval: TimeInterval = 20.0
    /// 连续多少轮读不到就把「休眠」改判为「未开放」（只对陌生型号）。
    static let noDataRounds = 5

    /// 只有电压换算出来的读数才走平滑器。
    /// 蓝牙 GATT Battery Level（0x2A19）是设备直接上报的整数百分比，与系统设置同源，
    /// 平滑只会让它滞后、和系统里显示的电量对不上。
    static func shouldStabilize(isBluetooth: Bool) -> Bool { !isBluetooth }

    private let lock = NSRecursiveLock()
    var states: [String: DeviceState] = [:]
    private var callbacks: [([DeviceState]) -> Void] = []
    private var stopFlag = false
    private(set) var pending = false
    var burstUntil: TimeInterval = 0
    private(set) var needing = false
    private(set) var busy = false
    private var workerDone: DispatchSemaphore?
    private var loopThread: Thread?
    private var watcherThread: Thread?
    private var watcherDone: DispatchSemaphore?
    private var wakeCondition = NSCondition()
    private var wakeFlag = false
    private var stopSemaphore = DispatchSemaphore(value: 0)
    private var storedInterval: TimeInterval = 60.0
    private(set) var lastScanAt: TimeInterval = 0
    private let scanQueue = DispatchQueue(label: "battery-scan", qos: .userInitiated)

    var interval: TimeInterval {
        get {
            lock.lock()
            defer { lock.unlock() }
            return storedInterval
        }
        set {
            lock.lock()
            storedInterval = newValue
            lock.unlock()
        }
    }

    // ---- 订阅 ----
    func subscribe(_ callback: @escaping ([DeviceState]) -> Void) {
        lock.lock()
        callbacks.append(callback)
        lock.unlock()
    }

    private func emit(_ explicit: [DeviceState]?) {
        let list: [DeviceState]
        if let explicit {
            list = explicit
        } else {
            lock.lock()
            list = Array(states.values)
            lock.unlock()
        }
        lock.lock()
        let handlers = callbacks
        lock.unlock()
        for handler in handlers { handler(list) }
    }

    // ---- 设备枚举与分组 ----
    func enumerate() -> [DeviceInfo] {
        var groups: [String: DeviceInfo] = [:]
        var order: [String] = []
        for item in enumerateHIDInterfaces() {
            let key = String(format: "%04X:%04X", item.vid, item.pid)
            let device: DeviceInfo
            if let existing = groups[key] {
                device = existing
            } else {
                device = DeviceInfo(key: key, vid: item.vid, pid: item.pid)
                groups[key] = device
                order.append(key)
            }
            device.interfaces.append(item)
            if !item.product.isEmpty && device.dongleName.isEmpty {
                device.dongleName = item.product
            }
        }
        var result: [DeviceInfo] = []
        for key in order {
            guard let device = groups[key] else { continue }
            device.kind = guessKind(device)
            // 上次读到过设备自报名字的话立刻套回去，否则设备休眠那几轮会退回
            // 「有键盘接口就算键盘」的兜底，图标和标题来回跳。
            _ = applyLearnedName(device)
            if Self.isCandidate(device) { result.append(device) }
        }
        return result
    }

    /// 可能是 2.4G 外设的候选设备（判据尽量与品牌无关）。
    static func isCandidate(_ device: DeviceInfo) -> Bool {
        if KNOWN_DEVICES[deviceTableKey(vid: device.vid, pid: device.pid)] != nil { return true }
        if ["keyboard", "mouse", "headset", "controller"].contains(device.kind) {
            if !device.vendorCollections.isEmpty || device.interfaces.contains(where: {
                ($0.usagePage == 0x01 && $0.usage == 0x02) || ($0.usagePage == 0x01 && $0.usage == 0x06)
            }) {
                return true
            }
        }
        if device.interfaces.contains(where: { hasBatteryUsage($0.path) }) { return true }
        let words = ["2.4g", "receiver", "dongle", "wireless", "无线", "接收器"]
        let name = device.dongleName.lowercased()
        return !device.vendorCollections.isEmpty && words.contains(where: { name.contains($0) })
    }

    // ---- 单设备查询 ----
    /// 按协议优先级查询；缓存成功的协议优先重试。
    func queryDevice(_ device: DeviceInfo) -> BatteryReading {
        lock.lock()
        let cachedProto = states[device.key]?.proto
        let lastPercent = states[device.key]?.lastPercent
        lock.unlock()
        let known = KNOWN_DEVICES[deviceTableKey(vid: device.vid, pid: device.pid)] != nil
            || VENDOR_NAMES[device.vid] != nil
        // 陌生品牌：先跑只读协议（标准 HID 电池、Realtek 被动监听），读不到也不往
        // 设备里写任何东西；确认都没戏才轮到要下帧的厂商协议。缓存成功的协议置顶。
        // 排序键 (是否非缓存, 是否要写帧, 原顺序) 等价于原版两次稳定排序。
        let ordered = HID_PROTOCOLS.enumerated().map { (index: $0.offset, proto: $0.element) }.sorted { a, b in
            let aCached = (cachedProto != nil && a.proto === cachedProto!) ? 0 : 1
            let bCached = (cachedProto != nil && b.proto === cachedProto!) ? 0 : 1
            if aCached != bCached { return aCached < bCached }
            if !known {
                let aPassive = a.proto.passive ? 0 : 1
                let bPassive = b.proto.passive ? 0 : 1
                if aPassive != bPassive { return aPassive < bPassive }
            }
            return a.index < b.index
        }
        var firstReading: BatteryReading?
        for entry in ordered {
            let proto = entry.proto
            guard proto.matches(device) else { continue }
            let reading = proto.query(device)
            if firstReading == nil { firstReading = reading }
            if reading.ok {
                lock.lock()
                if states[device.key] != nil {
                    states[device.key]!.proto = proto
                }
                lock.unlock()
                return reading
            }
        }
        // 设备休眠时 IOHIDDeviceOpen 会直接失败，这是常态而不是协议错误：统一按
        // 休眠呈现，真正的读写出错仍保持 error（界面显示「无响应」）。
        if var reading = firstReading {
            if reading.status == .error && reading.detail.contains("IOHIDDeviceOpen") {
                reading = BatteryReading(status: .sleeping, proto: reading.proto,
                                         connection: reading.connection,
                                         detail: "设备未就绪（\(reading.detail)）")
            }
            if reading.status == .sleeping, let lastPercent {
                reading.percent = lastPercent
            }
            firstReading = reading
        }
        if var reading = firstReading {
            // 兜底归因：只要系统没给「输入监控」授权，一律说清真正的原因。
            // 蓝牙电量走 CoreBluetooth，不依赖 HID 打开权限，不能套用这条归因。
            if !reading.ok && !device.isBluetooth && inputAccess() != .granted {
                reading = BatteryReading(status: .noAccess, proto: reading.proto,
                                         connection: reading.connection,
                                         detail: "需要「输入监控」授权")
            }
            return reading
        }
        // 没有任何协议匹配：区分「已知型号但无电量通道」与「完全未知」
        if KNOWN_DEVICES[deviceTableKey(vid: device.vid, pid: device.pid)] != nil {
            return BatteryReading(status: .noApi, proto: "—",
                                  connection: device.kind == "headset" ? "USB" : "2.4G",
                                  detail: "设备无电量上报通道")
        }
        return BatteryReading(status: .unsupported)
    }

    // ---- 全量扫描 ----
    func scanOnce() -> [DeviceState] {
        let start = Date().timeIntervalSince1970
        let devices = enumerate()
        if devices.isEmpty {
            lock.lock()
            let existing = Array(states.values)
            lock.unlock()
            if !existing.isEmpty {
                // 枚举偶尔会因 USB 挂起/驱动重启瞬时返回空，此时不要清空设备列表
                logWarning("本轮未枚举到任何设备，保留上次结果")
                return existing
            }
        }
        lock.lock()
        for device in devices where states[device.key] == nil {
            states[device.key] = DeviceState(info: device)
        }
        let live = Set(devices.map(\.key))
        for key in states.keys where !live.contains(key) {
            states.removeValue(forKey: key)
        }
        lock.unlock()

        var result: [DeviceState] = []
        for device in devices {
            lock.lock()
            let state = states[device.key]
            lock.unlock()
            guard let state else { continue }
            // 每轮都用最新枚举结果刷新 info：协议阶段可能补上自报名字与重判类型
            state.info = device
            let deviceStart = Date().timeIntervalSince1970
            var reading = queryDevice(device)
            let now = Date().timeIntervalSince1970
            let elapsed = now - deviceStart
            let rawPercent = reading.percent
            // 蓝牙 GATT Battery Level（0x2A19）本身就是设备上报的整数百分比，不做平滑：
            // 平滑会让显示落后于系统设置里显示的当前值，导致两处电量对不上。
            // 电压换算类设备（2.4G 鼠标等）读数抖动大，仍走平滑器。
            if reading.ok, let percent = reading.percent, Self.shouldStabilize(isBluetooth: device.isBluetooth) {
                reading.percent = state.stabilizer.feed(percent, at: now)
            }
            let pctText = reading.percent.map { String($0) } ?? "nil"
            let rawNote = rawPercent != nil && rawPercent != reading.percent ? " raw=\(rawPercent!)" : ""
            logInfo("  \(device.key) \(device.kind) -> \(reading.status.rawValue) pct=\(pctText)\(rawNote) \(String(format: "%.2f", elapsed))s \(reading.detail)")
            if reading.ok {
                state.lastPercent = reading.percent
                state.misses = 0
            } else {
                state.misses += 1
                // 只有「陌生品牌 + 从没读到过 + 已经匹配到协议」才升级成「未收到回包」。
                // 已知型号静置休眠是正常的，不能改判成「协议不匹配」。
                if state.lastPercent == nil && state.misses >= Self.noDataRounds
                    && KNOWN_DEVICES[deviceTableKey(vid: device.vid, pid: device.pid)] == nil
                    && [.sleeping, .unsupported, .error].contains(reading.status) {
                    reading = BatteryReading(status: .noApi, proto: reading.proto,
                                             connection: reading.connection,
                                             detail: "未收到电量回包（协议不匹配或固件未开放）")
                }
            }
            state.reading = reading
            result.append(state)
        }
        let merged = Self.mergeDuplicates(result)
        logInfo(String(format: "scan_once: %d devices (%d shown) in %.1fs",
                       devices.count, merged.count, Date().timeIntervalSince1970 - start))
        return merged
    }

    /// 同一物理设备的合并：鼠标插线充电/有线使用时走 USB 直连接口，其 2.4G 接收器
    /// 会显示「休眠」——此时隐藏休眠的 dongle 条目，避免一鼠标两卡片。
    static func mergeDuplicates(_ list: [DeviceState]) -> [DeviceState] {
        var wiredOK = Set<String>()
        for state in list {
            guard let reading = state.reading, reading.status == .ok,
                  reading.connection.uppercased() == "USB" else { continue }
            wiredOK.insert("\(state.info.vid)|\(state.info.kind)")
        }
        if wiredOK.isEmpty { return list }
        var output: [DeviceState] = []
        for state in list {
            if let reading = state.reading,
               wiredOK.contains("\(state.info.vid)|\(state.info.kind)"),
               reading.status == .sleeping,
               reading.connection.uppercased() != "USB" {
                logInfo("merge: hide sleeping dongle \(state.info.key) (same device wired online)")
                continue
            }
            output.append(state)
        }
        return output
    }

    // ---- 后台线程 ----
    func start() {
        lock.lock()
        if let loopThread, loopThread.isExecuting {
            lock.unlock()
            return
        }
        stopFlag = false
        pending = false
        stopSemaphore = DispatchSemaphore(value: 0)
        let watcherCompletion = DispatchSemaphore(value: 0)
        watcherDone = watcherCompletion

        let loop = Thread { [weak self] in self?.loopMain() }
        loop.name = "battery-scanner"
        loopThread = loop
        let watcher = Thread { [weak self] in
            defer { watcherCompletion.signal() }
            self?.watchInput()
        }
        watcher.name = "input-watch"
        watcherThread = watcher
        lock.unlock()
        loop.start()
        watcher.start()
    }

    func stop() {
        lock.lock()
        stopFlag = true
        let watcher = watcherDone
        lock.unlock()
        signalWake()
        stopSemaphore.signal()
        _ = watcher?.wait(timeout: .now() + 0.5)
    }

    /// 用户手动刷新：保证一定再扫一轮（正在扫描也不会被吞掉）。
    func refreshNow() {
        lock.lock()
        pending = true
        lock.unlock()
        signalWake()
    }

    private func signalWake() {
        wakeCondition.lock()
        wakeFlag = true
        wakeCondition.broadcast()
        wakeCondition.unlock()
    }

    private func waitWake(timeout: TimeInterval) {
        wakeCondition.lock()
        if !wakeFlag {
            _ = wakeCondition.wait(until: Date().addingTimeInterval(timeout))
        }
        wakeFlag = false
        wakeCondition.unlock()
    }

    /// 盯住「外设刚被唤醒」的那一瞬间：2.4G 鼠标/键盘静止两三秒就进休眠，只有被
    /// 操作后的那一两秒里才回包。按系统输入事件计数采样，一旦从静止转为有操作就
    /// 立刻叫醒扫描线程。
    private func watchInput() {
        var last = inputWakeupSince()
        while true {
            if stopSemaphore.wait(timeout: .now() + Self.inputPoll) == .success { return }
            lock.lock()
            let stopped = stopFlag
            lock.unlock()
            if stopped { return }
            let current = inputWakeupSince()
            let now = Date().timeIntervalSince1970
            if current < Self.activeIdle {
                if last >= 1.0 { // 静止 -> 操作：设备刚被唤醒
                    lock.lock()
                    burstUntil = now + Self.wakeBurst
                    lock.unlock()
                    signalWake()
                } else {
                    lock.lock()
                    let needBurst = needing && now >= burstUntil
                    if needBurst { burstUntil = now + Self.activeInterval }
                    lock.unlock()
                }
            }
            last = current
        }
    }

    private func loopMain() {
        while true {
            lock.lock()
            let stopped = stopFlag
            lock.unlock()
            if stopped { return }
            let start = Date().timeIntervalSince1970
            let hint = tick()
            let elapsed = Date().timeIntervalSince1970 - start
            lock.lock()
            let hasPending = pending
            let isBusy = busy
            lock.unlock()
            if hasPending && !isBusy { continue } // 手动刷新：马上补一轮，不进入等待
            let wait: TimeInterval
            if let hint {
                wait = hint
            } else {
                // 间隔从本轮开始计时，避免「扫描耗时 + 间隔」叠加成超长周期
                wait = max(1.0, interval - elapsed)
            }
            waitWake(timeout: wait)
        }
    }

    /// 跑一轮扫描。返回下一轮建议的等待秒数（nil 表示沿用默认间隔）。
    @discardableResult
    func tick() -> TimeInterval? {
        lock.lock()
        let wasBusy = busy
        let previousWorker = workerDone
        lock.unlock()
        if wasBusy {
            // 上一轮没收尾（超时后 worker 仍在跑）：等它真正退出，绝不并发开始第二轮
            // —— 两个线程同时开关同一个 HID 设备会让 open/close 失去配对。
            if let previousWorker {
                if previousWorker.wait(timeout: .now() + 10.0) == .timedOut {
                    logDebug("上一轮扫描仍在收尾，本轮跳过")
                    return nil
                }
            }
            lock.lock()
            busy = false
            lock.unlock()
        }
        lock.lock()
        busy = true
        pending = false
        lock.unlock()

        let done = DispatchSemaphore(value: 0)
        let box = ScanResultBox()
        lock.lock()
        workerDone = done
        lock.unlock()
        scanQueue.async { [weak self] in
            if let self {
                box.states = self.scanOnce()
            }
            done.signal()
        }
        if done.wait(timeout: .now() + scanTimeout) == .timedOut {
            // 本轮放弃；worker 仍然活着，busy 保持 true，下一次 tick 会等它退出
            logWarning("扫描超时（\(String(format: "%.1f", scanTimeout)) 秒），本轮放弃")
            return nil
        }
        lock.lock()
        busy = false
        lock.unlock()
        guard let scanned = box.states else { return nil }
        lastScanAt = Date().timeIntervalSince1970
        emit(scanned)
        return nextWaitHint(scanned)
    }

    /// 有设备读不到电量时缩短重扫间隔，抓住「刚被唤醒」的窗口。
    private func nextWaitHint(_ list: [DeviceState]) -> TimeInterval? {
        let waiting = list.contains { state in
            guard let reading = state.reading else { return true }
            return reading.status == .sleeping || reading.status == .error
        }
        lock.lock()
        needing = waiting
        let burst = burstUntil
        lock.unlock()
        if !waiting { return nil }
        if Date().timeIntervalSince1970 < burst { return Self.activeInterval }
        // 用户已离开：不必高频，但仍比正常间隔短，回来一动就能尽快刷新
        return Self.sleepingInterval
    }
}
