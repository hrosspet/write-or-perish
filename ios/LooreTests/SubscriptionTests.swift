import XCTest
@testable import Loore

/// Payments (#438) in the app: Settings shows the subscription's state and
/// nothing to buy; a reply refused for an account without AI replies shows
/// the server's message; the spend-cap fallback drops "free alpha" only
/// while payments are on. Without `payments_enabled` nothing changes.
final class SubscriptionTests: XCTestCase {
    override func tearDown() {
        APIError.paymentsEnabled = false
        super.tearDown()
    }

    private func map(_ status: Int, _ body: String) -> APIError {
        APIError.from(status: status, contentType: "application/json", data: Data(body.utf8))
    }

    func testAUserWithoutPaymentsDecodesAsBefore() throws {
        let user = try decode(CurrentUser.self, #"{"id": 1, "plan": "alpha"}"#)
        XCTAssertFalse(user.paymentsEnabled)
        XCTAssertNil(user.subscription)
        XCTAssertFalse(user.aiRepliesPaused)
    }

    func testTheSubscriptionDecodes() throws {
        let user = try decode(CurrentUser.self, #"""
        {"id": 1, "plan": "free", "payments_enabled": true,
         "subscription": {"level": "standard", "status": "trialing",
           "current_period_end": "2026-11-26T10:00:00Z", "trial_end": "2026-11-26T10:00:00Z",
           "cancel_at_period_end": false, "plan_set_by_hand": false, "ai_replies": true,
           "trial_available": false, "trial_days": 14, "has_customer": true}}
        """#)
        XCTAssertTrue(user.paymentsEnabled)
        let sub = try XCTUnwrap(user.subscription)
        XCTAssertEqual(sub.level, "standard")
        XCTAssertEqual(sub.status, "trialing")
        XCTAssertTrue(sub.aiReplies)
        XCTAssertFalse(user.aiRepliesPaused)
        XCTAssertEqual(sub.statusText(plan: "free"), "Standard trial until November 26, 2026.")
    }

    func testAnEndedSubscriptionPausesReplies() throws {
        let user = try decode(CurrentUser.self, #"""
        {"id": 1, "plan": "free", "payments_enabled": true,
         "subscription": {"status": "ended", "level": "standard", "ai_replies": false}}
        """#)
        XCTAssertTrue(user.aiRepliesPaused)
        XCTAssertTrue(user.subscription!.statusText(plan: "free").hasPrefix("Ended."))
    }

    func testStatusTextsOfferNothingToBuy() {
        let end = ISO8601DateFormatter().date(from: "2027-01-05T00:00:00Z")!
        let states = [
            SubscriptionState(level: "supporter", status: "active", currentPeriodEnd: end),
            SubscriptionState(level: "standard", status: "active", currentPeriodEnd: end, cancelAtPeriodEnd: true),
            SubscriptionState(level: "discounted", status: "past_due", currentPeriodEnd: end),
            SubscriptionState(status: "ended", aiReplies: false),
            SubscriptionState(status: "none", aiReplies: false),
            SubscriptionState(planSetByHand: true),
        ]
        let texts = states.map { $0.statusText(plan: "alpha") }
        XCTAssertEqual(texts[0], "Supporter. Renews on January 5, 2027.")
        XCTAssertEqual(texts[1], "Standard, cancelled. It ends on January 5, 2027.")
        XCTAssertEqual(texts[4], "No subscription.")
        XCTAssertEqual(texts[5], "Included with your plan (Alpha).")
        // A live subscription on a plan set by hand still shows: it renews.
        XCTAssertEqual(SubscriptionState(level: "standard", status: "active", currentPeriodEnd: end,
                                         planSetByHand: true).statusText(plan: "alpha"),
                       "Standard. Renews on January 5, 2027.")
        for text in texts {
            let lower = text.lowercased()
            for word in ["subscribe", "buy", "price", "$", "usd", "http", "loore.org", "web", "stripe", "manage"] {
                XCTAssertFalse(lower.contains(word), "\(text) mentions \(word)")
            }
        }
    }

    func testTheAlphaFreeMonth() throws {
        let user = try decode(CurrentUser.self, #"""
        {"id": 1, "plan": "free", "payments_enabled": true,
         "subscription": {"state": "active", "status": "none", "ai_replies": true,
           "alpha_tester": true, "free_month_active": true,
           "free_month_until": "2026-12-12T10:00:00Z"}}
        """#)
        let sub = try XCTUnwrap(user.subscription)
        XCTAssertTrue(sub.alphaTester)
        XCTAssertFalse(user.aiRepliesPaused)
        let running = sub.statusText(plan: "free")
        XCTAssertEqual(running, "Free month until December 12, 2026.")
        var ended = sub
        ended.freeMonthActive = false
        ended.aiReplies = false
        let after = ended.statusText(plan: "free")
        XCTAssertTrue(after.hasPrefix("Free month ended."))
        var subscribed = sub
        subscribed.level = "discounted"
        subscribed.status = "trialing"
        subscribed.trialEnd = sub.freeMonthUntil
        let during = subscribed.statusText(plan: "free")
        XCTAssertEqual(during, "Reduced. Free month until December 12, 2026.")
        // Nothing to buy, no price, no link, in any of them.
        for text in [running, after, during] {
            let lower = text.lowercased()
            for word in ["subscribe", "buy", "price", "$", "usd", "http", "loore.org", "web", "stripe", "manage"] {
                XCTAssertFalse(lower.contains(word), "\(text) mentions \(word)")
            }
        }
        // Before the Beta release date: the dates, as the alpha plan.
        let upcoming = SubscriptionState(status: "none", state: "set_by_hand", planSetByHand: true,
                                         alphaTester: true, freeMonthUpcoming: true,
                                         freeMonthStart: ISO8601DateFormatter().date(from: "2026-12-01T00:00:00Z"),
                                         freeMonthUntil: ISO8601DateFormatter().date(from: "2026-12-31T00:00:00Z"))
        XCTAssertEqual(upcoming.statusText(plan: "free"), "Free month from December 1, 2026 to December 31, 2026.")
        // An older server without the fields: not a tester.
        let older = try decode(SubscriptionState.self, #"{"status": "none", "ai_replies": false}"#)
        XCTAssertFalse(older.alphaTester)
        XCTAssertEqual(older.statusText(plan: "free"), "No subscription.")
    }

    /// Alpha accounts into the Beta (A.225): a month that ended before the
    /// payment provider is live is kept open; an account on the Beta's waiting
    /// list shows the server's sentence. Nothing to buy in either.
    func testAlphaAccountsIntoTheBeta() throws {
        let kept = try decode(CurrentUser.self, #"""
        {"id": 1, "plan": "free", "payments_enabled": true, "payments_open": false,
         "subscription": {"state": "active", "status": "none", "ai_replies": true,
           "alpha_tester": true, "free_month_active": true, "free_month_kept_open": true,
           "free_month_until": "2026-12-01T00:00:00Z"}}
        """#)
        let keptSub = try XCTUnwrap(kept.subscription)
        XCTAssertTrue(keptSub.freeMonthKeptOpen)
        XCTAssertFalse(kept.aiRepliesPaused)
        let keptText = keptSub.statusText(plan: "free", paymentsOpen: false)
        XCTAssertEqual(keptText, "Your free month as an alpha tester has ended. Subscriptions are not open "
                       + "yet, so Loore stays open for you until they are.")
        let message = "Loore is now in its Beta, and your account is on the waiting list. Your writing is "
            + "saved: you can read it, export it or delete it. AI replies are paused until you are invited."
        let waiting = try decode(CurrentUser.self, #"""
        {"id": 2, "plan": "free", "approved": true, "payments_enabled": true, "payments_open": true,
         "subscription": {"state": "lapsed", "status": "none", "ai_replies": false,
           "waiting_list": true, "waiting_list_message": "\#(message)"}}
        """#)
        let waitingSub = try XCTUnwrap(waiting.subscription)
        XCTAssertTrue(waitingSub.waitingList)
        XCTAssertFalse(waiting.notLetIn)
        let waitingText = waitingSub.statusText(plan: "free")
        XCTAssertEqual(waitingText, message)
        XCTAssertEqual(waitingSub.statusText(plan: "free", paymentsOpen: false), message)
        for text in [keptText, waitingText] {
            let lower = text.lowercased()
            for word in ["subscribe", "buy", "price", "$", "usd", "http", "loore.org", "stripe", "manage"] {
                XCTAssertFalse(lower.contains(word), "\(text) mentions \(word)")
            }
        }
        // An older server without the fields: as before.
        let older = try decode(SubscriptionState.self, #"{"status": "none", "state": "lapsed", "ai_replies": false}"#)
        XCTAssertFalse(older.waitingList || older.freeMonthKeptOpen)
        XCTAssertEqual(older.statusText(plan: "free"), "No subscription.")
    }

    /// The Beta walk of 2026-12-12: during the free days Account said "Included
    /// with your plan (Free)." (they let the account in as a plan set by hand).
    /// It says what the web's Account says for each state, with no price and no
    /// place to buy.
    func testTheFreePeriodInTheSubscriptionRow() throws {
        let utc = TimeZone(identifier: "UTC")!
        let user = try decode(CurrentUser.self, #"""
        {"id": 1, "plan": "free", "payments_enabled": true,
         "subscription": {"state": "set_by_hand", "status": "none", "plan_set_by_hand": true, "ai_replies": true},
         "free_period": {"state": "running", "days": 14, "started_at": "2026-12-10T10:00:00Z",
                         "ends_at": "2026-12-24T10:00:00Z", "ending_soon": false,
                         "price": {"cents": 3000, "currency": "usd"}}}
        """#)
        let sub = try XCTUnwrap(user.subscription)
        let running = sub.statusText(plan: "free", freePeriod: user.freePeriod, timeZone: utc)
        XCTAssertEqual(running, "Your free period runs until December 24. When it ends, Loore offers "
                       + "a subscription. Nothing is charged unless you choose it then.")
        XCTAssertEqual(sub.statusText(plan: "free"), "Included with your plan (Free).", "without the free period, as before")
        // Before the start (the web's FreePeriodAccount).
        let waiting = FreePeriodState(state: "not_started", days: 21)
        let before = SubscriptionState(status: "none", state: "none", aiReplies: false)
            .statusText(plan: "free", freePeriod: waiting)
        XCTAssertEqual(before, "Your 21 free days have not started. Your letter and your first reflection are open; "
                       + "the rest of Loore opens when you start them.")
        // After the end, not let in.
        let ended = FreePeriodState(state: "ended", days: 14, endsAt: user.freePeriod?.endsAt)
        let after = SubscriptionState(status: "none", state: "none", aiReplies: false)
            .statusText(plan: "free", freePeriod: ended, timeZone: utc)
        XCTAssertEqual(after, "Your 14 free days ended on December 24.")
        XCTAssertEqual(SubscriptionState(status: "none", state: "none")
                        .statusText(plan: "free", freePeriod: FreePeriodState(state: "ended", days: 14)),
                       "Your 14 free days ended.")
        // A subscription started during or after the days is shown as it is.
        var subscribed = sub
        subscribed.level = "standard"
        subscribed.status = "active"
        subscribed.currentPeriodEnd = user.freePeriod?.endsAt
        XCTAssertEqual(subscribed.statusText(plan: "free", freePeriod: user.freePeriod, timeZone: utc),
                       "Standard. Renews on December 24, 2026.")
        // No price, no place to buy, in any of them.
        for text in [running, before, after] {
            let lower = text.lowercased()
            for word in ["$", "30", "usd", "price", "checkout", "here", "http", "loore.org", "web", "stripe", "manage",
                         "included with"] {
                XCTAssertFalse(lower.contains(word), "\(text) mentions \(word)")
            }
        }
    }

    /// Before the payment provider is live (`payments_open` false): Account's
    /// row says that subscriptions are not open yet where the web's section
    /// would offer one; the days' end while they run; nothing to buy.
    func testTheSubscriptionRowBeforePaymentsOpen() throws {
        let utc = TimeZone(identifier: "UTC")!
        let byHand = SubscriptionState(status: "none", state: "set_by_hand", planSetByHand: true, aiReplies: true)
        let end = ISO8601DateFormatter().date(from: "2026-12-24T10:00:00Z")
        let running = FreePeriodState(state: "running", days: 14, endsAt: end)
        XCTAssertEqual(byHand.statusText(plan: "free", freePeriod: running, paymentsOpen: false, timeZone: utc),
                       "Your free period runs until December 24. Subscriptions are not open yet.")
        let kept = FreePeriodState(state: "ended", days: 14, endsAt: end, keptOpen: true)
        XCTAssertEqual(byHand.statusText(plan: "free", freePeriod: kept, paymentsOpen: false, timeZone: utc),
                       "Subscriptions are not open yet.")
        let none = SubscriptionState(status: "none", state: "none", aiReplies: false)
        XCTAssertEqual(none.statusText(plan: "free", paymentsOpen: false), "Subscriptions are not open yet.")
        // Before the start: the days, as with payments on.
        XCTAssertTrue(none.statusText(plan: "free", freePeriod: FreePeriodState(state: "not_started", days: 14),
                                      paymentsOpen: false).hasPrefix("Your 14 free days have not started."))
        // A plan set by hand: as before.
        XCTAssertEqual(byHand.statusText(plan: "alpha", paymentsOpen: false), "Included with your plan (Alpha).")
        // Payments on (the switch day): the ordinary texts.
        XCTAssertTrue(byHand.statusText(plan: "free", freePeriod: running, timeZone: utc)
            .hasPrefix("Your free period runs until December 24. When it ends"))
    }

    func testA402SubscriptionRequired() {
        let message = "Loore doesn't reply on an account without a subscription. Your writing is saved."
        let error = map(402, #"{"error": "subscription_required", "message": "\#(message)"}"#)
        XCTAssertEqual(error, .subscriptionRequired(message: message))
        XCTAssertEqual(error.status, 402)
        XCTAssertEqual(error.serverMessage, message)
        XCTAssertEqual(error.errorDescription, message)
        XCTAssertEqual(map(402, #"{"error": "subscription_required"}"#),
                       .subscriptionRequired(message: APIError.defaultSubscriptionMessage))
        XCTAssertFalse(APIError.defaultSubscriptionMessage.lowercased().contains("subscribe"))
    }

    func testTheSpendCapFallbackFollowsPayments() {
        APIError.paymentsEnabled = false
        XCTAssertEqual(map(402, #"{"error": "monthly_spend_limit_reached"}"#),
                       .spendCap(message: APIError.defaultSpendCapMessage))
        XCTAssertTrue(APIError.spendCapFallbackMessage.contains("free alpha"))
        APIError.paymentsEnabled = true
        XCTAssertEqual(map(402, #"{"error": "monthly_spend_limit_reached"}"#),
                       .spendCap(message: APIError.paidSpendCapMessage))
        XCTAssertFalse(APIError.spendCapFallbackMessage.contains("free alpha"))
    }

    func testASavedEntryWithASkippedReply() throws {
        let answer = try decode(TextmodeStartResponse.self, #"""
        {"user_node_id": 7, "conversation_id": 6, "subscription_required": true,
         "subscription_message": "Your subscription has ended, so Loore doesn't reply. Your writing is saved."}
        """#)
        XCTAssertNil(answer.llmNodeId)
        XCTAssertEqual(answer.subscriptionNotice,
                       "Your subscription has ended, so Loore doesn't reply. Your writing is saved.")
        let plain = try decode(TextmodeStartResponse.self, #"{"user_node_id": 7, "llm_node_id": 8}"#)
        XCTAssertNil(plain.subscriptionNotice)
        let saved = try decode(SaveAsNodeResponse.self, #"{"id": 3, "subscription_required": true}"#)
        XCTAssertEqual(saved.subscriptionNotice, APIError.defaultSubscriptionMessage)
    }

    @MainActor
    func testTheAppStateFollowsTheUser() throws {
        let app = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(),
                           defaults: UserDefaults(suiteName: "loore-tests-\(UUID().uuidString)")!)
        let paused = try decode(CurrentUser.self, #"""
        {"id": 1, "plan": "free", "payments_enabled": true, "subscription": {"status": "none", "ai_replies": false}}
        """#)
        app.replaceUser(paused)
        XCTAssertTrue(app.subscriptionRequired)
        XCTAssertTrue(APIError.paymentsEnabled)
        app.handle(.subscriptionRequired(message: "Why."))
        XCTAssertEqual(app.subscriptionBannerMessage, "Why.")
        let alpha = try decode(CurrentUser.self, #"{"id": 1, "plan": "alpha"}"#)
        app.replaceUser(alpha)
        XCTAssertFalse(app.subscriptionRequired)
        XCTAssertFalse(APIError.paymentsEnabled)
    }

    /// Peter, 2026-11-12: "people shouldn't be let in until they have a
    /// subscription". Only accounts in state "none" get NoSubscriptionView.
    func testWhoIsNotLetIn() throws {
        func user(_ subscription: String, payments: Bool = true, approved: Bool = true) throws -> CurrentUser {
            try decode(CurrentUser.self, #"""
            {"id": 1, "plan": "free", "approved": \#(approved), "payments_enabled": \#(payments),
             "subscription": \#(subscription)}
            """#)
        }
        XCTAssertTrue(try user(#"{"state": "none", "status": "none", "ai_replies": false}"#).notLetIn)
        // The first payment failed: never paid, so not let in either.
        XCTAssertTrue(try user(#"{"state": "none", "status": "past_due", "ai_replies": false}"#).notLetIn)
        XCTAssertFalse(try user(#"{"state": "active", "status": "trialing"}"#).notLetIn)
        XCTAssertFalse(try user(#"{"state": "lapsed", "status": "ended", "ai_replies": false}"#).notLetIn)
        XCTAssertFalse(try user(#"{"state": "set_by_hand", "status": "none", "plan_set_by_hand": true}"#).notLetIn)
        XCTAssertFalse(try user(#"{"state": "none", "status": "none"}"#, payments: false).notLetIn)
        XCTAssertFalse(try user(#"{"state": "none", "status": "none"}"#, approved: false).notLetIn)
        // An older server sends no state: nobody is stopped.
        XCTAssertFalse(try user(#"{"status": "none", "ai_replies": false}"#).notLetIn)
        XCTAssertFalse(try decode(CurrentUser.self, #"{"id": 1, "plan": "free", "approved": true}"#).notLetIn)
    }

    /// Peter, 2026-11-13: a recording in progress when the account stops being
    /// let in is kept. The server takes its chunks and finalize; the app stays on
    /// the screen it is made on until it is done, then shows NoSubscriptionView.
    @MainActor
    func testARecordingInProgressKeepsItsScreenUntilItIsDone() throws {
        let notLetIn = try decode(CurrentUser.self, #"""
        {"id": 1, "plan": "free", "approved": true, "payments_enabled": true,
         "subscription": {"state": "none", "status": "past_due", "ai_replies": false}}
        """#)
        let lapsed = try decode(CurrentUser.self, #"""
        {"id": 1, "plan": "free", "approved": true, "payments_enabled": true,
         "subscription": {"state": "lapsed", "status": "ended", "ai_replies": false}}
        """#)
        XCTAssertTrue(RootView.showsNoSubscription(user: notLetIn, recordingInProgress: false))
        XCTAssertFalse(RootView.showsNoSubscription(user: notLetIn, recordingInProgress: true))
        XCTAssertFalse(RootView.showsNoSubscription(user: lapsed, recordingInProgress: false))
        XCTAssertFalse(RootView.showsNoSubscription(user: nil, recordingInProgress: false))

        // An upload counts from its accepted init to its finalize.
        let center = AudioCenter()
        XCTAssertFalse(center.recordingInProgress)
        center.beginUpload()
        XCTAssertTrue(center.recordingInProgress)
        center.endUpload()
        XCTAssertFalse(center.recordingInProgress)
        center.endUpload()
        XCTAssertFalse(center.recordingInProgress, "never below zero")

        // A dictation counts only while it records or finalizes; one whose form
        // closed (its controller gone) holds nothing.
        let app = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(),
                           defaults: UserDefaults(suiteName: "loore-tests-\(UUID().uuidString)")!)
        var dictation: DictationController? = DictationController(app: app)
        center.dictation(dictation!, inProgress: true)
        XCTAssertFalse(center.recordingInProgress, "idle: not recording")
        dictation = nil
        XCTAssertFalse(center.recordingInProgress)
    }

    func testTheScreenWithoutASubscriptionOffersNothingToBuy() {
        let texts = [NoSubscriptionView.message, NoSubscriptionView.downloadLabel, AppState.paymentFailedMessage,
                     SubscriptionState(level: "standard", status: "past_due").statusText(plan: "free")]
        for text in texts {
            let lower = text.lowercased()
            for word in ["subscribe", "buy", "price", "$", "usd", "http", "loore.org", "web", "stripe",
                         "manage", "settings", "card"] {
                XCTAssertFalse(lower.contains(word), "\(text) mentions \(word)")
            }
        }
    }

    @MainActor
    func testAFailedPaymentIsSaidOnLoad() throws {
        let app = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(),
                           defaults: UserDefaults(suiteName: "loore-tests-\(UUID().uuidString)")!)
        let failed = try decode(CurrentUser.self, #"""
        {"id": 1, "plan": "free", "approved": true, "payments_enabled": true,
         "subscription": {"state": "lapsed", "status": "past_due", "level": "standard", "ai_replies": false}}
        """#)
        XCTAssertFalse(failed.notLetIn)
        app.replaceUser(failed)
        XCTAssertEqual(app.subscriptionBannerMessage, AppState.paymentFailedMessage)
        XCTAssertTrue(app.subscriptionRequired)
        // Payments off: no banner.
        let off = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(),
                           defaults: UserDefaults(suiteName: "loore-tests-\(UUID().uuidString)")!)
        off.replaceUser(try decode(CurrentUser.self, #"{"id": 1, "plan": "free", "approved": true}"#))
        XCTAssertNil(off.subscriptionBannerMessage)
    }
}
