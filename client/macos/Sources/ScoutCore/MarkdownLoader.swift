import Foundation

public enum MarkdownLoader {
    public static func resolveObsidianEmbed(
        vaultRoot: URL,
        articleRelativePath: String,
        target: String
    ) -> LocalImageResolution {
        let cleanTarget = target.split(separator: "|", maxSplits: 1).first.map(String.init)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !cleanTarget.isEmpty else {
            return LocalImageResolution(rawTarget: target, resolvedURL: nil, errorMessage: "空的图片嵌入路径")
        }

        let canonicalVault = vaultRoot.standardizedFileURL.resolvingSymlinksInPath()
        let vaultPrefix = canonicalVault.path.hasSuffix("/") ? canonicalVault.path : canonicalVault.path + "/"

        let candidate: URL
        if cleanTarget.contains("/") {
            candidate = canonicalVault.appendingPathComponent(cleanTarget).standardizedFileURL.resolvingSymlinksInPath()
        } else {
            let nsRel = articleRelativePath as NSString
            let parentDir = nsRel.deletingLastPathComponent.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
            let stem = (nsRel.lastPathComponent as NSString).deletingPathExtension
            let shortRel = parentDir.isEmpty ? "_resources/\(stem)/\(cleanTarget)" : "\(parentDir)/_resources/\(stem)/\(cleanTarget)"
            candidate = canonicalVault.appendingPathComponent(shortRel).standardizedFileURL.resolvingSymlinksInPath()
        }

        guard candidate.path.hasPrefix(vaultPrefix) else {
            return LocalImageResolution(rawTarget: cleanTarget, resolvedURL: nil, errorMessage: "图片路径超出资料库安全范围")
        }

        var isDir: ObjCBool = false
        if FileManager.default.fileExists(atPath: candidate.path, isDirectory: &isDir), !isDir.boolValue {
            return LocalImageResolution(rawTarget: cleanTarget, resolvedURL: candidate, errorMessage: nil)
        }
        return LocalImageResolution(
            rawTarget: cleanTarget,
            resolvedURL: nil,
            errorMessage: cleanTarget.contains("/") ? "未找到本地图片文件：\(cleanTarget)" : "同名资源目录中未唯一定位图片：\(cleanTarget)"
        )
    }

    public static func loadArticle(vaultRoot: URL, article: ArticleRecord) -> LoadedArticleDocument {
        if article.relativePath.hasPrefix("pending://") {
            return LoadedArticleDocument(
                articleId: article.id,
                fileReadable: false,
                fileError: "文章正文尚未获取成功（\(article.retryReason ?? "待重试")），可先打开原始链接或重试收录。",
                sourceURL: article.sourceURL,
                liveSummary: article.summary,
                frontmatter: [:],
                blocks: []
            )
        }

        let canonicalVault = vaultRoot.standardizedFileURL.resolvingSymlinksInPath()
        let fileURL = canonicalVault.appendingPathComponent(article.relativePath).standardizedFileURL.resolvingSymlinksInPath()
        let vaultPrefix = canonicalVault.path.hasSuffix("/") ? canonicalVault.path : canonicalVault.path + "/"

        guard fileURL.path.hasPrefix(vaultPrefix) else {
            return LoadedArticleDocument(
                articleId: article.id,
                fileReadable: false,
                fileError: "文章路径超出资料库根目录范围。",
                sourceURL: article.sourceURL,
                liveSummary: article.summary,
                frontmatter: [:],
                blocks: []
            )
        }

        guard FileManager.default.fileExists(atPath: fileURL.path) else {
            return LoadedArticleDocument(
                articleId: article.id,
                fileReadable: false,
                fileError: "本地文件暂不可读、已移动或尚未从 iCloud 下载完成。可点击「重新扫描定位」或访问原始链接。",
                sourceURL: article.sourceURL,
                liveSummary: article.summary,
                frontmatter: [:],
                blocks: []
            )
        }

        guard let rawText = try? String(contentsOf: fileURL, encoding: .utf8) else {
            return LoadedArticleDocument(
                articleId: article.id,
                fileReadable: false,
                fileError: "文件当前无法读取（可能被占用或处于 iCloud 离线状态）。",
                sourceURL: article.sourceURL,
                liveSummary: article.summary,
                frontmatter: [:],
                blocks: []
            )
        }

        let (fm, body) = splitFrontmatter(rawText)
        let blocks = parseBlocks(body: body, vaultRoot: vaultRoot, articleRelativePath: article.relativePath)
        let liveSummary = fm["summary"]?.trimmingCharacters(in: .whitespacesAndNewlines)
        return LoadedArticleDocument(
            articleId: article.id,
            fileReadable: true,
            fileError: nil,
            sourceURL: fm["source"] ?? article.sourceURL,
            liveSummary: (liveSummary?.isEmpty == false) ? liveSummary : article.summary,
            frontmatter: fm,
            blocks: blocks
        )
    }

    private static func splitFrontmatter(_ text: String) -> ([String: String], String) {
        let lines = text.components(separatedBy: .newlines)
        guard lines.first?.trimmingCharacters(in: .whitespaces) == "---" else {
            return ([:], text)
        }
        var endIdx: Int?
        for i in 1..<lines.count {
            if lines[i].hasPrefix("---"), lines[i].trimmingCharacters(in: .whitespaces) == "---" {
                endIdx = i
                break
            }
        }
        guard let end = endIdx else { return ([:], text) }

        var fields: [String: String] = [:]
        var i = 1
        while i < end {
            let line = lines[i]
            if let colon = line.firstIndex(of: ":"), !line.hasPrefix(" ") {
                let key = String(line[..<colon]).trimmingCharacters(in: .whitespaces)
                let rest = String(line[line.index(after: colon)...]).trimmingCharacters(in: .whitespaces)
                i += 1
                if rest == "|-" || rest == "|" || rest == ">" {
                    var block: [String] = []
                    while i < end, lines[i].hasPrefix("  ") || lines[i].trimmingCharacters(in: .whitespaces).isEmpty {
                        if lines[i].hasPrefix("  ") {
                            block.append(String(lines[i].dropFirst(2)))
                        } else {
                            block.append("")
                        }
                        i += 1
                    }
                    fields[key] = block.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
                } else {
                    fields[key] = rest.trimmingCharacters(in: CharacterSet(charactersIn: "\"'"))
                }
            } else {
                i += 1
            }
        }
        let body = lines[(end + 1)...].joined(separator: "\n")
        return (fields, body)
    }

    public static func summaryExcerpt(_ summary: String?) -> String {
        let blocks = summaryBlocks(summary)
        guard !blocks.isEmpty else { return "待总结" }
        let prose = blocks.lazy.compactMap { block -> String? in
            switch block {
            case let .paragraph(_, text), let .blockquote(_, text), let .listItem(_, _, text): return text
            default: return nil
            }
        }.prefix(2).joined(separator: " ")
        let text: String
        if !prose.isEmpty {
            text = prose
        } else {
            switch blocks[0] {
            case let .heading(_, _, title): text = title
            case let .codeBlock(_, _, code): return code
            default: return "图片概要"
            }
        }
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnly)
        guard let formatted = try? AttributedString(markdown: text, options: options) else { return text }
        return String(formatted.characters)
    }

    public static func summaryBlocks(
        _ summary: String?, vaultRoot: URL? = nil, articleRelativePath: String? = nil
    ) -> [MarkdownBlock] {
        guard let summary else { return [] }
        let blocks = parseBlocks(body: summary) { target in
            let placeholder = LocalImageResolution(rawTarget: target, resolvedURL: nil, errorMessage: nil)
            guard let vaultRoot, let articleRelativePath else { return placeholder }
            let path = articleRelativePath as NSString
            let folder = (path.deletingLastPathComponent as NSString)
                .appendingPathComponent("_resources/\((path.lastPathComponent as NSString).deletingPathExtension)")
            let name = String(target.prefix { $0 != "|" }).trimmingCharacters(in: .whitespaces)
            let file = (name as NSString).lastPathComponent
            guard name == file || name == "\(folder)/\(file)",
                  ["png", "jpg", "jpeg", "gif", "webp", "svg", "avif", "heic"].contains((file as NSString).pathExtension.lowercased())
            else { return placeholder }
            let image = resolveObsidianEmbed(vaultRoot: vaultRoot, articleRelativePath: articleRelativePath, target: name)
            let expected = vaultRoot.standardizedFileURL.resolvingSymlinksInPath().appendingPathComponent(folder)
            guard image.resolvedURL?.deletingLastPathComponent().path == expected.path else { return placeholder }
            return image
        }
        // Give older, unformatted Chinese summaries breathing room without
        // reinterpreting sentence starts as headings or numbered Markdown.
        guard blocks.count == 1, case let .paragraph(_, text) = blocks[0],
              text.count >= 100, !text.contains(where: { "*_`[]<>~".contains($0) }) else {
            return blocks
        }
        let sentences = text.replacingOccurrences(
            of: #"([。！？]+[”’」』]?)(?=[^。！？”’」』])"#, with: "$1\n", options: .regularExpression
        )
        return sentences.split(separator: "\n").enumerated().map { index, sentence in
            .paragraph(id: "p-\(index + 1)", text: String(sentence))
        }
    }

    static func parseBlocks(body: String, vaultRoot: URL, articleRelativePath: String) -> [MarkdownBlock] {
        parseBlocks(body: body) { target in
            resolveObsidianEmbed(vaultRoot: vaultRoot, articleRelativePath: articleRelativePath, target: target)
        }
    }

    private static func parseBlocks(
        body: String,
        resolveLocalImage: (String) -> LocalImageResolution
    ) -> [MarkdownBlock] {
        let lines = body.components(separatedBy: .newlines)
        var blocks: [MarkdownBlock] = []
        var idx = 0
        var blockSeq = 0

        func nextId(_ prefix: String) -> String {
            blockSeq += 1
            return "\(prefix)-\(blockSeq)"
        }

        while idx < lines.count {
            let line = lines[idx]
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty {
                idx += 1
                continue
            }

            if trimmed == "---" {
                blocks.append(.divider(id: nextId("hr")))
                idx += 1
                continue
            }

            // Fenced code block
            if trimmed.hasPrefix("```") {
                let lang = String(trimmed.dropFirst(3)).trimmingCharacters(in: .whitespaces)
                idx += 1
                var codeLines: [String] = []
                while idx < lines.count, !lines[idx].trimmingCharacters(in: .whitespaces).hasPrefix("```") {
                    codeLines.append(lines[idx])
                    idx += 1
                }
                if idx < lines.count { idx += 1 }
                blocks.append(.codeBlock(id: nextId("code"), language: lang, code: codeLines.joined(separator: "\n")))
                continue
            }

            // Obsidian local image embed ![[...]]
            if trimmed.hasPrefix("![[") && trimmed.hasSuffix("]]") {
                let target = String(trimmed.dropFirst(3).dropLast(2))
                blocks.append(.localImage(resolveLocalImage(target)))
                idx += 1
                continue
            }

            // Standard remote Markdown image ![alt](url)
            if let match = matchRemoteImage(trimmed) {
                blocks.append(.remoteImage(id: nextId("rimg"), alt: match.alt, urlString: match.url))
                idx += 1
                continue
            }

            // Heading
            if trimmed.hasPrefix("#") {
                let hashes = trimmed.prefix(while: { $0 == "#" })
                let level = min(6, hashes.count)
                let rest = String(trimmed.dropFirst(level)).trimmingCharacters(in: .whitespaces)
                // A whitespace-separated closing hash run can also leave the heading empty.
                let onlyClosingHashes = hashes.count <= 6 && rest.allSatisfy { $0 == "#" }
                if !onlyClosingHashes {
                    blocks.append(.heading(id: nextId("h"), level: level, text: rest))
                }
                idx += 1
                continue
            }

            // Blockquote
            if trimmed.hasPrefix(">") {
                var quoteLines: [String] = []
                while idx < lines.count, lines[idx].trimmingCharacters(in: .whitespaces).hasPrefix(">") {
                    let q = lines[idx].trimmingCharacters(in: .whitespaces).dropFirst().trimmingCharacters(in: .whitespaces)
                    quoteLines.append(q)
                    idx += 1
                }
                blocks.append(.blockquote(id: nextId("q"), text: quoteLines.joined(separator: "\n")))
                continue
            }

            // List item
            if trimmed.hasPrefix("- ") || trimmed.hasPrefix("* ") {
                let content = String(trimmed.dropFirst(2))
                blocks.append(.listItem(id: nextId("li"), bullet: "•", text: content))
                idx += 1
                continue
            }
            if let dotIdx = trimmed.firstIndex(of: "."),
               trimmed[..<dotIdx].allSatisfy(\.isNumber),
               !trimmed[..<dotIdx].isEmpty {
                let after = trimmed.index(after: dotIdx)
                if after < trimmed.endIndex, trimmed[after] == " " {
                    let bullet = String(trimmed[...dotIdx])
                    let content = String(trimmed[trimmed.index(after: after)...])
                    blocks.append(.listItem(id: nextId("oli"), bullet: bullet, text: content))
                    idx += 1
                    continue
                }
            }

            // Paragraph
            var paraLines: [String] = [publicationText(trimmed)]
            idx += 1
            while idx < lines.count {
                let nxt = lines[idx].trimmingCharacters(in: .whitespaces)
                if nxt.isEmpty || nxt == "---" || nxt.hasPrefix("#") || nxt.hasPrefix("```") || nxt.hasPrefix(">") ||
                    nxt.hasPrefix("![[") || nxt.hasPrefix("- ") || nxt.hasPrefix("* ") ||
                    nxt.hasPrefix("1. ") || matchRemoteImage(nxt) != nil {
                    break
                }
                paraLines.append(publicationText(nxt))
                idx += 1
            }
            blocks.append(.paragraph(id: nextId("p"), text: paraLines.joined(separator: " ")))
        }
        return blocks
    }

    // Some clippings concatenate the labels and links of the publication header.
    private static let publicationHeader = try! NSRegularExpression(
        pattern: #"^Published((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [0-9]{1,2}, [0-9]{4})(?:Category(\[[^\]]+\]\(https?://[^)]+\)))?(?:Team(\[[^\]]+\]\(https?://[^)]+\)))?(Topics|Authors?)?$"#
    )

    private static func publicationText(_ line: String) -> String {
        guard line.hasPrefix("Published"),
              let match = publicationHeader.firstMatch(in: line, range: NSRange(line.startIndex..., in: line))
        else { return line }
        let labels = ["Published ", "Category ", "Team ", ""]
        return labels.enumerated().compactMap { index, label -> String? in
            guard let range = Range(match.range(at: index + 1), in: line) else { return nil }
            return label + line[range]
        }.joined(separator: " · ")
    }

    private static func matchRemoteImage(_ line: String) -> (alt: String, url: String)? {
        guard line.hasPrefix("!["),
              let mid = line.range(of: "]("),
              line.hasSuffix(")") else {
            return nil
        }
        let alt = String(line[line.index(line.startIndex, offsetBy: 2)..<mid.lowerBound])
        let url = String(line[mid.upperBound..<line.index(before: line.endIndex)]).trimmingCharacters(in: .whitespaces)
        guard !url.isEmpty else { return nil }
        return (alt, url)
    }
}
