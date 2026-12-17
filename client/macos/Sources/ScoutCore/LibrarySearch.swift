import Foundation
import CryptoKit
import SQLite3

public actor SearchWorker {
    private var index: LibrarySearch?

    public init() {}

    public func matches(_ text: String, articles: [ArticleRecord], root: URL, path: String) throws -> Set<String> {
        try Task.checkCancellation()
        if index == nil {
            let next = try LibrarySearch(path: path + ".fts")
            _ = try next.sync(articles, vault: root)
            index = next
        }
        try Task.checkCancellation()
        return try index!.match(text)
    }
}

/// A rebuildable sidecar. Only the search worker owns its connection.
final class LibrarySearch {
    private let db: OpaquePointer

    init(path: String) throws {
        var handle: OpaquePointer?
        guard sqlite3_open(path, &handle) == SQLITE_OK, let handle else {
            sqlite3_close(handle)
            throw SQLiteStoreError.openFailed("无法打开全文索引")
        }
        db = handle
        sqlite3_busy_timeout(db, 5000)
        try run("CREATE TABLE IF NOT EXISTS files(id TEXT UNIQUE, stamp TEXT)")
        try run("CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5(title, summary, body, tokenize='trigram')")
    }

    deinit { sqlite3_close(db) }

    private func run(_ sql: String, _ args: [String] = [], row: (OpaquePointer) -> Void = { _ in }) throws {
        var statement: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &statement, nil) == SQLITE_OK, let statement else {
            throw SQLiteStoreError.prepareFailed(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(statement) }
        for (i, arg) in args.enumerated() {
            guard sqlite3_bind_text(statement, Int32(i + 1), arg, Int32(arg.utf8.count),
                                    unsafeBitCast(-1, to: sqlite3_destructor_type.self)) == SQLITE_OK else {
                throw SQLiteStoreError.stepFailed(String(cString: sqlite3_errmsg(db)))
            }
        }
        var code = sqlite3_step(statement)
        while code == SQLITE_ROW {
            row(statement)
            code = sqlite3_step(statement)
        }
        guard code == SQLITE_DONE else {
            throw SQLiteStoreError.stepFailed(String(cString: sqlite3_errmsg(db)))
        }
    }

    func sync(_ articles: [ArticleRecord], vault: URL) throws -> Int {
        let root = vault.standardizedFileURL.resolvingSymlinksInPath()
        try run("BEGIN IMMEDIATE")
        var committed = false
        defer { if !committed { try? run("ROLLBACK") } }
        var old: [String: String] = [:]
        try run("SELECT id, stamp FROM files") {
            old[String(cString: sqlite3_column_text($0, 0))] = String(cString: sqlite3_column_text($0, 1))
        }
        var count = 0
        for a in articles {
            try Task.checkCancellation()
            let url = root.appendingPathComponent(a.relativePath).standardizedFileURL.resolvingSymlinksInPath()
            let safe = url.path.hasPrefix(root.path + "/") && url.pathExtension.lowercased() == "md"
            let attrs = safe ? try? FileManager.default.attributesOfItem(atPath: url.path) : nil
            let modified = (attrs?[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0
            let fields = [url.path, String(modified), String(attrs?[.size] as? Int ?? 0),
                          a.contentHash ?? "", a.title, a.summary ?? ""]
            let stamp = Data(SHA256.hash(data: try JSONEncoder().encode(fields))).base64EncodedString()
            let prior = old.removeValue(forKey: a.id)
            if prior == stamp { continue }
            if prior != nil { try remove(a.id) }
            let raw = attrs?[.type] as? FileAttributeType == .typeRegular
                ? try? String(contentsOf: url, encoding: .utf8) : nil
            let body = raw.map { MarkdownLoader.splitFrontmatter($0).1 } ?? ""
            try run("INSERT INTO files VALUES(?,?)", [a.id, attrs != nil && raw == nil ? "" : stamp])
            try run("INSERT INTO docs(rowid,title,summary,body) VALUES(last_insert_rowid(),?,?,?)",
                    [a.title, a.summary ?? "", body])
            count += 1
        }
        for id in old.keys { try remove(id) }
        try run("COMMIT")
        committed = true
        return count
    }

    private func remove(_ id: String) throws {
        try run("DELETE FROM docs WHERE rowid=(SELECT rowid FROM files WHERE id=?)", [id])
        try run("DELETE FROM files WHERE id=?", [id])
    }

    func match(_ text: String) throws -> Set<String> {
        var ids = Set<String>()
        let query = "SELECT id FROM docs JOIN files ON files.rowid=docs.rowid WHERE "
        let short = text.unicodeScalars.count < 3
        let predicate = short ? "instr(lower(title),?1) OR instr(lower(summary),?1) OR instr(lower(body),?1)" : "docs MATCH ?"
        let literal = short ? text.lowercased() : "\"" + text.replacingOccurrences(of: "\"", with: "\"\"") + "\""
        try run(query + predicate, [literal]) { ids.insert(String(cString: sqlite3_column_text($0, 0))) }
        return ids
    }
}
