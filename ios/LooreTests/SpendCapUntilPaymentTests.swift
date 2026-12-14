import XCTest
@testable import Loore

/// Payments (#438): the trial's usage ceiling and an alpha tester's free month's
/// lift with the first payment, not when the trial ends and not with the month
/// (Peter, 2026-11-13: "pls fix this in a followup"). The server says so
/// (`lifts_with_payment` on the 402, `spend_cap_lifts_with_payment` on the user
/// and on a saved entry's answer); the banner and the toasts the app writes
/// itself then say the first payment, and still never where or how to pay.
final class SpendCapUntilPaymentTests: XCTestCase {
    private let trial402 = #"{"error":"monthly_spend_limit_reached","message":"You've reached the usage limit of your trial. It lifts with your first payment.","lifts_on":null,"lifts_with_payment":true}"#
    private let monthly402 = #"{"error":"monthly_spend_limit_reached","message":"You've reached your monthly usage limit. It resets at the start of next month.","lifts_on":"2026-12-01"}"#

    private func map(_ body: String) -> APIError {
        APIError.from(status: 402, contentType: "application/json", data: Data(body.utf8))
    }

    override func tearDown() {
        SpendCap.liftsWithPayment = false
        SpendCap.liftsOn = nil
        APIError.paymentsEnabled = false
        super.tearDown()
    }

    func testTheTrials402SaysTheFirstPayment() {
        APIError.paymentsEnabled = true
        XCTAssertEqual(map(trial402),
                       .spendCap(message: "You've reached the usage limit of your trial. It lifts with your first payment."))
        XCTAssertTrue(SpendCap.liftsWithPayment)
        XCTAssertEqual(SpendCap.toastMessage(.record),
                       "You've reached your usage limit, so you can't start a new recording until your first payment.")
        XCTAssertEqual(SpendCap.toastMessage(.glean),
                       "You've reached your usage limit, so you can't glean until your first payment.")
        XCTAssertEqual(APIError.spendCapFallbackMessage,
                       "You've reached your usage limit. It lifts with your first payment.")
        for text in [SpendCap.toastMessage(.upload), APIError.spendCapFallbackMessage] {
            XCTAssertFalse(text.contains("monthly"), text)
            XCTAssertFalse(text.contains("resets"), text)
            for word in ["subscribe", "Settings", "card", "web", "$"] {
                XCTAssertFalse(text.contains(word), text)
            }
        }
    }

    /// Control: a later 402 for the month's cap (after the first payment) names
    /// its reset again.
    func testAMonthly402KeepsTheReset() {
        APIError.paymentsEnabled = true
        _ = map(trial402)
        _ = map(monthly402)
        XCTAssertFalse(SpendCap.liftsWithPayment)
        XCTAssertTrue(SpendCap.toastMessage(.record).hasPrefix("You've reached your monthly limit on AI use"))
        XCTAssertEqual(APIError.spendCapFallbackMessage, APIError.paidSpendCapMessage)
    }

    func testTheUserAndTheAnswersCarryIt() throws {
        let capped = try decode(CurrentUser.self, #"""
        {"id": 1, "spend_blocked": true, "spend_cap_lifts_on": null, "spend_cap_lifts_with_payment": true}
        """#)
        XCTAssertTrue(capped.spendCapLiftsWithPayment)
        let monthly = try decode(CurrentUser.self, #"{"id": 1, "spend_blocked": true, "spend_cap_lifts_on": "2026-12-01"}"#)
        XCTAssertFalse(monthly.spendCapLiftsWithPayment)
        let saved = try decode(SaveAsNodeResponse.self,
                               #"{"id": 3, "spend_capped": true, "spend_cap_lifts_with_payment": true}"#)
        XCTAssertTrue(saved.spendCapLiftsWithPayment)
        let started = try decode(TextmodeStartResponse.self,
                                 #"{"user_node_id": 7, "spend_capped": true, "spend_cap_lifts_with_payment": true}"#)
        XCTAssertTrue(started.spendCapLiftsWithPayment)
        let plain = try decode(TextmodeStartResponse.self, #"{"user_node_id": 7, "spend_capped": true}"#)
        XCTAssertFalse(plain.spendCapLiftsWithPayment)
    }

    /// A saved entry whose reply the cap skipped raises the banner with the
    /// answer's cap; a press refused in the app keeps what is known.
    @MainActor
    func testTheBannerOfASavedEntry() {
        let app = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(),
                           defaults: UserDefaults(suiteName: "loore-tests-\(UUID().uuidString)")!)
        app.notifySpendBlocked(liftsWithPayment: true)
        XCTAssertTrue(app.spendCapped)
        XCTAssertEqual(app.spendCapBannerMessage, SpendCap.untilPaymentMessage)
        app.notifySpendBlocked()
        XCTAssertTrue(SpendCap.liftsWithPayment)
    }
}

/// The first-visit stories (2026-12-14, the web's PR 910): while payments are
/// on, the limit's message names the day new AI requests are paused until for
/// this account, as the server sends it, month first, in the web's words (Peter,
/// 2026-12-14). The app's own copy (a press refused in the app, an entry saved
/// with its reply skipped) says the same.
final class SpendCapPausedUntilTests: XCTestCase {
    private func utc(_ y: Int, _ mo: Int, _ d: Int) -> Date {
        var c = DateComponents()
        (c.year, c.month, c.day) = (y, mo, d)
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "UTC")!
        return cal.date(from: c)!
    }

    override func tearDown() {
        SpendCap.liftsWithPayment = false
        SpendCap.liftsOn = nil
        APIError.paymentsEnabled = false
        super.tearDown()
    }

    func testTheMessageNamesTheServersDay() {
        SpendCap.liftsOn = utc(2027, 2, 20)
        XCTAssertEqual(SpendCap.paidCapMessage(now: utc(2027, 1, 14)),
                       "You've reached your monthly limit on AI use. New AI requests are paused until February 20, 2027.")
        // The toast the app writes for a refused press: the banner's words and
        // day (web `spendCapToastMessage`, 2dfb65e1).
        XCTAssertEqual(SpendCap.toastMessage(.record, now: utc(2027, 1, 14)),
                       "You've reached your monthly limit on AI use, so you can't start a new recording. "
                       + "New AI requests are paused until February 20, 2027.")
    }

    func testWithoutADayOrWithAPastOneTheMonthAsBefore() {
        XCTAssertEqual(SpendCap.paidCapMessage(now: utc(2027, 1, 14)), APIError.paidSpendCapMessage)
        SpendCap.liftsOn = utc(2027, 1, 1)
        XCTAssertEqual(SpendCap.paidCapMessage(now: utc(2027, 1, 14)), APIError.paidSpendCapMessage)
        // The toast names the first of next month (UTC), as the web's does.
        XCTAssertTrue(SpendCap.toastMessage(.upload, now: utc(2027, 1, 14))
            .hasSuffix("New AI requests are paused until February 1, 2027."))
    }

    func testThe402TheUserAndTheAnswersCarryTheDay() throws {
        let body = #"{"error":"monthly_spend_limit_reached","message":"m","lifts_on":"2099-02-20"}"#
        _ = APIError.from(status: 402, contentType: "application/json", data: Data(body.utf8))
        XCTAssertEqual(SpendCap.liftsOn, utc(2099, 2, 20))
        APIError.paymentsEnabled = true
        XCTAssertEqual(APIError.spendCapFallbackMessage,
                       "You've reached your monthly limit on AI use. New AI requests are paused until February 20, 2099.")
        let user = try decode(CurrentUser.self, #"{"id": 1, "spend_blocked": true, "spend_cap_lifts_on": "2099-03-01"}"#)
        XCTAssertEqual(user.spendCapLiftsOn, utc(2099, 3, 1))
        let saved = try decode(SaveAsNodeResponse.self, #"{"id": 3, "spend_capped": true, "spend_cap_lifts_on": "2099-03-01"}"#)
        XCTAssertEqual(saved.spendCapLiftsOn, utc(2099, 3, 1))
        let started = try decode(TextmodeStartResponse.self, #"{"user_node_id": 7, "spend_capped": true, "spend_cap_lifts_on": null}"#)
        XCTAssertNil(started.spendCapLiftsOn)
    }

    /// The free alpha's words do not change.
    func testPaymentsOffKeepsTheFreeAlphasWords() {
        SpendCap.liftsOn = utc(2099, 2, 20)
        APIError.paymentsEnabled = false
        XCTAssertEqual(APIError.spendCapFallbackMessage, APIError.defaultSpendCapMessage)
    }

    @MainActor
    func testAnEntrySavedWithItsReplySkippedRaisesTheBannerWithTheDay() {
        let app = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(),
                           defaults: UserDefaults(suiteName: "loore-tests-\(UUID().uuidString)")!)
        APIError.paymentsEnabled = true
        app.notifySpendBlocked(liftsWithPayment: false, liftsOn: utc(2099, 2, 20))
        XCTAssertEqual(app.spendCapBannerMessage,
                       "You've reached your monthly limit on AI use. New AI requests are paused until February 20, 2099.")
    }
}

/// First letters (web `freePeriodMessageOf`, PR 910's branch): a free period's
/// ceiling is lifted by no payment and reset by no month. The app shows the
/// server's own sentence (`spend_cap_lifts_with_founder` + `spend_cap_message`,
/// a 402's `lifts_with_founder` + `message`) and names the free period in its
/// toasts, never a monthly limit, a reset or a day.
final class SpendCapFreePeriodTests: XCTestCase {
    private let sentence = "You've reached the usage limit of your free period. Write to the person who invited you about it."
    private var free402: String {
        #"{"error":"monthly_spend_limit_reached","message":"\#(sentence)","lifts_on":null,"lifts_with_founder":true}"#
    }
    private let monthly402 = #"{"error":"monthly_spend_limit_reached","message":"m","lifts_on":"2099-02-20"}"#

    private func map(_ body: String) -> APIError {
        APIError.from(status: 402, contentType: "application/json", data: Data(body.utf8))
    }

    override func tearDown() {
        SpendCap.liftsWithPayment = false
        SpendCap.liftsOn = nil
        SpendCap.freePeriodMessage = nil
        APIError.paymentsEnabled = false
        super.tearDown()
    }

    private func assertNoMonthOrDay(_ text: String, file: StaticString = #filePath, line: UInt = #line) {
        for word in ["monthly", "resets", "opens again", "payment", "January", "February"] {
            XCTAssertFalse(text.contains(word), "\(text) says \(word)", file: file, line: line)
        }
    }

    func testThe402sSentenceIsTheBannerAndTheToastsNameTheFreePeriod() {
        APIError.paymentsEnabled = true
        SpendCap.liftsOn = Date().addingTimeInterval(86_400 * 30)
        XCTAssertEqual(map(free402), .spendCap(message: sentence))
        XCTAssertEqual(SpendCap.freePeriodMessage, sentence)
        XCTAssertEqual(APIError.spendCapFallbackMessage, sentence)
        XCTAssertEqual(SpendCap.toastMessage(.record),
                       "You've reached the usage limit of your free period, so you can't start a new recording.")
        XCTAssertEqual(SpendCap.toastMessage(.upload),
                       "You've reached the usage limit of your free period, so you can't upload audio.")
        XCTAssertEqual(SpendCap.toastMessage(.glean),
                       "You've reached the usage limit of your free period, so you can't glean.")
        for action in [SpendCap.Action.record, .upload, .glean] { assertNoMonthOrDay(SpendCap.toastMessage(action)) }
        // Payments off: the same.
        APIError.paymentsEnabled = false
        XCTAssertEqual(APIError.spendCapFallbackMessage, sentence)
    }

    /// A later 402 for another cap clears it, as the web's interceptor does.
    func testAnotherCapsLater402ClearsIt() {
        _ = map(free402)
        _ = map(monthly402)
        XCTAssertNil(SpendCap.freePeriodMessage)
        XCTAssertTrue(SpendCap.toastMessage(.record).hasPrefix("You've reached your monthly limit on AI use"))
    }

    func testTheUserAndTheAnswersCarryTheSentence() throws {
        let user = try decode(CurrentUser.self, """
        {"id": 1, "spend_blocked": true, "spend_cap_lifts_on": null,
         "spend_cap_lifts_with_founder": true, "spend_cap_message": "\(sentence)"}
        """)
        XCTAssertEqual(user.freePeriodCapMessage, sentence)
        let saved = try decode(SaveAsNodeResponse.self, """
        {"id": 3, "spend_capped": true, "spend_cap_lifts_on": null,
         "spend_cap_lifts_with_founder": true, "spend_cap_message": "\(sentence)"}
        """)
        XCTAssertEqual(saved.freePeriodCapMessage, sentence)
        let started = try decode(TextmodeStartResponse.self, """
        {"user_node_id": 7, "spend_capped": true, "spend_cap_lifts_with_founder": true, "spend_cap_message": "\(sentence)"}
        """)
        XCTAssertEqual(started.freePeriodCapMessage, sentence)
        // Another cap's message is never taken for the free period's.
        let monthly = try decode(CurrentUser.self, #"{"id": 1, "spend_blocked": true, "spend_cap_message": "m"}"#)
        XCTAssertNil(monthly.freePeriodCapMessage)
        let empty = try decode(CurrentUser.self, #"{"id": 1, "spend_cap_lifts_with_founder": true, "spend_cap_message": ""}"#)
        XCTAssertNil(empty.freePeriodCapMessage)
    }

    /// A saved entry whose reply the free period's cap skipped raises the banner
    /// with the sentence; a press refused in the app keeps it.
    @MainActor
    func testTheBannerOfASavedEntryAndALaterPress() {
        let app = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(),
                           defaults: UserDefaults(suiteName: "loore-tests-\(UUID().uuidString)")!)
        APIError.paymentsEnabled = true
        app.notifySpendBlocked(liftsWithPayment: false, liftsOn: nil, freePeriodMessage: sentence)
        XCTAssertEqual(app.spendCapBannerMessage, sentence)
        app.spendCapBannerMessage = nil
        app.notifySpendBlocked()
        XCTAssertEqual(app.spendCapBannerMessage, sentence)
        XCTAssertEqual(SpendCap.freePeriodMessage, sentence)
    }
}
