import XCTest
@testable import Loore

/// First letters (#849; Peter, 2026-12-10): an invited person's free period
/// starts when they start it, in a dialog. The iPhone app has neither the
/// letter nor the first reflection, so an account that has not started its
/// period gets the dialog on opening, and a plain screen after "Not now".
/// The app names no price (the App Store rule of `NoSubscriptionView`).
@MainActor
final class FreePeriodTests: StubbedAppTestCase {
    static func userJSON(freePeriod: String?, approved: Bool = true) -> String {
        let field = freePeriod.map { #", "free_period": \#($0)"# } ?? ""
        return #"""
        {"id": 5, "username": "mara", "plan": "free", "approved": \#(approved), "terms_up_to_date": true,
         "payments_enabled": true, "subscription": {"state": "none", "status": "none", "ai_replies": false}\#(field)}
        """#
    }

    static let notStarted = #"""
    {"state": "not_started", "days": 14, "started_at": null, "ends_at": null, "ending_soon": false,
     "price": {"cents": 3000, "currency": "usd"}}
    """#
    static let running = #"""
    {"state": "running", "days": 14, "started_at": "2026-12-10T10:00:00Z",
     "ends_at": "2026-12-24T10:00:00Z", "ending_soon": false, "price": null}
    """#

    func testTheFreePeriodIsDecodedLeniently() throws {
        let absent = try decode(CurrentUser.self, Self.userJSON(freePeriod: nil))
        XCTAssertNil(absent.freePeriod)
        XCTAssertFalse(absent.freePeriodNotStarted)
        let null = try decode(CurrentUser.self, Self.userJSON(freePeriod: "null"))
        XCTAssertNil(null.freePeriod)
        let waiting = try decode(CurrentUser.self, Self.userJSON(freePeriod: Self.notStarted))
        XCTAssertEqual(waiting.freePeriod, FreePeriodState(state: "not_started", days: 14))
        XCTAssertTrue(waiting.freePeriodNotStarted)
        let running = try decode(CurrentUser.self, Self.userJSON(freePeriod: Self.running))
        XCTAssertEqual(running.freePeriod?.state, "running")
        XCTAssertNotNil(running.freePeriod?.endsAt)
        XCTAssertFalse(running.freePeriodNotStarted)
        // An odd field never fails the user.
        let odd = try decode(CurrentUser.self, Self.userJSON(freePeriod: #"{"state": 3, "days": "21"}"#))
        XCTAssertEqual(odd.freePeriod?.days, 21)
        XCTAssertFalse(odd.freePeriodNotStarted)
    }

    func testOnlyAnAccountThatHasNotStartedGetsTheDialog() throws {
        func shows(_ freePeriod: String?, approved: Bool = true) throws -> Bool {
            RootView.showsFreePeriodStart(user: try decode(
                CurrentUser.self, Self.userJSON(freePeriod: freePeriod, approved: approved)))
        }
        XCTAssertTrue(try shows(Self.notStarted))
        XCTAssertFalse(try shows(Self.running))
        XCTAssertFalse(try shows(#"{"state": "ended", "days": 14}"#))
        XCTAssertFalse(try shows("null"))
        XCTAssertFalse(try shows(nil))
        XCTAssertFalse(try shows(Self.notStarted, approved: false))
        XCTAssertFalse(RootView.showsFreePeriodStart(user: nil))
        // Such an account is in the subscription state "none" too: the free
        // period's screen comes first (RootView checks it before).
        let waiting = try decode(CurrentUser.self, Self.userJSON(freePeriod: Self.notStarted))
        XCTAssertTrue(waiting.notLetIn)
    }

    func testThe402IsMappedAndRaisesItsEvent() async {
        let body = #"{"error": "free_period_not_started", "message": "Start your free period to open the rest of Loore.", "reason": "first_reflection_limit"}"#
        let error = APIError.from(status: 402, contentType: "application/json", data: Data(body.utf8))
        XCTAssertTrue(error.isFreePeriodNotStarted)
        XCTAssertFalse(error.isNoSubscription)
        XCTAssertEqual(error.serverMessage, "Start your free period to open the rest of Loore.")
        XCTAssertEqual(error.reason, "first_reflection_limit")

        final class Box: @unchecked Sendable { var events: [APIEvent] = [] }
        let box = Box()
        let client = makeStubbedClient()
        client.setEventHandler { box.events.append($0) }
        StubURLProtocol.install { _ in .json(402, body) }
        do {
            let _: EmptyResponse = try await client.get("/api/log")
            XCTFail("expected the refusal")
        } catch {}
        XCTAssertEqual(box.events, [.freePeriodNotStarted])
    }

    func testTheEventReadsTheUserAgain() async throws {
        StubURLProtocol.install { _ in
            .json(200, #"{"user": \#(Self.userJSON(freePeriod: Self.notStarted))}"#)
        }
        app.handle(.freePeriodNotStarted)
        for _ in 0..<50 where app.user?.username != "mara" {
            try await Task.sleep(for: .milliseconds(20))
        }
        XCTAssertTrue(RootView.showsFreePeriodStart(user: app.user))
    }

    func testStartPostsJSONAndOpensTheApp() async throws {
        StubURLProtocol.install { request in
            switch (request.httpMethod, request.url?.path(percentEncoded: true)) {
            case ("POST", "/api/free-period/start"):
                return .json(200, #"{"free_period": \#(Self.running), "started": true}"#)
            default:
                return .json(200, #"{"user": \#(Self.userJSON(freePeriod: Self.running))}"#)
            }
        }
        try await app.startFreePeriod()
        XCTAssertEqual(calls.first, "POST /api/free-period/start")
        let post = try XCTUnwrap(StubURLProtocol.requests.first)
        XCTAssertEqual(post.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertEqual(body(of: "POST /api/free-period/start")?.isEmpty, true)
        XCTAssertTrue(calls.contains("GET /api/dashboard/"))
        XCTAssertFalse(RootView.showsFreePeriodStart(user: app.user))
        XCTAssertEqual(app.user?.freePeriod?.state, "running")
    }

    func testAStartWithNoPeriodToStartReadsTheUserAgain() async throws {
        StubURLProtocol.install { request in
            if request.httpMethod == "POST" {
                return .json(409, #"{"error": "This account has no free period to start.", "code": "free_period_none"}"#)
            }
            return .json(200, #"{"user": \#(Self.userJSON(freePeriod: "null"))}"#)
        }
        try await app.startFreePeriod()
        XCTAssertTrue(calls.contains("GET /api/dashboard/"))
        XCTAssertFalse(RootView.showsFreePeriodStart(user: app.user))
    }

    func testAFailedStartThrows() async {
        StubURLProtocol.install { _ in .json(500, #"{"error": "boom"}"#) }
        do {
            try await app.startFreePeriod()
            XCTFail("expected a failure")
        } catch {}
        XCTAssertEqual(calls, ["POST /api/free-period/start"])
    }

    func testTheDialogsWordsNameTheDaysAndNoPrice() {
        XCTAssertEqual(FreePeriodText.title(days: 14), "Start your 14 free days")
        XCTAssertEqual(FreePeriodText.startLabel(days: 21), "Start the 21 days")
        XCTAssertEqual(FreePeriodText.introStrong(days: 14), "14 days of everything, with no card.")
        // The web's DIALOG_INTRO: after the end the reflection is open for reading only.
        XCTAssertEqual(FreePeriodText.introLead, "You can read your letter and your first reflection either way. "
                       + "The rest of Loore opens when you start your free period: ")
        for text in FreePeriodText.all(days: 14) {
            let lower = text.lowercased()
            for word in ["$", "usd", "http", "loore.org", "stripe", "subscribe", "buy", "settings", "web"] {
                XCTAssertFalse(lower.contains(word), "\(text) mentions \(word)")
            }
            // "card" only as the design says it: no card is asked for.
            if lower.contains("card") {
                XCTAssertTrue(lower.contains("with no card"), text)
            }
        }
    }

    func testTheEndDateIsTheLocalDayPlusTheDays() throws {
        let prague = try XCTUnwrap(TimeZone(identifier: "Europe/Prague"))
        // 23:30 UTC on 10 December is already the 11th in Prague.
        let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-10T23:30:00Z"))
        XCTAssertEqual(FreePeriodText.endText(days: 14, from: now, timeZone: prague), "Ends December 25")
        let utc = try XCTUnwrap(TimeZone(identifier: "UTC"))
        XCTAssertEqual(FreePeriodText.endText(days: 14, from: now, timeZone: utc), "Ends December 24")
        XCTAssertEqual(FreePeriodText.endText(days: 30, from: now, timeZone: utc), "Ends January 9")
    }

    // MARK: The plain screen (the Beta walk of 2026-12-12)

    /// The server's answers before the start: the user carries the letter's
    /// path (`paths.letter`, the account's own live invitation only);
    /// `GET /api/free-period` says whether the reflection reached its limit.
    static let notStartedWithLetter = #"""
    {"state": "not_started", "days": 14, "started_at": null, "ends_at": null, "ending_soon": false,
     "price": null, "paths": {"letter": "/invitation/PDMiVFbeSD_nfX7W1DdL8LZRtmlm9-75", "reflection": "/node/13"}}
    """#

    static func freePeriodAnswer(limitReached: Bool) -> String {
        #"""
        {"free_period": \#(notStartedWithLetter),
         "reflection": {"letter_path": "/invitation/PDMiVFbeSD_nfX7W1DdL8LZRtmlm9-75",
           "open": {"text": "/node/13", "voice": "/voice?resume=13&parent=13"}, "root_id": 1, "started": true,
           "usage": {"turns": 5, "turn_limit": 5, "turns_left": 0, "audio_minutes": 0.0,
                     "audio_minute_limit": 120, "limit_reached": \#(limitReached)}}}
        """#
    }

    /// It said "Your first reflection continues at the link in your letter."
    /// with no link: "Open your letter" opens the person's own letter.
    func testTheScreenOpensThePersonsOwnLetter() throws {
        let user = try decode(CurrentUser.self, Self.userJSON(freePeriod: Self.notStartedWithLetter))
        XCTAssertEqual(user.freePeriod?.letterPath, "/invitation/PDMiVFbeSD_nfX7W1DdL8LZRtmlm9-75")
        app.useForTesting(api: app.api, user: user)
        let screen = FreePeriodScreenModel(app: app)
        XCTAssertEqual(screen.letterURL, app.environment.frontendURL(path: "/invitation/PDMiVFbeSD_nfX7W1DdL8LZRtmlm9-75"))
        XCTAssertEqual(FreePeriodScreenModel.letterURL(path: "/invitation/abc", environment: .production)?.absoluteString,
                       "https://loore.org/invitation/abc")
        XCTAssertEqual(FreePeriodText.openLetterLabel, "Open your letter")
        // Only a letter's path on Loore's own site opens.
        for odd in [nil, "", "/invitation/", "/node/13", "https://example.com/invitation/abc", "//example.com/invitation/a",
                    "/invitation//example.com", "/invitation/a\\b"] {
            XCTAssertNil(FreePeriodScreenModel.letterURL(path: odd, environment: .production), odd ?? "nil")
        }
        // Without paths (an older server): no button until the server's answer gives one.
        let without = try decode(CurrentUser.self, Self.userJSON(freePeriod: Self.notStarted))
        app.useForTesting(api: app.api, user: without)
        XCTAssertNil(FreePeriodScreenModel(app: app).letterURL)
    }

    /// After the reflection reached its limit it still said "continues": the
    /// server's `limit_reached` gives the web's words for a complete reflection.
    func testTheScreenSaysWhenTheReflectionIsComplete() async throws {
        let user = try decode(CurrentUser.self, Self.userJSON(freePeriod: Self.notStarted))
        app.useForTesting(api: app.api, user: user)
        StubURLProtocol.install { _ in .json(200, Self.freePeriodAnswer(limitReached: false)) }
        let screen = FreePeriodScreenModel(app: app)
        XCTAssertEqual(screen.title, "Your first reflection continues at the link in your letter.")
        await screen.load()
        XCTAssertEqual(calls, ["GET /api/free-period"])
        XCTAssertFalse(screen.reflectionComplete)
        XCTAssertEqual(screen.title, "Your first reflection continues at the link in your letter.")
        XCTAssertEqual(screen.letterURL, app.environment.frontendURL(path: "/invitation/PDMiVFbeSD_nfX7W1DdL8LZRtmlm9-75"),
                       "the server's answer gives the letter when the user did not")

        StubURLProtocol.install { _ in .json(200, Self.freePeriodAnswer(limitReached: true)) }
        await screen.load()
        XCTAssertTrue(screen.reflectionComplete)
        XCTAssertEqual(screen.title, "Your first reflection is complete for now.")
        XCTAssertEqual(screen.body, "The rest of it, and of Loore, opens when you start your free period: 14 days of "
                       + "everything, with no card.")
        XCTAssertEqual(screen.note, "\"Not now\" keeps you here. Loore asks again the next time you open the app.")
        for text in [screen.title, screen.body, screen.note] {
            XCTAssertFalse(text.contains("continues"), text)
        }

        // A failed read keeps what was shown.
        StubURLProtocol.install { _ in .json(500, #"{"error": "boom"}"#) }
        await screen.load()
        XCTAssertTrue(screen.reflectionComplete)
    }

    // MARK: The end (the Beta walk of 2026-12-12: the app never said it)

    static let endingSoon = #"""
    {"state": "running", "days": 14, "started_at": "2026-12-10T10:00:00Z",
     "ends_at": "2026-12-24T10:00:00Z", "ending_soon": true, "price": {"cents": 3000, "currency": "usd"}}
    """#

    /// The web's FreePeriodNotice: from three days before the end, on every
    /// page but a conversation, until dismissed for that end date.
    func testTheNoticeShowsInTheLastDaysOfThePeriod() throws {
        let utc = try XCTUnwrap(TimeZone(identifier: "UTC"))
        let user = try decode(CurrentUser.self, Self.userJSON(freePeriod: Self.endingSoon))
        let fp = try XCTUnwrap(user.freePeriod)
        XCTAssertTrue(fp.endingSoon)
        func text(_ fp: FreePeriodState?, dismissed: String? = nil, top: AppRoute? = nil) -> String? {
            FreePeriodNotice.text(fp, dismissedFor: dismissed, route: top, timeZone: utc)
        }
        XCTAssertEqual(text(fp), "Your free period ends on December 24.")
        XCTAssertEqual(text(fp, top: .log), "Your free period ends on December 24.")
        XCTAssertEqual(text(fp, top: .account(anchor: nil)), "Your free period ends on December 24.")
        XCTAssertEqual(text(fp, top: .textMode(glean: false)), "Your free period ends on December 24.",
                       "the web's /textmode is not a conversation page")
        XCTAssertNil(text(fp, top: .thread(id: 4, awaitLLM: nil)), "never over a thread")
        XCTAssertNil(text(fp, top: .voice(parentId: nil, resumeLLMId: nil)), "never over Voice")
        // Dismissed for this end date; a later end shows again.
        let token = try XCTUnwrap(FreePeriodNotice.dismissToken(fp))
        XCTAssertNil(text(fp, dismissed: token))
        var later = fp
        later.endsAt = fp.endsAt?.addingTimeInterval(86_400)
        XCTAssertNotNil(text(later, dismissed: token))
        // Only while it runs with a few days left.
        var early = fp
        early.endingSoon = false
        XCTAssertNil(text(early))
        XCTAssertNil(text(FreePeriodState(state: "ended", days: 14, endsAt: fp.endsAt, endingSoon: true)))
        XCTAssertNil(text(FreePeriodState(state: "not_started", days: 14)))
        XCTAssertNil(text(nil))
        XCTAssertEqual(text(FreePeriodState(state: "running", days: 14, endingSoon: true)), "Your free period ends soon.")
        XCTAssertEqual(FreePeriodText.noticeLink, "Subscription")
        XCTAssertEqual(DefaultsKey.freePeriodNoticeDismissed, "loore:free-period-notice-dismissed")
    }

    /// After the end, the not-let-in screen says the free days have ended (the
    /// web's subscribe page), and still offers nothing to buy.
    func testAfterTheEndTheScreenSaysTheFreeDaysHaveEnded() throws {
        let ended = try decode(CurrentUser.self, Self.userJSON(freePeriod: #"""
        {"state": "ended", "days": 14, "started_at": "2026-12-10T10:00:00Z", "ends_at": "2026-12-24T10:00:00Z",
         "ending_soon": false, "price": {"cents": 3000, "currency": "usd"}}
        """#))
        XCTAssertTrue(RootView.showsNoSubscription(user: ended, recordingInProgress: false))
        let texts = NoSubscriptionView.texts(user: ended)
        XCTAssertEqual(texts.title, "Your free days have ended")
        XCTAssertEqual(texts.line, "Loore opens again as soon as a subscription starts. What you wrote is kept, and "
                       + "you can download it below.")
        let never = try decode(CurrentUser.self, Self.userJSON(freePeriod: nil))
        XCTAssertEqual(NoSubscriptionView.texts(user: never).title, "Your account has no active subscription yet.")
        XCTAssertNil(NoSubscriptionView.texts(user: never).line)
        for text in [texts.title, texts.line ?? "", FreePeriodText.endingNotice(endsAt: nil), FreePeriodText.noticeLink] {
            let lower = text.lowercased()
            for word in ["$", "30", "usd", "price", "http", "loore.org", "stripe", "checkout", "buy", "web"] {
                XCTAssertFalse(lower.contains(word), "\(text) mentions \(word)")
            }
        }
    }

    /// After the end the dialog's promise holds ("You can read your letter and
    /// your first reflection either way"): the ended screen says where they
    /// stay readable, with no link (the web's letter shows Subscribe then), only
    /// when the person has a letter.
    func testAfterTheEndTheScreenOpensTheLetter() async throws {
        let ended = try decode(CurrentUser.self, Self.userJSON(freePeriod: #"""
        {"state": "ended", "days": 14, "started_at": "2026-12-10T10:00:00Z", "ends_at": "2026-12-24T10:00:00Z",
         "ending_soon": false, "price": null}
        """#))
        XCTAssertTrue(NoSubscriptionView.showsLetter(user: ended))
        XCTAssertFalse(NoSubscriptionView.showsLetter(user: try decode(CurrentUser.self, Self.userJSON(freePeriod: nil))))
        XCTAssertFalse(NoSubscriptionView.showsLetter(user: try decode(CurrentUser.self, Self.userJSON(freePeriod: Self.running))))
        XCTAssertEqual(FreePeriodText.letterStaysReadable,
                       "Your letter and your first reflection stay readable on the web, at the link you were sent.")
        for word in ["http", "loore.org", "subscribe", "subscription", "buy", "price"] {
            XCTAssertFalse(FreePeriodText.letterStaysReadable.lowercased().contains(word), word)
        }
        // After the end the user carries no paths: the letter comes from the server's answer.
        app.useForTesting(api: app.api, user: ended)
        let screen = FreePeriodScreenModel(app: app)
        XCTAssertNil(screen.letterURL, "no letter known: no sentence")
        StubURLProtocol.install { _ in .json(200, Self.freePeriodAnswer(limitReached: false)) }
        await screen.load()
        XCTAssertEqual(calls, ["GET /api/free-period"])
        XCTAssertEqual(screen.letterURL, app.environment.frontendURL(path: "/invitation/PDMiVFbeSD_nfX7W1DdL8LZRtmlm9-75"))
        // A server that sends no letter (not the account's own invitation): none.
        let other = FreePeriodScreenModel(app: app)
        StubURLProtocol.install { _ in .json(200, #"{"free_period": null, "reflection": null}"#) }
        await other.load()
        XCTAssertNil(other.letterURL)
    }
}
