import Foundation

/// `--diag` 诊断模式：枚举候选设备并逐个跑协议探测，输出纯文本报告。
public enum Diagnostics {
    public static func report() -> String {
        var lines: [String] = []
        func out(_ text: String = "") { lines.append(text) }
        out(String(repeating: "=", count: 70))
        out("2.4G Battery Check 诊断报告")
        out(String(repeating: "=", count: 70))
        let scanner = BatteryScanner()
        let devices = scanner.enumerate()
        out("")
        out("发现 \(devices.count) 个候选设备：")
        out("")
        for dev in devices {
            out("[\(dev.key)] \(friendlyName(dev)) (\(dev.kind))")
            out("  产品字符串: \(dev.dongleName)")
            for item in dev.interfaces {
                let vendor = item.isVendorCollection ? "True" : "False"
                out(String(format: "    接口 %04X:%04X in=%d out=%d feat=%d vendor=%@",
                           item.usagePage, item.usage, item.inputLen, item.outputLen, item.featureLen, vendor))
            }
            let r = scanner.queryDevice(dev)
            let pct = r.percent.map(String.init) ?? "None"
            let proto = r.proto.isEmpty ? "None" : r.proto
            out("  => status=\(r.status.rawValue) percent=\(pct) proto=\(proto) detail=\(r.detail)")
            out("")
        }
        out("")
        out("提示：键盘类设备在休眠时会拒绝查询，请先按任意键唤醒后再运行诊断。")
        return lines.joined(separator: "\n") + "\n"
    }

    /// 把报告写入 `~/Library/Logs/2.4GBatteryCheck/diagnostics.txt`，返回路径。
    public static func writeReport(_ report: String) throws -> URL {
        try FileManager.default.createDirectory(at: AppInfo.logDir, withIntermediateDirectories: true)
        let url = AppInfo.logDir.appendingPathComponent("diagnostics.txt")
        try report.write(to: url, atomically: true, encoding: .utf8)
        return url
    }
}
