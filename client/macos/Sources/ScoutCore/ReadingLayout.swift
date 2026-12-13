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
