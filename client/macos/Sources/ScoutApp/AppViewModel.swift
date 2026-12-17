import Foundation
import ScoutCore
import SwiftUI

enum ArticleAction: String {
    case ignore, original, restore, delete

    var title: String {
        switch self {
        case .ignore: return "忽略待补"
        case .original: return "标记为本地原创"
        case .restore: return "恢复待补提示"
        case .delete: return "删除收录"
        }
    }
}

struct ArticleConfirmation: Identifiable {
    let id = UUID()
    let action: ArticleAction
    let targets: [ArticleRecord]
    var allRetries = false

    var title: String {
        if action != .delete { return "清除 \(targets.count) 篇待补提示？" }
        if allRetries { return "清空全部待重试（\(targets.count) 篇）？" }
        return targets.count == 1 ? "删除《\(targets[0].title)》？" : "删除当前列表勾选的 \(targets.count) 篇收录？"
    }

    var message: String {
        guard action == .delete else {
            return "仅忽略这 \(targets.count) 篇的待补提示，保留收录和文件。可在「全部文章」中恢复提示。"
        }
        if allRetries || targets.count > 1 {
            let pending = targets.filter { $0.relativePath.hasPrefix("pending://") }.count
            var lines = allRetries ? ["包含被筛选条件隐藏的待重试文章。"] : []
            if pending > 0 { lines.append("\(pending) 篇没有文件，仅删除记录，无法撤销。") }
            if targets.count > pending {
                lines.append("其余 \(targets.count - pending) 篇将删除索引，现有正文与专属图片移入 Scout 回收站。同步设备也会受影响，阅读记录无法恢复。")
            }
            return lines.joined(separator: "\n")
        }
        let article = targets[0]
        if article.relativePath.hasPrefix("pending://") {
            return "这次收录没有生成文件。将删除 Scout 中的重试记录，无法撤销。"
        }
        return "\(article.relativePath)\n\n将删除 Scout 记录，并把现有的 Markdown 和专属图片移到资料库 .trash。其他笔记引用的图片会保留。删除会同步到使用同一资料库的设备。"
    }
}

@Observable
final class ReaderState {
    var selectedID: String?
    var document: LoadedArticleDocument?
}

@MainActor
final class AppViewModel: ObservableObject {
    struct SavedFilter: Identifiable, Codable, Equatable {
        let name: String
        let criteria: ArticleFilterCriteria
        let date: CollectionDateFilter
        var id: String { name }
    }

    @Published private(set) var savedFilters: [SavedFilter] = []
    private var filtersFile: URL {
        URL(fileURLWithPath: vault.databasePath).appendingPathExtension("filters.json")
    }

    private func readFilters() {
        savedFilters = []
        guard FileManager.default.fileExists(atPath: filtersFile.path) else { return }
        do { savedFilters = try JSONDecoder().decode([SavedFilter].self, from: Data(contentsOf: filtersFile)) }
        catch { errorMessage = "无法读取常用筛选，请检查资料库索引旁的 filters.json。" }
    }

    private func writeFilters(_ list: [SavedFilter]) -> Bool {
        do {
            if FileManager.default.fileExists(atPath: filtersFile.path) {
                let existing = try JSONDecoder().decode([SavedFilter].self, from: Data(contentsOf: filtersFile))
                guard existing == savedFilters else {
                    readFilters()
                    errorMessage = "常用筛选已在另一窗口变更，已重新载入。"
                    return false
                }
            }
            try JSONEncoder().encode(list).write(to: filtersFile, options: .atomic)
            savedFilters = list
            return true
        } catch {
            errorMessage = "无法保存常用筛选，请检查索引目录权限和筛选文件。"
            return false
        }
    }

    func canSaveFilter(_ name: String) -> Bool {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        return !trimmed.isEmpty && !savedFilters.contains { $0.name.localizedCaseInsensitiveCompare(trimmed) == .orderedSame }
    }

    @discardableResult
    func saveFilter(_ name: String) -> Bool {
        guard canSaveFilter(name) else { return false }
        let item = SavedFilter(name: name.trimmingCharacters(in: .whitespacesAndNewlines),
                               criteria: criteria, date: collectionDateFilter)
        return writeFilters(savedFilters + [item])
    }

    func removeFilter(_ item: SavedFilter) {
        _ = writeFilters(savedFilters.filter { $0.id != item.id })
    }

    func applyFilter(_ item: SavedFilter) {
        replaceFilters(item.criteria, date: item.date)
    }

    @Published var confirmation: ArticleConfirmation?
    @Published private(set) var vault: VaultSelection
    @Published private(set) var isScanning = false
    @Published var showsVaultSettings = false
    @Published var showsSkillInstallGuide = false
    @Published var vaultSettingsError: String?
    @Published var allArticles: [ArticleRecord] = []
    private var facetIndex = FacetIndex([])
    @Published private(set) var tags: [TagItem] = []
    @Published var criteria = ArticleFilterCriteria() {
        didSet { if oldValue != criteria { refreshFilters() } }
    }
    private var replacingFilters = false
    private var readingAnchor: String?
    private var readingBlocks: [String: Int] = [:]

    func readingBlock(for id: String) -> Int? { readingBlocks[id] }

    func rememberBlock(_ block: Int?, for id: String) {
        guard selectedArticleID == id else { return }
        readingBlocks[id] = block
    }

    private(set) var filteredArticles: [ArticleRecord] = []

    private let reader = ReaderState()
    private(set) var selectedArticleID: String? {
        get { reader.selectedID }
        set { reader.selectedID = newValue }
    }
    @Published var multiSelectedIDs: Set<String> = []
    @Published var isComparing: Bool = false
    private(set) var loadedDocument: LoadedArticleDocument? {
        get { reader.document }
        set { reader.document = newValue }
    }
    @Published var statusBanner: String?
    @Published var errorMessage: String?

    @Published var collectionDateFilter: CollectionDateFilter = .today {
        didSet { if oldValue != collectionDateFilter { refreshFilters() } }
    }

    private var store: SQLiteStore?
    private var openedArticleIDs: Set<String> = []
    let repoRoot: URL
    private let vaultSettings: VaultSettings
    private let launchVault: VaultSelection
    private var usesSelectedClippings: Bool

    init(repoRoot: URL, launchVault: VaultSelection, vaultSettings: VaultSettings, useSavedVault: Bool) {
        self.repoRoot = repoRoot
        self.launchVault = launchVault
        self.vaultSettings = vaultSettings
        let result = Result { useSavedVault ? try vaultSettings.load() : nil }
        let saved = try? result.get()
        vault = saved ?? launchVault
        usesSelectedClippings = saved != nil
        if saved != nil { collectionDateFilter = .all }
        reload()
        readFilters()
        if case .failure = result {
            errorMessage = "无法读取 Vault 配置，请在「资料库 → 配置 Vault…」重新选择。"
        }
    }

    func replaceFilters(_ next: ArticleFilterCriteria, date: CollectionDateFilter) {
        replacingFilters = true
        criteria = next
        collectionDateFilter = date
        replacingFilters = false
        refreshFilters()
    }

    private var searchWorker = SearchWorker()
    private var searchTask: Task<Void, Never>?
    @Published private(set) var searching = false

    private func refreshFilters(reloadDocument: Bool = false) {
        guard !replacingFilters else { return }
        searchTask?.cancel()
        if reloadDocument { searchWorker = SearchWorker() }
        var active = criteria
        active.dateMode = collectionDateFilter.mode()
        let query = active.searchQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        if active.fullText == true && !query.isEmpty {
            active.searchQuery = ""
            filteredArticles = []
            searching = true
            searchTask = Task { [weak self, searchWorker, allArticles, vault] in
                do {
                    try await Task.sleep(nanoseconds: 120_000_000)
                    let ids = try await searchWorker.matches(query, articles: allArticles,
                                                             root: vault.vaultRoot, path: vault.databasePath)
                    guard !Task.isCancelled, let self else { return }
                    self.applyResults(allArticles.filter { ids.contains($0.id) }, active, reloadDocument)
                } catch {
                    guard !Task.isCancelled, let self else { return }
                    self.errorMessage = "全文检索失败，可切换到标题搜索。\(error.localizedDescription)"
                    self.applyResults([], active, reloadDocument)
                }
            }
            return
        }
        applyResults(allArticles, active, reloadDocument)
    }

    private func applyResults(_ articles: [ArticleRecord], _ active: ArticleFilterCriteria, _ reloadDocument: Bool) {
        (filteredArticles, tags) = facetIndex.results(articles, active)
        searching = false
        if !reloadDocument { isComparing = false }
        let next = filteredArticles.first { $0.id == readingAnchor }
            ?? filteredArticles.first { $0.id == selectedArticleID }
            ?? filteredArticles.first
        if next?.id != selectedArticleID || reloadDocument {
            selectedArticleID = next?.id
            loadedDocument = next.map { MarkdownLoader.loadArticle(vaultRoot: vault.vaultRoot, article: $0) }
        }
    }

    func selectScope(_ scope: SidebarScope) {
        var next = scope == .all ? ArticleFilterCriteria() : criteria
        next.scope = scope == .today ? .all : scope
        replaceFilters(next, date: scope == .today ? .today : .all)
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

    var batchTargets: [ArticleRecord] {
        filteredArticles.filter { $0.needsAttention && (multiSelectedIDs.isEmpty || multiSelectedIDs.contains($0.id)) }
    }

    var comparableIDs: Set<String> {
        Set(allArticles.lazy.filter { !$0.isPendingRetry && self.multiSelectedIDs.contains($0.id) }.map(\.id))
    }

    var deleteTargets: [ArticleRecord] {
        filteredArticles.filter { multiSelectedIDs.contains($0.id) }
    }

    func toggleFilteredSelection() {
        let ids = Set(filteredArticles.map(\.id))
        if ids.isSubset(of: multiSelectedIDs) { multiSelectedIDs.subtract(ids) }
        else { multiSelectedIDs.formUnion(ids) }
        if comparableIDs.count < 2 { isComparing = false }
    }

    func requestBatchDelete(allRetries: Bool = false) {
        let targets = allRetries ? allArticles.filter(\.isPendingRetry) : deleteTargets
        guard !isScanning, !targets.isEmpty else { return }
        confirmation = ArticleConfirmation(action: .delete, targets: targets, allRetries: allRetries)
    }

    func requestBatchIgnore() {
        let targets = batchTargets
        guard !isScanning, !targets.isEmpty else { return }
        confirmation = ArticleConfirmation(action: .ignore, targets: targets)
    }

    func request(_ action: ArticleAction, article: ArticleRecord) {
        guard !isScanning else { return }
        if action == .delete {
            confirmation = ArticleConfirmation(action: action, targets: [article])
        } else {
            Task { await perform(action, on: [article]) }
        }
    }

    func perform(_ action: ArticleAction, on articles: [ArticleRecord]) async {
        guard !isScanning, !articles.isEmpty else { return }
        isScanning = true
        statusBanner = nil
        defer { isScanning = false }
        do {
            let proc = command(vault, useSelectedClippings: usesSelectedClippings,
                               arguments: ["article", action.rawValue])
            let snapshots = articles.map { article -> [String: Any] in
                ["id": article.id, "relative_path": article.relativePath,
                 "status": article.status, "content_hash": article.contentHash as Any? ?? NSNull(),
                 "attention_choice": article.attentionChoice as Any? ?? NSNull()]
            }
            let data = try JSONSerialization.data(withJSONObject: snapshots)
            let output = Pipe()
            if action == .delete { proc.standardOutput = output }
            let status = try await run(proc, input: data)
            guard status == 0 else {
                errorMessage = "\(action.title)失败，请检查文件、资料库权限并重新扫描。"
                return
            }
            multiSelectedIDs.subtract(articles.map(\.id))
            if comparableIDs.count < 2 { isComparing = false }
            reload()
            if errorMessage == nil {
                statusBanner = "\(action.title) · \(articles.count) 篇"
                if action == .delete {
                    struct Counts: Decodable { let moved, records_only: Int }
                    let counts = try JSONDecoder().decode(Counts.self, from: output.fileHandleForReading.readDataToEndOfFile())
                    var lines: [String] = []
                    if counts.moved > 0 { lines.append("已移入 Scout 回收站 \(counts.moved) 篇") }
                    if counts.records_only > 0 { lines.append("仅删除记录 \(counts.records_only) 篇") }
                    statusBanner = lines.joined(separator: "，")
                }
            }
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func reload() {
        errorMessage = nil
        do {
            if let store, store.dbPath == vault.databasePath {
                let articles = try store.fetchArticles()
                if store.listChanged {
                    allArticles = articles
                    facetIndex = FacetIndex(articles)
                    multiSelectedIDs.formIntersection(articles.map(\.id))
                }
                refreshFilters(reloadDocument: true)
            } else {
                installIndex(try IndexContents(vault))
            }
        } catch {
            self.errorMessage = error.localizedDescription
        }
    }

    private struct IndexContents {
        let store: SQLiteStore
        let articles: [ArticleRecord]
        let facets: FacetIndex

        init(_ vault: VaultSelection) throws {
            store = try SQLiteStore(dbPath: vault.databasePath)
            articles = try store.fetchArticles()
            facets = FacetIndex(articles)
        }
    }

    private func installIndex(_ index: IndexContents) {
        store = index.store
        allArticles = index.articles
        facetIndex = index.facets
        multiSelectedIDs.formIntersection(index.articles.map(\.id))
        refreshFilters(reloadDocument: true)
    }

    func selectArticle(_ article: ArticleRecord) {
        readingAnchor = article.id
        selectedArticleID = article.id
        if isComparing { isComparing = false }
        loadedDocument = MarkdownLoader.loadArticle(vaultRoot: vault.vaultRoot, article: article)
        if let store {
            let eventType = openedArticleIDs.contains(article.id) ? "article_revisit" : "article_open"
            openedArticleIDs.insert(article.id)
            try? store.recordReadingEvent(articleId: article.id, eventType: eventType)
        }
    }

    var hiddenSelectionCount: Int { multiSelectedIDs.count - deleteTargets.count }

    func searchTags(_ query: String) -> [TagItem] {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return tags.filter { term.isEmpty || $0.name.localizedCaseInsensitiveContains(term) }
    }

    func escapeFilters() {
        if !criteria.searchQuery.isEmpty { criteria.searchQuery = "" }
        else { selectScope(.all) }
    }

    func toggleTag(_ tagName: String, exclusive: Bool = false) {
        var next = criteria
        if exclusive {
            next.selectedTagNames = [tagName]
            next.allDimensions = []
        } else if !next.selectedTagNames.insert(tagName).inserted {
            next.selectedTagNames.remove(tagName)
            let dimension = Facets.shared.dimension(tagName)
            if next.selectedTagNames.filter({ Facets.shared.dimension($0) == dimension }).count < 2 {
                next.allDimensions.remove(dimension)
            }
        }
        criteria = next
    }

    func toggleMultiSelect(_ articleID: String) {
        if multiSelectedIDs.contains(articleID) {
            multiSelectedIDs.remove(articleID)
            if !ComparisonAction(count: comparableIDs.count).isEnabled {
                isComparing = false
            }
        } else {
            multiSelectedIDs.insert(articleID)
        }
    }

    func enterComparison() {
        guard ComparisonAction(count: comparableIDs.count).isEnabled, !isComparing else { return }
        isComparing = true
        if let store {
            for aid in comparableIDs {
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

    func trashEntries() async throws -> [TrashEntry] {
        let proc = command(vault, useSelectedClippings: usesSelectedClippings, arguments: ["trash", "list"])
        let pipe = Pipe()
        proc.standardOutput = pipe
        // Drain while running. Large vaults can exceed the OS pipe buffer.
        let reader = Task.detached { pipe.fileHandleForReading.readDataToEndOfFile() }
        defer { try? pipe.fileHandleForWriting.close() }
        guard try await run(proc) == 0 else { throw TrashError.unavailable }
        return try JSONDecoder().decode([TrashEntry].self, from: await reader.value)
    }

    func manageTrash(_ action: TrashAction, ids: [String]) async throws {
        guard !isScanning, !ids.isEmpty else { throw TrashError.unavailable }
        isScanning = true
        defer { isScanning = false }
        let proc = command(vault, useSelectedClippings: usesSelectedClippings, arguments: ["trash", action.rawValue])
        proc.standardOutput = FileHandle.nullDevice
        guard try await run(proc, input: JSONEncoder().encode(ids)) == 0 else { throw TrashError.changed }
        if action == .recover { reload() }
        statusBanner = action == .recover ? "已恢复回收文件" : "已清空 \(ids.count) 项回收文件"
    }

    func rescanVault() {
        guard !isScanning else { return }
        isScanning = true
        statusBanner = "正在扫描并补齐分类、概要和阅读建议…"
        Task {
            defer { isScanning = false }
            do {
                if usesSelectedClippings {
                    _ = try vaultSettings.selection(for: vault.clippingsDirectory.path, current: vault)
                }
                let result = try await scan(vault, useSelectedClippings: usesSelectedClippings)
                reload()
                statusBanner = errorMessage == nil ? "扫描完成，\(result)" : nil
            } catch {
                statusBanner = nil
                errorMessage = error.localizedDescription
            }
        }
    }

    func openVaultSettings() {
        vaultSettingsError = nil
        showsVaultSettings = true
    }

    func configureVault(path: String) async -> Bool {
        guard !isScanning else { return false }
        isScanning = true
        vaultSettingsError = nil
        defer { isScanning = false }
        do {
            let selected = try vaultSettings.selection(for: path, current: vault)
            let target = selected.clippingsDirectory == launchVault.clippingsDirectory ? launchVault : selected
            let result = try await scan(target, useSelectedClippings: true)
            _ = try vaultSettings.selection(for: target.clippingsDirectory.path, current: target)
            let index = try IndexContents(target)
            try vaultSettings.save(target)

            vault = target
            usesSelectedClippings = true
            replacingFilters = true
            criteria = ArticleFilterCriteria()
            collectionDateFilter = .all
            replacingFilters = false
            readingAnchor = nil
            readingBlocks.removeAll()
            selectedArticleID = nil
            multiSelectedIDs.removeAll()
            openedArticleIDs.removeAll()
            isComparing = false
            loadedDocument = nil
            errorMessage = nil
            installIndex(index)
            readFilters()
            statusBanner = "已切换资料库，共 \(index.articles.count) 篇，\(result)"
            return true
        } catch {
            vaultSettingsError = error.localizedDescription
            return false
        }
    }

    private struct ScanCounts: Decodable {
        let completed: Int
        let errors: Int
    }

    private func scan(_ target: VaultSelection, useSelectedClippings: Bool) async throws -> String {
        let proc = command(target, useSelectedClippings: useSelectedClippings, arguments: ["scan", "--counts-only"])
        let output = Pipe()
        proc.standardOutput = output
        let status = try await run(proc)
        guard status == 0 else {
            throw ScanError.failed(status)
        }
        let data = output.fileHandleForReading.readDataToEndOfFile()
        let counts = try JSONDecoder().decode(ScanCounts.self, from: data)
        let warning = counts.errors == 0 ? "。" : "。有 \(counts.errors) 项异常，请检查文件内容与读写权限。"
        return "补齐 \(counts.completed) 篇\(warning)"
    }

    private func command(_ target: VaultSelection, useSelectedClippings: Bool, arguments command: [String]) -> Process {
        let proc = Process()
        let environment = ProcessInfo.processInfo.environment
        var arguments: [String] = []
        let configuredPython = environment["SCOUT_PYTHON"]
            ?? (Bundle.main.object(forInfoDictionaryKey: "ScoutPythonExecutable") as? String)
            ?? Self.versionedPython(in: environment["PATH"] ?? "")
        if let python = configuredPython, !python.isEmpty {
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
            "--vault", target.vaultRoot.path,
            "--db", target.databasePath,
        ]
        if useSelectedClippings {
            let logDirectory = URL(fileURLWithPath: target.databasePath)
                .deletingLastPathComponent().appendingPathComponent("logs/app")
            arguments += ["--clippings-subdir", target.clippingsDirectory.lastPathComponent, "--log-dir", logDirectory.path]
        }
        proc.arguments = arguments + command
        return proc
    }

    private static func versionedPython(in path: String) -> String? {
        for directory in path.split(separator: ":") where directory.hasPrefix("/") {
            for minor in (11...15).reversed() {
                let candidate = "\(directory)/python3.\(minor)"
                if FileManager.default.isExecutableFile(atPath: candidate) { return candidate }
            }
        }
        return nil
    }

    private func run(_ proc: Process, input: Data? = nil) async throws -> Int32 {
        let pipe = input.map { _ in Pipe() }
        if let pipe { proc.standardInput = pipe }
        return try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Int32, Error>) in
            proc.terminationHandler = { process in continuation.resume(returning: process.terminationStatus) }
            do {
                try proc.run()
                if let pipe, let input {
                    DispatchQueue.global().async {
                        defer { try? pipe.fileHandleForWriting.close() }
                        try? pipe.fileHandleForWriting.write(contentsOf: input)
                    }
                }
            } catch {
                continuation.resume(throwing: error)
            }
        }
    }

    private enum ScanError: LocalizedError {
        case failed(Int32)

        var errorDescription: String? {
            switch self {
            case let .failed(status): return "扫描失败（退出码 \(status)），请检查资料库权限和 Python 3.11+。"
            }
        }
    }
}
