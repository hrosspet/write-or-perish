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

    func testMoreOpenLeavesAFormWithAFile() async throws {
        let model = try open("private", "chat")
        let file = FileManager.default.temporaryDirectory.appending(path: "river-\(UUID().uuidString).m4a")
        try Data([1]).write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        model.pickFile(file)
        await changedElsewhere("public", "train", model)
        XCTAssertEqual(shown(model), ["private", "chat"])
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
        for _ in 0..<300 where !server.held.isEmpty { try await Task.sleep(for: .milliseconds(10)) }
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
        while reads == 0 { try await Task.sleep(for: .milliseconds(10)) }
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
        for _ in 0..<100 where !app.spendCapped { try await Task.sleep(for: .milliseconds(10)) }
        XCTAssertTrue(app.spendCapped)
        server.refusal = refused
        await log()
        for _ in 0..<100 where app.phase != .signedOut { try await Task.sleep(for: .milliseconds(10)) }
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
