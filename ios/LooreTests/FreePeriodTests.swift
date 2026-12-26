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
        client.setEventHandler { event, _ in box.events.append(event) }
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

    // MARK: An uninvited person (Peter, 2026-12-11)

    static let lead = "What brought you here, at this point in your life?"
    static let question = lead + " Take a moment to look back at the choices you made, and at the lucky and "
        + "unlucky events without which you would not be here now."
    static let audio = #""/api/free-period/question.mp3?v=abc""#
    static func uninvited(state: String = "not_started", pending: Bool = false, audio: String = "null",
                          nodeId: String = "null", lead: Bool = true) -> String {
        #"""
        {"state": "\#(state)", "days": 14, "started_at": null, "ends_at": null, "ending_soon": false,
         "price": {"cents": 3000, "currency": "usd"}, "source": "signup",
         "question": {"text": "\#(question)", "lead": \#(lead ? #""\#(Self.lead)""# : "null"),
                      "audio": \#(audio), "node_id": \#(nodeId), "pending": \#(pending)},
         "paths": {"letter": null, "start": null, "reflection": null}}
        """#
    }

    /// The account's who-am-I as the server answers it: the terms not yet
    /// accepted, so no free period offered yet.
    /// `running`: inside the period the server counts the account as let in
    /// (`subscription.state` "set_by_hand", as for any free period).
    static func newAccountJSON(terms: Bool, freePeriod: String?, running: Bool = false,
                               wrote: Bool = false, more: String = "") -> String {
        let field = freePeriod.map { #", "free_period": \#($0)"# } ?? ""
        let state = running ? "set_by_hand" : "none"
        return #"""
        {"id": 5, "username": "sam", "plan": "free", "approved": true, "terms_up_to_date": \#(terms),
         "voice_mode_enabled": true, "payments_enabled": true, "has_own_entries": \#(wrote),
         "subscription": {"state": "\#(state)", "status": "none", "ai_replies": \#(running)}\#(field)\#(more)}
        """#
    }

    func testANewAccountGetsTheDialogRightAfterTheTerms() async throws {
        // The first who-am-I: terms not accepted, nothing offered yet (the
        // server offers the period once they are): the no-subscription screen
        // under the terms.
        StubURLProtocol.install { request in
            let path = request.url?.path(percentEncoded: true) ?? ""
            if path == "/api/terms/accept" { return .json(200, #"{"message": "ok"}"#) }
            let accepted = StubURLProtocol.requests.contains { $0.url?.path == "/api/terms/accept" }
            let user = accepted
                ? Self.newAccountJSON(terms: true, freePeriod: Self.uninvited())
                : Self.newAccountJSON(terms: false, freePeriod: nil)
            return .json(200, #"{"user": \#(user)}"#)
        }
        await app.loadUser()
        XCTAssertTrue(app.needsTerms)
        XCTAssertTrue(RootView.showsNoSubscription(user: app.user, recordingInProgress: false))
        XCTAssertFalse(RootView.showsFreePeriodStart(user: app.user))
        try await app.acceptTerms()
        // Read again after the terms: the dialog, not the no-subscription screen.
        XCTAssertEqual(calls.filter { $0 == "GET /api/dashboard/" }.count, 2)
        XCTAssertFalse(app.needsTerms)
        XCTAssertTrue(RootView.showsFreePeriodStart(user: app.user))
        XCTAssertTrue(app.user?.freePeriod?.uninvited == true)
    }

    /// An uninvited person inside their period, as the server answers it.
    private func started(pending: Bool = true, nodeId: String = "null", audio: String = FreePeriodTests.audio,
                         wrote: Bool = false, more: String = "") throws -> CurrentUser {
        try decode(CurrentUser.self, Self.newAccountJSON(
            terms: true, freePeriod: Self.uninvited(state: "running", pending: pending, audio: audio, nodeId: nodeId),
            running: true, wrote: wrote, more: more))
    }

    /// Peter, 2026-12-22: "Normal Loore home page should be displayed, with
    /// this text inside the reflection. Possibly the first part of it also
    /// displayed directly as text on the homepage?"
    func testAfterTheStartTheUsualHomeAsksTheQuestionsFirstSentence() throws {
        let user = try started()
        XCTAssertFalse(RootView.showsFreePeriodStart(user: user))
        XCTAssertFalse(RootView.showsNoSubscription(user: user, recordingInProgress: false))
        XCTAssertFalse(user.stepBeforeHome)
        XCTAssertEqual(user.homeQuestion, Self.lead)
        XCTAssertTrue(user.firstQuestionWaits)
        // The welcome card asks the same sentence.
        XCTAssertEqual(WelcomeView.firstEntryPrompt(user.freePeriod), Self.lead)
        XCTAssertEqual(WelcomeView.firstEntryPrompt(nil), WelcomeView.welcomeQuestion)
        XCTAssertEqual(WelcomeView.firstEntryPrompt(FreePeriodState(state: "running", source: "cohort")),
                       WelcomeView.welcomeQuestion)
        // A server without the first sentence: the whole question.
        let older = try decode(CurrentUser.self, Self.newAccountJSON(
            terms: true, freePeriod: Self.uninvited(state: "running", pending: true, lead: false), running: true))
        XCTAssertEqual(older.homeQuestion, Self.question)
    }

    func testTheQuestionWaitsUntilThePersonHasWrittenSomething() throws {
        // Its thread was opened and left unanswered: that one opens again.
        XCTAssertTrue(try started(pending: false, nodeId: "12").firstQuestionWaits)
        // Skipped in an older app, or no AI on the account: Home still asks it, its cards open as always.
        let skipped = try started(pending: false)
        XCTAssertFalse(skipped.firstQuestionWaits)
        XCTAssertEqual(skipped.homeQuestion, Self.lead)
        // Once they have written something, the everyday Home.
        for wrote in [try started(wrote: true), try started(pending: false, nodeId: "12", wrote: true)] {
            XCTAssertFalse(wrote.firstQuestionWaits)
            XCTAssertEqual(wrote.homeQuestion, "What's on your mind?")
        }
        // The thread was opened, then the account was set to No AI: the cards do what they always do.
        XCTAssertFalse(try started(pending: false, nodeId: "12", more: #", "default_ai_usage": "none""#).firstQuestionWaits)
        XCTAssertTrue(try started(pending: false, nodeId: "12", more: #", "default_ai_usage": "chat""#).firstQuestionWaits)
        // Not started, an invited person, or a server that does not say whether they have written.
        for json in [Self.newAccountJSON(terms: true, freePeriod: Self.uninvited(pending: true)),
                     Self.newAccountJSON(terms: true, freePeriod: Self.running, running: true),
                     Self.userJSON(freePeriod: Self.uninvited(state: "running", pending: true))] {
            XCTAssertFalse(try decode(CurrentUser.self, json).firstQuestionWaits)
        }
    }

    /// A.202: whether to fill the account from the person's public tweets, and
    /// the wait after a Yes, come before Home; what the wait left to say is on it.
    func testTheTweetsStepComesBeforeHomeAndHomeSaysWhatTheWaitLeft() throws {
        for before in [#", "prefill_offer": {"state": "ask", "kind": "tweets"}"#,
                       #", "prefill_offer": {"state": "checking"}"#,
                       #", "prefill_consent": "yes", "starting_point": {"status": "preparing", "kind": "tweets"}"#] {
            XCTAssertTrue(try started(more: before).stepBeforeHome, before)
            XCTAssertFalse(try started(pending: false, nodeId: "12", more: before).stepBeforeHome, before)
            // A later Yes on Account holds nobody up who has written something.
            XCTAssertFalse(try started(wrote: true, more: before).stepBeforeHome, before)
        }
        let over = #", "prefill_consent": "yes", "starting_point": {"status": "ready", "kind": "tweets", "profile_later": true}"#
        let home = try started(more: over)
        XCTAssertFalse(home.stepBeforeHome)
        XCTAssertEqual(HomeView.afterWait(home), PrefillText.profileLater)
        XCTAssertNil(HomeView.afterWait(try started(wrote: true, more: over)))
        XCTAssertNil(HomeView.afterWait(try started()))
    }

    /// Peter, 2026-12-22: "Only one click should be needed". The screen's
    /// button and the dialog's are the same press.
    func testTheButtonSaysStartingWhileThePressIsAnswered() {
        XCTAssertEqual(FreePeriodText.startButton(days: 14, starting: false), "Start the 14 days")
        XCTAssertEqual(FreePeriodText.startButton(days: 14, starting: true), "Starting…")
    }

    /// The empty-account notice does not open over the Home the person lands on
    /// right after the start; at the next visit it does.
    func testTheEmptyNoticeWaitsForTheVisitAfterTheStart() async throws {
        let before = try decode(CurrentUser.self, Self.newAccountJSON(terms: true, freePeriod: Self.uninvited()))
        app.useForTesting(api: makeStubbedClient(environment: .local), user: before)
        StubURLProtocol.install { request in
            request.url?.path == "/api/free-period/start"
                ? .json(200, #"{"free_period": \#(Self.uninvited(state: "running", pending: true)), "started": true}"#)
                : .json(200, #"{"user": \#(Self.newAccountJSON(terms: true, freePeriod: Self.uninvited(state: "running", pending: true), running: true, more: #", "empty_account_notice": true"#))}"#)
        }
        try await app.startFreePeriod()
        XCTAssertTrue(app.user?.emptyAccountNotice == true)
        let landing = await EmptyAccountNotice.decide(app, defaults: defaults)
        XCTAssertNil(landing, "not decided on this visit")
        let later = await EmptyAccountNotice.decide(app, defaults: defaults)
        XCTAssertEqual(later, true)
    }

    private func serveQuestion(voicePath: String = "/voice?resume=12&parent=12", audio: String = FreePeriodTests.audio) {
        let opened = Self.uninvited(state: "running", audio: audio, nodeId: "12")
        StubURLProtocol.install { request in
            guard request.httpMethod == "POST", request.url?.path == "/api/free-period/reflection" else {
                return .json(500, #"{"error": "unexpected"}"#)
            }
            return .json(201, #"""
            {"created": true, "reflection_node_id": 11, "question_node_id": 12, "mode": "voice",
             "open": {"text": "/node/12", "voice": "\#(voicePath)"}, "free_period": \#(opened)}
            """#)
        }
    }

    /// The requests Home made (the app's own timezone sync on a user without
    /// one is left out).
    private var questionCalls: [String] { calls.filter { !$0.hasSuffix("/api/dashboard/timezone") } }

    func testVoiceOnHomeOpensTheThreadAndPlaysTheQuestionAsAReply() async throws {
        app.useForTesting(api: makeStubbedClient(environment: .local), user: try started())
        serveQuestion()
        try await app.openFirstQuestion(byVoice: true)
        XCTAssertEqual(questionCalls, ["POST /api/free-period/reflection"])
        XCTAssertEqual(body(of: "POST /api/free-period/reflection")?["mode"] as? String, "voice")
        XCTAssertEqual(app.router.path(for: app.router.selectedTab).last,
                       .voice(parentId: 12, resumeLLMId: 12, opening: 1))
        // Its thread is known; until they write, Home opens that one again.
        XCTAssertEqual(app.user?.freePeriod?.question?.nodeId, 12)
        XCTAssertTrue(app.user?.firstQuestionWaits == true)
        XCTAssertFalse(app.user?.freePeriod?.questionPending ?? true)
        // Loore says the question, so Voice writes nothing of it; under a later message, the everyday words.
        let question = app.user?.freePeriod?.question
        XCTAssertNil(VoiceView.prompt(question: question, threadId: 12, spoken: true))
        XCTAssertEqual(VoiceView.prompt(question: question, threadId: 40, spoken: false), "What's on your mind?")
        XCTAssertEqual(VoiceView.prompt(question: nil, threadId: nil, spoken: false), "What's on your mind?")
    }

    func testWithoutItsAudioVoiceOpensAtTheRecordButtonUnderTheWrittenQuestion() async throws {
        app.useForTesting(api: makeStubbedClient(environment: .local), user: try started(audio: "null"))
        serveQuestion(voicePath: "/voice?parent=12", audio: "null")
        try await app.openFirstQuestion(byVoice: true)
        XCTAssertEqual(app.router.path(for: app.router.selectedTab).last,
                       .voice(parentId: 12, resumeLLMId: nil, opening: 1))
        XCTAssertEqual(VoiceView.prompt(question: app.user?.freePeriod?.question, threadId: 12, spoken: false),
                       Self.question)
    }

    func testTextOnHomeOpensTheThreadAtTheQuestion() async throws {
        app.useForTesting(api: makeStubbedClient(environment: .local), user: try started())
        serveQuestion()
        try await app.openFirstQuestion(byVoice: false)
        XCTAssertEqual(body(of: "POST /api/free-period/reflection")?["mode"] as? String, "text")
        XCTAssertEqual(app.router.path(for: app.router.selectedTab).last, .thread(id: 12, awaitLLM: nil))
    }

    func testARefusalIsSaidOnHome() async throws {
        app.useForTesting(api: makeStubbedClient(environment: .local), user: try started())
        StubURLProtocol.install { _ in
            .json(403, #"{"error": "Your account is set to No AI, so Loore can't hold this conversation.", "code": "ai_usage_none"}"#)
        }
        do {
            try await app.openFirstQuestion(byVoice: false)
            XCTFail("expected the refusal")
        } catch {
            XCTAssertEqual(FirstQuestionText.refusal(error),
                           "Your account is set to No AI, so Loore can't hold this conversation.")
        }
        XCTAssertTrue(app.router.path(for: app.router.selectedTab).isEmpty)
        XCTAssertEqual(FirstQuestionText.refusal(URLError(.timedOut)),
                       "Couldn't open your first reflection. Please try again.")
    }

    func testAnUninvitedPersonGetsTheDialogRightAway() throws {
        let user = try decode(CurrentUser.self, Self.userJSON(freePeriod: Self.uninvited()))
        let period = try XCTUnwrap(user.freePeriod)
        XCTAssertTrue(period.uninvited)
        XCTAssertTrue(user.freePeriodNotStarted)
        XCTAssertEqual(period.question?.text, Self.question)
        XCTAssertTrue(RootView.showsFreePeriodStart(user: user))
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

    func testAnUninvitedPersonsWordsNameNoLetterAndNoFirstReflection() {
        for text in [FreePeriodText.introLead(uninvited: true), FreePeriodText.notNowNote(uninvited: true),
                     FreePeriodText.screenMessage(uninvited: true),
                     FreePeriodText.screenBody(days: 14, uninvited: true)] {
            XCTAssertFalse(text.lowercased().contains("letter"), text)
            XCTAssertFalse(text.lowercased().contains("first reflection"), text)
            XCTAssertFalse(text.lowercased().contains("browser"), text)
        }
        XCTAssertEqual(FreePeriodText.introLead(uninvited: false), FreePeriodText.introLead)
        XCTAssertEqual(FreePeriodText.notNowNote(uninvited: false), FreePeriodText.notNowNote)
        XCTAssertEqual(FreePeriodText.screenMessage(uninvited: false), FreePeriodText.screenMessage)
        XCTAssertEqual(FreePeriodText.screenBody(days: 14, uninvited: false), FreePeriodText.screenBody(days: 14))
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

    /// Under the screen's Start button, which starts the days without the
    /// dialog: the dialog's own end day and its sentence about the money.
    func testTheStartScreenSaysWhenTheDaysEndAndThatNothingIsCharged() throws {
        let prague = try XCTUnwrap(TimeZone(identifier: "Europe/Prague"))
        let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-10T23:30:00Z"))
        XCTAssertEqual(FreePeriodText.startNote(days: 14, from: now, timeZone: prague),
                       "Started today, they end on December 25. Nothing is charged unless you choose it then.")
        XCTAssertEqual(FreePeriodText.startNote(days: 30, from: now, timeZone: prague),
                       "Started today, they end on January 10. Nothing is charged unless you choose it then.")
        XCTAssertTrue(FreePeriodText.afterwards.hasSuffix("Nothing is charged unless you choose it then."))
        XCTAssertTrue(FreePeriodText.all(days: 14).contains(FreePeriodText.startNote(days: 14)))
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

    /// Before the payment provider is live (`payments_open` false; Peter,
    /// 2026-12-14): the notice says that Loore stays open, in the last three
    /// days and after the end (`kept_open`), with no price and no place to buy.
    func testWithoutPaymentsTheNoticeSaysLooreStaysOpen() throws {
        let utc = try XCTUnwrap(TimeZone(identifier: "UTC"))
        let json = #"""
        {"id": 5, "username": "mara", "plan": "free", "approved": true, "terms_up_to_date": true,
         "payments_enabled": true, "payments_open": false,
         "subscription": {"state": "set_by_hand", "status": "none", "plan_set_by_hand": true, "ai_replies": true},
         "free_period": {"state": "ended", "days": 14, "started_at": "2026-12-10T10:00:00Z",
                         "ends_at": "2026-12-24T10:00:00Z", "ending_soon": false, "kept_open": true,
                         "price": null}}
        """#
        let user = try decode(CurrentUser.self, json)
        XCTAssertTrue(user.paymentsEnabled)
        XCTAssertFalse(user.paymentsOpen)
        XCTAssertFalse(user.notLetIn)
        let ended = try XCTUnwrap(user.freePeriod)
        XCTAssertTrue(ended.keptOpen)
        let endedLine = "Your free days have ended. Subscriptions are not open yet, so Loore stays open for you "
            + "until they are. We will tell you before anything changes."
        XCTAssertEqual(FreePeriodNotice.text(ended, dismissedFor: nil, route: nil, paymentsOpen: false,
                                             timeZone: utc), endedLine)
        XCTAssertNil(FreePeriodNotice.text(ended, dismissedFor: nil, route: nil, paymentsOpen: true,
                                           timeZone: utc), "with payments on an ended period is the closed screen")
        var lastDays = ended
        lastDays.state = "running"
        lastDays.endingSoon = true
        lastDays.keptOpen = false
        let endingLine = "Your free days end on December 24. Subscriptions are not open yet, so Loore stays open "
            + "for you after that until they are."
        XCTAssertEqual(FreePeriodNotice.text(lastDays, dismissedFor: nil, route: nil, paymentsOpen: false,
                                             timeZone: utc), endingLine)
        XCTAssertEqual(FreePeriodNotice.text(lastDays, dismissedFor: nil, route: nil, timeZone: utc),
                       "Your free period ends on December 24.", "payments on: the ordinary line")
        // Dismissing the last days' line does not hide the one after the end.
        let token = try XCTUnwrap(FreePeriodNotice.dismissToken(lastDays))
        XCTAssertNotNil(FreePeriodNotice.text(ended, dismissedFor: token, route: nil, paymentsOpen: false))
        XCTAssertNil(FreePeriodNotice.text(ended, dismissedFor: FreePeriodNotice.dismissToken(ended), route: nil,
                                           paymentsOpen: false))
        XCTAssertNil(FreePeriodNotice.text(ended, dismissedFor: nil, route: .thread(id: 4, awaitLLM: nil),
                                           paymentsOpen: false), "never over a thread")
        // An older server sends no `payments_open`: as `payments_enabled`.
        let older = try decode(CurrentUser.self, Self.userJSON(freePeriod: nil))
        XCTAssertTrue(older.paymentsOpen)
        for text in [endedLine, endingLine, FreePeriodText.subscriptionsNotOpen] {
            let lower = text.lowercased()
            for word in ["$", "30", "usd", "price", "http", "loore.org", "stripe", "checkout", "buy", "web"] {
                XCTAssertFalse(lower.contains(word), "\(text) mentions \(word)")
            }
        }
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
