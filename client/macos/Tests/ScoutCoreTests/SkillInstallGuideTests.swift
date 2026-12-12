import Foundation
import XCTest
@testable import ScoutCore

final class SkillInstallGuideTests: XCTestCase {
    func testGuideCoversEverySupportedHostAndBothScoutSkills() throws {
        let repo = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let blocks = try SkillInstallGuide.load(repoRoot: repo)
        let headings = blocks.compactMap { block -> String? in
            guard case let .heading(_, _, text) = block else { return nil }
            return text
        }.joined(separator: " ")
        for host in ["Codex", "Antigravity", "DeepSeek Harness", "WorkBuddy"] {
            XCTAssertTrue(headings.contains(host), host)
        }
        let commands = blocks.compactMap { block -> String? in
            guard case let .codeBlock(_, "bash", code) = block else { return nil }
            return code
        }.joined(separator: "\n")
        XCTAssertTrue(commands.contains("scout-clip"))
        XCTAssertTrue(commands.contains("scout-tags"))
        XCTAssertTrue(commands.contains(".agents/skills"))
        XCTAssertTrue(commands.contains("skill-packages/scout-clip.zip"))
    }
}
