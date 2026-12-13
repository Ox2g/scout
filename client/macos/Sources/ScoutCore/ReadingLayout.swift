import Foundation

/// Widths include the horizontal insets of each scroll view.
public struct ReadingLayout {
    public let articleWidth: CGFloat
    public let summaryWidth: CGFloat?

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
