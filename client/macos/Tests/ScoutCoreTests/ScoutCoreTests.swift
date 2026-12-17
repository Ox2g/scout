import Foundation
import AppKit
import SQLite3
import SwiftUI
import XCTest
@testable import ScoutCore
@testable import ScoutApp

final class ScoutCoreTests: XCTestCase {
    func testLibraryBenchmark() throws {
        guard let path = ProcessInfo.processInfo.environment["SCOUT_BENCH_COPY"] else {
            throw XCTSkip("Requires an isolated database copy")
        }
        let store = try SQLiteStore(dbPath: path)
        let articles = try store.fetchArticles()
        let facets = FacetIndex(articles)
        func measureMS(_ name: String, _ work: () throws -> Int) rethrows {
            var times: [Double] = []
            var count = 0
            for _ in 0..<21 {
                let start = DispatchTime.now().uptimeNanoseconds
                count = try work()
                times.append(Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6)
            }
            times.sort()
            print("BENCH", name, count, times[10], times[19])
        }
        try measureMS("initial") { FacetIndex(try SQLiteStore(dbPath: path).fetchArticles()).results(articles, .init()).0.count }
        try measureMS("reload") { try store.fetchArticles().count }
        var c = ArticleFilterCriteria()
        c.searchQuery = "Agent"
        measureMS("title") { facets.results(articles, c).0.count }
        c.searchQuery = ""
        c.selectedTagNames = ["AI 智能体"]
        measureMS("tags") { facets.results(articles, c).0.count }
        let search = try LibrarySearch(path: path + ".fts")
        let vault = URL(fileURLWithPath: path).deletingLastPathComponent().appendingPathComponent("vault")
        let start = Date()
        let built = try search.sync(articles, vault: vault)
        print("BENCH sync", built, Date().timeIntervalSince(start))
        for q in ["Agent", "人工智能", "模型"] {
            try measureMS(q) { try search.match(q).count }
        }
    }

    @MainActor
    func testLibraryScope() async throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let vm = try filterFixture(dir)
        let a = try XCTUnwrap(vm.allArticles.first)
        try "只在正文出现".write(to: dir.appendingPathComponent(a.relativePath), atomically: true, encoding: .utf8)
        vm.criteria.searchQuery = "只在正文"
        XCTAssertTrue(vm.filteredArticles.isEmpty)
        vm.criteria.fullText = true
        for _ in 0..<200 where vm.searching { try await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertEqual(vm.filteredArticles.map(\.id), [a.id])
        vm.criteria.searchQuery = "模型"
        vm.criteria.fullText = false
        vm.criteria.searchQuery = ""
        try await Task.sleep(nanoseconds: 250_000_000)
        XCTAssertEqual(vm.filteredArticles, vm.allArticles)
    }

    func testLibrarySearch() throws {
        let root = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: root) }
        let db = root.appendingPathComponent("library.db")
        let vault = root.appendingPathComponent("vault")
        try seedDatabase(at: db, vaultURL: vault)
        let articles = try SQLiteStore(dbPath: db.path).fetchArticles()
        let a = try XCTUnwrap(articles.first { $0.summary?.isEmpty == false })
        let file = vault.appendingPathComponent(a.relativePath)
        try "---\nsecret: 私有字段\n---\n中文短词 A\"BC OR *".write(to: file, atomically: true, encoding: .utf8)
        let search = try LibrarySearch(path: root.appendingPathComponent("search.db").path)
        XCTAssertEqual(try search.sync([a], vault: vault), 1)
        XCTAssertEqual(try search.sync([a], vault: vault), 0)
        for q in ["短", "短词", "中文短", "a\"bc", "OR *", a.title, a.summary!] {
            XCTAssertEqual(try search.match(q), [a.id], q)
        }
        XCTAssertEqual(try search.match("私有字段"), [])
        try "修改之后".write(to: file, atomically: true, encoding: .utf8)
        XCTAssertEqual(try search.sync([a], vault: vault), 1)
        XCTAssertEqual(try search.match("中文短"), [])
        XCTAssertEqual(try search.match("修改之后"), [a.id])
        _ = try search.sync([], vault: vault)
        XCTAssertEqual(try search.match("修改之后"), [])
    }

    func testLibraryCachedFilters() throws {
        let root = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: root) }
        let db = root.appendingPathComponent("library.db")
        try seedDatabase(at: db, vaultURL: root)
        let records = try SQLiteStore(dbPath: db.path).fetchArticles()
        var expansions = 0
        let index = FacetIndex(records) { tags in
            expansions += 1
            return Facets.shared.expanded(tags)
        }
        for q in ["", "  记忆", "X", "agent", "工具", "工", "abc", "AgEnt"] {
            var criteria = ArticleFilterCriteria()
            criteria.searchQuery = q
            let actual = index.results(records, criteria)
            XCTAssertEqual(actual.0, FilterEngine.apply(articles: records, criteria: criteria))
            if q.isEmpty { XCTAssertEqual(actual.1, Facets.shared.counted(records)) }
        }
        XCTAssertEqual(expansions, records.count)
    }

    func testLibraryDelta() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let path = dir.appendingPathComponent("test.db")
        try seedDatabase(at: path, vaultURL: dir.appendingPathComponent("vault"))
        let store = try SQLiteStore(dbPath: path.path)
        let initial = try store.fetchArticles()
        var db: OpaquePointer?
        XCTAssertEqual(sqlite3_open(path.path, &db), SQLITE_OK)
        defer { sqlite3_close(db) }
        let id = try XCTUnwrap(initial.first(where: { !$0.tags.isEmpty })).id
        for (sql, count) in [
            ("SELECT 1", 0),
            ("UPDATE articles SET title='新标题', created_date=NULL WHERE id='\(id)'", 1),
            ("UPDATE recommendations SET rationale='changed' WHERE article_id='\(id)'", 1),
            ("UPDATE article_tags SET suppressed=1 WHERE article_id='\(id)'", 1),
            ("UPDATE article_tags SET suppressed=0 WHERE article_id='\(id)'", 1),
            ("DELETE FROM articles WHERE id='\(id)'", 0),
            ("INSERT INTO articles(id,title,relative_path,created_at_utc,updated_at_utc) VALUES ('new','新','new.md','1','1')", 1)
        ] {
            XCTAssertEqual(sqlite3_exec(db, sql, nil, nil, nil), SQLITE_OK)
            XCTAssertEqual(try store.fetchArticles(), try SQLiteStore(dbPath: path.path).fetchArticles(), sql)
            XCTAssertEqual(store.decodedCount, count, sql)
            XCTAssertEqual(store.listChanged, sql != "SELECT 1")
            if sql == "SELECT 1" {
                XCTAssertTrue(store.reusedOrder)
            }
        }
        XCTAssertEqual(sqlite3_exec(db, "UPDATE tags SET name=name || 'x'", nil, nil, nil), SQLITE_OK)
        XCTAssertEqual(try store.fetchArticles(), try SQLiteStore(dbPath: path.path).fetchArticles())
        XCTAssertFalse(store.reusedOrder)
    }

    func testLibraryOrderPlan() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let path = dir.appendingPathComponent("test.db")
        try seedDatabase(at: path, vaultURL: dir.appendingPathComponent("vault"))
        _ = try SQLiteStore(dbPath: path.path).fetchArticles()
        var db: OpaquePointer?
        XCTAssertEqual(sqlite3_open(path.path, &db), SQLITE_OK)
        defer { sqlite3_close(db) }
        var stmt: OpaquePointer?
        defer { sqlite3_finalize(stmt) }
        let sql = "EXPLAIN QUERY PLAN SELECT id FROM articles ORDER BY COALESCE(created_date,'') DESC, updated_at_utc DESC"
        XCTAssertEqual(sqlite3_prepare_v2(db, sql, -1, &stmt, nil), SQLITE_OK)
        var plan = ""
        while sqlite3_step(stmt) == SQLITE_ROW { plan += String(cString: sqlite3_column_text(stmt, 3)) }
        XCTAssertTrue(plan.contains("idx_articles_list"), plan)
        XCTAssertFalse(plan.contains("TEMP B-TREE"))
    }
    @MainActor
    func testFilterReadingPositionIsPerArticle() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let vm = try filterFixture(dir)
        let original = try XCTUnwrap(vm.allArticles.first { $0.tags.contains("软件工程") })
        vm.selectArticle(original)
        vm.rememberBlock(5, for: original.id)
        vm.toggleTag("工具发布")
        let next = try XCTUnwrap(vm.selectedArticleID)
        XCTAssertNil(vm.readingBlock(for: next))
        vm.rememberBlock(nil, for: original.id)
        vm.selectScope(.all)
        XCTAssertEqual(vm.selectedArticleID, original.id)
        XCTAssertEqual(vm.readingBlock(for: original.id), 5)
    }
    @MainActor
    func testFilterSavedConditionsReopenAndDelete() throws {
        let root = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: root) }
        let vm = try filterFixture(root)
        vm.collectionDateFilter = .last7Days
        vm.criteria.searchQuery = "Agent"
        vm.criteria.tierFilter = "精读"
        vm.criteria.selectedTagNames = ["AI 编程", "软件工程", "案例"]
        vm.criteria.allDimensions = [.topic]
        XCTAssertFalse(vm.saveFilter("  "))
        XCTAssertTrue(vm.saveFilter(" 本周精读 "))
        XCTAssertFalse(vm.saveFilter("本周精读"))
        let other = try filterFixture(root)
        let saved = try XCTUnwrap(other.savedFilters.first)
        other.applyFilter(saved)
        XCTAssertEqual(other.criteria, vm.criteria)
        XCTAssertEqual(other.collectionDateFilter, .last7Days)
        other.removeFilter(saved)
        XCTAssertTrue(try filterFixture(root).savedFilters.isEmpty)
    }
    @MainActor
    func testFilterModesSearchAndHiddenSelection() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let vm = try filterFixture(dir)
        let all = vm.allArticles
        vm.multiSelectedIDs = Set(all.map(\.id))
        vm.criteria.selectedTagNames = ["软件工程", "AI 智能体", "工具发布", "研究"]
        vm.criteria.allDimensions = [.topic]
        XCTAssertTrue(vm.filteredArticles.isEmpty)
        vm.toggleTag("软件工程")
        XCTAssertFalse(vm.criteria.allDimensions.contains(.topic))
        XCTAssertEqual(vm.hiddenSelectionCount, all.count - vm.filteredArticles.count)
        XCTAssertEqual(vm.deleteTargets.count, vm.filteredArticles.count)
        XCTAssertEqual(vm.searchTags("  上下文 ").map(\.name), ["上下文与记忆"])
        XCTAssertTrue(vm.searchTags("zzzMissing").isEmpty)
        vm.toggleTag("软件工程", exclusive: true)
        XCTAssertEqual(vm.criteria.selectedTagNames, ["软件工程"])
        vm.criteria.searchQuery = "abc"
        vm.escapeFilters()
        XCTAssertEqual(vm.criteria.selectedTagNames, ["软件工程"])
        vm.escapeFilters()
        XCTAssertEqual(vm.filteredArticles.count, all.count)
    }
    @MainActor
    func testFilterCountsMatchOtherDimensions() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let vm = try filterFixture(dir)
        let order = vm.tags.map(\.name)
        for selection: Set<String> in [["软件工程"], ["工具发布"], ["AI 智能体", "研究"]] {
            vm.criteria.selectedTagNames = selection
            XCTAssertEqual(order, vm.tags.map(\.name))
            for item in vm.tags {
                let dim = Facets.shared.dimension(item.name)
                var test = vm.criteria
                test.selectedTagNames = selection.filter { Facets.shared.dimension($0) != dim }
                test.selectedTagNames.insert(item.name)
                XCTAssertEqual(item.articleCount, FilterEngine.apply(articles: vm.allArticles, criteria: test).count)
            }
        }
    }
    @MainActor
    private func filterFixture(_ root: URL) throws -> AppViewModel {
        let db = root.appendingPathComponent("filter.sqlite3")
        if !FileManager.default.fileExists(atPath: db.path) { try seedDatabase(at: db, vaultURL: root) }
        let vm = AppViewModel(repoRoot: root, launchVault: VaultSelection(
            clippingsDirectory: root.appendingPathComponent("Clippings"), databasePath: db.path),
            vaultSettings: VaultSettings(file: root.appendingPathComponent("settings")), useSavedVault: false)
        vm.selectScope(.all)
        return vm
    }

    @MainActor
    func testFilterReaderAndReset() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let vm = try filterFixture(dir)
        let original = try XCTUnwrap(vm.allArticles.first { $0.tags.contains("软件工程") })
        vm.selectArticle(original)
        vm.toggleTag("工具发布")
        XCTAssertEqual(vm.selectedArticleID, vm.filteredArticles.first?.id)
        vm.criteria.searchQuery = "no-match-123"
        XCTAssertNil(vm.selectedArticleID)
        XCTAssertTrue(vm.loadedDocument == nil)
        vm.selectScope(.all)
        XCTAssertEqual(vm.filteredArticles.count, 4)
        XCTAssertEqual(vm.selectedArticleID, original.id)
    }
    @MainActor
    func testListRowHeightIgnoresSummaryAndRationale() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let db = dir.appendingPathComponent("test.sqlite3")
        try seedDatabase(at: db, vaultURL: dir)
        let vm = AppViewModel(repoRoot: dir, launchVault: VaultSelection(
            clippingsDirectory: dir.appendingPathComponent("Clippings"), databasePath: db.path),
            vaultSettings: VaultSettings(file: dir.appendingPathComponent("settings")), useSavedVault: false)
        let window = MainWindowView(vm: vm)
        vm.selectScope(.all)
        XCTAssertEqual(vm.tags.first { $0.name == "AI 智能体" }?.articleCount, 2)
        func height(_ summary: String?, _ reason: String) -> CGFloat {
            let item = ArticleRecord(id: "sample", sourceURL: nil, relativePath: "Clippings/sample.md",
                title: "文章标题", authors: [], publishedDate: nil, createdDate: nil, descriptionText: nil,
                summary: summary, summaryVersion: 1, status: "indexed", sourceType: "local",
                retryReason: nil, tags: [], recommendationTier: "精读", recommendationRationale: reason,
                policyVersion: 1, isManualOverride: false, overrideReason: "", contentHash: nil,
                attentionChoice: nil, hasConflict: false)
            return NSHostingView(rootView: window.articleRow(item).frame(width: 320)).fittingSize.height
        }
        let baseline = height(nil, "")
        XCTAssertGreaterThan(baseline, 0)
        XCTAssertEqual(height(String(repeating: "很长的文章摘要", count: 30), ""), baseline)
        XCTAssertEqual(height(nil, "推荐理由"), baseline)
    }

    @MainActor
    func testTrashListRecoverAndEmpty() async throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let db = dir.appendingPathComponent("index.sqlite3")
        try seedDatabase(at: db, vaultURL: dir)
        let root = URL(fileURLWithPath: #filePath + "/../../../../..").standardizedFileURL
        let vm = AppViewModel(repoRoot: root, launchVault: VaultSelection(
            clippingsDirectory: dir.appendingPathComponent("Clippings"), databasePath: db.path),
            vaultSettings: VaultSettings(file: dir.appendingPathComponent("settings")), useSavedVault: false)
        let pair = Array(vm.allArticles.prefix(2))
        await vm.perform(.delete, on: pair)
        XCTAssertTrue(vm.statusBanner?.contains("回收站 2") == true)
        let deleted = try await vm.trashEntries()
        XCTAssertEqual(Set(deleted.map(\.path)), Set(pair.map(\.relativePath)))
        let first = try XCTUnwrap(deleted.first)
        try await vm.manageTrash(.recover, ids: [first.id])
        XCTAssertTrue(vm.allArticles.contains { $0.relativePath == first.path })
        let remaining = try await vm.trashEntries()
        XCTAssertEqual(remaining.count, 1)
        try await vm.manageTrash(.purge, ids: remaining.map(\.id))
        let final = try await vm.trashEntries()
        XCTAssertTrue(final.isEmpty)
        XCTAssertTrue(FileManager.default.fileExists(atPath: dir.appendingPathComponent(first.path).path))
    }

    func testPressSuppressesPreviewUntilPointerReenters() {
        var hover = RowHover()
        hover.enter(true)
        XCTAssertTrue(hover.wantsPreview)
        hover.press()
        hover.enter(true)
        XCTAssertFalse(hover.wantsPreview)
        hover.enter(false)
        hover.enter(true)
        XCTAssertTrue(hover.wantsPreview)
    }

    func testReadingImageDownsamplesAndHandlesMissingFiles() async throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let url = dir.appendingPathComponent("large.png")
        let missing = await ReadingImage.thumbnail(url, limit: 120)
        XCTAssertNil(missing)
        let bitmap = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 1800,
            pixelsHigh: 900, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
            isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
        try XCTUnwrap(bitmap.representation(using: .png, properties: [:])).write(to: url)
        let thumb = await ReadingImage.thumbnail(url, limit: 120)
        XCTAssertEqual(thumb?.size.width, 120)
        XCTAssertEqual(thumb?.size.height, 60)
    }

    func testHoverWaitsBrieflyAndCancelsWhenPointerLeaves() async throws {
        let clock = ContinuousClock()
        let start = clock.now
        try await ArticleSummaryHover.waitForPointer(entering: true)
        let elapsed = start.duration(to: clock.now)
        XCTAssertGreaterThanOrEqual(elapsed, .milliseconds(100))
        XCTAssertLessThan(elapsed, .milliseconds(300))
        let leaving = Task { try await ArticleSummaryHover.waitForPointer(entering: false) }
        leaving.cancel()
        do {
            try await leaving.value
            XCTFail("移入预览后应取消关闭")
        } catch is CancellationError {}
    }

    @MainActor
    func testSelectionDoesNotInvalidateArticleList() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let db = dir.appendingPathComponent("test.sqlite3")
        try seedDatabase(at: db, vaultURL: dir)
        let vm = AppViewModel(repoRoot: dir, launchVault: VaultSelection(
            clippingsDirectory: dir.appendingPathComponent("Clippings"), databasePath: db.path),
            vaultSettings: VaultSettings(file: dir.appendingPathComponent("settings")), useSavedVault: false)
        XCTAssertGreaterThan(vm.allArticles.count, 1)
        var updates = 0
        let token = vm.objectWillChange.sink { updates += 1 }
        defer { token.cancel() }
        for article in vm.allArticles {
            vm.selectArticle(article)
            XCTAssertEqual(vm.selectedArticleID, article.id)
            XCTAssertEqual(vm.loadedDocument?.articleId, article.id)
        }
        XCTAssertEqual(updates, 0)
    }

    private func makeTempDir() throws -> URL {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("scout-macos-test-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    private func seedDatabase(at dbURL: URL, vaultURL: URL, legacyFormatOnly: Bool = false,
                              extraPending: Int = 0, retries: Bool = false) throws {
        // Initialize schema via Python core.db + synthetic fixtures so Swift tests validate real SQLite contract
        let repoRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // ScoutCoreTests
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // macos
            .deletingLastPathComponent() // client
            .deletingLastPathComponent() // repo root
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        proc.currentDirectoryURL = repoRoot
        proc.arguments = [
            "python3", "-c",
            """
            import sys
            from pathlib import Path
            from core.db import ScoutDatabase
            from core.scanner import ClippingScanner
            from core.tags_sync import TagSyncService
            from core.recommender import RecommendationService
            from tests.fixtures.synthetic_vault import create_legacy_compatibility_vault

            vault = Path(sys.argv[1])
            db_path = Path(sys.argv[2])
            db = ScoutDatabase(db_path)
            db.migrate()
            create_legacy_compatibility_vault(vault)
            for n in range(int(sys.argv[4])):
                (vault / "Clippings" / f"Extra-{n}.md").write_text("Local note")
            tag_svc = TagSyncService(db)
            ClippingScanner(db=db, vault_root=vault, tag_sync_hook=tag_svc.sync_from_frontmatter).scan()
            rec_svc = RecommendationService(db)
            with db.connect() as conn:
                ids = [r['id'] for r in conn.execute('SELECT id FROM articles').fetchall()]
            for aid in ids:
                rec_svc.recommend_article(aid)
            if sys.argv[5] == "retry":
                from core.writer import ClippingWriter
                writer = ClippingWriter(db, vault)
                writer.record_pending_retry("https://example.org/a", "访问受限")
                ignored = writer.record_pending_retry("https://example.org/b", "访问受限")
                with db.connect() as conn:
                    conn.execute("UPDATE articles SET attention_choice='ignore' WHERE id=?", (ignored,))
            if sys.argv[3] == "legacy":
                with db.connect() as conn:
                    conn.execute("UPDATE tags SET kind='format' WHERE name='工具发布'")
                    conn.execute(
                        "DELETE FROM article_tags WHERE article_id = (SELECT id FROM articles WHERE title=?) "
                        "AND tag_id NOT IN (SELECT id FROM tags WHERE name IN ('clippings','工具发布'))",
                        ("X状态-工具新版本快讯",),
                    )
            """,
            vaultURL.path,
            dbURL.path,
            legacyFormatOnly ? "legacy" : "current",
            String(extraPending),
            retries ? "retry" : "regular",
        ]
        try proc.run()
        proc.waitUntilExit()
        XCTAssertEqual(proc.terminationStatus, 0, "Failed to seed SQLite test fixture")
    }

    @MainActor
    func testArticleManagementConfirmationAndBatchScope() async throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let vault = dir.appendingPathComponent("vault")
        let db = dir.appendingPathComponent("scout.sqlite3")
        try seedDatabase(at: db, vaultURL: vault, extraPending: 3)
        let vm = AppViewModel(repoRoot: URL(fileURLWithPath: #filePath + "/../../../../..").standardizedFileURL,
                              launchVault: VaultSelection(clippingsDirectory: vault.appendingPathComponent("Clippings"),
                                                          databasePath: db.path),
                              vaultSettings: VaultSettings(file: dir.appendingPathComponent("settings")),
                              useSavedVault: false)
        vm.selectScope(.needsAttention)
        let group = vm.filteredArticles
        XCTAssertEqual(group.count, 4)
        vm.criteria.searchQuery = "Extra"
        for mask in 0..<(1 << group.count) {
            let selected = group.enumerated().filter { (mask & (1 << $0.offset)) != 0 }.map(\.element.id)
            vm.multiSelectedIDs = Set(selected)
            let visible = Set(vm.filteredArticles.map(\.id))
            XCTAssertEqual(Set(vm.batchTargets.map(\.id)), mask == 0 ? visible : visible.intersection(selected))
        }
        vm.requestBatchIgnore()
        let request = try XCTUnwrap(vm.confirmation)
        XCTAssertEqual(request.action, .ignore)
        XCTAssertEqual(request.targets.count, 3)
        vm.confirmation = nil
        XCTAssertEqual(vm.needsAttentionCount, 4)
        let indexed = try XCTUnwrap(vm.allArticles.first { !$0.needsAttention })
        vm.request(.delete, article: indexed)
        let deletion = try XCTUnwrap(vm.confirmation)
        XCTAssertEqual(deletion.targets, [indexed])
        XCTAssertTrue(deletion.message.contains(indexed.relativePath))
        XCTAssertTrue(deletion.message.contains("图片"))
        vm.confirmation = nil
        XCTAssertTrue(FileManager.default.fileExists(atPath: vault.appendingPathComponent(indexed.relativePath).path))
        await vm.perform(request.action, on: request.targets)
        XCTAssertEqual(vm.needsAttentionCount, 1)
    }

    @MainActor
    func testArticleManagement() async throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let vault = dir.appendingPathComponent("vault")
        let dbURL = dir.appendingPathComponent("scout.sqlite3")
        try seedDatabase(at: dbURL, vaultURL: vault)
        let root = URL(fileURLWithPath: #filePath + "/../../../../..").standardizedFileURL
        let selection = VaultSelection(clippingsDirectory: vault.appendingPathComponent("Clippings"),
                                       databasePath: dbURL.path)
        let vm = AppViewModel(repoRoot: root, launchVault: selection,
                              vaultSettings: VaultSettings(file: dir.appendingPathComponent("settings")),
                              useSavedVault: false)
        vm.selectScope(.needsAttention)
        let pending = try XCTUnwrap(vm.filteredArticles.first)
        XCTAssertTrue(pending.canMarkOriginal)
        vm.selectArticle(pending)
        vm.toggleMultiSelect(pending.id)
        await vm.perform(.original, on: [pending])
        XCTAssertNil(vm.errorMessage)
        XCTAssertTrue(vm.filteredArticles.isEmpty)
        XCTAssertNil(vm.selectedArticle)
        XCTAssertNil(vm.loadedDocument)
        XCTAssertTrue(vm.multiSelectedIDs.isEmpty)
        let marked = try XCTUnwrap(vm.allArticles.first { $0.id == pending.id })
        XCTAssertEqual(marked.attentionLabel, "本地原创")
        await vm.perform(.restore, on: [marked])
        XCTAssertEqual(vm.needsAttentionCount, 1)
        await vm.perform(.ignore, on: vm.batchTargets)
        XCTAssertEqual(vm.needsAttentionCount, 0)
        vm.selectScope(.all)
        let article = try XCTUnwrap(vm.filteredArticles.first { $0.status == "indexed" })
        vm.selectArticle(article)
        vm.multiSelectedIDs = [article.id, pending.id]
        vm.enterComparison()
        await vm.perform(.delete, on: [article])
        XCTAssertNil(vm.errorMessage)
        XCTAssertFalse(vm.allArticles.contains { $0.id == article.id })
        XCTAssertNotEqual(vm.selectedArticleID, article.id)
        XCTAssertFalse(vm.isComparing)
        XCTAssertFalse(FileManager.default.fileExists(atPath: vault.appendingPathComponent(article.relativePath).path))
    }

    @MainActor
    func testDesktopRescanReportsPartialSuccessAndSkipsCompletedNotes() async throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let vault = dir.appendingPathComponent("vault")
        let folder = vault.appendingPathComponent("Clippings")
        let db = dir.appendingPathComponent("scout.sqlite3")
        try seedDatabase(at: db, vaultURL: vault)
        let root = URL(fileURLWithPath: #filePath + "/../../../../..").standardizedFileURL
        let vm = AppViewModel(repoRoot: root, launchVault: VaultSelection(
            clippingsDirectory: folder, databasePath: db.path),
            vaultSettings: VaultSettings(file: dir.appendingPathComponent("settings")), useSavedVault: false)
        try "这是新放入资料库的历史笔记。".write(to: folder.appendingPathComponent("历史.md"), atomically: true, encoding: .utf8)
        try Data([0xff]).write(to: folder.appendingPathComponent("异常.md"))
        for count in [1, 0] {
            vm.rescanVault()
            for _ in 0..<300 where vm.isScanning { try await Task.sleep(for: .milliseconds(20)) }
            XCTAssertFalse(vm.isScanning)
            XCTAssertNil(vm.errorMessage)
            XCTAssertTrue(vm.statusBanner?.contains("补齐 \(count) 篇") == true)
            XCTAssertTrue(vm.statusBanner?.contains("1 项异常") == true)
            let historical = try XCTUnwrap(vm.allArticles.first { $0.title == "历史" })
            XCTAssertTrue(historical.needsAttention)
            XCTAssertFalse(historical.tags.isEmpty)
            XCTAssertTrue(historical.displaySummary.contains("历史笔记"))
            XCTAssertFalse(historical.recommendationRationale.isEmpty)
        }
    }

    @MainActor
    func testRetryQueueIsSeparateEvenAfterPreviousIgnore() async throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let vault = dir.appendingPathComponent("vault")
        let db = dir.appendingPathComponent("scout.sqlite3")
        try seedDatabase(at: db, vaultURL: vault, retries: true)
        let root = URL(fileURLWithPath: #filePath + "/../../../../..").standardizedFileURL
        let vm = AppViewModel(repoRoot: root, launchVault: VaultSelection(
            clippingsDirectory: vault.appendingPathComponent("Clippings"), databasePath: db.path),
            vaultSettings: VaultSettings(file: dir.appendingPathComponent("settings")), useSavedVault: false)
        XCTAssertEqual(vm.uncategorizedCount, 0)
        XCTAssertEqual(vm.needsAttentionCount, 1)
        vm.selectScope(.pendingRetry)
        XCTAssertEqual(vm.filteredArticles.count, 2)
        XCTAssertTrue(vm.batchTargets.isEmpty)
        for article in vm.filteredArticles {
            XCTAssertTrue(article.isPendingRetry)
            XCTAssertEqual(article.recommendationTier, "待重试")
            XCTAssertFalse(article.displaySummary.contains("待总结"))
            XCTAssertTrue(article.recommendationRationale.isEmpty)
            vm.toggleMultiSelect(article.id)
        }
        XCTAssertEqual(vm.multiSelectedIDs.count, 2)
        vm.enterComparison()
        XCTAssertFalse(vm.isComparing)
        XCTAssertTrue(vm.comparisonCards.isEmpty)
        let all = vm.allArticles
        for mask in 0..<(1 << all.count) {
            let selected = all.enumerated().compactMap { mask & (1 << $0.offset) != 0 ? $0.element : nil }
            vm.multiSelectedIDs = Set(selected.map(\.id))
            XCTAssertEqual(Set(vm.deleteTargets.map(\.id)), Set(selected.filter(\.isPendingRetry).map(\.id)))
            XCTAssertEqual(vm.comparableIDs.count, selected.filter { !$0.isPendingRetry }.count)
        }
        vm.toggleFilteredSelection()
        XCTAssertTrue(vm.deleteTargets.isEmpty)
        vm.toggleFilteredSelection()
        vm.requestBatchDelete()
        XCTAssertEqual(vm.confirmation?.targets.count, 2)
        vm.criteria.searchQuery = "no matches"
        XCTAssertTrue(vm.deleteTargets.isEmpty)
        vm.requestBatchDelete(allRetries: true)
        let request = try XCTUnwrap(vm.confirmation)
        XCTAssertTrue(request.title.contains("全部待重试"))
        XCTAssertTrue(request.message.contains("无法撤销"))
        await vm.perform(request.action, on: request.targets)
        XCTAssertEqual(vm.allArticles.count, all.count - 2)
        XCTAssertTrue(vm.statusBanner?.contains("仅删除记录 2") == true)
        XCTAssertFalse(vm.statusBanner?.contains("回收站") == true)
    }

    func testS09FilteringTodaySearchMultiTagAndDateRange() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let vault = dir.appendingPathComponent("vault", isDirectory: true)
        let dbURL = dir.appendingPathComponent("scout.sqlite3")
        try seedDatabase(at: dbURL, vaultURL: vault)

        let store = try SQLiteStore(dbPath: dbURL.path)
        let articles = try store.fetchArticles()
        let tags = try store.fetchTagsWithCounts()

        XCTAssertEqual(articles.count, 4)
        // clippings system tag must not be returned in topic/format tag list
        XCTAssertFalse(tags.contains(where: { $0.name == "clippings" }))

        // Date filter for 2026-12-10 ("today" relative to fixture)
        var criteria = ArticleFilterCriteria()
        criteria.dateMode = .specificDay("2026-12-10")
        let dayArticles = FilterEngine.apply(articles: articles, criteria: criteria)
        XCTAssertEqual(dayArticles.count, 2)

        // Multi-tag intersection: AI 智能体 + 工具发布
        var multiCriteria = ArticleFilterCriteria()
        multiCriteria.selectedTagNames = ["AI 智能体", "工具发布"]
        let multiFiltered = FilterEngine.apply(articles: articles, criteria: multiCriteria)
        XCTAssertEqual(multiFiltered.count, 1)
        XCTAssertEqual(multiFiltered.first?.title, "X状态-工具新版本快讯")

        multiCriteria.selectedTagNames = ["AI 智能体", "软件工程"]
        let union = articles.filter { !Set($0.tags).isDisjoint(with: ["AI 智能体", "上下文与记忆", "软件工程"]) }
        XCTAssertEqual(FilterEngine.apply(articles: articles, criteria: multiCriteria), union)
        XCTAssertFalse(union.isEmpty)
        multiCriteria.matchAllTags = true
        XCTAssertEqual(FilterEngine.apply(articles: articles, criteria: multiCriteria),
                       articles.filter { Set($0.tags).isSuperset(of: multiCriteria.selectedTagNames) })
        for (parent, children) in Facets.shared.groups {
            for child in children {
                XCTAssertEqual(Facets.shared.expanded([child, parent, child]), [parent, child])
            }
        }
        XCTAssertEqual(Facets.shared.dimension("Anthropic"), .entity)
        XCTAssertEqual(Facets.shared.dimension("案例"), .format)
        XCTAssertEqual(Facets.shared.visible(["其他", "案例", "本体"]), ["案例", "本体"])
        XCTAssertEqual(Facets.shared.visible(["其他", "研究", "Anthropic"]), ["其他", "研究", "Anthropic"])

        // Title keyword search + date range combination
        var comboCriteria = ArticleFilterCriteria()
        comboCriteria.searchQuery = "记忆"
        comboCriteria.dateMode = .dateRange(start: "2026-12-09", end: "2026-12-09")
        let comboFiltered = FilterEngine.apply(articles: articles, criteria: comboCriteria)
        XCTAssertEqual(comboFiltered.count, 1)
        XCTAssertEqual(comboFiltered.first?.recommendationTier, "精读")
    }

    func testLegacyLabelsCountAndFilterAsOrdinaryTags() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let dbURL = dir.appendingPathComponent("scout.sqlite3")
        try seedDatabase(at: dbURL, vaultURL: dir.appendingPathComponent("vault"), legacyFormatOnly: true)
        let store = try SQLiteStore(dbPath: dbURL.path)
        let article = try XCTUnwrap(store.fetchArticles().first { $0.title == "X状态-工具新版本快讯" })
        XCTAssertEqual(article.tags, ["工具发布"])
        XCTAssertFalse(article.isUncategorized)
        let tags = try store.fetchTagsWithCounts()
        let release = try XCTUnwrap(tags.firstIndex { $0.name == "工具发布" })
        let empty = try XCTUnwrap(tags.firstIndex { $0.articleCount == 0 })
        XCTAssertLessThan(release, empty)
        var criteria = ArticleFilterCriteria()
        criteria.selectedTagNames = ["工具发布"]
        XCTAssertEqual(FilterEngine.apply(articles: [article], criteria: criteria).map(\.id), [article.id])
    }

    func testMarkdownRuleInsideSummaryDoesNotLeakIntoBody() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let vault = dir.appendingPathComponent("vault")
        let db = dir.appendingPathComponent("scout.sqlite3")
        try seedDatabase(at: db, vaultURL: vault)
        let article = try XCTUnwrap(SQLiteStore(dbPath: db.path).fetchArticles().first)
        let text = "---\nsummary: |-\n  **结论**\n  ---\n  - 证据\n---\n正文"
        try text.write(to: vault.appendingPathComponent(article.relativePath), atomically: true, encoding: .utf8)
        let doc = MarkdownLoader.loadArticle(vaultRoot: vault, article: article)
        XCTAssertEqual(doc.liveSummary, "**结论**\n---\n- 证据")
        XCTAssertEqual(doc.blocks, [.paragraph(id: "p-1", text: "正文")])
        XCTAssertEqual(MarkdownLoader.summaryBlocks(doc.liveSummary).count, 3)
    }

    func testS10MarkdownPreviewImageResolutionAndOfflineFallback() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let vault = dir.appendingPathComponent("vault", isDirectory: true)
        let dbURL = dir.appendingPathComponent("scout.sqlite3")
        try seedDatabase(at: dbURL, vaultURL: vault)

        let store = try SQLiteStore(dbPath: dbURL.path)
        let articles = try store.fetchArticles()

        // 1. Full path embed resolves inside vault
        let fullArticle = try XCTUnwrap(articles.first(where: { $0.relativePath.contains("Agent 长期记忆对照实验笔记") }))
        let parsedFull = MarkdownLoader.loadArticle(vaultRoot: vault, article: fullArticle)
        XCTAssertTrue(parsedFull.fileReadable)
        let fullImgBlocks = parsedFull.blocks.compactMap { block -> LocalImageResolution? in
            if case let .localImage(res) = block { return res }
            return nil
        }
        XCTAssertEqual(fullImgBlocks.count, 1)
        XCTAssertNotNil(fullImgBlocks.first?.resolvedURL)

        // 2. Short filename embed resolves from sibling _resources/<stem>/
        let shortArticle = try XCTUnwrap(articles.first(where: { $0.relativePath.contains("短文件名嵌入样本") }))
        let parsedShort = MarkdownLoader.loadArticle(vaultRoot: vault, article: shortArticle)
        let shortImgBlocks = parsedShort.blocks.compactMap { block -> LocalImageResolution? in
            if case let .localImage(res) = block { return res }
            return nil
        }
        XCTAssertEqual(shortImgBlocks.count, 1)
        XCTAssertNotNil(shortImgBlocks.first?.resolvedURL)

        // 3. Remote markdown image syntax recognized cleanly
        let remoteArticle = try XCTUnwrap(articles.first(where: { $0.relativePath.contains("X状态-工具新版本快讯") }))
        let parsedRemote = MarkdownLoader.loadArticle(vaultRoot: vault, article: remoteArticle)
        let remoteImgs = parsedRemote.blocks.filter {
            if case .remoteImage = $0 { return true }
            return false
        }
        XCTAssertEqual(remoteImgs.count, 1)

        // 4. Path traversal guard blocks escaping vault root
        let escaped = MarkdownLoader.resolveObsidianEmbed(
            vaultRoot: vault,
            articleRelativePath: shortArticle.relativePath,
            target: "../../etc/passwd"
        )
        XCTAssertNil(escaped.resolvedURL)
        XCTAssertEqual(escaped.errorMessage, "图片路径超出资料库安全范围")

        // 5. Missing/offline file returns recoverable state preserving source URL
        try FileManager.default.removeItem(at: vault.appendingPathComponent(shortArticle.relativePath))
        let missingLoaded = MarkdownLoader.loadArticle(vaultRoot: vault, article: shortArticle)
        XCTAssertFalse(missingLoaded.fileReadable)
        XCTAssertEqual(missingLoaded.sourceURL, shortArticle.sourceURL)
    }

    func testS11ComparisonAndS14ManualOverrideWriteback() throws {
        let dir = try makeTempDir()
        defer { try? FileManager.default.removeItem(at: dir) }
        let vault = dir.appendingPathComponent("vault", isDirectory: true)
        let dbURL = dir.appendingPathComponent("scout.sqlite3")
        try seedDatabase(at: dbURL, vaultURL: vault)

        let store = try SQLiteStore(dbPath: dbURL.path)
        let articles = try store.fetchArticles()
        let selected = Array(articles.prefix(2))
        let items = ComparisonBuilder.build(articles: selected)
        XCTAssertEqual(items.count, 2)
        XCTAssertEqual(items.map(\.position), [1, 2])
        let reversed = ComparisonBuilder.build(articles: Array(selected.reversed()))
        XCTAssertEqual(reversed.first?.id, items.last?.id)
        XCTAssertEqual(reversed.first?.position, 1)
        let local = try XCTUnwrap(articles.first { $0.canMarkOriginal })
        XCTAssertFalse(local.isUncategorized)
        XCTAssertNotEqual(local.recommendationTier, "待总结")
        XCTAssertTrue(ComparisonBuilder.build(articles: [local])[0].displaySummary.contains("原文摘录"))

        // S14: Manual override from macOS writes back to recommendations & feedback_events
        let target = try XCTUnwrap(articles.first(where: { $0.title == "X状态-工具新版本快讯" }))
        try store.overrideRecommendation(articleId: target.id, newTier: "精读", reason: "本周重点跟进该 CLI")
        let refreshed = try store.fetchArticles().first(where: { $0.id == target.id })
        XCTAssertEqual(refreshed?.recommendationTier, "精读")
        XCTAssertEqual(refreshed?.isManualOverride, true)
    }
}
