import CryptoKit
import Foundation
import SQLite3

private let SQLITE_TRANSIENT = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

public enum SQLiteStoreError: Error, LocalizedError {
    case openFailed(String)
    case prepareFailed(String)
    case stepFailed(String)

    public var errorDescription: String? {
        switch self {
        case let .openFailed(msg): return "打开 SQLite 失败: \(msg)"
        case let .prepareFailed(msg): return "准备 SQL 失败: \(msg)"
        case let .stepFailed(msg): return "执行 SQL 失败: \(msg)"
        }
    }
}

public final class SQLiteStore {
    public let dbPath: String

    public init(dbPath: String) throws {
        self.dbPath = dbPath
        // Verify database can be opened
        let db = try openConnection()
        sqlite3_close(db)
    }

    private func openConnection() throws -> OpaquePointer {
        var db: OpaquePointer?
        let rc = sqlite3_open_v2(dbPath, &db, SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE, nil)
        guard rc == SQLITE_OK, let handle = db else {
            let msg = db.flatMap { String(cString: sqlite3_errmsg($0)) } ?? "unknown"
            if let db { sqlite3_close(db) }
            throw SQLiteStoreError.openFailed(msg)
        }
        sqlite3_busy_timeout(handle, 5000)
        sqlite3_exec(handle, "PRAGMA foreign_keys = ON;", nil, nil, nil)
        return handle
    }

    private func columnText(_ stmt: OpaquePointer?, _ idx: Int32) -> String? {
        guard let ptr = sqlite3_column_text(stmt, idx) else { return nil }
        return String(cString: ptr)
    }

    private func parseJSONStringArray(_ raw: String?) -> [String] {
        guard let raw, let data = raw.data(using: .utf8),
              let arr = try? JSONSerialization.jsonObject(with: data) as? [String] else {
            return []
        }
        return arr
    }

    private var revisions: [String: Int64] = [:]
    private var orderedRecords: [ArticleRecord] = []
    private(set) var reusedOrder = false
    private(set) var decodedCount = 0
    public private(set) var listChanged = true

    private func rows(_ db: OpaquePointer, _ sql: String, ids: String? = nil,
                      visit: (OpaquePointer) -> Void) throws {
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw SQLiteStoreError.prepareFailed(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }
        if let ids, sqlite3_bind_text(stmt, 1, ids, -1, SQLITE_TRANSIENT) != SQLITE_OK {
            throw SQLiteStoreError.stepFailed(String(cString: sqlite3_errmsg(db)))
        }
        var status = sqlite3_step(stmt)
        while status == SQLITE_ROW {
            visit(stmt)
            status = sqlite3_step(stmt)
        }
        guard status == SQLITE_DONE else {
            throw SQLiteStoreError.stepFailed(String(cString: sqlite3_errmsg(db)))
        }
    }

    public func fetchArticles() throws -> [ArticleRecord] {
        let db = try openConnection()
        defer { sqlite3_close(db) }

        guard sqlite3_exec(db, "BEGIN", nil, nil, nil) == SQLITE_OK else {
            throw SQLiteStoreError.stepFailed(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_exec(db, "ROLLBACK", nil, nil, nil) }
        decodedCount = 0
        let tracked = sqlite3_table_column_metadata(db, nil, "article_revisions", "revision",
                                                    nil, nil, nil, nil, nil) == SQLITE_OK
        var current: [String: Int64] = [:]
        var changed: [String] = []
        if tracked {
            try rows(db, "SELECT article_id, revision FROM article_revisions") { row in
                guard let id = columnText(row, 0) else { return }
                let revision = sqlite3_column_int64(row, 1)
                current[id] = revision
                if revisions[id] != revision { changed.append(id) }
            }
        }
        let delta = tracked && !orderedRecords.isEmpty && changed.count <= current.count / 2
        reusedOrder = delta && changed.isEmpty && revisions.count == current.count
        if reusedOrder {
            listChanged = false
            return orderedRecords
        }
        var results: [ArticleRecord]
        if delta {
            let updates = changed.isEmpty ? [] : try readArticles(db, ids: String(decoding: JSONEncoder().encode(changed), as: UTF8.self))
            var next = Dictionary(uniqueKeysWithValues: orderedRecords.map { ($0.id, $0) })
            for article in updates { next[article.id] = article }
            results = []
            try rows(db, "SELECT id FROM articles ORDER BY COALESCE(created_date, '') DESC, updated_at_utc DESC") { row in
                if let id = columnText(row, 0), let article = next[id] { results.append(article) }
            }
            guard results.count == current.count else {
                throw SQLiteStoreError.stepFailed("文章列表版本不一致，请重新扫描")
            }
        } else {
            results = try readArticles(db, ids: nil)
        }
        orderedRecords = tracked ? results : []
        listChanged = true
        revisions = current
        return results
    }

    private func readArticles(_ db: OpaquePointer, ids: String?) throws -> [ArticleRecord] {

        // First fetch active tags per article
        var tagsByArticle: [String: [String]] = [:]
        let tagSQL = """
            SELECT at.article_id, t.name
            FROM article_tags at
            JOIN tags t ON t.id = at.tag_id
            WHERE at.suppressed = 0 AND t.status = 'active' AND t.kind != 'system'
            \(ids == nil ? "" : "AND at.article_id IN (SELECT value FROM json_each(?))")
            ORDER BY t.name ASC
            """
        try rows(db, tagSQL, ids: ids) { tagStmt in
            if let aid = columnText(tagStmt, 0), let name = columnText(tagStmt, 1) {
                tagsByArticle[aid, default: []].append(name)
            }
        }

        // Older indexes migrate on the first scan or article command.
        let choice = sqlite3_table_column_metadata(db, nil, "articles", "attention_choice",
                                                  nil, nil, nil, nil, nil) == SQLITE_OK
            ? "a.attention_choice" : "NULL"
        let sql = """
            SELECT
                a.id, a.source_url, a.relative_path, a.title, a.authors_json,
                a.published_date, a.created_date, a.description, a.summary,
                a.summary_version, a.status, a.source_type, a.retry_reason,
                CASE WHEN a.status = 'pending_retry' THEN '待重试'
                     ELSE COALESCE(r.tier, CASE WHEN a.summary IS NULL OR TRIM(a.summary) = '' THEN '待总结' ELSE '略读' END) END,
                CASE WHEN a.status = 'pending_retry' THEN ''
                     ELSE COALESCE(r.rationale, CASE WHEN a.summary IS NULL OR TRIM(a.summary) = '' THEN '缺少概要，显示为待总结。' ELSE '' END) END,
                COALESCE(r.policy_version, 1) AS policy_version,
                COALESCE(r.is_manual_override, 0) AS is_manual_override,
                COALESCE(r.override_reason, '') AS override_reason,
                a.content_hash, \(choice), a.conflict_details
            FROM articles a
            LEFT JOIN recommendations r ON r.article_id = a.id AND r.is_current = 1
            \(ids == nil ? "" : "WHERE a.id IN (SELECT value FROM json_each(?))")
            ORDER BY COALESCE(a.created_date, '') DESC, a.updated_at_utc DESC
            """
        var results: [ArticleRecord] = []
        try rows(db, sql, ids: ids) { stmt in
            decodedCount += 1
            let id = columnText(stmt, 0) ?? ""
            let allTags = Facets.shared.visible(tagsByArticle[id] ?? [])

            results.append(
                ArticleRecord(
                    id: id,
                    sourceURL: columnText(stmt, 1),
                    relativePath: columnText(stmt, 2) ?? "",
                    title: columnText(stmt, 3) ?? "未命名文章",
                    authors: parseJSONStringArray(columnText(stmt, 4)),
                    publishedDate: columnText(stmt, 5),
                    createdDate: columnText(stmt, 6),
                    descriptionText: columnText(stmt, 7),
                    summary: columnText(stmt, 8),
                    summaryVersion: Int(sqlite3_column_int(stmt, 9)),
                    status: columnText(stmt, 10) ?? "indexed",
                    sourceType: columnText(stmt, 11) ?? "unknown",
                    retryReason: columnText(stmt, 12),
                    tags: allTags,
                    recommendationTier: columnText(stmt, 13) ?? "待总结",
                    recommendationRationale: columnText(stmt, 14) ?? "",
                    policyVersion: Int(sqlite3_column_int(stmt, 15)),
                    isManualOverride: sqlite3_column_int(stmt, 16) != 0,
                    overrideReason: columnText(stmt, 17) ?? "",
                    contentHash: columnText(stmt, 18),
                    attentionChoice: columnText(stmt, 19),
                    hasConflict: columnText(stmt, 20) != nil
                )
            )
        }
        return results
    }

    public func fetchTagsWithCounts() throws -> [TagItem] {
        let db = try openConnection()
        defer { sqlite3_close(db) }

        let sql = """
            SELECT
                t.id, t.name, t.definition,
                COUNT(DISTINCT CASE WHEN at.suppressed = 0 THEN at.article_id END) AS cnt
            FROM tags t
            LEFT JOIN article_tags at ON at.tag_id = t.id
            WHERE t.status = 'active' AND t.kind != 'system'
            GROUP BY t.id
            ORDER BY cnt DESC, t.name ASC
            """
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else {
            throw SQLiteStoreError.prepareFailed(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }

        var items: [TagItem] = []
        while sqlite3_step(stmt) == SQLITE_ROW {
            items.append(
                TagItem(
                    id: columnText(stmt, 0) ?? "",
                    name: columnText(stmt, 1) ?? "",
                    definition: columnText(stmt, 2) ?? "",
                    articleCount: Int(sqlite3_column_int(stmt, 3))
                )
            )
        }
        return items
    }

    public func overrideRecommendation(articleId: String, newTier: String, reason: String) throws {
        let db = try openConnection()
        defer { sqlite3_close(db) }

        let now = ISO8601DateFormatter().string(from: Date())
        let articles = try fetchArticles()
        guard let article = articles.first(where: { $0.id == articleId }) else { return }

        sqlite3_exec(db, "BEGIN IMMEDIATE;", nil, nil, nil)
        do {
            // Query active policy version
            var policyVer: Int32 = 1
            var polStmt: OpaquePointer?
            if sqlite3_prepare_v2(db, "SELECT version FROM policy_versions WHERE is_active = 1 ORDER BY version DESC LIMIT 1", -1, &polStmt, nil) == SQLITE_OK {
                if sqlite3_step(polStmt) == SQLITE_ROW {
                    policyVer = sqlite3_column_int(polStmt, 0)
                }
                sqlite3_finalize(polStmt)
            }

            // Deactivate prior current recommendation
            var updStmt: OpaquePointer?
            guard sqlite3_prepare_v2(db, "UPDATE recommendations SET is_current = 0 WHERE article_id = ? AND is_current = 1", -1, &updStmt, nil) == SQLITE_OK else {
                throw SQLiteStoreError.prepareFailed(String(cString: sqlite3_errmsg(db)))
            }
            sqlite3_bind_text(updStmt, 1, articleId, -1, SQLITE_TRANSIENT)
            sqlite3_step(updStmt)
            sqlite3_finalize(updStmt)

            // Insert manual override recommendation
            let recId = "rec-\(UUID().uuidString.replacingOccurrences(of: "-", with: "").prefix(12))"
            let rationale = reason.isEmpty ? "用户手工改档为「\(newTier)」。" : "用户手工改档为「\(newTier)」：\(reason)"
            let insSQL = """
                INSERT INTO recommendations (
                    id, article_id, tier, rationale, evidence_json,
                    summary_version, policy_version, is_manual_override,
                    override_reason, is_current, created_at_utc
                ) VALUES (?, ?, ?, ?, '{}', ?, ?, 1, ?, 1, ?)
                """
            var insStmt: OpaquePointer?
            guard sqlite3_prepare_v2(db, insSQL, -1, &insStmt, nil) == SQLITE_OK else {
                throw SQLiteStoreError.prepareFailed(String(cString: sqlite3_errmsg(db)))
            }
            sqlite3_bind_text(insStmt, 1, recId, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(insStmt, 2, articleId, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(insStmt, 3, newTier, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(insStmt, 4, rationale, -1, SQLITE_TRANSIENT)
            sqlite3_bind_int(insStmt, 5, Int32(article.summaryVersion))
            sqlite3_bind_int(insStmt, 6, policyVer)
            sqlite3_bind_text(insStmt, 7, reason, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(insStmt, 8, now, -1, SQLITE_TRANSIENT)
            guard sqlite3_step(insStmt) == SQLITE_DONE else {
                sqlite3_finalize(insStmt)
                throw SQLiteStoreError.stepFailed(String(cString: sqlite3_errmsg(db)))
            }
            sqlite3_finalize(insStmt)

            // Insert idempotent feedback_events row for autonomous learning across Agents
            let dedupeInput = "\(articleId)|tier_override|\(newTier)|\(reason.trimmingCharacters(in: .whitespacesAndNewlines))"
            let hash = SHA256.hash(data: Data(dedupeInput.utf8)).map { String(format: "%02x", $0) }.joined()
            let dedupeKey = String(hash.prefix(32))
            let topicsJSON = String(data: (try? JSONSerialization.data(withJSONObject: article.tags)) ?? Data("[]".utf8), encoding: .utf8) ?? "[]"
            let signals = Self.inferSignals(title: article.title, summary: article.summary ?? "", tags: article.tags)
            let signalsJSON = String(data: (try? JSONSerialization.data(withJSONObject: signals)) ?? Data("[]".utf8), encoding: .utf8) ?? "[]"
            let fbId = "fb-\(UUID().uuidString.replacingOccurrences(of: "-", with: "").prefix(12))"

            let fbSQL = """
                INSERT OR IGNORE INTO feedback_events (
                    id, dedupe_key, article_id, event_type, from_tier, to_tier,
                    reason, topics_json, content_format, evidence_signals_json,
                    source_host, created_at_utc
                ) VALUES (?, ?, ?, 'tier_override', ?, ?, ?, ?, ?, ?, 'macos', ?)
                """
            var fbStmt: OpaquePointer?
            guard sqlite3_prepare_v2(db, fbSQL, -1, &fbStmt, nil) == SQLITE_OK else {
                throw SQLiteStoreError.prepareFailed(String(cString: sqlite3_errmsg(db)))
            }
            sqlite3_bind_text(fbStmt, 1, fbId, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(fbStmt, 2, dedupeKey, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(fbStmt, 3, articleId, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(fbStmt, 4, article.recommendationTier, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(fbStmt, 5, newTier, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(fbStmt, 6, reason, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(fbStmt, 7, topicsJSON, -1, SQLITE_TRANSIENT)
            // Preserve the optional field consumed by existing feedback and policy tooling.
            let readingHints: Set<String> = ["动态", "观点", "教程", "案例", "研究", "工具发布"]
            sqlite3_bind_text(fbStmt, 8, article.tags.first(where: readingHints.contains) ?? "", -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(fbStmt, 9, signalsJSON, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(fbStmt, 10, now, -1, SQLITE_TRANSIENT)
            sqlite3_step(fbStmt)
            sqlite3_finalize(fbStmt)

            sqlite3_exec(db, "COMMIT;", nil, nil, nil)
        } catch {
            sqlite3_exec(db, "ROLLBACK;", nil, nil, nil)
            throw error
        }
    }

    public func recordReadingEvent(articleId: String, eventType: String) throws {
        let db = try openConnection()
        defer { sqlite3_close(db) }
        let now = ISO8601DateFormatter().string(from: Date())
        let eid = "re-\(UUID().uuidString.replacingOccurrences(of: "-", with: "").prefix(12))"
        let sql = "INSERT INTO reading_events (id, article_id, event_type, source_host, created_at_utc) VALUES (?, ?, ?, 'macos', ?)"
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else {
            throw SQLiteStoreError.prepareFailed(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, eid, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 2, articleId, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 3, eventType, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 4, now, -1, SQLITE_TRANSIENT)
        sqlite3_step(stmt)
    }

    private static func inferSignals(title: String, summary: String, tags: [String]) -> [String] {
        let text = "\(title)\n\(summary)".lowercased()
        var signals: [String] = []
        let expKeywords = ["对照实验", "可复现", "实测", "消融", "基准评测", "benchmark"]
        if expKeywords.contains(where: { text.contains($0) }) && !text.contains("尚未提供") && !text.contains("无基准") {
            signals.append("reproducible_experiment")
        }
        let newsKeywords = ["发布", "上线", "快讯", "宣布", "公告", "新版本"]
        if tags.contains("工具发布") || newsKeywords.contains(where: { text.contains($0) }) {
            signals.append("brief_release_news")
        }
        if ["综述", "对比", "盘点"].contains(where: { text.contains($0) }) {
            signals.append("survey_overview")
        }
        return signals
    }
}
