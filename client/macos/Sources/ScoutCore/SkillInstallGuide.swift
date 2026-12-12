import Foundation

public enum SkillInstallGuide {
    public static func load(repoRoot: URL) throws -> [MarkdownBlock] {
        let path = "docs/ops/agent-skills.md"
        let url = Bundle.main.url(forResource: "agent-skills", withExtension: "md")
            ?? repoRoot.appendingPathComponent(path)
        let markdown = try String(contentsOf: url, encoding: .utf8)
        return MarkdownLoader.parseBlocks(body: markdown, vaultRoot: repoRoot, articleRelativePath: path)
    }
}
