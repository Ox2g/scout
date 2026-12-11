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
    public let topicTags: [String]
    public let formatTag: String?
    public let recommendationTier: String
    public let recommendationRationale: String
    public let policyVersion: Int
    public let isManualOverride: Bool
    public let overrideReason: String

    public var displaySummary: String {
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
        topicTags.isEmpty
    }

    public var needsAttention: Bool {
        status != "indexed"
    }
}

public struct TagItem: Identifiable, Hashable, Sendable {
    public let id: String
    public let name: String
    public let kind: String // topic | format
    public let definition: String
    public let articleCount: Int
}

public struct LocalImageResolution: Hashable, Sendable {
    public let rawTarget: String
    public let resolvedURL: URL?
    public let errorMessage: String?
}

public enum MarkdownBlock: Identifiable, Hashable, Sendable {
    case heading(id: String, level: Int, text: String)
    case paragraph(id: String, text: String)
    case blockquote(id: String, text: String)
    case codeBlock(id: String, language: String, code: String)
    case listItem(id: String, bullet: String, text: String)
    case localImage(LocalImageResolution)
    case remoteImage(id: String, alt: String, urlString: String)

    public var id: String {
        switch self {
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
    public let article: ArticleRecord
    public let displaySummary: String
    public let isSummaryMissing: Bool
}
