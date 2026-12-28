import Foundation
import IOKit
import IOKit.hid

/// HID 层错误。`description` 直接进日志与诊断输出的 detail 字段。
public enum HIDError: Error, CustomStringConvertible {
    case runtime(String)
    case notFound(String)
    case openFailed(IOReturn)
    case accessDenied(IOReturn)

    public var description: String {
        switch self {
        case .runtime(let message), .notFound(let message):
            return message
        case .openFailed(let code):
            // 保留 "IOHIDDeviceOpen" 前缀：扫描器靠它把打开失败归因为「未就绪/休眠」
            return String(format: "IOHIDDeviceOpen 失败: 0x%08X", UInt32(bitPattern: code))
        case .accessDenied(let code):
            return String(format: "未获得「输入监控」授权，无法打开设备（0x%08X）", UInt32(bitPattern: code))
        }
    }
}

public enum InputAccess: String {
    case granted
    case denied
    case unknown
}

/// 写入失败是否表示「这个集合不支持这条报告」（而不是设备休眠）。
/// 注意 IOReturn 是有符号 Int32，比较必须用同一类型（SDK 常量）。
public func reportUnsupported(_ error: IOReturn) -> Bool {
    error == kIOReturnUnsupported || error == kIOReturnBadArgument
}

public func accessDenied(_ error: IOReturn) -> Bool {
    error == kIOReturnExclusiveAccess || error == kIOReturnNotPermitted
}

/// 当前进程的「输入监控」授权状态。
public func inputAccess() -> InputAccess {
    let access = IOHIDCheckAccess(kIOHIDRequestTypeListenEvent)
    if access == kIOHIDAccessTypeGranted { return .granted }
    if access == kIOHIDAccessTypeDenied { return .denied }
    return .unknown
}

/// 向系统申请「输入监控」授权。
@discardableResult
public func requestInputAccess() -> Bool {
    IOHIDRequestAccess(kIOHIDRequestTypeListenEvent)
}

/// 一个可通信的集合（与 Windows 的设备接口路径一一对应）。
public struct HidInterfaceInfo {
    public let path: String
    public let vid: Int
    public let pid: Int
    public let product: String
    public let usagePage: Int
    public let usage: Int
    public let inputLen: Int      // 含 report ID 字节
    public let outputLen: Int
    public let featureLen: Int
    public let instanceID: String
    public let interfaceNumber: Int
    public let reportIDs: Set<Int>
    /// IOHIDDevice 的 Transport（"USB" / "Bluetooth Low Energy" / "Bluetooth" 等）。
    public let transport: String
    /// BLE 外设的唯一标识：与 CoreBluetooth 的 `CBPeripheral.identifier` 相同。
    public let physicalDeviceID: String

    public var isVendorCollection: Bool { usagePage >= 0xFF00 }

    /// 蓝牙 HID 设备（BLE 或经典蓝牙）；电量走 CoreBluetooth GATT，不是接收器私有协议。
    public var isBluetooth: Bool { transport.lowercased().hasPrefix("bluetooth") }

    public init(path: String, vid: Int = 0, pid: Int = 0, product: String = "",
                usagePage: Int = 0, usage: Int = 0,
                inputLen: Int = 0, outputLen: Int = 0, featureLen: Int = 0,
                instanceID: String = "", interfaceNumber: Int = -1,
                reportIDs: Set<Int> = [], transport: String = "", physicalDeviceID: String = "") {
        self.path = path
        self.vid = vid
        self.pid = pid
        self.product = product
        self.usagePage = usagePage
        self.usage = usage
        self.inputLen = inputLen
        self.outputLen = outputLen
        self.featureLen = featureLen
        self.instanceID = instanceID
        self.interfaceNumber = interfaceNumber
        self.reportIDs = reportIDs
        self.transport = transport
        self.physicalDeviceID = physicalDeviceID
    }
}

/// 标准 HID 里能表示「电量百分比」的用法：
///   0x06/0x20  Generic Device Controls › Battery Strength（最常见）
///   0x85/0x66  Battery System › Relative State of Charge
///   0x84/0x65  Power Device › Absolute State of Charge
///   0x84/0x66  Power Device › Relative State of Charge
public let BATTERY_USAGES: [(page: Int, usage: Int)] = [
    (0x06, 0x20), (0x85, 0x66), (0x84, 0x65), (0x84, 0x66),
]

/// 原始值 → 百分比（按描述符声明的 logicalMin/logicalMax 折算）。
///
/// 同样声明 Battery Strength，有的固件按 0~255 上报。范围大得离谱（例如把 mV
/// 塞进这个元素）时不硬算，只认 0~100 的原值，绝不编数字。
public func scaledBatteryPercent(raw: Int, logicalMin: Int, logicalMax: Int) -> Int? {
    let span = logicalMax - logicalMin
    if span > 0 && span <= 1000 && raw >= logicalMin && raw <= logicalMax {
        let percent = Int((Double(raw - logicalMin) * 100.0 / Double(span)).rounded(.toNearestOrEven))
        return (0...100).contains(percent) ? percent : nil
    }
    return (0...100).contains(raw) ? raw : nil
}

private let hidReportBufferSize = 256

private let hidReportCallback: IOHIDReportCallback = { context, result, _, _, reportID, report, length in
    guard let context else { return }
    let device = Unmanaged<HIDRuntime.Device>.fromOpaque(context).takeUnretainedValue()
    device.handleReport(result: result, reportID: reportID, report: report, length: length)
}

private final class CallResult<T> {
    var value: T?
}

/// 统一的 IOHIDDevice 管理：枚举、打开、输入报告分发，以及一条专门跑
/// CFRunLoop 的后台线程（打开/调度/关闭/取值都必须与调度线程一致）。
final class HIDRuntime {
    static let shared = HIDRuntime()

    final class Collection {
        let info: HidInterfaceInfo
        private let ids: Set<Int>
        private var frames: [Data] = []
        private let condition = NSCondition()

        init(info: HidInterfaceInfo) {
            self.info = info
            self.ids = info.reportIDs
        }

        func matches(_ reportID: Int) -> Bool {
            ids.isEmpty ? reportID == 0 : ids.contains(reportID)
        }

        func push(_ data: Data) {
            condition.lock()
            if frames.count >= 64 { frames.removeFirst() }
            frames.append(data)
            condition.signal()
            condition.unlock()
        }

        func pop(timeout: TimeInterval) -> Data? {
            condition.lock()
            if frames.isEmpty {
                _ = condition.wait(until: Date().addingTimeInterval(timeout))
            }
            let data = frames.isEmpty ? nil : frames.removeFirst()
            condition.unlock()
            return data
        }

        func drain() {
            condition.lock()
            frames.removeAll()
            condition.unlock()
        }
    }

    /// 一个 USB 接口对应的 IOHIDDevice。
    final class Device {
        let key: String
        let ref: IOHIDDevice
        let collections: [Collection]
        var buffer: UnsafeMutablePointer<UInt8>?
        // 同一接口会被多个集合并发/先后打开，open/close 必须成对计数：只关一次的话
        // 设备会一直挂在 run loop 上，输入报告持续唤醒 run loop。
        var openCount = 0

        init(key: String, ref: IOHIDDevice, collections: [Collection]) {
            self.key = key
            self.ref = ref
            self.collections = collections
        }

        func handleReport(result: IOReturn, reportID: UInt32, report: UnsafeMutablePointer<UInt8>, length: CFIndex) {
            if result != kIOReturnSuccess || length <= 0 { return }
            var data = Data(bytes: report, count: length)
            // 个别驱动不给缓冲区带回 report ID，归一化成 r[0] == report id 的语义
            if reportID != 0 && (data.isEmpty || data[0] != UInt8(reportID & 0xFF)) {
                data.insert(UInt8(reportID & 0xFF), at: 0)
            }
            let rid = Int(reportID)
            for collection in collections where collection.matches(rid) {
                collection.push(data)
            }
        }
    }

    private let lock = NSLock()
    private let refreshLock = NSRecursiveLock()
    private var devices: [String: Device] = [:]
    private var paths: [String: Collection] = [:]
    private var orderedPaths: [String] = []
    /// 已拔出但不敢释放的句柄：热插拔与正在进行的查询可能并发，run loop 上仍在飞
    /// 的回调一旦碰到已释放的句柄就是 use-after-free。保留强引用换取绝不崩溃。
    private var retired: [Device] = []

    private var loop: CFRunLoop?
    private var thread: Thread?
    private var ready = DispatchSemaphore(value: 0)
    private let jobsLock = NSLock()
    private var jobs: [() -> Void] = []

    private init() {}

    // ---------------------------------------------------------------- run loop 线程
    private func ensureThread() {
        lock.lock()
        if let thread, thread.isExecuting {
            lock.unlock()
            return
        }
        ready = DispatchSemaphore(value: 0)
        let worker = Thread { [weak self] in self?.runLoopMain() }
        worker.name = "iokit-runloop"
        thread = worker
        worker.start()
        lock.unlock()
        _ = ready.wait(timeout: .now() + 3.0)
    }

    private func runLoopMain() {
        let runLoop = CFRunLoopGetCurrent()
        loop = runLoop
        ready.signal()
        while true {
            var job: (() -> Void)?
            jobsLock.lock()
            if !jobs.isEmpty { job = jobs.removeFirst() }
            jobsLock.unlock()
            if let job {
                job()
                continue
            }
            // 泵 run loop：设备调度在本线程上，输入报告靠这一步投递。
            // 在后台线程里 CFRunLoopRunInMode 可能不按超时阻塞而是立刻返回，
            // 所以这一跳如果没真正等到东西就主动睡一小会儿，避免空转吃满一个核。
            let start = CFAbsoluteTimeGetCurrent()
            _ = CFRunLoopRunInMode(CFRunLoopMode.defaultMode, 0.05, false)
            if CFAbsoluteTimeGetCurrent() - start < 0.005 {
                Thread.sleep(forTimeInterval: 0.005)
            }
        }
    }

    private func call<T>(timeout: TimeInterval = 3.0, _ body: @escaping () -> T) throws -> T {
        ensureThread()
        let result = CallResult<T>()
        let done = DispatchSemaphore(value: 0)
        jobsLock.lock()
        jobs.append {
            result.value = body()
            done.signal()
        }
        jobsLock.unlock()
        if let loop { CFRunLoopWakeUp(loop) }
        if done.wait(timeout: .now() + timeout) == .timedOut {
            throw HIDError.runtime("IOKit run loop 无响应")
        }
        guard let value = result.value else {
            throw HIDError.runtime("IOKit run loop 未返回结果")
        }
        return value
    }

    // ---------------------------------------------------------------- 属性读取
    private func intProperty(_ device: IOHIDDevice, _ key: String) -> Int {
        (IOHIDDeviceGetProperty(device, key as CFString) as? NSNumber)?.intValue ?? 0
    }

    private func stringProperty(_ device: IOHIDDevice, _ key: String) -> String {
        IOHIDDeviceGetProperty(device, key as CFString) as? String ?? ""
    }

    private func dataProperty(_ device: IOHIDDevice, _ key: String) -> Data {
        IOHIDDeviceGetProperty(device, key as CFString) as? Data ?? Data()
    }

    // ---------------------------------------------------------------- 枚举
    func refresh() {
        refreshLock.lock()
        defer { refreshLock.unlock() }
        guard let matching = IOServiceMatching("IOHIDDevice") else { return }
        var iterator: io_iterator_t = 0
        guard IOServiceGetMatchingServices(kIOMainPortDefault, matching, &iterator) == KERN_SUCCESS else { return }

        var seen = Set<String>()
        var created: [Device] = []
        while case let service = IOIteratorNext(iterator), service != 0 {
            defer { IOObjectRelease(service) }
            guard let ref = IOHIDDeviceCreate(kCFAllocatorDefault, service) else { continue }
            let vid = intProperty(ref, "VendorID")
            let pid = intProperty(ref, "ProductID")
            let interface = intProperty(ref, "bInterfaceNumber")
            let location = intProperty(ref, "LocationID")
            let key = String(format: "%04X:%04X:%02X:%08X", vid, pid, interface, location)
            seen.insert(key)

            lock.lock()
            let exists = devices[key] != nil
            lock.unlock()
            if exists { continue } // 集合视图已建过

            let product = stringProperty(ref, "Product")
            let transport = stringProperty(ref, "Transport")
            let physicalDeviceID = stringProperty(ref, "PhysicalDeviceUniqueID")
            let descriptor = dataProperty(ref, "ReportDescriptor")
            let parsed = descriptor.isEmpty ? [] : parseCollections(descriptor)
            var collections: [Collection] = []
            if parsed.isEmpty {
                // 描述符缺失时的兜底：按接口级属性造一个集合
                let page = intProperty(ref, "PrimaryUsagePage")
                let usage = intProperty(ref, "PrimaryUsage")
                let info = HidInterfaceInfo(
                    path: String(format: "%@:%04X:%04X", key, page, usage),
                    vid: vid, pid: pid, product: product, usagePage: page, usage: usage,
                    inputLen: intProperty(ref, "MaxInputReportSize"),
                    outputLen: intProperty(ref, "MaxOutputReportSize"),
                    featureLen: intProperty(ref, "MaxFeatureReportSize"),
                    instanceID: key, interfaceNumber: interface,
                    transport: transport, physicalDeviceID: physicalDeviceID)
                collections.append(Collection(info: info))
            } else {
                for item in parsed {
                    let info = HidInterfaceInfo(
                        path: String(format: "%@:%04X:%04X", key, item.usagePage, item.usage),
                        vid: vid, pid: pid, product: product,
                        usagePage: item.usagePage, usage: item.usage,
                        inputLen: item.length("in"), outputLen: item.length("out"),
                        featureLen: item.length("feat"), instanceID: key,
                        interfaceNumber: interface, reportIDs: item.reportIDs,
                        transport: transport, physicalDeviceID: physicalDeviceID)
                    collections.append(Collection(info: info))
                }
            }
            created.append(Device(key: key, ref: ref, collections: collections))
        }
        IOObjectRelease(iterator)

        var removed: [Device] = []
        lock.lock()
        for device in created {
            guard devices[device.key] == nil else { continue }
            devices[device.key] = device
            for collection in device.collections {
                paths[collection.info.path] = collection
                orderedPaths.append(collection.info.path)
            }
        }
        let staleKeys = devices.keys.filter { !seen.contains($0) }
        for key in staleKeys {
            guard let device = devices.removeValue(forKey: key) else { continue }
            let removedPaths = Set(device.collections.map(\.info.path))
            for path in removedPaths { paths.removeValue(forKey: path) }
            orderedPaths.removeAll { removedPaths.contains($0) }
            removed.append(device)
        }
        lock.unlock()

        for device in removed {
            device.openCount = min(device.openCount, 1)
            close(device)
            lock.lock()
            retired.append(device)
            lock.unlock()
        }
    }

    func allInterfaces() -> [HidInterfaceInfo] {
        refresh()
        lock.lock()
        defer { lock.unlock() }
        return orderedPaths.compactMap { paths[$0]?.info }
    }

    private func lookup(_ path: String) -> (Device, Collection)? {
        lock.lock()
        defer { lock.unlock() }
        guard let collection = paths[path] else { return nil }
        for device in devices.values where device.collections.contains(where: { $0 === collection }) {
            return (device, collection)
        }
        return nil
    }

    func resolve(_ path: String) -> (Device, Collection)? {
        if let pair = lookup(path) { return pair }
        refresh()
        return lookup(path)
    }

    func device(forPath path: String) -> Device? {
        resolve(path)?.0
    }

    // ---------------------------------------------------------------- 打开 / 关闭
    func open(_ device: Device) throws -> IOReturn {
        try call {
            if device.openCount > 0 {
                device.openCount += 1
                return kIOReturnSuccess
            }
            let rc = IOHIDDeviceOpen(device.ref, IOOptionBits(0))
            if rc != kIOReturnSuccess { return rc }
            let buffer = UnsafeMutablePointer<UInt8>.allocate(capacity: hidReportBufferSize)
            device.buffer = buffer
            let context = Unmanaged.passUnretained(device).toOpaque()
            IOHIDDeviceRegisterInputReportCallback(
                device.ref, buffer, hidReportBufferSize, hidReportCallback, context)
            if let loop = self.loop {
                IOHIDDeviceScheduleWithRunLoop(device.ref, loop, CFRunLoopMode.defaultMode.rawValue)
            }
            device.openCount = 1
            return kIOReturnSuccess
        }
    }

    func close(_ device: Device) {
        let job: () -> Void = {
            if device.openCount <= 0 { return }
            device.openCount -= 1
            if device.openCount > 0 { return }
            if let buffer = device.buffer {
                IOHIDDeviceRegisterInputReportCallback(
                    device.ref, buffer, hidReportBufferSize, nil, nil)
            }
            if let loop = self.loop {
                IOHIDDeviceUnscheduleFromRunLoop(device.ref, loop, CFRunLoopMode.defaultMode.rawValue)
            }
            IOHIDDeviceClose(device.ref, IOOptionBits(0))
        }
        _ = try? call(job)
    }

    // ---------------------------------------------------------------- 标准 HID 电池
    /// 该设备上所有「电量用法」的元素（含 Input / Feature 两种）。
    /// 判据（哪些页面算电池）与读取（怎么折成百分比）都从这里出发，
    /// `hasBatteryUsage` 与 `batteryOf` 不会各写一套、各漏一页。
    private static func batteryElements(_ device: IOHIDDevice) -> [IOHIDElement] {
        guard let array = IOHIDDeviceCopyMatchingElements(device, nil, 0) else { return [] }
        var found: [IOHIDElement] = []
        for index in 0..<CFArrayGetCount(array) {
            guard let raw = CFArrayGetValueAtIndex(array, index) else { continue }
            let element = Unmanaged<IOHIDElement>.fromOpaque(raw).takeUnretainedValue()
            let page = Int(IOHIDElementGetUsagePage(element))
            let usage = Int(IOHIDElementGetUsage(element))
            if BATTERY_USAGES.contains(where: { $0.page == page && $0.usage == usage }) {
                found.append(element)
            }
        }
        return found
    }

    static func hasBatteryUsage(_ device: IOHIDDevice) -> Bool {
        !batteryElements(device).isEmpty
    }

    private static func batteryOf(_ device: Device) -> Int? {
        for element in batteryElements(device.ref) {
            var valueRef: Unmanaged<IOHIDValue>?
            let rc = withUnsafeMutablePointer(to: &valueRef) { pointer in
                pointer.withMemoryRebound(to: Unmanaged<IOHIDValue>.self, capacity: 1) {
                    IOHIDDeviceGetValue(device.ref, element, $0)
                }
            }
            guard rc == kIOReturnSuccess, let valueRef else { continue }
            let value = valueRef.takeUnretainedValue()
            // 时间戳为 0 = 这个元素还没被上报过。Feature 元素例外：GetValue 会真的
            // 下发一次 GetReport 取当前值（时间戳通常仍为 0），不能按「没上报」丢掉。
            let isFeature = IOHIDElementGetType(element) == kIOHIDElementTypeFeature
            if !isFeature && IOHIDValueGetTimeStamp(value) == 0 { continue }
            let raw = Int(IOHIDValueGetIntegerValue(value))
            let lo = Int(IOHIDElementGetLogicalMin(element))
            let hi = Int(IOHIDElementGetLogicalMax(element))
            if let percent = scaledBatteryPercent(raw: raw, logicalMin: lo, logicalMax: hi) {
                return percent
            }
        }
        return nil
    }

    func readBattery(path: String) -> Int? {
        guard let device = resolve(path)?.0 else { return nil }
        guard let rc = try? open(device), rc == kIOReturnSuccess else { return nil }
        defer { close(device) }
        return (try? call { HIDRuntime.batteryOf(device) }) ?? nil
    }
}

// MARK: - 对外接口

/// 枚举当前所有 HID 集合（与 Windows 路径粒度一致）。
public func enumerateHIDInterfaces() -> [HidInterfaceInfo] {
    HIDRuntime.shared.allInterfaces()
}

/// 这个集合是否暴露了标准 HID 电量用法（与厂商无关的判据）。
public func hasBatteryUsage(_ path: String) -> Bool {
    guard let device = HIDRuntime.shared.device(forPath: path) else { return false }
    return HIDRuntime.hasBatteryUsage(device.ref)
}

/// 按描述符读这个集合的电池百分比（0~100），读不到返回 nil。
public func readBatteryStrength(_ path: String) -> Int? {
    HIDRuntime.shared.readBattery(path: path)
}

/// 一个集合的读写句柄。
public final class HidDevice {
    public let path: String
    public private(set) var lastError: IOReturn = 0
    private let device: HIDRuntime.Device
    private let collection: HIDRuntime.Collection
    private let numbered: Bool
    private var closed = false

    public init(path: String) throws {
        self.path = path
        guard let (device, collection) = HIDRuntime.shared.resolve(path) else {
            throw HIDError.notFound("未找到 HID 集合: \(path)")
        }
        self.device = device
        self.collection = collection
        self.numbered = !collection.info.reportIDs.isEmpty
        let rc = try HIDRuntime.shared.open(device)
        lastError = rc
        if rc != kIOReturnSuccess {
            closed = true
            // 没授权与「设备没响应」必须分开：前者重试一万次也打不开
            if accessDenied(rc) {
                throw HIDError.accessDenied(rc)
            }
            throw HIDError.openFailed(rc)
        }
    }

    deinit {
        close()
    }

    public func close() {
        if closed { return }
        closed = true
        HIDRuntime.shared.close(device)
    }

    // ---- 读 ----
    public func read(size: Int, timeoutMs: Int) -> Data? {
        let timeout = max(0.0, Double(timeoutMs) / 1000.0)
        guard let data = collection.pop(timeout: timeout) else { return nil }
        if size > 0 && data.count > size {
            return Data(data.prefix(size))
        }
        return data
    }

    /// 丢掉队列里残留的旧报告（每次查询开头调用，避免读到上一轮的包）。
    public func flushInput() {
        collection.drain()
    }

    // ---- 写 ----
    private func setReport(_ type: IOHIDReportType, _ data: Data) -> Bool {
        if closed || data.isEmpty {
            lastError = closed ? -1 : -2
            return false
        }
        // macOS 约定：缓冲区第 0 字节即 report ID，同时单独传 reportID 参数
        let reportID = numbered ? CFIndex(data[0]) : 0
        let rc = data.withUnsafeBytes { raw -> IOReturn in
            guard let base = raw.bindMemory(to: UInt8.self).baseAddress else { return kIOReturnBadArgument }
            return IOHIDDeviceSetReport(device.ref, type, reportID, base, data.count)
        }
        lastError = rc
        return rc == kIOReturnSuccess
    }

    /// 写一条输出报告（data[0] 为 report ID）。
    public func write(_ data: Data) -> Bool {
        setReport(kIOHIDReportTypeOutput, data)
    }

    public func setFeature(_ data: Data) -> Bool {
        setReport(kIOHIDReportTypeFeature, data)
    }

    // ---- Feature / Input 报告 ----
    private func getReport(_ type: IOHIDReportType, reportID: Int, size: Int) -> Data? {
        if closed || size <= 0 { return nil }
        var buffer = [UInt8](repeating: 0, count: size)
        var length = CFIndex(size)
        let rc = IOHIDDeviceGetReport(device.ref, type, CFIndex(reportID), &buffer, &length)
        lastError = rc
        if rc != kIOReturnSuccess || length <= 0 { return nil }
        var data = Data(buffer[0..<min(Int(length), size)])
        if reportID != 0 && (data.isEmpty || data[0] != UInt8(reportID & 0xFF)) {
            data.insert(UInt8(reportID & 0xFF), at: 0)
        }
        return data
    }

    public func getFeature(reportID: Int, size: Int) -> Data? {
        getReport(kIOHIDReportTypeFeature, reportID: reportID, size: size)
    }
}
