import XCTest
@testable import Loore

/// Default privacy and Default AI usage are the account's: set on one device, they count
/// on every other too (A.254). The app reads them again when it is in front again and when
/// a new entry's form opens; what an open form makes of them depends on what is in it.
@MainActor
final class AccountDefaultsTests: StubbedAppTestCase {
    /// The account as the server has it.
    private final class Server: @unchecked Sendable {
        var privacy = "public", aiUsage = "chat", more = "", connected = true
        var id = 5
        /// Hold the next answers back, the one asked for first with the first of these.
        var held: [DispatchSemaphore] = []
        var refusal = StubResponse.json(401, #"{"error":"Unauthorized"}"#)
        func holding(_ response: StubResponse) -> StubResponse {
            var response = response
            if !held.isEmpty { response.held = held.removeFirst() }
            return response
        }
        var user: String {
            """
            {"id":\(id),"username":"ines","approved":true,"terms_up_to_date":true,
             "default_privacy_level":"\(privacy)","default_ai_usage":"\(aiUsage)"\(more)}
            """
        }
    }

    private let server = Server()
    private var now = Date(timeIntervalSince1970: 1_800_000_000)
    private var reads: Int { calls.filter { $0 == "GET /api/dashboard/" }.count }

    private func signIn(_ privacy: String, _ aiUsage: String) throws {
        server.privacy = privacy
        server.aiUsage = aiUsage
        app.clock = { [unowned self] in now }
        let server = server
        StubURLProtocol.install { request in
            switch request.url?.path(percentEncoded: true) {
            case "/api/dashboard/", "/api/dashboard/user":
                let answer = #"{"user":\#(server.user)}"#
                guard server.connected else { return StubResponse(status: 200, failWith: URLError(.notConnectedToInternet)) }
                return server.holding(.json(200, answer))
            case "/api/account/data":
                return server.holding(.json(200, #"{"status":"scheduled","purge_at":"2027-01-12T10:00:00Z"}"#))
            case "/api/terms/accept":
                return server.holding(.json(200, "{}"))
            case "/api/log":
                return server.holding(server.refusal)
            case "/api/textmode/start":
                return .json(202, #"{"conversation_id":1,"user_node_id":2,"llm_node_id":3}"#)
            default:
                return .json(404, #"{"error":"No draft"}"#)
            }
        }
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, server.user))
    }

    /// Signed in here with these, and a new entry's form open, with `text` in it.
    private func open(_ privacy: String, _ aiUsage: String, text: String = "", craftMode: Bool = true) throws -> NodeFormModel {
        try signIn(privacy, aiUsage)
        let model = NodeFormModel(config: NodeFormConfig(parentId: nil, hidePowerFeatures: !craftMode, allowAgenticPrompt: true),
                                  app: app, defaults: defaults)
        model.content = text
        XCTAssertEqual(shown(model), [privacy, aiUsage])
        return model
    }

    private func shown(_ model: NodeFormModel) -> [String] { [model.privacy.rawString, model.aiUsage.rawString] }

    /// The account's defaults are changed on another device, and the app comes back to the
    /// front here; the form's view sees the account change.
    private func changedElsewhere(_ privacy: String, _ aiUsage: String, _ model: NodeFormModel? = nil) async {
        server.privacy = privacy
        server.aiUsage = aiUsage
        await app.refreshOnReturn()
        model?.followAccountDefaults()
    }

    // MARK: Made stricter elsewhere

    func testStricterReachesAnEmptyForm() async throws {
        let model = try open("public", "chat")
        await changedElsewhere("private", "none", model)
        XCTAssertEqual(shown(model), ["private", "none"])
        let next = NodeFormModel(config: NodeFormConfig(parentId: nil), app: app, defaults: defaults)
        XCTAssertEqual(shown(next), ["private", "none"], "the next form starts with it")
    }

    func testStricterReachesAFormWithText() async throws {
        let model = try open("public", "chat", text: "The river was high.")
        await changedElsewhere("private", "none", model)
        XCTAssertEqual(shown(model), ["private", "none"])
        XCTAssertEqual(model.content, "The river was high.")
    }

    func testStricterLeavesWhatWasPicked() async throws {
        let model = try open("public", "chat")
        model.choosePrivacy(.public)
        await changedElsewhere("private", "none", model)
        XCTAssertEqual(shown(model), ["public", "none"], "the one not picked follows")
        model.chooseAIUsage(.train)
        await changedElsewhere("private", "chat", model)
        XCTAssertEqual(shown(model), ["public", "train"])
    }

    // MARK: Made more open elsewhere

    func testMoreOpenReachesAnEmptyForm() async throws {
        let model = try open("private", "none", craftMode: false)
        await changedElsewhere("public", "chat", model)
        XCTAssertEqual(shown(model), ["public", "chat"])
        XCTAssertFalse(model.showsSelectors)
    }

    func testMoreOpenLeavesAFormWithText() async throws {
        let model = try open("private", "none", text: "The river was high.")
        await changedElsewhere("public", "chat", model)
        XCTAssertEqual(shown(model), ["private", "none"])
        await changedElsewhere("public", "train", model)
        XCTAssertEqual(shown(model), ["private", "none"])
        model.discardDraft()
        XCTAssertEqual(shown(model), ["public", "train"], "nothing is in it any more")
    }

    func testAFormWithoutSelectorsShowsThemThen() async throws {
        let model = try open("private", "none", text: "The river was high.", craftMode: false)
        XCTAssertFalse(model.showsSelectors)
        await changedElsewhere("public", "chat", model)
        XCTAssertTrue(model.showsSelectors, "so that it can be changed")
        model.chooseAIUsage(.chat)
        model.choosePrivacy(.public)
        model.followAccountDefaults()
        XCTAssertTrue(model.showsSelectors, "they don't go away under the finger")
        model.discardDraft()
        XCTAssertFalse(model.showsSelectors)
        XCTAssertEqual(shown(model), ["public", "chat"])
    }

    func testMoreOpenLeavesWhatWasPicked() async throws {
        let model = try open("private", "chat")
        model.choosePrivacy(.private)
        model.chooseAIUsage(.off)
        await changedElsewhere("public", "train", model)
        XCTAssertEqual(shown(model), ["private", "none"])
    }

    func testMoreOpenLeavesAFormWithARecording() async throws {
        let model = try open("private", "chat")
        model.dictationStarted()
        await changedElsewhere("public", "train", model)
        XCTAssertEqual(shown(model), ["private", "chat"])
        model.dictationFinished(sessionId: "s-1", transcript: "")
        await changedElsewhere("public", "train", model)
        XCTAssertEqual(shown(model), ["private", "chat"], "its text is still with the server")
        await changedElsewhere("private", "none", model)
        XCTAssertEqual(shown(model), ["private", "none"], "stricter reaches it")
    }

    /// A recording that ended without a word leaves nothing behind.
    func testMoreOpenReachesAFormWhoseRecordingWasLeft() async throws {
        let model = try open("private", "chat")
        model.dictationStarted()
        await changedElsewhere("public", "train", model)
        XCTAssertEqual(shown(model), ["private", "chat"])
        model.dictationLeft()
        XCTAssertEqual(shown(model), ["public", "train"])
    }

    /// An emptied box still has its draft, which was written under these: it keeps them, for Undo too.
    func testAnEmptiedBoxKeepsWhatItsDraftWasWrittenUnder() async throws {
        let model = try open("private", "none")
        for (old, new) in [("", "The river was high."), ("The river was high.", "")] {
            model.content = new
            model.contentChanged(from: old, to: new)
        }
        await changedElsewhere("public", "chat", model)
        XCTAssertEqual(shown(model), ["private", "none"])
        model.writing.openAgain()
        XCTAssertEqual(model.content, "The river was high.")
        XCTAssertEqual(shown(model), ["private", "none"])
    }

    func testMoreOpenLeavesAFormWithAFile() async throws {
        let model = try open("private", "chat")
        let file = FileManager.default.temporaryDirectory.appending(path: "river-\(UUID().uuidString).m4a")
        try Data([1]).write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        model.pickFile(file)
        await changedElsewhere("public", "train", model)
        XCTAssertEqual(shown(model), ["private", "chat"])
    }

    /// Two forms for a new entry (Text mode's, and the sheet over it) show the same settings, and one
    /// of them has a file. Which of them hears of the change first is not fixed.
    func testMoreOpenLeavesAFileInOneOfTwoFormsThatHearsOfItFirst() async throws {
        try await twoForms { [$0, $1] }
    }

    func testMoreOpenLeavesAFileInOneOfTwoFormsThatHearsOfItLast() async throws {
        try await twoForms { [$1, $0] }
    }

    /// - Parameter order: the form with the file and the empty one, as they hear of it.
    private func twoForms(_ order: (NodeFormModel, NodeFormModel) -> [NodeFormModel]) async throws {
        let one = try open("private", "none")
        await one.start()
        let two = NodeFormModel(config: one.config, app: app, defaults: defaults)
        await two.start()
        XCTAssertTrue(one.writing === two.writing)
        let file = FileManager.default.temporaryDirectory.appending(path: "river-\(UUID().uuidString).m4a")
        try Data([1]).write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        one.pickFile(file)
        await changedElsewhere("public", "chat")
        for form in order(one, two) { form.followAccountDefaults() }
        XCTAssertEqual(shown(one), ["private", "none"])
        // One that opens now starts with the account's new ones, and goes on with the same.
        let three = NodeFormModel(config: one.config, app: app, defaults: defaults)
        await three.start()
        XCTAssertEqual(shown(one), ["private", "none"])
    }

    /// Replies keep their thread's settings, edits their entry's.
    func testRepliesAndEditsAreLeftAlone() async throws {
        try signIn("public", "chat")
        let reply = NodeFormModel(config: NodeFormConfig(parentId: 7, parentPrivacy: .public), app: app, defaults: defaults)
        let edit = NodeFormModel(config: NodeFormConfig(edit: .init(nodeId: 9, initialContent: "x", initialPrivacy: .public,
                                                                    initialAIUsage: .chat)),
                                 app: app, defaults: defaults)
        let before = [shown(reply), shown(edit)]
        await changedElsewhere("private", "none")
        reply.followAccountDefaults()
        edit.followAccountDefaults()
        XCTAssertEqual([shown(reply), shown(edit)], before)
    }

    // MARK: Reading the account

    func testOpeningsReadItOnceIn30Seconds() async throws {
        try signIn("public", "chat")
        await app.refreshAccountDefaults()
        await app.refreshAccountDefaults()
        XCTAssertEqual(reads, 1)
        now += 29
        await app.refreshAccountDefaults()
        XCTAssertEqual(reads, 1)
        now += 1
        await app.refreshAccountDefaults()
        XCTAssertEqual(reads, 2)
        now -= 3600
        await app.refreshAccountDefaults()
        XCTAssertEqual(reads, 3, "a clock set back doesn't hold it up")
    }

    private var defaultsHere: [String?] { [app.user?.defaultPrivacyLevel.rawString, app.user?.defaultAIUsage.rawString] }

    /// Also when it was changed on the other device a few seconds after the app was opened here.
    func testEveryReturnReadsIt() async throws {
        try signIn("public", "chat")
        await app.loadUser()
        now += 20
        await changedElsewhere("private", "none")
        XCTAssertEqual(defaultsHere, ["private", "none"])
        await changedElsewhere("private", "chat")
        XCTAssertEqual(defaultsHere, ["private", "chat"])
        XCTAssertEqual(reads, 3)
    }

    /// Waits until it is so, at most as long as a refusal's sign-out may take on the CI's simulator
    /// (`signOutCeiling`): 7 s on 26 December, after two of 68 s and 286 s in the same test.
    private func until(_ isSo: () -> Bool) async throws {
        let limit = ContinuousClock.now + .seconds(AccountPartsTestCase.signOutCeiling)
        while !isSo(), ContinuousClock.now < limit { try await Task.sleep(for: .milliseconds(10)) }
    }

    /// A question that is with the server, which says what holds now; the answer waits.
    private struct Asked {
        let answer = DispatchSemaphore(value: 0)
        var task = Task {}
        @MainActor func arrives() async {
            answer.signal()
            await task.value
        }
    }

    private func asks(_ ask: @escaping @MainActor () async -> Void) async throws -> Asked {
        var asked = Asked()
        server.held = [asked.answer]
        asked.task = Task { await ask() }
        try await until { server.held.isEmpty }
        XCTAssertTrue(server.held.isEmpty)
        return asked
    }

    private let paying = #","payments_enabled":true,"subscription":{"state":"active","status":"active","ai_replies":true}"#

    /// Signed in here with these, as the server has them.
    private func load(_ privacy: String, _ aiUsage: String, more: String = "") async throws {
        server.more = more
        try signIn(privacy, aiUsage)
        await app.loadUser()
        XCTAssertEqual(defaultsHere, [privacy, aiUsage])
    }

    private func onTheServer(_ privacy: String, _ aiUsage: String) {
        server.privacy = privacy
        server.aiUsage = aiUsage
    }

    /// Account's save here, answered before an older reading.
    private func savedHere(_ privacy: PrivacyLevel, _ aiUsage: AIUsage) throws {
        var user = try XCTUnwrap(app.user)
        user.defaultPrivacyLevel = privacy
        user.defaultAIUsage = aiUsage
        app.replaceUser(user)
    }

    func testAFormThatOpensWhileAnAnswerIsOnItsWayAsksForNoOther() async throws {
        try await load("public", "chat")
        now += 31
        onTheServer("private", "none")
        let app = app!
        let answer = try await asks { await app.refreshOnReturn() }
        await app.refreshAccountDefaults()
        XCTAssertEqual(reads, 2)
        await answer.arrives()
        XCTAssertEqual(defaultsHere, ["private", "none"])
    }

    /// The first answer hangs: the next return asks all the same, and what the first one says
    /// after that is older.
    func testOnlyTheNewestAnswerCounts() async throws {
        let app = app!
        for payments in ["", paying] {
            try await load("private", "none", more: payments)
            onTheServer("public", "chat")
            let old = try await asks { await app.refreshOnReturn() }
            await changedElsewhere("private", "none")
            await old.arrives()
            XCTAssertEqual(defaultsHere, ["private", "none"])
        }
    }

    /// Saved in Account here while the older answer was on its way: the save stands, and the
    /// account is read once more.
    func testAnAnswerOlderThanAChangeMadeHereIsDropped() async throws {
        let app = app!
        for payments in ["", paying] {
            try await load("public", "chat", more: payments)
            let old = try await asks { await app.refreshOnReturn() }
            try savedHere(.private, .chat)
            onTheServer("private", "none")
            await old.arrives()
            XCTAssertEqual(reads, 3)
            XCTAssertEqual(defaultsHere, ["private", "none"], "the other one was set elsewhere")
        }
    }

    func testAlsoWhenItWasChangedHereAndBack() async throws {
        let app = app!
        try await load("private", "none")
        onTheServer("public", "chat")
        let old = try await asks { await app.refreshOnReturn() }
        try savedHere(.public, .chat)
        try savedHere(.private, .off)
        onTheServer("private", "none")
        await old.arrives()
        XCTAssertEqual(reads, 3)
        XCTAssertEqual(defaultsHere, ["private", "none"])
    }

    /// The readings that take the whole user whenever they come bring no older default back either.
    func testTheWholeUserBringsNoOlderDefaultBack() async throws {
        let app = app!
        let questions: [@MainActor () async -> Void] = [{ await app.loadUser() }, { await app.reloadUser() }]
        for question in questions {
            try await load("public", "chat")
            server.more = paying
            let old = try await asks(question)
            try savedHere(.private, .off)
            await old.arrives()
            XCTAssertEqual(defaultsHere, ["private", "none"])
            XCTAssertEqual(app.user?.paymentsEnabled, true, "the rest is taken")
        }
    }

    /// Signed out while it was on its way; and then somebody else, or the same person, signed in.
    func testAnAnswerCountsOnlyForTheSignInThatAskedForIt() async throws {
        let app = app!
        let questions: [(String, @MainActor () async -> Void)] = [
            ("return", { await app.refreshOnReturn() }),
            ("form", { await app.refreshAccountDefaults() }),
            ("load", { await app.loadUser() }),
            ("reload", { await app.reloadUser() }),
            ("save", { _ = try? await app.updateUser(["craft_mode": .bool(true)]) }),
        ]
        for payments in ["", paying] {
            for (what, question) in questions {
                for next in [nil, 9, 5] {
                    server.id = 5
                    try await load("public", "chat", more: payments)
                    now += 31
                    onTheServer("public", "train")
                    let old = try await asks(question)
                    await app.signOutLocally()
                    if let next {
                        server.id = next
                        onTheServer("private", "none")
                        await app.signInCompleted()
                    }
                    XCTAssertEqual(app.user?.id, next)
                    let read = reads
                    await old.arrives()
                    XCTAssertEqual(app.user?.id, next, "\(what), then \(next ?? 0)")
                    XCTAssertEqual(defaultsHere, next == nil ? [nil, nil] : ["private", "none"], "\(what), then \(next ?? 0)")
                    XCTAssertEqual(app.phase, next == nil ? .signedOut : .signedIn, "\(what), then \(next ?? 0)")
                    XCTAssertEqual(reads, read, "\(what), then \(next ?? 0)")
                }
            }
        }
    }

    func testTheStartOfTheAppCountsAsAReading() async throws {
        try signIn("public", "chat")
        await app.loadUser()
        XCTAssertEqual(reads, 1)
        await app.refreshAccountDefaults()
        XCTAssertEqual(reads, 1)
    }

    func testWithoutAConnectionNothingChanges() async throws {
        let model = try open("public", "chat", text: "The river was high.")
        server.connected = false
        await changedElsewhere("private", "none", model)
        XCTAssertEqual(app.phase, .signedIn)
        XCTAssertEqual(app.user?.username, "ines")
        XCTAssertEqual(shown(model), ["public", "chat"])
        XCTAssertEqual(reads, 1)
    }

    /// The first request after a return can fail because the connection isn't back yet.
    func testAFailedOneDoesNotCount() async throws {
        for isReturn in [true, false] {
            let model = try open("public", "chat")
            await app.loadUser()
            now += 3600
            server.connected = false
            await changedElsewhere("private", "none", model)
            XCTAssertEqual(shown(model), ["public", "chat"])
            server.connected = true
            now += 2
            if isReturn { await app.refreshOnReturn() } else { await app.refreshAccountDefaults() }
            XCTAssertEqual(defaultsHere, ["private", "none"])
        }
    }

    func testOnlyTheTwoAreTaken() async throws {
        try signIn("public", "chat")
        server.more = #","username":"renamed","craft_mode":true,"approved":false"#
        await changedElsewhere("private", "chat")
        XCTAssertEqual(app.user?.defaultPrivacyLevel, .private)
        XCTAssertEqual(app.user?.username, "ines")
        XCTAssertEqual(app.user?.approved, true)
        XCTAssertNil(app.user?.craftMode)
    }

    /// Send doesn't wait for the answer: the entry goes with what the form shows.
    func testSendBeforeTheAnswerTakesWhatTheFormShows() async throws {
        let model = try open("public", "chat", text: "The river was high.", craftMode: false)
        let answered = DispatchSemaphore(value: 0)
        server.held = [answered]
        let reading = Task { await changedElsewhere("private", "none", model) }
        try await until { reads > 0 }
        await model.submit()
        let sent = try XCTUnwrap(body(of: "POST /api/textmode/start"))
        XCTAssertEqual(sent["privacy_level"] as? String, "public")
        XCTAssertEqual(sent["ai_usage"] as? String, "chat")
        answered.signal()
        await reading.value
        XCTAssertEqual(app.user?.defaultPrivacyLevel, .private)
    }

    /// So do the answers about a part of the account; and the next sign-in doesn't wait for the
    /// last one's.
    func testAnAnswerAboutAPartCountsOnlyForTheSignInThatAskedForIt() async throws {
        let app = app!
        let questions: [(String, @MainActor () async -> Void)] = [
            ("deletion", { await app.refreshDataDeletion() }),
            ("terms", { try? await app.acceptTerms() }),
        ]
        for (what, question) in questions {
            for next in [9, 5] {
                server.id = 5
                try await load("public", "chat")
                let old = try await asks(question)
                await app.signOutLocally()
                server.id = next
                await app.signInCompleted()
                let read = reads
                await old.arrives()
                XCTAssertEqual(app.user?.id, next)
                XCTAssertNil(app.user?.dataDeletion, "\(what), then \(next)")
                XCTAssertEqual(reads, read, "\(what), then \(next)")
            }
        }
        let old = try await asks { await app.refreshDataDeletion() }
        await app.signOutLocally()
        await app.signInCompleted()
        await app.refreshDataDeletion()
        XCTAssertEqual(app.user?.dataDeletion?.status, "scheduled")
        await old.arrives()
    }

    /// And so do the refusals, the one that ends a sign-in and a spent budget.
    func testARefusalCountsOnlyForTheSignInThatAsked() async throws {
        let app = app!
        let log: @MainActor () async -> Void = { _ = try? await app.api.data(for: APIRequest(.get, "/api/log")) }
        let spent = StubResponse.json(402, #"{"error":"monthly_spend_limit_reached","message":"capped"}"#)
        let refused = server.refusal
        for (what, answer) in [("refused", refused), ("spent", spent)] {
            for next in [9, 5] {
                server.id = 5
                try await load("public", "chat")
                server.refusal = answer
                let old = try await asks(log)
                await app.signOutLocally()
                server.id = next
                await app.signInCompleted()
                await old.arrives()
                try await Task.sleep(for: .milliseconds(50))
                XCTAssertEqual(app.phase, .signedIn, "\(what), then \(next)")
                XCTAssertEqual(app.user?.id, next, "\(what), then \(next)")
                XCTAssertFalse(app.spendCapped, "\(what), then \(next)")
            }
        }
        // The present one's.
        await log()
        try await until { app.spendCapped }
        XCTAssertTrue(app.spendCapped)
        server.refusal = refused
        await log()
        try await until { app.phase == .signedOut }
        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertNil(app.user)
    }

    /// With payments on every return reads the whole user: something bought on the web shows.
    func testWithPaymentsOnTheWholeUserIsRead() async throws {
        try await load("public", "chat", more: paying)
        server.more = #","payments_enabled":true,"subscription":{"state":"none","ai_replies":false}"#
        await changedElsewhere("private", "none")
        XCTAssertEqual(reads, 2)
        XCTAssertEqual(app.user?.notLetIn, true)
        XCTAssertEqual(app.user?.defaultAIUsage, .off)
        server.more = paying
        await app.refreshOnReturn()
        XCTAssertEqual(reads, 3)
        XCTAssertEqual(app.user?.notLetIn, false)
    }
}

/// What a new entry's text was written under stays with it on this phone, in every form that takes it,
/// also after a restart (A.254, docs/DRAFTS.md). Nothing is saved at the server for that.
final class HeldDefaultsTests: WritingFormTestCase {
    private let typed = "The river was high."
    private let strict = "private none"
    private let open = "public chat"
    private let save = "POST /api/drafts/"
    private var folder: URL!
    private var notes: URL { folder.appendingPathComponent("written-under-5.json") }

    override func setUp() async throws {
        folder = FileManager.default.temporaryDirectory.appendingPathComponent("texts-\(UUID().uuidString)")
        try await super.setUp()
        try startAgain(strict)
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: folder)
        try await super.tearDown()
    }

    private func account(_ defaults: String) {
        let its = defaults.split(separator: " ").map(String.init)
        var user = app.user!
        user.defaultPrivacyLevel = PrivacyLevel(rawString: its[0])
        user.defaultAIUsage = AIUsage(rawString: its[1])
        app.replaceUser(user)
    }

    /// The app is started (again), with what is on the phone; the account has these defaults by now.
    private func startAgain(_ defaults: String, account id: Int = 5) throws {
        app = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(), defaults: self.defaults,
                       unsavedTexts: UnsavedTextFiles(folder))
        app.writings.again = 60
        app.useForTesting(api: makeStubbedClient(environment: .local), user: nil)
        try signIn(id)
        account(defaults)
    }

    private func changedElsewhere(_ defaults: String, _ models: NodeFormModel...) {
        account(defaults)
        models.forEach { $0.followAccountDefaults() }
    }

    private func written(_ text: String? = nil) async -> NodeFormModel {
        let model = await open(Self.newEntry)
        write(text ?? typed, in: model)
        await model.writing.suspend()
        XCTAssertEqual(server.texts(""), [text ?? typed])
        return model
    }

    private func held(_ model: NodeFormModel) -> [String] { [model.content, shown(model)] }
    private func opened() async -> [String] { held(await open(Self.newEntry)) }

    func testASecondFormHoldsItToo() async throws {
        for isSaved in [false, true] {
            try startAgain(strict)
            let first = await open(Self.newEntry)
            write(typed, in: first)
            if isSaved { await first.writing.suspend() }
            changedElsewhere(open, first)
            XCTAssertEqual(held(first), [typed, strict])
            let second = await open(Self.newEntry)
            XCTAssertEqual(held(second), [typed, strict], "saved: \(isSaved)")
            XCTAssertTrue(second.showsSelectors)
            write(typed + " It", in: second)
            XCTAssertEqual([shown(first), shown(second)], [strict, strict], "saved: \(isSaved)")
            second.discardDraft()
            XCTAssertEqual(shown(second), open, "nothing is in it any more")
            await close(first)
            await close(second)
            server[""] = nil
        }
    }

    func testClosedAndOpenedAgainItStays() async throws {
        for isSaved in [false, true] {
            try startAgain(strict)
            let first = await open(Self.newEntry)
            write(typed, in: first)
            if isSaved { await first.writing.suspend() }
            changedElsewhere(open, first)
            await close(first)
            let again = await open(Self.newEntry)
            XCTAssertEqual(held(again), [typed, strict], "saved: \(isSaved)")
            again.discardDraft()
            XCTAssertEqual(shown(again), open)
            await close(again)
            server[""] = nil
        }
    }

    /// The defaults were changed while the app ran, or while it didn't.
    func testAfterARestartItStays() async throws {
        for isSaved in [false, true] {
            for whileOpen in [false, true] {
                let what = "saved: \(isSaved), changed while open: \(whileOpen)"
                try startAgain(strict)
                let first = await open(Self.newEntry)
                server.isOffline = !isSaved
                write(typed, in: first)
                await first.writing.suspend()
                if whileOpen { changedElsewhere(open, first) }
                try startAgain(open)
                let again = await open(Self.newEntry)
                XCTAssertEqual(held(again), [typed, strict], what)
                XCTAssertTrue(again.showsSelectors, what)
                server.isOffline = false
                write(typed + " It took the bridge.", in: again)
                await again.writing.suspend()
                XCTAssertEqual(server[""], Row(content: typed + " It took the bridge."), "\(what): the draft names no choice")
                try startAgain(open)
                let last = await open(Self.newEntry)
                XCTAssertEqual(held(last), [typed + " It took the bridge.", strict], what)
                await send(last, Self.newEntry)
                let sent = bodies("POST /api/nodes/").last
                XCTAssertEqual(sent?["privacy_level"] as? String, "private", what)
                XCTAssertEqual(sent?["ai_usage"] as? String, "none", what)
                server[""] = nil
            }
        }
    }

    /// The text can have been sent or gone on with on the device where the defaults were changed.
    func testTheChangeAloneSavesNothing() async {
        let model = await written()
        server[""] = nil
        changedElsewhere(open, model)
        await model.writing.suspend()
        XCTAssertEqual(shown(model), strict)
        XCTAssertEqual(server.texts(""), [], "sent elsewhere, it doesn't come back")
    }

    func testAStricterDefaultStillReachesIt() async throws {
        try startAgain(open)
        _ = await written()
        try startAgain("public none")
        var its = await opened()
        XCTAssertEqual(its, [typed, "public none"])
        // It has been under None now.
        try startAgain(open)
        its = await opened()
        XCTAssertEqual(its, [typed, "public none"])
    }

    /// What is chosen by hand counts in every form, also where it is more open.
    func testAChoiceReplacesIt() async throws {
        let first = await written()
        changedElsewhere(open, first)
        first.chooseAIUsage(.chat)
        await first.writing.suspend()
        try startAgain(open)
        let its = await opened()
        XCTAssertEqual(its, [typed, "private chat"])
    }

    func testChangedOnAnotherDeviceItStaysUnlessSomethingWasChosenThere() async throws {
        _ = await written()
        server[""] = Row(content: "The river was high there.")
        try startAgain(open)
        var its = await opened()
        XCTAssertEqual(its, ["The river was high there.", strict])
        server[""] = Row(content: "The river was high there.", aiUsage: "train")
        try startAgain(open)
        its = await opened()
        XCTAssertEqual(its, ["The river was high there.", "private train"])
    }

    /// In a form beside the one that has it as it was. Another draft there says nothing about it.
    func testChangedOnAnotherDeviceItStaysBesideAFormWithTheOldText() async throws {
        for isTheSame in [true, false] {
            try startAgain(strict)
            let first = await written()
            if isTheSame { server.change("The river was high there.", at: "") } else { server[""] = Row(content: "From the train.") }
            changedElsewhere(open, first)
            let second = await open(Self.newEntry)
            XCTAssertEqual(held(first), [typed, strict])
            XCTAssertEqual(held(second), isTheSame ? ["The river was high there.", strict] : ["From the train.", open])
            await close(first)
            await close(second)
            server[""] = nil
        }
    }

    func testASaveWithoutAnAnswerIsKnownInTheNextForm() async {
        server.loseAnswer(to: save, arrives: true)
        let first = await written()
        changedElsewhere(open, first)
        let second = await open(Self.newEntry)
        XCTAssertEqual([held(first), held(second)], [[typed, strict], [typed, strict]])
    }

    /// The server has the text, and its answer finds nobody signed in.
    func testTheSignInEndsWhileASaveIsOnItsWay() async throws {
        let first = await open(Self.newEntry)
        write(typed, in: first)
        server.delay(save, 0.4)
        let saving = Task { await first.writing.suspend() }
        await eventually("the server has it") { server.texts("") == [typed] }
        await app.signOutLocally()
        first.closed()
        await saving.value
        server.delay(save, 0)
        try signIn()
        account(open)
        let its = await opened()
        XCTAssertEqual(its, [typed, strict])
    }

    /// Sent here as it was before that: the server keeps the other state.
    func testChangedOnAnotherDeviceAndSentHereItStays() async throws {
        let first = await written()
        server.change("The river was high there.", at: "")
        await send(first, Self.newEntry)
        try startAgain(open)
        let its = await opened()
        XCTAssertEqual(its, ["The river was high there.", strict])
    }

    /// Discarded or sent, but the server didn't hear of it: the draft can come back.
    func testADeletionWithoutAnAnswerForgetsNothing() async throws {
        for (isSaveAnswered, isSent) in [(true, true), (true, false), (false, true), (false, false)] {
            let what = "save answered: \(isSaveAnswered), sent: \(isSent)"
            try startAgain(strict)
            if !isSaveAnswered { server.loseAnswer(to: save, arrives: true) }
            server.loseAnswer(to: "DELETE /api/drafts/", arrives: false)
            let first = await written()
            if isSent { await send(first, Self.newEntry) } else { first.discardDraft() }
            await arrived(first)
            try startAgain(open)
            server.losesNoAnswer()
            let again = await open(Self.newEntry)
            XCTAssertEqual(held(again), [typed, strict], what)
            again.discardDraft()
            await arrived(again)
            XCTAssertFalse(FileManager.default.fileExists(atPath: notes.path), what)
            server[""] = nil
        }
    }

    /// Send is pressed before the first save, and is answered after it.
    func testSavedForTheFirstTimeWhileItIsSentNothingOfItStays() async {
        let model = await open(Self.newEntry)
        write(typed, in: model)
        await send(model, Self.newEntry) {
            await model.writing.suspend()
            XCTAssertTrue(FileManager.default.fileExists(atPath: notes.path))
        }
        XCTAssertEqual(server.texts(""), [])
        XCTAssertFalse(FileManager.default.fileExists(atPath: notes.path))
    }

    func testSentOnAnotherDeviceItSaysNothingAboutANewText() async throws {
        _ = await written()
        server[""] = nil
        try startAgain(open)
        let next = await open(Self.newEntry)
        XCTAssertEqual(held(next), ["", open])
        write("The bridge is gone.", in: next)
        await next.writing.suspend()
        // Changed there, so that no version fits.
        server[""] = Row(content: "The bridge is gone!")
        try startAgain(open)
        let its = await opened()
        XCTAssertEqual(its, ["The bridge is gone!", open])
    }

    /// Sent or discarded here, the same words written anew are another text.
    func testItGoesWithItsText() async throws {
        for isSent in [true, false] {
            try startAgain(strict)
            let first = await written()
            XCTAssertTrue(FileManager.default.fileExists(atPath: notes.path))
            if isSent { await send(first, Self.newEntry) } else { first.discardDraft() }
            await arrived(first)
            XCTAssertFalse(FileManager.default.fileExists(atPath: notes.path), "sent: \(isSent)")
            try startAgain(open)
            await close(written())
            let its = await opened()
            XCTAssertEqual(its, [typed, open], "sent: \(isSent)")
            server[""] = nil
        }
    }

    func testAnotherAccountDoesNotGetIt() async throws {
        _ = await written()
        try startAgain(open, account: 6)
        let theirs = await open(Self.newEntry)
        XCTAssertEqual(shown(theirs), open)
        try startAgain(open)
        let its = await opened()
        XCTAssertEqual(its, [typed, strict])
        app.writings.reset(account: 5)
        XCTAssertFalse(FileManager.default.fileExists(atPath: notes.path), "with the sign-out the person asked for it goes")
    }

    /// It stays as long as the texts do, and is there when the account is restored.
    func testOfADeletedAccountItGoesOnTheLastDay() async throws {
        _ = await written()
        let end = Date().addingTimeInterval(30 * 86_400)
        await app.accountDeletionScheduled(deleteOn: end)
        XCTAssertTrue(FileManager.default.fileExists(atPath: notes.path))
        try startAgain(open)
        let its = await opened()
        XCTAssertEqual(its, [typed, strict], "restored")
        await app.accountDeletionScheduled(deleteOn: end)
        for (now, isThere) in [(end.addingTimeInterval(-60), true), (end.addingTimeInterval(60), false)] {
            Writings(files: UnsavedTextFiles(folder), recordingSettings: RecordingSettings(), now: { now })
                .signedIn(account: 6, api: app.api)
            XCTAssertEqual(FileManager.default.fileExists(atPath: notes.path), isThere)
        }
    }

    func testANoteThatCannotBeReadKeepsNoTextFromOpening() async throws {
        let unknown = #"{"server":"\#(app.api.environment.backendOrigin.absoluteString)","notes":[{"version":"x","aiUsage":"whatever"}]}"#
        for kept in ["{", "", "null", #"{"server":"x","notes":7}"#, unknown] {
            try startAgain(strict)
            await close(written())
            try Data(kept.utf8).write(to: notes)
            try startAgain(open)
            let its = await opened()
            XCTAssertEqual(its, [typed, open], kept)
            server[""] = nil
        }
    }

    /// The words of a recording have its settings; what is held under stricter ones doesn't become more
    /// open by them.
    func testTheWordsOfARecordingDoNotOpenIt() async throws {
        server[""] = Row(content: typed)
        server.add(["session_id": "s1", "recorded": ["privacy_level": "public", "ai_usage": "chat"]], to: "")
        var its = await opened()
        XCTAssertEqual(its, [typed, strict])
        try startAgain(open)
        its = await opened()
        XCTAssertEqual(its, [typed, strict])
    }

    /// An audio file in an empty form: taken out, nothing of it is left.
    func testAFileThatIsTakenOutLeavesNothingOfIt() async {
        let model = await open(Self.newEntry)
        model.uploadedFile = PickedAudioFile(url: URL(fileURLWithPath: "/tmp/river.m4a"), name: "river.m4a", size: 4)
        changedElsewhere(open, model)
        XCTAssertEqual(shown(model), strict)
        model.uploadedFile = nil
        XCTAssertEqual(shown(model), open)
    }

    /// An emptied box still has its draft: Undo brings the text back, and so does opening it again.
    /// Discarded, it is gone.
    func testAnEmptiedBoxKeepsIt() async throws {
        for whileEmpty in [false, true] {
            try startAgain(strict)
            let first = await written()
            if whileEmpty { write("", in: first) }
            changedElsewhere(open, first)
            if !whileEmpty { write("", in: first) }
            XCTAssertEqual(held(first), ["", strict])
            write(typed, in: first)
            XCTAssertEqual(held(first), [typed, strict])
            write("", in: first)
            await close(first)
            let again = await open(Self.newEntry)
            XCTAssertEqual(held(again), [typed, strict])
            again.discardDraft()
            XCTAssertEqual(held(again), ["", open])
            await arrived(again)
            server[""] = nil
        }
    }

    func testAReplyIsNotConcerned() async throws {
        _ = await written()
        server[Self.reply.name] = Row(content: typed)
        try startAgain(open)
        let reply = await open(Self.reply)
        let its = await opened()
        XCTAssertEqual(reply.content, typed)
        XCTAssertNotEqual(shown(reply), strict)
        XCTAssertEqual(its, [typed, strict])
    }
}
