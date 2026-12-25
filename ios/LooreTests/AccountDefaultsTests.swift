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
        var beforeTheAnswer: () -> Void = {}
        var held: DispatchSemaphore?
        var user: String {
            """
            {"id":5,"username":"ines","approved":true,"terms_up_to_date":true,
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
            case "/api/dashboard/":
                let answer = #"{"user":\#(server.user)}"#
                server.beforeTheAnswer()
                guard server.connected else { return StubResponse(status: 200, failWith: URLError(.notConnectedToInternet)) }
                var response = StubResponse.json(200, answer)
                response.held = server.held
                return response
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
        now += 31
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

    func testItIsReadOnceIn30Seconds() async throws {
        try signIn("public", "chat")
        await app.refreshAccountDefaults()
        await app.refreshAccountDefaults()
        await app.refreshOnReturn()
        XCTAssertEqual(reads, 1)
        now += 29
        await app.refreshOnReturn()
        XCTAssertEqual(reads, 1)
        now += 1
        await app.refreshOnReturn()
        await app.refreshAccountDefaults()
        XCTAssertEqual(reads, 2)
        now -= 3600
        await app.refreshAccountDefaults()
        XCTAssertEqual(reads, 3, "a clock set back doesn't hold it up")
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
        let tried = reads
        XCTAssertGreaterThan(tried, 0)
        await app.refreshAccountDefaults()
        XCTAssertEqual(reads, tried, "a failed one counts too")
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

    /// Saved in Account here while the older answer was on its way: the save stands.
    func testAnAnswerOlderThanAChangeMadeHereIsDropped() async throws {
        try signIn("public", "chat")
        server.privacy = "private"
        server.aiUsage = "none"
        let saved = try decode(CurrentUser.self, server.user)
        let app = app!
        server.beforeTheAnswer = {
            DispatchQueue.main.sync { MainActor.assumeIsolated { app.useForTesting(api: app.api, user: saved) } }
        }
        await changedElsewhere("public", "train")
        XCTAssertEqual(app.user?.defaultPrivacyLevel, .private)
        XCTAssertEqual(app.user?.defaultAIUsage, .off)
    }

    /// Send doesn't wait for the answer: the entry goes with what the form shows.
    func testSendBeforeTheAnswerTakesWhatTheFormShows() async throws {
        let model = try open("public", "chat", text: "The river was high.", craftMode: false)
        let answered = DispatchSemaphore(value: 0)
        server.held = answered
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

    /// With payments on the return reads the whole user, at once where something bought on
    /// the web is waited for.
    func testWithPaymentsOnTheWholeUserIsRead() async throws {
        let paying = #","payments_enabled":true,"subscription":{"state":"active","status":"active","ai_replies":true}"#
        server.more = paying
        try signIn("public", "chat")
        await app.loadUser()
        await app.refreshOnReturn()
        XCTAssertEqual(reads, 1)
        server.more = #","payments_enabled":true,"subscription":{"state":"none","ai_replies":false}"#
        await changedElsewhere("private", "none")
        XCTAssertEqual(reads, 2)
        XCTAssertEqual(app.user?.notLetIn, true)
        XCTAssertEqual(app.user?.defaultAIUsage, .off)
        server.more = paying
        await app.refreshOnReturn()
        XCTAssertEqual(reads, 3, "a payment is waited for")
        XCTAssertEqual(app.user?.notLetIn, false)
    }
}
