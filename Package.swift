// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "BatteryCheck",
    platforms: [.macOS("26.0")],
    products: [
        .executable(name: "BatteryCheck", targets: ["BatteryCheck"]),
        .library(name: "BatteryCheckKit", targets: ["BatteryCheckKit"]),
    ],
    targets: [
        .target(
            name: "BatteryCheckKit",
            path: "Sources/BatteryCheckKit",
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
        .executableTarget(
            name: "BatteryCheck",
            dependencies: ["BatteryCheckKit"],
            path: "Sources/BatteryCheck",
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
        .testTarget(
            name: "BatteryCheckKitTests",
            dependencies: ["BatteryCheckKit"],
            path: "Tests/BatteryCheckKitTests",
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
    ]
)
