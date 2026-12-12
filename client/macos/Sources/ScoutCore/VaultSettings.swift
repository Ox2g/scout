import CryptoKit
import Foundation

public struct VaultSelection: Codable, Equatable {
    private let clippingsPath: String
    public let databasePath: String

    public var clippingsDirectory: URL { URL(fileURLWithPath: clippingsPath, isDirectory: true) }
    public var vaultRoot: URL { clippingsDirectory.deletingLastPathComponent() }

    public init(clippingsDirectory: URL, databasePath: String) {
        self.clippingsPath = clippingsDirectory.resolvingSymlinksInPath().path
        self.databasePath = databasePath
    }

    private enum CodingKeys: String, CodingKey {
        case clippingsPath = "clippings_path"
        case databasePath = "db_path"
    }

    fileprivate var isWellFormed: Bool {
        clippingsPath.hasPrefix("/") && clippingsDirectory.lastPathComponent == "Clippings"
            && databasePath.hasPrefix("/")
    }
}

public struct VaultSettings {
    public let file: URL

    public init(file: URL) {
        self.file = file
    }

    public func load() throws -> VaultSelection? {
        guard FileManager.default.fileExists(atPath: file.path) else { return nil }
        let selection = try JSONDecoder().decode(VaultSelection.self, from: Data(contentsOf: file))
        guard selection.isWellFormed else { throw SettingsError.invalidSettings }
        return selection
    }

    public func selection(for path: String, current: VaultSelection? = nil) throws -> VaultSelection {
        let expanded = (path.trimmingCharacters(in: .whitespacesAndNewlines) as NSString).expandingTildeInPath
        guard expanded.hasPrefix("/") else { throw SettingsError.invalidFolder }
        let folder = URL(fileURLWithPath: expanded, isDirectory: true)
            .standardizedFileURL.resolvingSymlinksInPath()
        guard folder.lastPathComponent == "Clippings" else { throw SettingsError.invalidFolder }
        do {
            _ = try FileManager.default.contentsOfDirectory(atPath: folder.path)
        } catch {
            throw SettingsError.unreadableFolder
        }
        if let current, current.clippingsDirectory.path == folder.path {
            return current
        }
        let digest = SHA256.hash(data: Data(folder.path.utf8)).map { String(format: "%02x", $0) }.joined()
        let database = file.deletingLastPathComponent().appendingPathComponent("vaults", isDirectory: true)
            .appendingPathComponent("\(digest).sqlite3").path
        return VaultSelection(clippingsDirectory: folder, databasePath: database)
    }

    public func save(_ selection: VaultSelection) throws {
        guard selection.isWellFormed else { throw SettingsError.invalidSettings }
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try JSONEncoder().encode(selection).write(to: file, options: .atomic)
    }

    private enum SettingsError: LocalizedError {
        case invalidFolder
        case unreadableFolder
        case invalidSettings

        var errorDescription: String? {
            switch self {
            case .invalidFolder: return "请选择名为 Clippings 的文件夹。"
            case .unreadableFolder: return "无法读取此 Clippings 文件夹，请检查路径或资料库权限。"
            case .invalidSettings: return "Vault 配置文件有误，请在菜单中重新选择 Clippings 文件夹。"
            }
        }
    }
}
