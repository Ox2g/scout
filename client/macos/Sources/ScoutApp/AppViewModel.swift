import Foundation
import ScoutCore
import SwiftUI

@MainActor
final class AppViewModel: ObservableObject {
    @Published var vaultRoot: URL
    @Published var dbPath: String
    @Published var allArticles: [ArticleRecord] = []
    @Published var tags: [TagItem] = []
    @Published var criteria: ArticleFilterCriteria = {
        var c = ArticleFilterCriteria()
        c.scope = .today
        return c
    }()

    @Published var selectedArticleID: String?
    @Published var multiSelectedIDs: Set<String> = []
    @Published var isComparing: Bool = false
    @Published var loadedDocument: LoadedArticleDocument?
    @Published var statusBanner: String?
    @Published var errorMessage: String?

    @Published var customRangeEnabled: Bool = false
    @Published var customStartDate: Date = Calendar.current.date(byAdding: .day, value: -7, to: Date()) ?? Date()
    @Published var customEndDate: Date = Date()

    private var store: SQLiteStore?
    private var openedArticleIDs: Set<String> = []
    private let repoRoot: URL?

    init(vaultRoot: URL, dbPath: String, repoRoot: URL? = nil) {
        self.vaultRoot = vaultRoot
        self.dbPath = dbPath
        self.repoRoot = repoRoot
        self.reload()
    }

    var filteredArticles: [ArticleRecord] {
        var active = criteria
        if customRangeEnabled {
            active.scope = .all
            active.dateMode = .dateRange(
                start: FilterEngine.todayDateString(date: customStartDate),
                end: FilterEngine.todayDateString(date: customEndDate)
            )
        }
        return FilterEngine.apply(articles: allArticles, criteria: active)
    }

    var selectedArticle: ArticleRecord? {
        guard let id = selectedArticleID else { return nil }
        return allArticles.first(where: { $0.id == id })
    }

    var comparisonCards: [ComparisonCard] {
        let selected = allArticles.filter { multiSelectedIDs.contains($0.id) }
        return ComparisonBuilder.build(articles: selected)
    }

    var todayCount: Int {
        let today = FilterEngine.todayDateString()
        return allArticles.filter { $0.createdDate == today }.count
    }

    var uncategorizedCount: Int {
        allArticles.filter(\.isUncategorized).count
    }

    var needsAttentionCount: Int {
        allArticles.filter(\.needsAttention).count
    }

    func reload() {
        errorMessage = nil
        do {
            let s = try SQLiteStore(dbPath: dbPath)
            self.store = s
            self.allArticles = try s.fetchArticles()
            self.tags = try s.fetchTagsWithCounts()
            if let currentId = selectedArticleID, let art = allArticles.first(where: { $0.id == currentId }) {
                self.loadedDocument = MarkdownLoader.loadArticle(vaultRoot: vaultRoot, article: art)
            } else if let first = filteredArticles.first {
                selectArticle(first)
            } else {
                self.loadedDocument = nil
            }
        } catch {
            self.errorMessage = error.localizedDescription
        }
    }

    func selectArticle(_ article: ArticleRecord) {
        selectedArticleID = article.id
        isComparing = false
        loadedDocument = MarkdownLoader.loadArticle(vaultRoot: vaultRoot, article: article)
        if let store {
            let eventType = openedArticleIDs.contains(article.id) ? "article_revisit" : "article_open"
            openedArticleIDs.insert(article.id)
            try? store.recordReadingEvent(articleId: article.id, eventType: eventType)
        }
    }

    func toggleTag(_ tagName: String) {
        if criteria.selectedTagNames.contains(tagName) {
            criteria.selectedTagNames.remove(tagName)
        } else {
            criteria.selectedTagNames.insert(tagName)
        }
    }

    func toggleMultiSelect(_ articleID: String) {
        if multiSelectedIDs.contains(articleID) {
            multiSelectedIDs.remove(articleID)
        } else {
            multiSelectedIDs.insert(articleID)
        }
    }

    func enterComparison() {
        guard multiSelectedIDs.count >= 2 else { return }
        isComparing = true
        if let store {
            for aid in multiSelectedIDs {
                try? store.recordReadingEvent(articleId: aid, eventType: "compare_include")
            }
        }
    }

    func jumpFromComparison(to article: ArticleRecord) {
        // Preserves current sidebar/search/tag filters and multi-selection
        selectArticle(article)
    }

    func overrideTier(for article: ArticleRecord, newTier: String, reason: String) {
        guard let store else { return }
        do {
            try store.overrideRecommendation(articleId: article.id, newTier: newTier, reason: reason)
            statusBanner = "已将《\(article.title)》改档为「\(newTier)」，并记录反馈供后续策略学习。"
            reload()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func rescanVault() {
        guard let repoRoot else {
            reload()
            return
        }
        let proc = Process()
        let environment = ProcessInfo.processInfo.environment
        var arguments: [String] = []
        if let python = environment["SCOUT_PYTHON"], !python.isEmpty {
            proc.executableURL = URL(fileURLWithPath: python)
        } else {
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/env")
            arguments.append("python3")
        }
        proc.currentDirectoryURL = repoRoot
        arguments += ["-B", "-m", "core.cli"]
        if let config = environment["SCOUT_CONFIG_PATH"] {
            arguments += ["--config", config]
        }
        arguments += [
            "--vault", vaultRoot.path,
            "--db", dbPath,
            "scan",
        ]
        proc.arguments = arguments
        do {
            try proc.run()
            proc.waitUntilExit()
            if proc.terminationStatus == 0 {
                statusBanner = "资料库重新扫描完成，已同步最新路径、概要与手工标签。"
            } else {
                errorMessage = "重新扫描退出码 \(proc.terminationStatus)。请检查资料库设置与 Python 3.11+。"
            }
            reload()
        } catch {
            errorMessage = "触发重新扫描失败：\(error.localizedDescription)"
        }
    }
}
