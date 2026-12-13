// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "ScoutMacOS",
    platforms: [
        .macOS(.v14)
    ],
    products: [
        .library(name: "ScoutCore", targets: ["ScoutCore"]),
        .executable(name: "ScoutApp", targets: ["ScoutApp"]),
    ],
    targets: [
        .target(
            name: "ScoutCore",
            path: "Sources/ScoutCore",
            resources: [.process("Resources")],
            linkerSettings: [
                .linkedLibrary("sqlite3")
            ]
        ),
        .executableTarget(
            name: "ScoutApp",
            dependencies: ["ScoutCore"],
            path: "Sources/ScoutApp"
        ),
        .testTarget(
            name: "ScoutCoreTests",
            dependencies: ["ScoutCore", "ScoutApp"],
            path: "Tests/ScoutCoreTests"
        ),
    ]
)
