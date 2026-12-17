import Foundation

public enum DateFilterMode: Codable, Equatable, Sendable {
    case all
    case specificDay(String) // YYYY-MM-DD
    case dateRange(start: String, end: String) // inclusive YYYY-MM-DD
}

public enum CollectionDateFilter: Codable, Equatable, Sendable {
    case all, today, last7Days, last30Days
    case custom(start: Date, end: Date)

    public static func customRange(start: Date, end: Date, calendar: Calendar = .current) -> Self? {
        guard calendar.compare(start, to: end, toGranularity: .day) != .orderedDescending else { return nil }
        return .custom(start: start, end: end)
    }

    public func mode(now: Date = Date(), calendar: Calendar = .current) -> DateFilterMode {
        func day(_ date: Date) -> String { FilterEngine.todayDateString(date: date, calendar: calendar) }
        switch self {
        case .all:
            return .all
        case .today:
            return .specificDay(day(now))
        case .last7Days, .last30Days:
            let offset = self == .last7Days ? -6 : -29
            let start = calendar.date(byAdding: .day, value: offset, to: now) ?? now
            return .dateRange(start: day(start), end: day(now))
        case let .custom(start, end):
            return .dateRange(start: day(start), end: day(end))
        }
    }
}

public enum SidebarScope: Codable, Equatable, Sendable {
    case today
    case all
    case uncategorized
    case needsAttention
    case pendingRetry
}

public struct ArticleFilterCriteria: Codable, Equatable, Sendable {
    public var scope: SidebarScope = .all
    public var allDimensions: Set<Facets.Dimension> = []
    public var matchAllTags: Bool {
        get { allDimensions.count == Facets.Dimension.allCases.count }
        set { allDimensions = newValue ? Set(Facets.Dimension.allCases) : [] }
    }

    func requiresAll(_ dimension: Facets.Dimension) -> Bool { allDimensions.contains(dimension) }

    func matches(_ labels: Set<String>, _ dimension: Facets.Dimension, _ tags: [String]) -> Bool {
        requiresAll(dimension) ? labels.isSuperset(of: tags) : !labels.isDisjoint(with: tags)
    }
    public var selectedTagNames: Set<String> = []
    public var searchQuery: String = ""
    public var fullText: Bool?
    public var dateMode: DateFilterMode = .all
    public var tierFilter: String? = nil

    public init() {}
}

public enum FilterEngine {
    public static func todayDateString(date: Date = Date(), calendar: Calendar = .current) -> String {
        let fmt = DateFormatter()
        fmt.calendar = Calendar(identifier: .gregorian)
        fmt.locale = Locale(identifier: "en_US_POSIX")
        fmt.timeZone = calendar.timeZone
        fmt.dateFormat = "yyyy-MM-dd"
        return fmt.string(from: date)
    }

    public static func apply(
        articles: [ArticleRecord],
        criteria: ArticleFilterCriteria,
        todayString: String? = nil,
        foldedTitles: [String: String] = [:]
    ) -> [ArticleRecord] {
        let today = todayString ?? todayDateString()
        let query = criteria.searchQuery.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()

        let facets = Facets.shared
        let selected = Dictionary(grouping: criteria.selectedTagNames, by: facets.dimension)
        return articles.filter { article in
            // 1. Sidebar scope
            switch criteria.scope {
            case .today:
                if article.createdDate != today { return false }
            case .all:
                break
            case .uncategorized:
                if !article.isUncategorized { return false }
            case .needsAttention:
                if !article.needsAttention { return false }
            case .pendingRetry:
                if !article.isPendingRetry { return false }
            }

            // 2. Date range / specific day filter (by created_date)
            switch criteria.dateMode {
            case .all:
                break
            case let .specificDay(day):
                if article.createdDate != day { return false }
            case let .dateRange(start, end):
                guard let created = article.createdDate, !created.isEmpty else { return false }
                if !start.isEmpty && created < start { return false }
                if !end.isEmpty && created > end { return false }
            }

            // Same dimension uses the selected mode. Different dimensions always intersect.
            if !selected.isEmpty {
                let names = facets.expanded(article.tags)
                for (dimension, group) in selected {
                    if !criteria.matches(names, dimension, group) {
                        return false
                    }
                }
            }

            // 4. Optional tier filter
            if let tier = criteria.tierFilter, !tier.isEmpty {
                if article.recommendationTier != tier { return false }
            }

            // 5. Title keyword search
            if !query.isEmpty {
                let title = foldedTitles[article.id] ?? article.title.lowercased()
                if !title.contains(query) {
                    return false
                }
            }

            return true
        }
    }
}

public enum ComparisonBuilder {
    public static func build(articles: [ArticleRecord]) -> [ComparisonCard] {
        articles.filter { !$0.isPendingRetry }.enumerated().map { index, article in
            let trimmed = (article.summary ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let missing = trimmed.isEmpty
            return ComparisonCard(
                id: article.id,
                position: index + 1,
                article: article,
                displaySummary: missing ? "待总结" : trimmed,
                isSummaryMissing: missing
            )
        }
    }
}
