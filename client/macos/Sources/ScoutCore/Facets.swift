import Foundation

public struct Facets: Decodable, Sendable {
    public let groups: [String: [String]]
    public let formats: [String]
    public let entities: [String]
    public static let shared: Facets = {
        let url = Bundle.main.url(forResource: "facets", withExtension: "json")
            ?? Bundle.module.url(forResource: "facets", withExtension: "json")!
        return try! JSONDecoder().decode(Self.self, from: Data(contentsOf: url))
    }()

    public enum Dimension: String, Codable, CaseIterable, Sendable {
        case topic = "知识主题", format = "内容类型", entity = "知识实体"
    }

    public func dimension(_ name: String) -> Dimension {
        if formats.contains(name) { return .format }
        if entities.contains(name) { return .entity }
        return .topic
    }

    public func parent(_ name: String) -> String? {
        groups.first { $0.value.contains(name) }?.key
    }

    public func visible(_ names: [String]) -> [String] {
        if names.contains("其他") && names.contains(where: { $0 != "其他" && dimension($0) == .topic }) {
            return names.filter { $0 != "其他" }
        }
        return names
    }

    public func expanded(_ names: [String]) -> Set<String> {
        Set(names + names.compactMap(parent))
    }

    public func counted(_ articles: [ArticleRecord]) -> [TagItem] {
        countedNames(articles.lazy.map { expanded($0.tags) })
    }

    func countedNames(_ sets: some Sequence<Set<String>>) -> [TagItem] {
        var counts: [String: Int] = [:]
        for labels in sets {
            for name in labels { counts[name, default: 0] += 1 }
        }
        return counts.map { TagItem(id: $0.key, name: $0.key, definition: "", articleCount: $0.value) }
            .sorted { $0.articleCount == $1.articleCount ? $0.name < $1.name : $0.articleCount > $1.articleCount }
    }
}
