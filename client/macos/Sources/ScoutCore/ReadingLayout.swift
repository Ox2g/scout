import Foundation

public struct ReadingMeasure {
    public let fontSize: CGFloat
    public let inset: CGFloat

    public init(width: CGFloat) {
        switch width {
        case ..<420: (fontSize, inset) = (14, 16)
        case ..<680: (fontSize, inset) = (15, 20)
        default: (fontSize, inset) = (16, 28)
        }
    }
}

/// Widths include the horizontal insets of each scroll view.
public struct ReadingLayout {
    public static func bodyBlocks(_ blocks: [MarkdownBlock], title: String) -> ArraySlice<MarkdownBlock> {
        if case let .heading(_, 1, text) = blocks.first, text == title {
            return blocks.dropFirst()
        }
        return blocks[...]
    }

    public static func authorName(_ raw: String) -> String {
        guard raw.hasPrefix("[["), raw.hasSuffix("]]") else { return raw }
        let name = raw.dropFirst(2).dropLast(2)
        guard !name.contains("[["), !name.contains("]]"),
              let label = name.split(separator: "|", maxSplits: 1).last else { return raw }
        return String(label)
    }

    public let articleWidth: CGFloat
    public let summaryWidth: CGFloat?
    public let sidebarInset: CGFloat = 20

    public var summaryMeasure: ReadingMeasure {
        let width = summaryWidth.map { $0 - 2 * sidebarInset }
            ?? (articleWidth - 2 * ReadingMeasure(width: articleWidth).inset)
        return ReadingMeasure(width: width)
    }

    public init(width: CGFloat) {
        guard width >= 1120 else {
            articleWidth = min(width, 960)
            summaryWidth = nil
            return
        }
        let available = min(width, 1728)
        articleWidth = min((available * 0.62).rounded(), 1040)
        summaryWidth = available - articleWidth
    }
}

public struct ComparisonAction {
    private let count: Int

    public init(count: Int) { self.count = count }

    public var isEnabled: Bool { count >= 2 }
    public var title: String {
        switch count {
        case 0: return "概要对比"
        case 1: return "再选 1 篇对比"
        default: return "对比已选 (\(count))"
        }
    }
}

public struct ComparisonLayout {
    public let inset: CGFloat = 20
    public let spacing: CGFloat = 16
    public let cardWidth: CGFloat

    public init(width: CGFloat, count: Int) {
        let columns = CGFloat(max(1, count))
        let available = width - 2 * inset - (columns - 1) * spacing
        cardWidth = min(800, max(320, (available / columns).rounded(.down)))
    }
}
