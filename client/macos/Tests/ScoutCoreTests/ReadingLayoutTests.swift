import XCTest
@testable import ScoutCore

final class ReadingLayoutTests: XCTestCase {
    func testNarrowReaderKeepsSummaryInlineAndLimitsLineLength() {
        for width: CGFloat in [0, 360, 620, 820, 1080, 1119] {
            let layout = ReadingLayout(width: width)
            XCTAssertNil(layout.summaryWidth)
            XCTAssertEqual(layout.articleWidth, min(width, 960))
        }
    }

    func testWideReaderSplitsOnlyWhenBothPanesFitAndCapsUltrawideLines() {
        for width in stride(from: CGFloat(1120), through: 3500, by: 8) {
            let layout = ReadingLayout(width: width)
            guard let summary = layout.summaryWidth else { return XCTFail("Expected summary alongside article") }
            XCTAssertTrue((680...1040).contains(layout.articleWidth))
            XCTAssertTrue((420...688).contains(summary))
            XCTAssertEqual(layout.articleWidth + summary, min(width, 1728))
        }
    }
}
