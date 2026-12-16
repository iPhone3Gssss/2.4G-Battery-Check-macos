import Foundation

/// 描述符里的一个顶层 collection。
///
/// macOS 把每个 USB 接口暴露成一个 IOHIDDevice，接口内所有顶层 collection 共用
/// 一个句柄，`PrimaryUsagePage` 只反映第一个集合。协议匹配按「集合的 usage page /
/// usage + 该集合的报告长度」进行，所以这里按描述符逐项解析，还原出与 Windows
/// 语义一致的集合视图：
/// - 每个顶层 collection 一个 `HidCollection`
/// - 报告长度按该集合内所有主项（Input/Output/Feature）累加，嵌套集合并入父集合
/// - 集合内出现 Report ID 时，长度补 1 字节（*ReportByteLength 含 ID）
public struct HidCollection {
    public let usagePage: Int
    public let usage: Int
    /// 每个 (reportID, kind) 的负载字节数，kind 为 "in" / "out" / "feat"。
    public var sizes: [HidReportKey: Int] = [:]
    public var reportIDs: Set<Int> = []

    public func length(_ kind: String) -> Int {
        let payload = sizes.filter { $0.key.kind == kind }.map(\.value).max() ?? 0
        if payload == 0 { return 0 }
        let numbered = sizes.contains { $0.key.kind == kind && $0.key.reportID != 0 }
        return payload + (numbered ? 1 : 0)
    }
}

public struct HidReportKey: Hashable {
    public let reportID: Int
    public let kind: String
}

private enum MainItem {
    static let input = 0x8
    static let output = 0x9
    static let feature = 0xB
    static let collection = 0xA
    static let endCollection = 0xC
}

private enum GlobalTag {
    static let usagePage = 0x0
    static let reportSize = 0x7
    static let reportID = 0x8
    static let reportCount = 0x9
}

/// 解析报告描述符，返回顶层 collection 列表（按描述符顺序）。
public func parseCollections(_ descriptor: Data) -> [HidCollection] {
    let bytes = [UInt8](descriptor)
    var collections: [HidCollection] = []
    var stack: [HidCollection] = []

    var usagePage = 0
    var reportSize = 0
    var reportCount = 0
    var reportID = 0
    var usage = 0

    var i = 0
    let n = bytes.count
    let widths = [0, 1, 2, 4]

    while i < n {
        let prefix = Int(bytes[i])
        i += 1
        if prefix == 0xFE { // 长项：跳过
            if i >= n { break }
            let size = Int(bytes[i])
            i += 1 + size
            continue
        }

        let itemSize = prefix & 0x03
        let itemType = (prefix >> 2) & 0x03
        let itemTag = prefix >> 4
        let width = widths[itemSize]
        if i + width > n { break }
        var value = 0
        if width > 0 {
            for offset in 0..<width {
                value |= Int(bytes[i + offset]) << (8 * offset)
            }
        }
        i += width

        if itemType == 0x1 { // 全局项
            switch itemTag {
            case GlobalTag.usagePage: usagePage = value & 0xFFFF
            case GlobalTag.reportSize: reportSize = value
            case GlobalTag.reportCount: reportCount = value
            case GlobalTag.reportID: reportID = value
            default: break
            }
            continue
        }

        if itemType == 0x2 { // 局部项
            if itemTag == 0x0 { usage = value & 0xFFFF }
            continue
        }

        if itemType != 0x0 { // 保留项
            continue
        }

        if itemTag == MainItem.collection {
            // Collection 项的数据是「集合类型」；集合自身的 usage 来自紧邻它之前的
            // Usage 项；只有 4 字节写法才直接携带扩展 usage（page 在高 16 位）。
            let page: Int
            let collUsage: Int
            if width == 4 {
                page = (value >> 16) & 0xFFFF
                collUsage = value & 0xFFFF
            } else {
                page = usagePage
                collUsage = usage
            }
            let coll = HidCollection(usagePage: page, usage: collUsage)
            if stack.isEmpty { collections.append(coll) }
            stack.append(coll)
            usage = 0
            continue
        }

        if itemTag == MainItem.endCollection {
            if !stack.isEmpty {
                let child = stack.removeLast()
                if !stack.isEmpty {
                    for (key, size) in child.sizes {
                        stack[stack.count - 1].sizes[key, default: 0] += size
                    }
                    stack[stack.count - 1].reportIDs.formUnion(child.reportIDs)
                } else if !collections.isEmpty {
                    // HidCollection 是值类型：入栈时追加进 collections 的只是副本，
                    // 顶层集合关闭时必须把累计好的长度写回，否则长度全是 0
                    collections[collections.count - 1] = child
                }
            }
            usage = 0
            continue
        }

        if (itemTag == MainItem.input || itemTag == MainItem.output || itemTag == MainItem.feature),
           !stack.isEmpty {
            let kind: String
            switch itemTag {
            case MainItem.input: kind = "in"
            case MainItem.output: kind = "out"
            default: kind = "feat"
            }
            let nbytes = (reportSize * reportCount + 7) / 8
            let key = HidReportKey(reportID: reportID, kind: kind)
            let last = stack.count - 1
            stack[last].sizes[key, default: 0] += nbytes
            stack[last].reportIDs.insert(reportID)
            usage = 0
        }
    }

    return collections
}
