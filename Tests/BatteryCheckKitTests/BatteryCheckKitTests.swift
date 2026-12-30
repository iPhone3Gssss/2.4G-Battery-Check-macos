import XCTest
import IOKit.hid
@testable import BatteryCheckKit

final class BatteryScaleTests: XCTestCase {
    func testStandardRange() {
        for raw in [0, 1, 9, 50, 99, 100] {
            XCTAssertEqual(scaledBatteryPercent(raw: raw, logicalMin: 0, logicalMax: 100), raw)
        }
    }

    func testUnusualRangeIsScaled() {
        XCTAssertEqual(scaledBatteryPercent(raw: 255, logicalMin: 0, logicalMax: 255), 100)
        XCTAssertEqual(scaledBatteryPercent(raw: 128, logicalMin: 0, logicalMax: 255), 50)
        XCTAssertEqual(scaledBatteryPercent(raw: 0, logicalMin: 0, logicalMax: 255), 0)
    }

    func testHugeRangeFallsBackToRawPercentage() {
        XCTAssertNil(scaledBatteryPercent(raw: 3600, logicalMin: 0, logicalMax: 5000))
        XCTAssertEqual(scaledBatteryPercent(raw: 90, logicalMin: 0, logicalMax: 5000), 90)
    }

    func testNonZeroLogicalMin() {
        XCTAssertEqual(scaledBatteryPercent(raw: 1, logicalMin: 1, logicalMax: 100), 0)
        XCTAssertEqual(scaledBatteryPercent(raw: 100, logicalMin: 1, logicalMax: 100), 100)
    }

    func testOutOfRangeIsRejected() {
        XCTAssertNil(scaledBatteryPercent(raw: 200, logicalMin: 0, logicalMax: 100))
        XCTAssertNil(scaledBatteryPercent(raw: 70000, logicalMin: 0, logicalMax: 100))
    }

    func testBatteryUsagesCoverThreeFamilies() {
        let pairs = BATTERY_USAGES.map { "\(String(format: "%02X:%02X", $0.page, $0.usage))" }
        for expected in ["06:20", "85:66", "84:65", "84:66"] {
            XCTAssertTrue(pairs.contains(expected), "缺少电量用法 \(expected)")
        }
    }

    func testFeatureElementTypeConstant() {
        XCTAssertEqual(kIOHIDElementTypeFeature.rawValue, 0x101)
    }
}

final class ReportedNameTests: XCTestCase {
    private let full = "G304 Lightspeed Wireless Gaming Mouse"
    private let key = "046D:C53F"

    override func setUp() {
        super.setUp()
        DeviceNamer.shared.reset()
    }

    private func dongle() -> DeviceInfo {
        let dev = DeviceInfo(key: key, vid: 0x046D, pid: 0xC53F)
        dev.dongleName = "USB Receiver"
        dev.interfaces.append(HidInterfaceInfo(path: "/dev/fake1", usagePage: 0x01, usage: 0x06))
        dev.interfaces.append(HidInterfaceInfo(path: "/dev/fake2", usagePage: 0x01, usage: 0x02))
        dev.kind = guessKind(dev)
        return dev
    }

    func testFallbackGuessesKeyboardFirst() {
        let first = dongle()
        XCTAssertEqual(first.kind, "keyboard")
        XCTAssertEqual(friendlyName(first), "USB Receiver")
    }

    func testReportedNameUpdatesKindAndDisplayName() {
        let first = dongle()
        XCTAssertTrue(applyReportedName(first, full))
        XCTAssertEqual(first.kind, "mouse")
        XCTAssertEqual(first.dongleName, "G304 Lightspeed")
    }

    func testLearnedNameIsReappliedOnNextEnumeration() {
        XCTAssertTrue(applyReportedName(dongle(), full))
        let second = dongle()
        XCTAssertEqual(second.kind, "keyboard")
        XCTAssertTrue(applyLearnedName(second))
        XCTAssertEqual(second.kind, "mouse")
        XCTAssertEqual(second.dongleName, "G304 Lightspeed")
    }

    func testUnknownDeviceIsNotTouched() {
        let other = DeviceInfo(key: "3554:FB3E", vid: 0x3554, pid: 0xFB3E, kind: "mouse")
        other.dongleName = "VGN DragonFly F2 Pro Max"
        XCTAssertFalse(applyLearnedName(other))
        XCTAssertEqual(friendlyName(other), "VGN DragonFly F2 Pro Max")
    }

    func testSpecificWiredNameIsNotOverwritten() {
        let wired = DeviceInfo(key: "046D:C547", vid: 0x046D, pid: 0xC547)
        wired.dongleName = "PRO X SUPERLIGHT 2"
        wired.kind = "mouse"
        XCTAssertFalse(applyReportedName(wired, full))
        XCTAssertEqual(wired.kind, "mouse")
        XCTAssertEqual(wired.dongleName, "PRO X SUPERLIGHT 2")
    }

    func testBlankNameIsRejectedAndNotCached() {
        let blank = DeviceInfo(key: "AAAA:BBBB", vid: 0xAAAA, pid: 0xBBBB)
        blank.dongleName = "USB Receiver"
        blank.kind = "keyboard"
        XCTAssertFalse(applyReportedName(blank, "   "))
        XCTAssertTrue(applyReportedName(dongle(), full))
        XCTAssertTrue(applyLearnedName(dongle()))
        XCTAssertFalse(applyLearnedName(blank))
    }
}

final class DescriptorParserTests: XCTestCase {
    func testVendorCollectionWithReportID() {
        let descriptor: [UInt8] = [
            0x06, 0x02, 0xFF,        // Usage Page (Vendor 0xFF02)
            0x09, 0x02,              // Usage (0x02)
            0xA1, 0x01,              // Collection (Application)
            0x85, 0x13,              //   Report ID (19)
            0x15, 0x00,              //   Logical Min 0
            0x26, 0xFF, 0x00,        //   Logical Max 255
            0x75, 0x08,              //   Report Size 8
            0x95, 0x13,              //   Report Count 19
            0x91, 0x02,              //   Output (Data,Var,Abs) → 19 字节 + ID = 20
            0x95, 0x13,              //   Report Count 19
            0x81, 0x02,              //   Input → 20
            0x95, 0x10,              //   Report Count 16
            0xB1, 0x02,              //   Feature → 17
            0xC0,                    // End Collection
        ]
        let collections = parseCollections(Data(descriptor))
        XCTAssertEqual(collections.count, 1)
        let coll = collections[0]
        XCTAssertEqual(coll.usagePage, 0xFF02)
        XCTAssertEqual(coll.usage, 0x0002)
        XCTAssertEqual(coll.length("out"), 20)
        XCTAssertEqual(coll.length("in"), 20)
        XCTAssertEqual(coll.length("feat"), 17)
        XCTAssertTrue(coll.reportIDs.contains(19))
    }

    func testUnnumberedKeyboardCollection() {
        let descriptor: [UInt8] = [
            0x05, 0x01,              // Usage Page (Generic Desktop)
            0x09, 0x06,              // Usage (Keyboard)
            0xA1, 0x01,              // Collection (Application)
            0x75, 0x08,              //   Report Size 8
            0x95, 0x08,              //   Report Count 8
            0x81, 0x02,              //   Input → 8 字节，无 report ID
            0xC0,                    // End Collection
        ]
        let collections = parseCollections(Data(descriptor))
        XCTAssertEqual(collections.count, 1)
        XCTAssertEqual(collections[0].usagePage, 0x01)
        XCTAssertEqual(collections[0].usage, 0x06)
        XCTAssertEqual(collections[0].length("in"), 8)
        XCTAssertTrue(collections[0].reportIDs.contains(0))
    }
}

final class ScannerGuardTests: XCTestCase {
    private func makeState(_ kind: String, _ status: DeviceStatus, _ pct: Int? = nil) -> DeviceState {
        let info = DeviceInfo(key: "TEST:\(kind)", vid: 0x391D, pid: 0x1234, kind: kind)
        let state = DeviceState(info: info)
        state.reading = BatteryReading(percent: pct, status: status, proto: "test")
        return state
    }

    private final class FakeScanner: BatteryScanner {
        enum Behavior { case ok, hang }
        var behavior: Behavior
        var statesOut: [DeviceState]

        init(behavior: Behavior, states: [DeviceState] = []) {
            self.behavior = behavior
            self.statesOut = states
            super.init()
            scanTimeout = 0.5
        }

        override func scanOnce() -> [DeviceState] {
            if behavior == .hang {
                Thread.sleep(forTimeInterval: 1.2)
                return []
            }
            return statesOut
        }
    }

    func testNormalRoundBroadcastsAndResetsBusy() {
        let sc = FakeScanner(behavior: .ok, states: [makeState("keyboard", .ok, 88)])
        var events: [[DeviceState]] = []
        sc.subscribe { events.append($0) }
        let hint = sc.tick()
        XCTAssertNil(hint)
        XCTAssertEqual(events.count, 1)
        XCTAssertFalse(sc.busy)
        XCTAssertGreaterThan(sc.lastScanAt, 0)
    }

    func testHangingScanTimesOutAndNextRoundWaitsForWorker() {
        let sc = FakeScanner(behavior: .hang)
        let start = Date()
        let hint = sc.tick()
        let elapsed = Date().timeIntervalSince(start)
        XCTAssertNil(hint)
        XCTAssertGreaterThanOrEqual(elapsed, 0.4)
        XCTAssertLessThan(elapsed, 0.95)
        XCTAssertTrue(sc.busy, "超时后 worker 仍在跑，busy 必须保持 true")

        var events: [[DeviceState]] = []
        sc.subscribe { events.append($0) }
        sc.behavior = .ok
        sc.statesOut = [makeState("mouse", .ok, 50)]
        let second = sc.tick()
        XCTAssertNil(second)
        XCTAssertEqual(events.count, 1, "必须等上一轮收尾后再重扫")
        XCTAssertFalse(sc.busy)
    }

    func testSleepingDeviceUsesLongIntervalAndBurstUsesFastInterval() {
        let sleeping = FakeScanner(behavior: .ok, states: [makeState("keyboard", .sleeping, 99)])
        XCTAssertEqual(sleeping.tick() ?? -1, BatteryScanner.sleepingInterval, accuracy: 0.001)
        XCTAssertTrue(sleeping.needing)

        let burst = FakeScanner(behavior: .ok, states: [makeState("keyboard", .sleeping, 99)])
        burst.burstUntil = Date().timeIntervalSince1970 + BatteryScanner.wakeBurst
        XCTAssertEqual(burst.tick() ?? -1, BatteryScanner.activeInterval, accuracy: 0.001)

        let ok = FakeScanner(behavior: .ok, states: [makeState("keyboard", .ok, 99)])
        XCTAssertNil(ok.tick())
        XCTAssertFalse(ok.needing)
    }

    func testManualRefreshIsNotSwallowed() {
        let sc = FakeScanner(behavior: .ok, states: [makeState("mouse", .ok, 42)])
        var events: [[DeviceState]] = []
        sc.subscribe { events.append($0) }
        sc.refreshNow()
        XCTAssertTrue(sc.pending)
        _ = sc.tick()
        XCTAssertEqual(events.count, 1)
        XCTAssertFalse(sc.pending)
    }

    func testEmptyEnumerationKeepsPreviousStates() {
        final class EmptyEnumScanner: BatteryScanner {
            override func enumerate() -> [DeviceInfo] { [] }
        }
        let sc = EmptyEnumScanner()
        let old = makeState("keyboard", .ok, 77)
        sc.states[old.key] = old
        let kept = sc.scanOnce()
        XCTAssertEqual(kept.count, 1)
        XCTAssertEqual(kept.first?.key, old.key)
    }
}

final class ToastLayoutTests: XCTestCase {
    private let short = "G304 Lightspeed 电量只剩 9%，请及时更换电池"
    private let long = "VGN DragonFly F2 Pro Max 电量只剩 15%，接收器信号较弱，"
        + "建议先充电再继续使用，避免游戏中突然断连影响操作手感。"

    func testMetricsMatchSystemBanner() {
        XCTAssertEqual(ToastLayout.width, 340)
        XCTAssertEqual(ToastLayout.icon, 30)
        XCTAssertEqual(ToastLayout.textWidth, ToastLayout.width - ToastLayout.pad - ToastLayout.icon
                       - ToastLayout.textGap - ToastLayout.pad)
        XCTAssertEqual(ToastLayout.height(lines: 1), ToastLayout.bodyY + ToastLayout.lineHeight + ToastLayout.bottom)
        XCTAssertEqual(ToastLayout.height(lines: 2), 85)
    }

    func testShortBodyFitsOneLine() {
        XCTAssertEqual(ToastLayout.wrapCount(short), 1)
        XCTAssertEqual(ToastLayout.fitBody(short), short)
        XCTAssertEqual(ToastLayout.height(lines: ToastLayout.lineCount(short)), 69)
    }

    func testLongBodyIsTruncatedToTwoLines() {
        let fitted = ToastLayout.fitBody(long)
        XCTAssertEqual(ToastLayout.lineCount(fitted), ToastLayout.maxLines)
        XCTAssertTrue(fitted.hasSuffix("…"))
        XCTAssertLessThan(fitted.count, long.count)
        XCTAssertLessThanOrEqual(ToastLayout.wrapCount(fitted), ToastLayout.maxLines)
    }

    func testEmptyBody() {
        XCTAssertEqual(ToastLayout.fitBody("   "), "")
        XCTAssertEqual(ToastLayout.wrapCount(""), 1)
        XCTAssertEqual(ToastLayout.height(lines: 1), 69)
    }

    func testManagerDismissAllClearsActiveList() {
        _ = NSApplication.shared
        ToastManager.shared.dismissAll()
        XCTAssertEqual(ToastManager.shared.activeCount, 0)
        ToastManager.shared.show(theme: Theme(name: ThemeName.light), title: "电量偏低",
                                 body: short, percent: 9)
        XCTAssertEqual(ToastManager.shared.activeCount, 1)
        // 没有电量数字的信息类通知（如授权提示）走另一套强调色图标
        ToastManager.shared.show(theme: Theme(name: ThemeName.dark), title: "在「输入监控」里勾选本应用",
                                 body: "列表里没有它时，点列表下方的「+」选中本应用")
        XCTAssertEqual(ToastManager.shared.activeCount, 2)
        ToastManager.shared.dismissAll()
        XCTAssertEqual(ToastManager.shared.activeCount, 0)
    }
}

final class VoltageCurveTests: XCTestCase {
    func testCurveEndpoints() {
        XCTAssertEqual(voltageToLevel(3050, charging: false), 1)
        XCTAssertEqual(voltageToLevel(4186, charging: false), 100)
        XCTAssertEqual(voltageToLevel(4186, charging: true), 99)
        XCTAssertEqual(voltageToLevel(3420, charging: false), 5)
        XCTAssertEqual(voltageToLevel(2000, charging: false), 1)
        XCTAssertEqual(voltageToLevel(4110, charging: false), 100)
    }

    func testLogitechCurve() {
        XCTAssertEqual(LogitechHidppProtocol.voltageToPercent(4186), 100)
        XCTAssertEqual(LogitechHidppProtocol.voltageToPercent(4300), 100)
        XCTAssertEqual(LogitechHidppProtocol.voltageToPercent(3500), 0)
        XCTAssertEqual(LogitechHidppProtocol.voltageToPercent(3000), 0)
        XCTAssertEqual(LogitechHidppProtocol.voltageToPercent(4067), 90)
    }
}

final class PercentStabilizerTests: XCTestCase {
    func testRapidRepeatSamplesDoNotChangeDisplayedValue() {
        var filter = PercentStabilizer()
        XCTAssertEqual(filter.feed(88, at: 0), 88)
        // 10 秒内每 0.2 秒读一次，电压随负载忽高忽低
        let jitter = [82, 90, 84, 86, 81, 89]
        for i in 0..<50 {
            let value = filter.feed(jitter[i % jitter.count], at: 0.2 * Double(i + 1))
            XCTAssertEqual(value, 88, "连点期间电量不应变化")
        }
        XCTAssertEqual(filter.displayed, 88)
    }

    func testSingleOutlierAfterLongIdleIsIgnored() {
        var filter = PercentStabilizer()
        XCTAssertEqual(filter.feed(88, at: 0), 88)
        XCTAssertEqual(filter.feed(82, at: 300), 88, "休眠很久后的单个抖动样本不改变显示")
        XCTAssertEqual(filter.feed(88, at: 360), 88)
    }

    func testSustainedChangeIsAccepted() {
        var filter = PercentStabilizer()
        XCTAssertEqual(filter.feed(88, at: 0), 88)
        var shown = 88
        for step in 1...4 {
            shown = filter.feed(80, at: 15 * Double(step))
        }
        XCTAssertLessThanOrEqual(shown, 84)
        XCTAssertGreaterThanOrEqual(shown, 80)
    }

    func testOnePointDriftNeedsSlowHold() {
        var filter = PercentStabilizer()
        XCTAssertEqual(filter.feed(90, at: 0), 90)
        for step in 1...5 {
            XCTAssertEqual(filter.feed(89, at: 15 * Double(step)), 90, "1% 漂移需要持续更久")
        }
        var shown = 90
        for step in 6...12 {
            shown = filter.feed(89, at: 15 * Double(step))
        }
        XCTAssertEqual(shown, 89)
    }

    func testOutOfRangeIsClamped() {
        var high = PercentStabilizer()
        XCTAssertEqual(high.feed(150, at: 0), 100)
        var low = PercentStabilizer()
        XCTAssertEqual(low.feed(-20, at: 0), 0)
    }
}

final class BluetoothBatteryTests: XCTestCase {
    private func bluetoothDevice(transport: String = "Bluetooth Low Energy",
                                 physicalID: String = "2E329F69-83B1-1E8A-DEF0-EEBC521FF1D8") -> DeviceInfo {
        let dev = DeviceInfo(key: "000E:3412", vid: 0x000E, pid: 0x3412,
                             dongleName: "BT5.0 KB", kind: "keyboard")
        dev.interfaces.append(HidInterfaceInfo(path: "/dev/bt", usagePage: 0x01, usage: 0x06,
                                               transport: transport, physicalDeviceID: physicalID))
        return dev
    }

    func testBluetoothDeviceDetection() {
        let dev = bluetoothDevice()
        XCTAssertTrue(dev.isBluetooth)
        XCTAssertEqual(dev.bluetoothID, "2E329F69-83B1-1E8A-DEF0-EEBC521FF1D8")
        XCTAssertTrue(BluetoothBatteryProtocol().matches(dev))

        let usb = DeviceInfo(key: "3554:FB3E", vid: 0x3554, pid: 0xFB3E, kind: "mouse")
        usb.interfaces.append(HidInterfaceInfo(path: "/dev/usb", usagePage: 0x01, usage: 0x02,
                                               transport: "USB"))
        XCTAssertFalse(usb.isBluetooth)
        XCTAssertNil(usb.bluetoothID)
        XCTAssertFalse(BluetoothBatteryProtocol().matches(usb))

        let classic = bluetoothDevice(transport: "Bluetooth", physicalID: "")
        XCTAssertTrue(classic.isBluetooth)
        XCTAssertNil(classic.bluetoothID)
    }

    func testPeripheralMatching() {
        XCTAssertTrue(BluetoothBatteryReader.matches(
            candidateID: "2e329f69-83b1-1e8a-def0-eebc521ff1d8", candidateName: "BT5.0 KB",
            identifier: "2E329F69-83B1-1E8A-DEF0-EEBC521FF1D8", name: "BT5.0 KB"))
        // 有 UUID 时只认 UUID，不按同名兜底，避免两台同名设备串台
        XCTAssertFalse(BluetoothBatteryReader.matches(
            candidateID: "AAAAAAAA-0000-0000-0000-000000000000", candidateName: "BT5.0 KB",
            identifier: "2E329F69-83B1-1E8A-DEF0-EEBC521FF1D8", name: "BT5.0 KB"))
        // 没有 UUID 才退回按名字匹配
        XCTAssertTrue(BluetoothBatteryReader.matches(
            candidateID: "whatever", candidateName: "BT5.0 KB", identifier: "", name: "BT5.0 KB"))
        XCTAssertFalse(BluetoothBatteryReader.matches(
            candidateID: "whatever", candidateName: "Other", identifier: "", name: "BT5.0 KB"))
    }

    func testBatteryLevelParsing() {
        XCTAssertEqual(BluetoothBatteryReader.parseLevel(Data([0x3C])), 60)
        XCTAssertEqual(BluetoothBatteryReader.parseLevel(Data([0x00])), 0)
        XCTAssertEqual(BluetoothBatteryReader.parseLevel(Data([0x64])), 100)
        XCTAssertNil(BluetoothBatteryReader.parseLevel(Data([0x65])))
        XCTAssertNil(BluetoothBatteryReader.parseLevel(Data()))
        XCTAssertNil(BluetoothBatteryReader.parseLevel(nil))
    }

    func testCacheKeyFallsBackToNameWithoutIdentifier() {
        XCTAssertEqual(BluetoothBatteryReader.cacheKey(identifier: "abc", name: "BT5.0 KB"), "ABC")
        XCTAssertEqual(BluetoothBatteryReader.cacheKey(identifier: "", name: "BT5.0 KB"), "name:BT5.0 KB")
    }

    func testReaderRefusesWithoutUsageDescription() {
        // xctest 进程没有 NSBluetoothAlwaysUsageDescription：不能创建 CBCentralManager（会触发
        // TCC 崩溃），应直接返回 unavailable。
        guard !BluetoothBatteryReader.canUseBluetooth else { return }
        let result = BluetoothBatteryReader.shared.read(identifier: "X", name: "N", timeout: 0.2)
        guard case .unavailable = result else {
            return XCTFail("缺少用途说明时应返回 unavailable，实际 \(result)")
        }
    }

    func testDisplayedPercentUsesRawGATTValueForBluetooth() {
        // 蓝牙 GATT 电量是设备直接上报的百分比，必须原样显示，不能套平滑器否则会滞后于系统设置
        let bt = bluetoothDevice()
        let btState = DeviceState(info: bt)
        XCTAssertEqual(BatteryScanner.displayedPercent(50, device: bt, state: btState, at: 0), 50)
        XCTAssertEqual(BatteryScanner.displayedPercent(60, device: bt, state: btState, at: 1), 60)

        // 非蓝牙设备仍由平滑器过滤电压换算带来的突变
        let wired = DeviceInfo(key: "046D:C53F", vid: 0x046D, pid: 0xC53F, kind: "mouse")
        wired.interfaces.append(HidInterfaceInfo(path: "/dev/usb", usagePage: 0x01, usage: 0x02,
                                                 transport: "USB"))
        let wiredState = DeviceState(info: wired)
        XCTAssertEqual(BatteryScanner.displayedPercent(50, device: wired, state: wiredState, at: 0), 50)
        XCTAssertEqual(BatteryScanner.displayedPercent(60, device: wired, state: wiredState, at: 1), 50)
    }
}

final class SettingsHideUnreportedTests: XCTestCase {
    func testHideUnreportedDefaultsOffAndPersists() {
        let suite = "BatteryCheckKitTests.hideUnreported"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let settings = Settings(defaults: defaults)
        XCTAssertFalse(settings.hideUnreported)
        settings.hideUnreported = true
        XCTAssertTrue(Settings(defaults: defaults).hideUnreported)
        settings.hideUnreported = false
        XCTAssertFalse(Settings(defaults: defaults).hideUnreported)
    }
}

final class VisibleStatesTests: XCTestCase {
    private func makeState(_ key: String, status: DeviceStatus) -> DeviceState {
        let info = DeviceInfo(key: key, vid: 1, pid: 2, dongleName: key, kind: "keyboard")
        let state = DeviceState(info: info)
        state.reading = BatteryReading(percent: status == .ok ? 50 : nil, status: status)
        return state
    }

    func testHideUnreportedOnlyRemovesNoApiDevices() {
        let states = [makeState("OK", status: .ok),
                      makeState("NOAPI", status: .noApi),
                      makeState("SLEEP", status: .sleeping),
                      makeState("NOACCESS", status: .noAccess)]
        XCTAssertEqual(AppController.visibleStates(states, hideUnreported: false).map(\.key),
                       ["OK", "NOAPI", "SLEEP", "NOACCESS"])
        XCTAssertEqual(AppController.visibleStates(states, hideUnreported: true).map(\.key),
                       ["OK", "SLEEP", "NOACCESS"])
    }
}
