import XCTest
@testable import Loore

final class LooreDateTests: XCTestCase {
    private func utc(_ y: Int, _ mo: Int, _ d: Int, _ h: Int = 0, _ mi: Int = 0, _ s: Int = 0) -> Date {
        var c = DateComponents()
        (c.year, c.month, c.day, c.hour, c.minute, c.second) = (y, mo, d, h, mi, s)
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "UTC")!
        return cal.date(from: c)!
    }

    func testMicrosecondsWithZ() throws {
        let date = try XCTUnwrap(LooreDate.parse("2026-09-30T12:34:56.123456Z"))
        XCTAssertEqual(date.timeIntervalSince1970, utc(2026, 9, 30, 12, 34, 56).timeIntervalSince1970 + 0.123456, accuracy: 1e-6)
    }

    func testNoFractionWithZ() {
        XCTAssertEqual(LooreDate.parse("2026-09-30T12:34:56Z"), utc(2026, 9, 30, 12, 34, 56))
    }

    func testOffsetForms() {
        let expected = utc(2026, 9, 30, 12, 34, 56)
        XCTAssertEqual(LooreDate.parse("2026-09-30T12:34:56+00:00"), expected)
        XCTAssertEqual(LooreDate.parse("2026-09-30T14:34:56+02:00"), expected)
        XCTAssertEqual(LooreDate.parse("2026-09-30T07:34:56-05:00"), expected)
        XCTAssertEqual(LooreDate.parse("2026-09-30T18:04:56+0530"), expected)
        let withFraction = LooreDate.parse("2026-09-30T12:34:56.5+00:00")!
        XCTAssertEqual(withFraction.timeIntervalSince(expected), 0.5, accuracy: 1e-9)
    }

    func testNoZoneIsUTC() {
        // `batch_submitted_at` and the log cursor carry no zone marker; utils/date.js assumes UTC.
        XCTAssertEqual(LooreDate.parse("2026-09-30T12:34:56"), utc(2026, 9, 30, 12, 34, 56))
        XCTAssertEqual(LooreDate.parse("2026-09-30T12:34:56.000001")!.timeIntervalSince(utc(2026, 9, 30, 12, 34, 56)),
                       0.000001, accuracy: 1e-7)
        XCTAssertEqual(LooreDate.parse("2026-09-30 12:34:56"), utc(2026, 9, 30, 12, 34, 56))
        XCTAssertEqual(LooreDate.parse("2026-09-30T12:34"), utc(2026, 9, 30, 12, 34))
    }

    func testDateOnly() {
        XCTAssertEqual(LooreDate.parse("2026-09-28"), utc(2026, 9, 28))
    }

    func testRejectsGarbage() {
        for bad in ["", "yesterday", "2026-13-01", "2026-09-30T25:00:00Z", "2026-09-30T12:34:56Q", "2026/09/30", "2026-09-30T12:34:56."] {
            XCTAssertNil(LooreDate.parse(bad), bad)
        }
    }

    func testDecoderStrategyInModels() throws {
        struct Box: Decodable { var a: Date; var b: Date?; var c: Date? }
        let box = try decode(Box.self, #"{"a": "2026-09-30T12:34:56.123456Z", "b": null, "c": "2026-09-28"}"#)
        XCTAssertEqual(box.a.timeIntervalSince(utc(2026, 9, 30, 12, 34, 56)), 0.123456, accuracy: 1e-6)
        XCTAssertNil(box.b)
        XCTAssertEqual(box.c, utc(2026, 9, 28))
    }

    func testDecoderRejectsBadTimestampWithClearError() {
        struct Box: Decodable { var a: Date }
        XCTAssertThrowsError(try decode(Box.self, #"{"a": "soon"}"#))
    }

    func testIsoStringRoundTrip() {
        let date = utc(2026, 1, 2, 3, 4, 5)
        XCTAssertEqual(LooreDate.parse(LooreDate.isoString(date)), date)
    }
}

/// Port of `frontend/src/utils/date.test.js` plus the Home greeting.
final class DateFormattingTests: XCTestCase {
    private let prague = TimeZone(identifier: "Europe/Prague")!

    private func local(_ y: Int, _ mo: Int, _ d: Int, _ h: Int = 12, _ mi: Int = 0, _ s: Int = 0, tz: TimeZone) -> Date {
        var c = DateComponents()
        (c.year, c.month, c.day, c.hour, c.minute, c.second) = (y, mo, d, h, mi, s)
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = tz
        return cal.date(from: c)!
    }

    func testYmdZeroPads() {
        XCTAssertEqual(LooreDateFormat.ymd(local(2026, 1, 5, tz: prague), timeZone: prague), "2026/01/05")
    }

    func testDateMonDYYYYForNonRecent() {
        let date = LooreDate.parse("2024-03-07T12:00:00Z")
        XCTAssertEqual(LooreDateFormat.date(date, relative: false, timeZone: prague), "7 Mar 2024")
    }

    func testRelativeTodayAndYesterday() {
        let now = local(2026, 9, 30, 15, tz: prague)
        XCTAssertEqual(LooreDateFormat.date(local(2026, 9, 30, 1, tz: prague), now: now, timeZone: prague), "today")
        XCTAssertEqual(LooreDateFormat.date(local(2026, 9, 29, 23, tz: prague), now: now, timeZone: prague), "yesterday")
        XCTAssertEqual(LooreDateFormat.date(local(2026, 9, 28, 23, tz: prague), now: now, timeZone: prague), "28 Sep 2026")
    }

    func testDateTimeWithoutSeconds() {
        XCTAssertEqual(LooreDateFormat.dateTime(local(2026, 9, 12, 9, 5, 30, tz: prague), timeZone: prague), "12 Sep 2026, 09:05")
    }

    func testDateTimeRendersInLocalZone() {
        // A UTC timestamp shows in the viewer's zone (the web's reason for appending "Z").
        let date = LooreDate.parse("2026-09-12T22:30:00Z")
        XCTAssertEqual(LooreDateFormat.dateTime(date, timeZone: prague), "13 Sep 2026, 00:30")
    }

    // The first-visit stories (2026-12-14): the web's "14 Dec 2026, 09:05".
    func testDateTimeIsDayFirstWithTheTimeAfterAComma() {
        XCTAssertEqual(LooreDateFormat.dateTime(local(2026, 12, 14, 9, 5, tz: prague), timeZone: prague), "14 Dec 2026, 09:05")
        XCTAssertEqual(LooreDateFormat.dateTime(local(2027, 1, 5, 23, 59, tz: prague), timeZone: prague), "5 Jan 2027, 23:59")
    }

    func testEmptyInputReturnsFallback() {
        XCTAssertEqual(LooreDateFormat.date(nil, fallback: "default"), "default")
        XCTAssertEqual(LooreDateFormat.dateTime(nil), "")
    }

    // The shared day-first formatter. Fixed inputs: instants are built in an explicit
    // time zone, and every call names its zone. The formatter takes no locale: it is
    // always English, day before month and Gregorian, so the phone's region setting
    // cannot reorder it (nothing in these tests reads `Locale.current`).

    func testLongDayIsDayMonthYearWithoutLeadingZero() {
        XCTAssertEqual(LooreDateFormat.longDay(local(2027, 1, 5, tz: prague), timeZone: prague), "5 January 2027")
        XCTAssertEqual(LooreDateFormat.longDay(local(2026, 12, 24, tz: prague), timeZone: prague), "24 December 2026")
    }

    func testDayMonthLeavesTheYearOut() {
        XCTAssertEqual(LooreDateFormat.dayMonth(local(2027, 1, 5, tz: prague), timeZone: prague), "5 January")
        XCTAssertEqual(LooreDateFormat.dayMonth(local(2026, 11, 1, tz: prague), timeZone: prague), "1 November")
    }

    func testShortDayAbbreviatesTheMonth() {
        XCTAssertEqual(LooreDateFormat.shortDay(local(2026, 9, 12, tz: prague), timeZone: prague), "12 Sep 2026")
        XCTAssertEqual(LooreDateFormat.shortDay(local(2026, 5, 3, tz: prague), timeZone: prague), "3 May 2026")
    }

    func testTheDayFollowsTheNamedTimeZone() {
        // 23:30 UTC on 31 December is already 1 January in Prague (UTC+1).
        let instant = local(2026, 12, 31, 23, 30, tz: TimeZone(identifier: "UTC")!)
        XCTAssertEqual(LooreDateFormat.longDay(instant, timeZone: TimeZone(identifier: "UTC")!), "31 December 2026")
        XCTAssertEqual(LooreDateFormat.longDay(instant, timeZone: prague), "1 January 2027")
    }

    func testAnotherCalendarInTheTimeZoneDoesNotChangeTheYear() {
        // A Buddhist-calendar region would write 2570 with a localized template.
        XCTAssertEqual(LooreDateFormat.longDay(local(2027, 1, 5, tz: TimeZone(identifier: "Asia/Bangkok")!),
                                               timeZone: TimeZone(identifier: "Asia/Bangkok")!), "5 January 2027")
    }

    func testGreetingByHour() {
        XCTAssertEqual(LooreDateFormat.greeting(at: local(2026, 9, 30, 7, tz: prague), timeZone: prague), "Good morning")
        XCTAssertEqual(LooreDateFormat.greeting(at: local(2026, 9, 30, 12, tz: prague), timeZone: prague), "Good afternoon")
        XCTAssertEqual(LooreDateFormat.greeting(at: local(2026, 9, 30, 18, tz: prague), timeZone: prague), "Good evening")
    }
}

/// Port of `frontend/src/utils/spendCap.test.js`.
final class SpendCapTests: XCTestCase {
    private func utc(_ y: Int, _ mo: Int, _ d: Int, _ h: Int = 0, _ mi: Int = 0) -> Date {
        var c = DateComponents()
        (c.year, c.month, c.day, c.hour, c.minute) = (y, mo, d, h, mi)
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "UTC")!
        return cal.date(from: c)!
    }

    func testResetDateIsFirstOfNextUTCMonth() {
        XCTAssertEqual(SpendCap.resetDateText(now: utc(2026, 9, 30, 23, 30)), "1 October")
        XCTAssertEqual(SpendCap.resetDateText(now: utc(2026, 12, 15)), "1 January")
        XCTAssertEqual(SpendCap.resetDate(now: utc(2026, 12, 15)), utc(2027, 1, 1))
    }

    func testToastNamesTheRefusedAction() {
        let now = utc(2026, 9, 23)
        XCTAssertTrue(SpendCap.toastMessage(.record, now: now).contains("start a new recording"))
        XCTAssertTrue(SpendCap.toastMessage(.upload, now: now).contains("upload audio"))
        XCTAssertEqual(SpendCap.toastMessage(.record, now: now),
                       "You've reached your monthly usage limit, so you can't start a new recording until it resets on 1 October.")
    }

    func testRecognisesOnlyTheSpendCap402() {
        let capped = APIError.from(status: 402, contentType: "application/json",
                                   data: Data(#"{"error":"monthly_spend_limit_reached","message":"m"}"#.utf8))
        XCTAssertTrue(SpendCap.isSpendCapError(capped))
        let other402 = APIError.from(status: 402, contentType: "application/json", data: Data(#"{"error":"something_else"}"#.utf8))
        XCTAssertFalse(SpendCap.isSpendCapError(other402))
        let bad400 = APIError.from(status: 400, contentType: "application/json",
                                   data: Data(#"{"error":"monthly_spend_limit_reached"}"#.utf8))
        XCTAssertFalse(SpendCap.isSpendCapError(bad400))
        XCTAssertFalse(SpendCap.isSpendCapError(URLError(.notConnectedToInternet)))
    }
}
