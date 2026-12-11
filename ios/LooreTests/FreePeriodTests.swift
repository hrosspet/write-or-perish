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

    // MARK: An uninvited person (Peter, 2026-12-11)

    static let question = "What brought you here, at this point in your life? Take a moment to look back "
        + "at the choices you made, and at the lucky and unlucky events without which you would not be here now."
    static func uninvited(audio: String = "null") -> String {
        #"""
        {"state": "not_started", "days": 14, "started_at": null, "ends_at": null, "ending_soon": false,
         "price": {"cents": 3000, "currency": "usd"}, "source": "signup",
         "question": {"text": "\#(question)", "audio": \#(audio), "node_id": null},
         "paths": {"letter": null, "start": "/first-reflection", "reflection": null}}
        """#
    }

    func testAnUninvitedPersonsPeriodCarriesTheQuestion() throws {
        let user = try decode(CurrentUser.self, Self.userJSON(freePeriod: Self.uninvited()))
        let period = try XCTUnwrap(user.freePeriod)
        XCTAssertTrue(period.uninvited)
        XCTAssertTrue(user.freePeriodNotStarted)
        XCTAssertEqual(period.question?.text, Self.question)
        XCTAssertEqual(period.question?.hasAudio, false)
        XCTAssertTrue(RootView.showsFreePeriodStart(user: user))
        let withAudio = try decode(CurrentUser.self, Self.userJSON(
            freePeriod: Self.uninvited(audio: #""/api/free-period/question.mp3?v=abc""#)))
        XCTAssertEqual(withAudio.freePeriod?.question?.hasAudio, true)
        // An invited person's period has no source from older servers, and no question.
        let invited = try decode(CurrentUser.self, Self.userJSON(freePeriod: Self.notStarted))
        XCTAssertFalse(invited.freePeriod?.uninvited ?? true)
        XCTAssertNil(invited.freePeriod?.question)
        // An odd question never fails the user.
        let odd = try decode(CurrentUser.self, Self.userJSON(
            freePeriod: #"{"state": "not_started", "days": 14, "source": "signup", "question": 7}"#))
        XCTAssertTrue(odd.freePeriod?.uninvited ?? false)
        XCTAssertNil(odd.freePeriod?.question)
    }

    func testTheScreenAndTheWelcomeCardAskTheQuestion() throws {
        let user = try decode(CurrentUser.self, Self.userJSON(freePeriod: Self.uninvited()))
        XCTAssertEqual(FreePeriodView.screenMessage(uninvited: true, question: user.freePeriod?.question),
                       Self.question)
        XCTAssertEqual(FreePeriodView.screenMessage(uninvited: true, question: nil),
                       FreePeriodText.screenMessageUninvited)
        XCTAssertEqual(FreePeriodView.screenMessage(uninvited: false, question: nil),
                       FreePeriodText.screenMessage)
        XCTAssertEqual(WelcomeView.firstEntryPrompt(user.freePeriod), Self.question)
        XCTAssertEqual(WelcomeView.firstEntryPrompt(nil), WelcomeView.welcomeQuestion)
        XCTAssertEqual(WelcomeView.firstEntryPrompt(FreePeriodState(state: "running", source: "cohort")),
                       WelcomeView.welcomeQuestion)
    }

    func testAnAccountSetToNoAIGetsTheDialogWithItsReason() throws {
        let json = #"""
        {"state": "not_started", "days": 14, "source": "signup", "ai_off": true,
         "question": {"text": "\#(Self.question)", "audio": null, "node_id": null},
         "paths": {"letter": null, "start": null, "reflection": null}}
        """#
        let user = try decode(CurrentUser.self, Self.userJSON(freePeriod: json))
        let period = try XCTUnwrap(user.freePeriod)
        XCTAssertTrue(period.aiOff)
        XCTAssertTrue(RootView.showsFreePeriodStart(user: user))
        XCTAssertEqual(FreePeriodView.screenMessage(uninvited: true, question: period.question, aiOff: true),
                       FreePeriodText.screenMessageAiOff)
        XCTAssertEqual(FreePeriodText.introLead(uninvited: true, aiOff: true), FreePeriodText.introLeadAiOff)
        XCTAssertTrue(FreePeriodText.introLeadAiOff.contains("No AI"))
        // Absent from older servers: false.
        let older = try decode(CurrentUser.self, Self.userJSON(freePeriod: Self.uninvited()))
        XCTAssertFalse(older.freePeriod?.aiOff ?? true)
    }

    func testAnUninvitedPersonsWordsNameNoLetter() {
        for text in [FreePeriodText.introLead(uninvited: true), FreePeriodText.notNowNote(uninvited: true),
                     FreePeriodText.screenMessageUninvited, FreePeriodText.screenBodyUninvited(days: 14)] {
            XCTAssertFalse(text.lowercased().contains("letter"), text)
        }
        XCTAssertEqual(FreePeriodText.introLead(uninvited: false), FreePeriodText.introLead)
        XCTAssertEqual(FreePeriodText.notNowNote(uninvited: false), FreePeriodText.notNowNote)
    }

    func testTheEndDateIsTheLocalDayPlusTheDays() throws {
        let prague = try XCTUnwrap(TimeZone(identifier: "Europe/Prague"))
        // 23:30 UTC on 10 December is already the 11th in Prague.
        let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-10T23:30:00Z"))
        XCTAssertEqual(FreePeriodText.endText(days: 14, from: now, timeZone: prague), "Ends 25 December")
        let utc = try XCTUnwrap(TimeZone(identifier: "UTC"))
        XCTAssertEqual(FreePeriodText.endText(days: 14, from: now, timeZone: utc), "Ends 24 December")
        XCTAssertEqual(FreePeriodText.endText(days: 30, from: now, timeZone: utc), "Ends 9 January")
    }
}
