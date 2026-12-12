import Foundation
import XCTest
@testable import ScoutCore

final class ArticleTagFlowTests: XCTestCase {
    func testWrapsAllTagsWithoutDroppingTheFourthLabel() {
        let sizes = [
            CGSize(width: 36, height: 18),
            CGSize(width: 45, height: 24),
            CGSize(width: 38, height: 18),
            CGSize(width: 40, height: 18),
        ]
        let frames = ArticleTagFlow.frames(for: sizes, width: 100, spacing: 5)
        XCTAssertEqual(frames.map(\.origin), [
            CGPoint(x: 0, y: 0), CGPoint(x: 41, y: 0),
            CGPoint(x: 0, y: 29), CGPoint(x: 43, y: 29),
        ])
    }

    func testAFullWidthTagGetsItsOwnLine() {
        let sizes = [
            CGSize(width: 90, height: 34),
            CGSize(width: 40, height: 18),
        ]
        let frames = ArticleTagFlow.frames(for: sizes, width: 90, spacing: 5)
        XCTAssertEqual(frames.map(\.origin), [.zero, CGPoint(x: 0, y: 39)])
        XCTAssertEqual(frames.last?.maxY, 57)
    }
}
