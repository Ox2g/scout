import Foundation

public struct ArticleRecord: Identifiable, Hashable, Sendable {
    public let id: String
    public let sourceURL: String?
    public let relativePath: String
    public let title: String
    public let authors: [String]
    public let publishedDate: String?
    public let createdDate: String?
    public let descriptionText: String?
    public let summary: String?
    public let summaryVersion: Int
    public let status: String
    public let sourceType: String
    public let retryReason: String?
    public let tags: [String]
    public let recommendationTier: String
    public let recommendationRationale: String
    public let policyVersion: Int
    public let isManualOverride: Bool
    public let overrideReason: String
    public let contentHash: String?
    public let attentionChoice: String?
    public let hasConflict: Bool

    public var isPendingRetry: Bool { status == "pending_retry" }

    public var displaySummary: String {
        if isPendingRetry { return "尚未获取正文，请重新收录原始链接。" }
        let trimmed = (summary ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "待总结" : trimmed
    }

    public var sourceDomain: String {
        guard let raw = sourceURL, let url = URL(string: raw), let host = url.host else {
            return "本地文件"
        }
        return host
    }

    public var isUncategorized: Bool {
        !isPendingRetry && tags.isEmpty
    }

    public var needsAttention: Bool {
        !isPendingRetry && status != "indexed" && attentionChoice == nil
    }

    public var canMarkOriginal: Bool {
        status == "needs_metadata" && sourceURL == nil && !hasConflict && attentionChoice != "original"
    }

    public var attentionLabel: String? {
        if isPendingRetry { return nil }
        if attentionChoice == "original" { return "本地原创" }
        if attentionChoice == "ignore" { return "已忽略待补" }
        switch status {
        case "needs_metadata": return canMarkOriginal ? "缺少来源" : "请检查文章属性"
        case "offline_or_missing": return "文件缺失或离线"
        case "conflict": return "来源重复"
        default: return nil
        }
    }
}

public struct TagItem: Identifiable, Hashable, Sendable {
    public let id: String
    public let name: String
    public let definition: String
    public let articleCount: Int
}

public struct LocalImageResolution: Hashable, Sendable {
    public let rawTarget: String
    public let resolvedURL: URL?
    public let errorMessage: String?
}

public enum MarkdownBlock: Identifiable, Hashable, Sendable {
    case divider(id: String)
    case heading(id: String, level: Int, text: String)
    case paragraph(id: String, text: String)
    case blockquote(id: String, text: String)
    case codeBlock(id: String, language: String, code: String)
    case listItem(id: String, bullet: String, text: String)
    case localImage(LocalImageResolution)
    case remoteImage(id: String, alt: String, urlString: String)

    public var id: String {
        switch self {
        case let .divider(id): return id
        case let .heading(id, _, _): return id
        case let .paragraph(id, _): return id
        case let .blockquote(id, _): return id
        case let .codeBlock(id, _, _): return id
        case let .listItem(id, _, _): return id
        case let .localImage(res): return "loc-\(res.rawTarget)-\(res.resolvedURL?.path ?? res.errorMessage ?? "")"
        case let .remoteImage(id, _, _): return id
        }
    }
}

public struct LoadedArticleDocument: Sendable {
    public let articleId: String
    public let fileReadable: Bool
    public let fileError: String?
    public let sourceURL: String?
    public let liveSummary: String?
    public let frontmatter: [String: String]
    public let blocks: [MarkdownBlock]
}

public struct ComparisonCard: Identifiable, Hashable, Sendable {
    public let id: String
    public let position: Int
    public let article: ArticleRecord
    public let displaySummary: String
    public let isSummaryMissing: Bool
}
