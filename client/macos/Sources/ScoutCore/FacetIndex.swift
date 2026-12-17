import Foundation

/// Cache expanded names once per article. Count alternatives in the same pass as filtering.
public struct FacetIndex {
    private let names: [String: Set<String>]
    private let dimensions: [String: Facets.Dimension]
    private let ordered: [TagItem]
    private let titles: [String: String]

    public init(_ articles: [ArticleRecord]) {
        self.init(articles, expand: Facets.shared.expanded)
    }

    init(_ articles: [ArticleRecord], expand: ([String]) -> Set<String>) {
        names = Dictionary(uniqueKeysWithValues: articles.map { ($0.id, expand($0.tags)) })
        titles = Dictionary(uniqueKeysWithValues: articles.map { ($0.id, $0.title.lowercased()) })
        ordered = Facets.shared.countedNames(names.values)
        dimensions = Dictionary(uniqueKeysWithValues: ordered.map { ($0.name, Facets.shared.dimension($0.name)) })
    }

    public func results(_ articles: [ArticleRecord], _ criteria: ArticleFilterCriteria) -> ([ArticleRecord], [TagItem]) {
        var base = criteria
        base.selectedTagNames = []
        let groups = Dictionary(grouping: criteria.selectedTagNames, by: Facets.shared.dimension)
        var counts: [String: Int] = [:]
        var matches: [ArticleRecord] = []
        for article in FilterEngine.apply(articles: articles, criteria: base, foldedTitles: titles) {
            let labels = names[article.id] ?? []
            var excludedBy: Facets.Dimension?
            var eligible = true
            for (dimension, tags) in groups where !criteria.matches(labels, dimension, tags) {
                if excludedBy != nil || criteria.requiresAll(dimension) {
                    eligible = false
                    break
                }
                excludedBy = dimension
            }
            guard eligible else { continue }
            if excludedBy == nil { matches.append(article) }
            for name in labels where excludedBy == nil || dimensions[name] == excludedBy {
                counts[name, default: 0] += 1
            }
        }
        return (matches, ordered.map {
            TagItem(id: $0.id, name: $0.name, definition: $0.definition, articleCount: counts[$0.name, default: 0])
        })
    }
}
