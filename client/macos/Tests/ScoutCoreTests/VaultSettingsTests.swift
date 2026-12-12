import Foundation
import XCTest
@testable import ScoutCore

final class VaultSettingsTests: XCTestCase {
    func testValidatesClippingsSavesSelectionAndKeepsEachIndexSeparate() throws {
        let root = FileManager.default.temporaryDirectory
            .appendingPathComponent("scout-vault-tests-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let first = root.appendingPathComponent("资料库 A/Clippings", isDirectory: true)
        let second = root.appendingPathComponent("资料库 B/Clippings", isDirectory: true)
        for folder in [first, second] {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        }
        let file = root.appendingPathComponent("runtime/vault-settings.json")
        let settings = VaultSettings(file: file)

        XCTAssertNil(try settings.load())
        XCTAssertThrowsError(try settings.selection(for: first.deletingLastPathComponent().path))
        XCTAssertThrowsError(try settings.selection(for: root.appendingPathComponent("Missing/Clippings").path))
        let a = try settings.selection(for: first.path)
        let b = try settings.selection(for: second.path, current: a)
        XCTAssertEqual(a.clippingsDirectory, first.resolvingSymlinksInPath())
        XCTAssertEqual(a.vaultRoot, first.deletingLastPathComponent().resolvingSymlinksInPath())
        XCTAssertNotEqual(a.databasePath, b.databasePath)
        XCTAssertEqual(try settings.selection(for: first.path, current: b).databasePath, a.databasePath)

        try settings.save(b)
        XCTAssertEqual(try VaultSettings(file: file).load(), b)
        let json = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as? [String: String]
        XCTAssertEqual(json?["clippings_path"], b.clippingsDirectory.path)
        XCTAssertEqual(json?["db_path"], b.databasePath)
    }

    func testConfirmingCurrentClippingsReusesAnExplicitDatabase() throws {
        let root = FileManager.default.temporaryDirectory
            .appendingPathComponent("scout-vault-tests-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let folder = root.appendingPathComponent("Clippings", isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let existing = VaultSelection(clippingsDirectory: folder, databasePath: root.appendingPathComponent("existing.sqlite3").path)
        let settings = VaultSettings(file: root.appendingPathComponent("runtime/vault-settings.json"))
        XCTAssertEqual(try settings.selection(for: folder.path, current: existing).databasePath, existing.databasePath)
    }
}
