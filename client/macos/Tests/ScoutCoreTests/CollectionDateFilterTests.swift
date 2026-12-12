import Foundation
import XCTest
@testable import ScoutCore

final class CollectionDateFilterTests: XCTestCase {
    private var calendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 8 * 3600)!
        return calendar
    }

    private func date(_ day: Int) throws -> Date {
        try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 12, day: day, hour: 1)))
    }

    func testPresetsIncludeTodayAndUseLocalCalendarDays() throws {
        let today = try date(12)
        XCTAssertEqual(CollectionDateFilter.today.mode(now: today, calendar: calendar), .specificDay("2026-12-12"))
        XCTAssertEqual(CollectionDateFilter.last7Days.mode(now: today, calendar: calendar),
                       .dateRange(start: "2026-12-06", end: "2026-12-12"))
        XCTAssertEqual(CollectionDateFilter.last30Days.mode(now: today, calendar: calendar),
                       .dateRange(start: "2026-11-13", end: "2026-12-12"))
        XCTAssertEqual(CollectionDateFilter.all.mode(now: today, calendar: calendar), .all)
    }

    func testCustomRangeAllowsOneDayAndRejectsReversedDates() throws {
        let first = try date(10)
        let last = try date(11)
        XCTAssertEqual(CollectionDateFilter.customRange(start: first, end: last, calendar: calendar)?
            .mode(now: last, calendar: calendar), .dateRange(start: "2026-12-10", end: "2026-12-11"))
        XCTAssertNotNil(CollectionDateFilter.customRange(start: first, end: first, calendar: calendar))
        XCTAssertNil(CollectionDateFilter.customRange(start: last, end: first, calendar: calendar))
    }
}
