import AppKit
import XCTest
@testable import ScoutCore

final class ScoutAppIconTests: XCTestCase {
    func testAppIconIsBundledAsADecodableSquareImage() throws {
        let image = try XCTUnwrap(ScoutAppIcon.load())
        let bitmap = try XCTUnwrap(image.representations.compactMap { $0 as? NSBitmapImageRep }.max {
            $0.pixelsWide < $1.pixelsWide
        })
        XCTAssertEqual(bitmap.pixelsWide, bitmap.pixelsHigh)
        XCTAssertGreaterThanOrEqual(bitmap.pixelsWide, 512)
        XCTAssertTrue(bitmap.hasAlpha)
    }
}
