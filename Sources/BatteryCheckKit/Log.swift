import Foundation

/// 轻量日志：同时写 stdout 与 `~/Library/Logs/2.4GBatteryCheck/app.log`。
/// 打包成 .app 后没有终端，日志文件是排查问题的唯一线索。
public final class Log {
    public static let shared = Log()

    private let lock = NSLock()
    private var handle: FileHandle?
    private var debugEnabled = false
    private let formatter: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd HH:mm:ss"
        return f
    }()

    private init() {}

    public func setup(debug: Bool) {
        lock.lock()
        debugEnabled = debug
        if handle == nil {
            let fm = FileManager.default
            try? fm.createDirectory(at: AppInfo.logDir, withIntermediateDirectories: true)
            let url = AppInfo.logDir.appendingPathComponent("app.log")
            if !fm.fileExists(atPath: url.path) {
                fm.createFile(atPath: url.path, contents: nil)
            }
            handle = try? FileHandle(forWritingTo: url)
            _ = try? handle?.seekToEnd()
        }
        lock.unlock()
    }

    public func info(_ message: @autoclosure () -> String) { write("INFO", message()) }
    public func warning(_ message: @autoclosure () -> String) { write("WARNING", message()) }

    public func debug(_ message: @autoclosure () -> String) {
        lock.lock()
        let enabled = debugEnabled
        lock.unlock()
        if enabled { write("DEBUG", message()) }
    }

    private func write(_ level: String, _ message: String) {
        let line = "\(formatter.string(from: Date())) \(level) \(message)\n"
        guard let data = line.data(using: .utf8) else { return }
        lock.lock()
        FileHandle.standardOutput.write(data)
        handle?.write(data)
        lock.unlock()
    }
}

public func logInfo(_ message: @autoclosure () -> String) { Log.shared.info(message()) }
public func logWarning(_ message: @autoclosure () -> String) { Log.shared.warning(message()) }
public func logDebug(_ message: @autoclosure () -> String) { Log.shared.debug(message()) }
