import XCTest
@testable import Loore

/// The drafts' side of the server: one draft per place, answered as `routes/drafts.py` does
/// (both settings, null where nothing was chosen by hand), the entry replied to (7) and the
/// entry edited (9), as they are now.
final class DraftServer: @unchecked Sendable {
    struct Row: Equatable {
        var content: String
        var privacy: String?
        var aiUsage: String?
    }

    private let lock = NSLock()
    private var stored: [String: Row] = [:]
    private var extra: [String: [String: Any]] = [:]
    private var answers: [String: StubResponse] = [:]
    private var delays: [String: TimeInterval] = [:]
    private var nodes: [Int: [String: Any]] = [
        7: ["id": 7, "content": "p", "node_type": "user", "user": ["id": 5, "username": "seowriter"],
            "privacy_level": "public", "ai_usage": "train"],
        9: ["id": 9, "content": "An entry.", "node_type": "user", "user": ["id": 5, "username": "seowriter"],
            "privacy_level": "public", "ai_usage": "chat", "child_count": 0, "children": [], "ancestors": []],
    ]

    private func locked<T>(_ work: () -> T) -> T {
        lock.lock()
        defer { lock.unlock() }
        return work()
    }

    /// The draft of a place: "" (a new entry), "parent_id=7", "node_id=9".
    subscript(place: String) -> Row? {
        get { locked { stored[place] } }
        set { locked { stored[place] = newValue } }
    }

    /// Further fields of a place's draft, as GET answers them.
    func add(_ fields: [String: Any], to place: String) { locked { extra[place] = fields } }
    func set(_ fields: [String: Any], of node: Int) { locked { nodes[node]?.merge(fields) { $1 } } }
    /// Answers `call` ("METHOD /path") in place of the stand-in; nil: the stand-in again.
    func answer(_ call: String, _ status: Int, _ body: String = #"{"error":"no"}"#) { locked { answers[call] = .json(status, body) } }
    func answersAgain(_ call: String) { locked { answers[call] = nil } }
    func delay(_ call: String, _ seconds: TimeInterval) { locked { delays[call] = seconds } }

    func respond(_ request: URLRequest) -> StubResponse {
        let call = "\(request.httpMethod ?? "") \(request.url?.path(percentEncoded: true) ?? "")"
        var stub = locked { answers[call] } ?? standIn(call, request)
        stub.chunkDelay = locked { delays[call] } ?? 0
        return stub
    }

    private func json(_ status: Int, _ body: [String: Any]) -> StubResponse {
        .json(status, String(data: try! JSONSerialization.data(withJSONObject: body), encoding: .utf8)!)
    }

    private func place(_ ids: [String: Any]) -> String {
        for key in ["node_id", "parent_id"] { if let id = ids[key], !(id is NSNull) { return "\(key)=\(id)" } }
        return ""
    }

    private func standIn(_ call: String, _ request: URLRequest) -> StubResponse {
        let query = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)?.queryItems ?? []
        let asked = place(Dictionary(query.map { ($0.name, $0.value ?? "") }) { first, _ in first })
        switch call {
        case "GET /api/drafts/":
            guard let row = self[asked] else { return json(404, ["error": "No draft found"]) }
            var body: [String: Any] = ["id": 5, "content": row.content, "updated_at": "2026-12-24T10:00:00Z",
                                       "privacy_level": row.privacy ?? NSNull(), "ai_usage": row.aiUsage ?? NSNull()]
            body.merge(locked { extra[asked] ?? [:] }) { $1 }
            // Outside an edit only a form that names itself is told of it.
            if !asked.hasPrefix("node_id"), !query.contains(where: { $0.name == "form_key" }) { body["older_draft"] = nil }
            return json(200, body)
        case "POST /api/drafts/":
            let sent = request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
            let place = place(sent)
            locked {
                var row = stored[place] ?? Row(content: "")
                row.content = sent["content"] as? String ?? ""
                if let level = sent["privacy_level"] { row.privacy = level as? String }
                if let usage = sent["ai_usage"] { row.aiUsage = usage as? String }
                stored[place] = row
            }
            return json(200, ["id": 5, "content": "", "updated_at": "2026-12-24T10:00:00Z"])
        case "DELETE /api/drafts/":
            self[asked] = nil
            return json(200, ["message": "Draft deleted"])
        case "GET /api/nodes/7": return json(200, locked { nodes[7]! })
        case "GET /api/nodes/9": return json(200, locked { nodes[9]! })
        case "PUT /api/nodes/9": return json(200, ["node": ["id": 9, "content": "saved"], "descendants_updated": 0])
        case "POST /api/nodes/": return json(201, ["id": 20])
        case "POST /api/textmode/start": return json(202, ["conversation_id": 1, "user_node_id": 2, "llm_node_id": 3])
        default: return json(404, ["error": "unexpected \(call)"])
        }
    }
}

/// The privacy level and AI usage a person chose by hand belong to the draft (A.245): they are
/// saved with it and stand in the form when it is opened again. What nobody chose is the form's
/// own start: the account's defaults, the thread's or the entry's settings, as they are then.
@MainActor
final class DraftSettingsTests: StubbedAppTestCase {
    private typealias Row = DraftServer.Row
    private var server: DraftServer!

    private let newEntry = WriteNewEntrySheet.config(craftMode: true)
    private let reply = NodeFormConfig(parentId: 7)
    private let edit = NodeFormConfig(edit: .init(nodeId: 9, initialContent: "An entry.", initialPrivacy: .public,
                                                  initialAIUsage: .chat))

    override func setUp() async throws {
        try await super.setUp()
        let server = DraftServer()
        self.server = server
        StubURLProtocol.install { server.respond($0) }
        defaults.set("true", forKey: DefaultsKey.publicReplyAck)
        try account("public", "chat")
    }

    private func account(_ privacy: String, _ aiUsage: String, craftMode: Bool = true) throws {
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, """
        {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha","craft_mode":\(craftMode),
         "default_privacy_level":"\(privacy)","default_ai_usage":"\(aiUsage)","timezone":"UTC"}
        """))
    }

    /// Long pauses: what a test sees saved was saved because of what it did, not because time passed.
    private func form(_ config: NodeFormConfig) -> NodeFormModel {
        NodeFormModel(config: config, app: app, defaults: defaults, saveDelay: 60, saveInterval: 60, lookInterval: 0.02)
    }

    private func open(_ config: NodeFormConfig) async -> NodeFormModel {
        let model = form(config)
        await model.start()
        return model
    }

    /// "Recover": the text of the recording on offer comes into the form.
    private func recover(_ model: NodeFormModel) async {
        model.takeRecording()
        await model.offerTask?.value
    }

    private func type(_ text: String, in model: NodeFormModel) {
        let old = model.content
        model.content = text
        model.contentChanged(from: old, to: text)
    }

    /// The form leaves the screen.
    private func leave(_ model: NodeFormModel) async { await model.drafts.suspend() }

    private func eventually(_ condition: () -> Bool) async -> Bool {
        for _ in 0..<200 {
            if condition() { return true }
            try? await Task.sleep(nanoseconds: 25_000_000)
        }
        return condition()
    }

    /// What the two selectors show: "private none".
    private func shown(_ model: NodeFormModel) -> String { "\(model.privacy.rawString) \(model.aiUsage.rawString)" }

    /// The two settings of a request: "-" for one left out, "null" for one cleared.
    private func settings(_ body: [String: Any]?) -> String {
        ["privacy_level", "ai_usage"].map { key in body?[key].map { $0 as? String ?? "null" } ?? "-" }.joined(separator: " ")
    }

    private func sent(_ call: String) -> String { settings(body(of: call)) }

    private var saves: [[String: Any]] {
        StubURLProtocol.requests.filter { $0.httpMethod == "POST" && $0.url?.path(percentEncoded: true) == "/api/drafts/" }
            .compactMap { $0.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } }
    }

    /// The settings of every request to the recording's own draft, in order.
    private var recordingSaves: [String] {
        StubURLProtocol.requests.filter { $0.url?.path(percentEncoded: true) == "/api/drafts/streaming/s1/settings" }
            .map { settings($0.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }) }
    }

    // MARK: Opened again

    func testANewEntryOpenedAgainKeepsThePrivacyAndAIUsageChosenForIt() async {
        let first = await open(newEntry)
        XCTAssertEqual(shown(first), "public chat")
        type("A first line.", in: first)
        first.choosePrivacy(.private)
        first.chooseAIUsage(.off)
        await leave(first)
        XCTAssertEqual(server[""], Row(content: "A first line.", privacy: "private", aiUsage: "none"))

        let again = await open(newEntry)
        XCTAssertEqual(again.content, "A first line.")
        XCTAssertEqual(shown(again), "private none")
        await again.submit()
        XCTAssertEqual(body(of: "POST /api/nodes/")?["content"] as? String, "A first line.")
        XCTAssertEqual(sent("POST /api/nodes/"), "private none")
    }

    func testAChoiceMoreOpenThanTheDefaultsComesBackToo() async throws {
        try account("private", "chat")
        let first = await open(newEntry)
        type("A first line.", in: first)
        first.choosePrivacy(.public)
        first.chooseAIUsage(.train)
        await leave(first)
        let again = await open(newEntry)
        XCTAssertEqual(shown(again), "public train")
        await again.submit()
        XCTAssertEqual(sent("POST /api/textmode/start"), "public train")
    }

    func testAReplyOpenedAgainKeepsThem() async {
        let first = await open(reply)
        XCTAssertEqual(shown(first), "public train", "the thread's")
        type("A reply.", in: first)
        first.choosePrivacy(.private)
        first.chooseAIUsage(.off)
        await leave(first)

        let again = await open(reply)
        XCTAssertEqual(again.content, "A reply.")
        XCTAssertEqual(shown(again), "private none")
        await again.submit()
        XCTAssertEqual(sent("POST /api/nodes/"), "private none")
        XCTAssertEqual(body(of: "POST /api/nodes/")?["parent_id"] as? Int, 7)
    }

    func testAnEditOpenedAgainKeepsThem() async {
        let first = await open(edit)
        XCTAssertEqual(shown(first), "public chat", "the entry's")
        type("An entry, changed.", in: first)
        first.choosePrivacy(.private)
        first.chooseAIUsage(.off)
        await leave(first)

        let again = await open(edit)
        XCTAssertEqual(again.content, "An entry, changed.")
        XCTAssertEqual(shown(again), "private none")
        await again.submit()
        XCTAssertEqual(sent("PUT /api/nodes/9"), "private none")
    }

    // MARK: A choice counts at once

    func testAChoiceAfterTheLastLetterIsSavedAtOnce() async {
        let model = await open(newEntry)
        type("A first line.", in: model)
        await model.drafts.flush()
        XCTAssertEqual(server[""], Row(content: "A first line."))
        model.chooseAIUsage(.off)
        var saved = await eventually { server[""]?.aiUsage == "none" }
        XCTAssertTrue(saved)
        model.choosePrivacy(.private)
        saved = await eventually { server[""] == Row(content: "A first line.", privacy: "private", aiUsage: "none") }
        XCTAssertTrue(saved)
        XCTAssertEqual(saves.map(settings), ["- -", "- none", "private none"])
    }

    func testAChoiceDuringASaveOnItsWayIsSavedAfterIt() async {
        let model = await open(newEntry)
        type("A first line.", in: model)
        server.delay("POST /api/drafts/", 0.3)
        let saving = Task { await model.drafts.flush() }
        let onItsWay = await eventually { saves.count == 1 }
        XCTAssertTrue(onItsWay)
        model.chooseAIUsage(.off)
        await saving.value
        await leave(model)
        XCTAssertEqual(saves.map(settings), ["- -", "- none"])
        XCTAssertFalse(model.drafts.hasPendingChanges)
    }

    func testAChoiceThatCouldNotBeSavedGoesOutWithTheNextTry() async {
        let model = await open(newEntry)
        type("A first line.", in: model)
        await model.drafts.flush()
        server.answer("POST /api/drafts/", 500)
        model.chooseAIUsage(.off)
        let tried = await eventually { saves.count == 2 && !model.drafts.isSaving }
        XCTAssertTrue(tried)
        XCTAssertTrue(model.drafts.hasPendingChanges)
        server.answersAgain("POST /api/drafts/")
        await leave(model)
        XCTAssertEqual(server[""]?.aiUsage, "none")
        XCTAssertFalse(model.drafts.hasPendingChanges)
    }

    func testAChoiceWithoutTextWaitsForTheFirstText() async {
        let model = await open(newEntry)
        model.choosePrivacy(.private)
        await leave(model)
        XCTAssertEqual(saves.count, 0)
        XCTAssertFalse(model.hasDraft)
        type("A first line.", in: model)
        await leave(model)
        XCTAssertEqual(server[""], Row(content: "A first line.", privacy: "private"))
    }

    func testAChoiceOverAnEmptiedFormIsSavedWithTheDraftsText() async {
        let model = await open(newEntry)
        type("A first line.", in: model)
        await model.drafts.flush()
        type("", in: model)
        model.choosePrivacy(.private)
        await leave(model)
        XCTAssertEqual(server[""], Row(content: "A first line.", privacy: "private"))
    }

    func testAChoiceAloneMakesNoDraftOfAnEntry() async {
        let model = await open(edit)
        model.choosePrivacy(.private)
        await leave(model)
        XCTAssertEqual(saves.count, 0)
        await model.submit()
        XCTAssertEqual(sent("PUT /api/nodes/9"), "private chat")
    }

    // MARK: What was not chosen

    func testWhatWasNotChosenIsLeftOutAndFollowsTheAccountTheThreadAndTheEntry() async throws {
        for (config, text) in [(newEntry, "A first line."), (reply, "A reply."), (edit, "An entry, changed.")] {
            let model = await open(config)
            type(text, in: model)
            model.chooseAIUsage(.off)
            await leave(model)
        }
        XCTAssertEqual(saves.map(settings), ["- none", "- none", "- none"])
        try account("private", "chat")
        server.set(["privacy_level": "private"], of: 7)
        server.set(["privacy_level": "private"], of: 9)
        for config in [newEntry, reply, edit] {
            let model = await open(config)
            XCTAssertEqual(shown(model), "private none")
            XCTAssertFalse(model.privacyChosen)
        }
    }

    func testWhatWasChosenStaysWhenTheAccountsDefaultsChange() async throws {
        try account("public", "none")
        server[""] = Row(content: "A first line.", aiUsage: "none")
        let model = await open(newEntry)
        try account("private", "chat")
        model.followAccountDefaults()
        XCTAssertEqual(shown(model), "private none", "the AI usage was chosen, the privacy was not")
    }

    // MARK: What comes with the draft

    func testWhatCameWithTheDraftIsSavedWithItAgain() async {
        server[""] = Row(content: "A first line.", privacy: "private", aiUsage: "none")
        let model = await open(newEntry)
        await leave(model)
        XCTAssertEqual(saves.count, 0, "opening it saves nothing")
        type("A first line. A second.", in: model)
        // Discarded on another device meanwhile: the new row has them too.
        server[""] = nil
        await leave(model)
        XCTAssertEqual(server[""], Row(content: "A first line. A second.", privacy: "private", aiUsage: "none"))
    }

    func testAChoiceMadeBeforeTheDraftArrivesStaysAndIsSavedWithIt() async {
        server[""] = Row(content: "A first line.", privacy: "public", aiUsage: "train")
        server.delay("GET /api/drafts/", 0.3)
        let model = form(newEntry)
        let opening = Task { await model.start() }
        let asked = await eventually { calls.contains("GET /api/drafts/") }
        XCTAssertTrue(asked)
        model.choosePrivacy(.private)
        await opening.value
        XCTAssertEqual(model.content, "A first line.")
        XCTAssertEqual(shown(model), "private train")
        let saved = await eventually { server[""] == Row(content: "A first line.", privacy: "private", aiUsage: "train") }
        XCTAssertTrue(saved)
    }

    /// `/api/textmode/start` takes no Circles. A draft can bring it: a reply's, whose thread is gone.
    func testANewEntryIsNeverCircles() async {
        server[""] = Row(content: "A first line.", privacy: "circles")
        let new = await open(newEntry)
        XCTAssertEqual(new.privacy, .private)
        server["parent_id=7"] = Row(content: "A reply.", privacy: "circles")
        let answer = await open(reply)
        XCTAssertEqual(answer.privacy, .circles)
    }

    /// Text typed in a form that could not read its draft is saved with what the form shows.
    func testADraftThatCouldNotBeReadLendsNothing() async {
        server[""] = Row(content: "Another.", privacy: "public", aiUsage: "train")
        server.answer("GET /api/drafts/", 500)
        let model = await open(newEntry)
        type("A first line.", in: model)
        model.chooseAIUsage(.off)
        await leave(model)
        XCTAssertEqual(server[""], Row(content: "A first line.", aiUsage: "none"))
    }

    // MARK: Discard draft and Send

    func testDiscardingTheDraftForgetsTheChoice() async {
        for (config, place, start) in [(newEntry, "", "public chat"), (reply, "parent_id=7", "public train"),
                                       (edit, "node_id=9", "public chat")] {
            server[place] = Row(content: "Written.", privacy: "private", aiUsage: "none")
            let model = await open(config)
            XCTAssertEqual(shown(model), "private none")
            model.discardDraft()
            XCTAssertEqual(shown(model), start)
            var gone = await eventually { server[place] == nil }
            XCTAssertTrue(gone)
            model.chooseAIUsage(.off)
            await leave(model)
            XCTAssertNil(server[place], "a choice alone brings nothing back")

            // The row that could not be deleted keeps nothing of it either.
            type("Written again.", in: model)
            await leave(model)
            server.answer("DELETE /api/drafts/", 500)
            let deletes = calls.filter { $0 == "DELETE /api/drafts/" }.count
            model.discardDraft()
            gone = await eventually { calls.filter { $0 == "DELETE /api/drafts/" }.count > deletes }
            XCTAssertTrue(gone)
            type("And again.", in: model)
            await leave(model)
            XCTAssertEqual(server[place], Row(content: "And again."))
            server.answersAgain("DELETE /api/drafts/")
        }
    }

    func testTheNextEntryStartsAfresh() async {
        let model = await open(newEntry)
        type("A first line.", in: model)
        model.choosePrivacy(.private)
        model.chooseAIUsage(.off)
        await model.submit()
        XCTAssertEqual(shown(model), "private none", "what was sent, while the form closes")
        XCTAssertNil(server[""])
        model.chooseAIUsage(.train)
        await leave(model)
        XCTAssertNil(server[""], "nothing is saved after the send")
        let next = await open(newEntry)
        XCTAssertEqual(shown(next), "public chat")
    }

    func testARefusedSendKeepsTheChoice() async {
        let model = await open(newEntry)
        type("A first line.", in: model)
        model.choosePrivacy(.private)
        model.chooseAIUsage(.off)
        await leave(model)
        server.answer("POST /api/nodes/", 500)
        await model.submit()
        XCTAssertNotNil(model.error)
        XCTAssertEqual(shown(model), "private none")
        XCTAssertEqual(server[""], Row(content: "A first line.", privacy: "private", aiUsage: "none"))
        type("A first line. A second.", in: model)
        await leave(model)
        XCTAssertEqual(server[""], Row(content: "A first line. A second.", privacy: "private", aiUsage: "none"))
    }

    func testNoAutomaticReplyIsAskedUnderAnEntryAtNone() async {
        for agentic in [true, false] {
            server[""] = Row(content: "A first line.", privacy: "private", aiUsage: "none")
            let model = await open(newEntry)
            model.useAgenticPrompt = agentic
            await model.submit()
            XCTAssertNil(model.error)
        }
        XCTAssertEqual(calls.filter { $0.hasPrefix("POST ") }, ["POST /api/nodes/", "POST /api/nodes/"])
    }

    // MARK: An older edit

    private let olderEdit: [String: Any] = ["older_than_entry": true, "entry_updated_at": "2026-12-24T11:00:00Z"]

    func testAnOlderEditBringsItsSettingsOnceItIsUsed() async {
        server["node_id=9"] = Row(content: "An older edit.", privacy: "private", aiUsage: "none")
        server.add(olderEdit, to: "node_id=9")
        let model = await open(edit)
        XCTAssertEqual(model.content, "An entry.")
        XCTAssertEqual(shown(model), "public chat", "only offered")
        XCTAssertEqual(saves.count, 0)
        model.useOlderDraft()
        XCTAssertEqual(model.content, "An older edit.")
        XCTAssertEqual(shown(model), "private none")
        await leave(model)
        XCTAssertEqual(settings(saves.last), "private none")
        await model.submit()
        XCTAssertEqual(sent("PUT /api/nodes/9"), "private none")
    }

    func testAnOlderEditBesideWhatWasTypedSinceKeepsItsOwn() async throws {
        server["node_id=9"] = Row(content: "Typed since.", aiUsage: "none")
        server.add(["older_draft": ["id": 3, "content": "An older edit.", "updated_at": "2026-12-23T10:00:00Z",
                                    "privacy_level": "private", "ai_usage": NSNull()],
                    "entry_updated_at": "2026-12-24T09:00:00Z"], to: "node_id=9")
        let model = await open(edit)
        XCTAssertEqual(model.content, "Typed since.")
        XCTAssertEqual(shown(model), "public none")
        XCTAssertEqual(try XCTUnwrap(model.olderDraft).chosen, ChosenSettings(privacy: .private))
    }

    func testAChoiceInTheFormStaysWhenTheOlderEditIsUsed() async {
        server["node_id=9"] = Row(content: "An older edit.", privacy: "public", aiUsage: "none")
        server.add(olderEdit, to: "node_id=9")
        let model = await open(edit)
        model.choosePrivacy(.private)
        model.useOlderDraft()
        XCTAssertEqual(shown(model), "private none")
        await leave(model)
        XCTAssertEqual(settings(saves.last), "private none")
    }

    func testARefusedEditIsKeptWithItsSettings() async {
        server.answer("PUT /api/nodes/9", 409, #"{"error":"There's a newer version of this text","code":"content_changed"}"#)
        let model = await open(edit)
        type("An entry, changed.", in: model)
        model.choosePrivacy(.private)
        await leave(model)
        // Saved on another device, which deletes the entry's drafts.
        server["node_id=9"] = nil
        await model.submit()
        XCTAssertTrue(model.newerVersion)
        XCTAssertEqual(server["node_id=9"], Row(content: "An entry, changed.", privacy: "private"))
    }

    // MARK: Somebody else's thread, recordings

    func testAReplyUnderSomeoneElsesPublicEntryStaysPublic() async {
        server.set(["user": ["id": 8, "username": "other"]], of: 7)
        server["parent_id=7"] = Row(content: "A reply.", privacy: "private", aiUsage: "none")
        let model = await open(reply)
        XCTAssertTrue(model.lockPrivacy)
        XCTAssertEqual(model.effectivePrivacy, .public)
        await model.submit()
        XCTAssertEqual(sent("POST /api/nodes/"), "public none")
    }

    /// A recording left behind: its text comes with the settings the server answers for it.
    func testARecoveredRecordingComesBackWithItsSettings() async {
        server[""] = Row(content: "", privacy: "private")
        server.add(["session_id": "s1", "has_stored_chunks": true], to: "")
        server.answer("POST /api/drafts/streaming/s1/transcribe-remaining", 200, "{}")
        server.answer("GET /api/drafts/streaming/s1/status", 200,
                      #"{"session_id":"s1","streaming_status":"completed","content":"Spoken.","completed_chunks":1,"failed_chunks":0,"chunks":[]}"#)
        let model = await open(newEntry)
        await recover(model)
        XCTAssertEqual(model.content, "Spoken.")
        XCTAssertEqual(shown(model), "private chat")
        await leave(model)
        XCTAssertEqual(server[""], Row(content: "Spoken.", privacy: "private"))
        XCTAssertEqual(recordingSaves, [], "its draft has them")
    }

    func testARecordingThatIsNotRecoveredBringsNothing() async {
        server[""] = Row(content: "", privacy: "private", aiUsage: "none")
        server.add(["session_id": "s1", "has_stored_chunks": true], to: "")
        server.answer("POST /api/drafts/streaming/s1/transcribe-remaining", 409)
        let model = await open(newEntry)
        await recover(model)
        XCTAssertEqual(shown(model), "public chat")
        XCTAssertFalse(model.privacyChosen)
        XCTAssertNil(model.streamingSessionId)
    }

    func testAChoiceDuringARecordingIsSavedWithTheTypedTextAndThenWithTheTranscript() async {
        server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
        let model = await open(newEntry)
        type("Typed.", in: model)
        await model.drafts.flush()
        model.dictationStarted()
        model.dictationSession("s1")
        model.dictationTranscript("Spoken")
        model.choosePrivacy(.private)
        let saved = await eventually { server[""] == Row(content: "Typed.", privacy: "private") && !recordingSaves.isEmpty }
        XCTAssertTrue(saved)
        XCTAssertEqual(recordingSaves, ["private -"], "both have a draft of their own")
        model.dictationFinished(sessionId: "s1", transcript: "Spoken.")
        await leave(model)
        XCTAssertEqual(server[""], Row(content: "Typed.\n\nSpoken.", privacy: "private"))
    }

    // MARK: Before a recording's text is in

    func testAChoiceDuringADictationGoesToTheRecordingsOwnDraftAtOnce() async {
        server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
        let model = await open(newEntry)
        model.chooseAIUsage(.train)
        model.dictationStarted()
        model.dictationSession("s1")
        try? await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(recordingSaves, [], "it was started with what was chosen before")
        model.choosePrivacy(.private)
        let first = await eventually { recordingSaves == ["private train"] }
        XCTAssertTrue(first)
        model.chooseAIUsage(.off)
        let second = await eventually { recordingSaves == ["private train", "private none"] }
        XCTAssertTrue(second)
        XCTAssertEqual(saves.count, 0, "there is no text yet")
        XCTAssertEqual(shown(model), "private none")

        // The text is in: from now on a choice goes with it.
        model.dictationFinished(sessionId: "s1", transcript: "Spoken.")
        model.choosePrivacy(.public)
        let saved = await eventually { server[""] == Row(content: "Spoken.", privacy: "public", aiUsage: "none") }
        XCTAssertTrue(saved)
        XCTAssertEqual(recordingSaves.count, 2)
    }

    func testAChoiceBeforeTheRecordingIsOpenIsSentOnceItIs() async {
        server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
        let model = await open(newEntry)
        model.dictationStarted()
        model.choosePrivacy(.private)
        try? await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(recordingSaves, [])
        model.dictationSession("s1")
        let sent = await eventually { recordingSaves == ["private -"] }
        XCTAssertTrue(sent)
    }

    func testAChoiceTheRecordingDidNotTakeIsSentAgainUntilItDoes() async {
        server.answer("POST /api/drafts/streaming/s1/settings", 503)
        app.recordingSettings.again = 0.05
        let model = await open(newEntry)
        model.dictationStarted()
        model.dictationSession("s1")
        model.chooseAIUsage(.off)
        let again = await eventually { recordingSaves.count >= 2 }
        XCTAssertTrue(again)
        server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
        await app.recordingSettings.arrived()
        let sent = recordingSaves
        XCTAssertEqual(Set(sent), ["- none"])
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(recordingSaves.count, sent.count, "it is there")
    }

    /// 404: an entry already, discarded, or a server that doesn't know the request.
    func testAChoiceRefusedForTheRecordingIsNotSentAgainAndGoesWithTheText() async {
        for status in [400, 402, 403, 404] {
            server[""] = nil
            server.answer("POST /api/drafts/streaming/s1/settings", status)
            let before = recordingSaves.count
            app.recordingSettings.again = 0.05
            let model = await open(newEntry)
            model.dictationStarted()
            model.dictationSession("s1")
            model.choosePrivacy(.private)
            await app.recordingSettings.arrived()
            try? await Task.sleep(nanoseconds: 200_000_000)
            XCTAssertEqual(recordingSaves.count, before + 1, "\(status)")
            XCTAssertEqual(shown(model), "private chat", "\(status)")
            // Another choice is asked for once more: it may be one the server takes.
            model.chooseAIUsage(.off)
            await app.recordingSettings.arrived()
            XCTAssertEqual(recordingSaves.last, "private none", "\(status)")
            model.dictationFinished(sessionId: "s1", transcript: "Spoken.")
            await leave(model)
            XCTAssertEqual(server[""], Row(content: "Spoken.", privacy: "private", aiUsage: "none"), "\(status)")
            XCTAssertEqual(recordingSaves.count, before + 2, "\(status)")
        }
    }

    /// What was chosen before the form let go of a recording still arrives there. What is chosen
    /// later is for the form's text, which is another one unless the recording's came in. One
    /// that failed is still there, and a stricter choice is for it too.
    func testAChoiceStillOnItsWayArrivesHoweverTheRecordingEndsForTheForm() async {
        let text = #"{"session_id":"s1","streaming_status":"completed","content":"Spoken.","completed_chunks":1,"failed_chunks":0,"chunks":[]}"#
        let live = #"{"session_id":"s1","streaming_status":"recording","live":true,"content":"","chunks":[]}"#
        let endings: [(String, (NodeFormModel) async -> Void)] = [
            ("failed", { $0.dictationFailed("Streaming transcription failed", spendCapped: false) }),
            ("continued elsewhere", {
                $0.dictationOver()
                $0.dictationFailed(RecordingDevice.takenOverMessage, spendCapped: false)
            }),
            ("left behind", { $0.dictationLeft() }),
            ("its text discarded", {
                $0.dictationFinished(sessionId: "s1", transcript: "Spoken.")
                $0.discardDraft()
                await $0.drafts.delete()
            }),
            ("another device records it", { [server] in
                server?[""] = Row(content: "")
                server?.add(["session_id": "s1", "has_stored_chunks": true], to: "")
                server?.answer("GET /api/drafts/streaming/s1/status", 200, live)
                await $0.start()
                await self.recover($0)
            }),
            ("its text in the box", { [server] in
                server?[""] = Row(content: "")
                server?.add(["session_id": "s1", "has_stored_chunks": true], to: "")
                server?.answer("GET /api/drafts/streaming/s1/status", 200, text)
                await $0.start()
                await self.recover($0)
            }),
        ]
        server.answer("POST /api/drafts/streaming/s1/transcribe-remaining", 200, "{}")
        app.recordingSettings.again = 0.05
        for (name, end) in endings {
            let recovers = ["another device records it", "its text in the box"].contains(name)
            server[""] = nil
            server.answer("POST /api/drafts/streaming/s1/settings", 503)
            let before = recordingSaves.count
            let model = form(newEntry)
            if !recovers {
                await model.start()
                model.dictationStarted()
                model.dictationSession("s1")
            }
            model.choosePrivacy(.private)
            await end(model)
            let asked = await eventually { recordingSaves.count > before + 1 }
            XCTAssertTrue(asked, name)
            let textIsIn = model.content == "Spoken."
            XCTAssertEqual(textIsIn, name == "its text in the box", name)
            model.chooseAIUsage(.off)
            server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
            await app.recordingSettings.arrived()
            // With its text in the box the choice that arrives last is the newest one.
            XCTAssertEqual(recordingSaves.last, textIsIn || name == "failed" ? "private none" : "private -", name)
            let sent = recordingSaves.count
            model.chooseAIUsage(.train)
            type("The next text.", in: model)
            await leave(model)
            await app.recordingSettings.arrived()
            XCTAssertEqual(server[""], Row(content: "The next text.", privacy: name == "its text discarded" ? nil : "private",
                                           aiUsage: "train"), name)
            XCTAssertEqual(recordingSaves.count, sent, name)
        }
    }

    // MARK: Discard draft while a recording's text is still to come

    /// The typed text goes, for good. The recording goes on with what was chosen.
    func testDiscardingTheTypedTextDuringADictationKeepsTheChoice() async throws {
        try account("public", "chat", craftMode: false)
        server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
        server.answer("POST /api/drafts/streaming/s1/save-as-node", 201, #"{"id":20}"#)
        server[""] = Row(content: "Typed.", privacy: "private")
        let model = await open(WriteNewEntrySheet.config(craftMode: false))
        model.dictationStarted()
        model.dictationSession("s1")
        model.chooseAIUsage(.off)
        await model.drafts.flush()
        model.dictationTranscript("Spoken")
        XCTAssertEqual(model.content, "Typed.\n\nSpoken")

        model.discardDraft()
        await model.drafts.delete()
        XCTAssertEqual(model.content, "")
        XCTAssertFalse(model.hasDraft)
        XCTAssertEqual(shown(model), "private none")
        XCTAssertTrue(model.showsSelectors)
        XCTAssertNil(server[""])
        model.chooseAIUsage(.chat)
        model.chooseAIUsage(.off)
        await model.drafts.flush()
        XCTAssertNil(server[""], "a choice doesn't save the discarded text again")
        await app.recordingSettings.arrived()
        XCTAssertEqual(recordingSaves.last, "private none")

        model.dictationTranscript("Spoken.")
        XCTAssertEqual(model.content, "Spoken.")
        model.dictationFinished(sessionId: "s1", transcript: "Spoken.")
        await model.drafts.flush()
        XCTAssertEqual(server[""], Row(content: "Spoken.", privacy: "private", aiUsage: "none"))
        XCTAssertEqual(shown(model), "private none")
        await model.submit()
        XCTAssertEqual(sent("POST /api/drafts/streaming/s1/save-as-node"), "private none")
    }

    /// Of a recording left behind that is turned into text: with the settings it was recorded with.
    func testDiscardingTheTypedTextDuringARecoveryKeepsTheRecordingsSettings() async {
        server[""] = Row(content: "", aiUsage: "none")
        server.add(["session_id": "s1", "has_stored_chunks": true], to: "")
        server.answer("POST /api/drafts/streaming/s1/transcribe-remaining", 200, "{}")
        server.answer("GET /api/drafts/streaming/s1/status", 200,
                      #"{"session_id":"s1","streaming_status":"completed","content":"Spoken.","completed_chunks":1,"failed_chunks":0,"chunks":[]}"#)
        server.delay("GET /api/drafts/streaming/s1/status", 0.5)
        let model = await open(newEntry)
        let recovering = Task { await recover(model) }
        let taken = await eventually { shown(model) == "public none" }
        XCTAssertTrue(taken)
        type("Typed.", in: model)
        model.discardDraft()
        XCTAssertEqual(shown(model), "public none")
        XCTAssertEqual(model.content, "")
        await recovering.value
        XCTAssertEqual(model.content, "Spoken.")
        XCTAssertEqual(shown(model), "public none")
        await leave(model)
        XCTAssertEqual(server[""], Row(content: "Spoken.", aiUsage: "none"))
        XCTAssertEqual(saves.map(settings), ["- none"], "its own None is not cleared")
    }

    func testAChoiceStillOnItsWayArrivesWhenTheFormIsClosed() async {
        server.answer("POST /api/drafts/streaming/s1/settings", 503)
        app.recordingSettings.again = 0.05
        var model: NodeFormModel? = await open(newEntry)
        weak var closed = model
        model?.dictationStarted()
        model?.dictationSession("s1")
        model?.chooseAIUsage(.off)
        model?.dictationLeft()
        if let model { await leave(model) }
        model = nil
        let gone = await eventually { closed == nil }
        XCTAssertTrue(gone)

        // Its text comes into the next form: what was chosen for it stands there, and a choice
        // made there before arrives with it.
        server[""] = Row(content: "")
        server.add(["session_id": "s1", "has_stored_chunks": true], to: "")
        server.answer("POST /api/drafts/streaming/s1/transcribe-remaining", 200, "{}")
        server.answer("GET /api/drafts/streaming/s1/status", 200,
                      #"{"session_id":"s1","streaming_status":"completed","content":"Spoken.","chunks":[]}"#)
        let next = await open(newEntry)
        next.choosePrivacy(.private)
        XCTAssertEqual(shown(next), "private chat")
        await recover(next)
        XCTAssertEqual(shown(next), "private none")
        server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
        await app.recordingSettings.arrived()
        XCTAssertEqual(recordingSaves.last, "private none")
    }

    func testNothingIsOnItsWayAfterSigningOut() async {
        server.answer("POST /api/drafts/streaming/s1/settings", 503)
        app.recordingSettings.again = 0.05
        let model = await open(newEntry)
        model.dictationStarted()
        model.dictationSession("s1")
        model.chooseAIUsage(.off)
        await app.signOutLocally()
        await app.recordingSettings.arrived()
        let sent = recordingSaves.count
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(recordingSaves.count, sent)
    }

    /// The next text is an entry of its own, not the discarded recording's.
    func testAfterDiscardingADictatedTextTheNextOneIsSentAsTyped() async {
        let model = form(reply)
        await model.start()
        model.dictationStarted()
        model.dictationSession("s1")
        model.dictationFinished(sessionId: "s1", transcript: "Spoken.")
        model.discardDraft()
        type("Typed.", in: model)
        await model.submit()
        XCTAssertNil(model.error)
        XCTAssertEqual(body(of: "POST /api/nodes/")?["content"] as? String, "Typed.")
        XCTAssertFalse(calls.contains { $0.hasSuffix("/save-as-node") })
    }

    /// Loore has it, and its text may still come, here or in the next form. A choice made by then
    /// may be for another text: it makes the recording stricter, never more open.
    func testARecordingWithoutItsTextTakesOnlyAStricterChoice() async {
        server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
        /// What the recording gets of a choice.
        func got(_ choose: () -> Void) async -> String? {
            let before = recordingSaves.count
            choose()
            await app.recordingSettings.arrived()
            return recordingSaves.count > before ? recordingSaves.last : nil
        }
        let dictated = await open(newEntry)
        dictated.dictationStarted()
        dictated.dictationSession("s1")
        dictated.dictationFailed("Streaming transcription failed", spendCapped: false)
        var its = await got { dictated.chooseAIUsage(.train) }
        XCTAssertNil(its, "it was recorded with Chat")
        its = await got { dictated.chooseAIUsage(.off) }
        XCTAssertEqual(its, "- none")
        its = await got { dictated.chooseAIUsage(.chat) }
        XCTAssertNil(its)
        its = await got { dictated.choosePrivacy(.private) }
        XCTAssertEqual(its, "private -")
        type("Another text.", in: dictated)
        its = await got { dictated.choosePrivacy(.public) }
        XCTAssertNil(its)
        await dictated.drafts.flush()
        XCTAssertEqual(server[""], Row(content: "Another text.", privacy: "public", aiUsage: "chat"))
        dictated.discardDraft()
        let gone = await eventually { server[""] == nil }
        XCTAssertTrue(gone)
        its = await got { dictated.chooseAIUsage(.off) }
        XCTAssertNil(its, "the form begins afresh")

        // It never began.
        dictated.dictationStarted()
        dictated.dictationFailed("Could not start recording.", spendCapped: false)
        its = await got { dictated.choosePrivacy(.private) }
        XCTAssertNil(its)

        // No words were heard in it: its settings stand in the form, which would send it with its audio.
        // Where it can't be asked for its text it isn't this form's: it is on offer as before.
        let failed = #"{"session_id":"s1","streaming_status":"failed","content":"","chunks":[]}"#
        server.answer("GET /api/drafts/streaming/s1/status", 200, failed)
        for status in [200, 500] {
            server[""] = Row(content: "", privacy: "private")
            server.add(["session_id": "s1", "has_stored_chunks": true], to: "")
            server.answer("POST /api/drafts/streaming/s1/transcribe-remaining", status, "{}")
            let model = await open(newEntry)
            await recover(model)
            XCTAssertFalse(model.isRecoveringAudio)
            XCTAssertEqual(shown(model), status == 200 ? "private chat" : "public chat", "\(status)")
            its = await got { model.choosePrivacy(.public) }
            XCTAssertNil(its, "\(status)")
            its = await got { model.chooseAIUsage(.off) }
            XCTAssertEqual(its, status == 200 ? "- none" : nil, "\(status)")
            XCTAssertEqual(model.offer == nil, status == 200, "\(status)")
        }
    }

    /// Its first minutes are text already. Saved as a typed draft they would hide the rest.
    func testAChoiceWhileTheRestIsTurnedIntoTextSavesNoDraftOfTheFirstPart() async {
        server[""] = Row(content: "The first part", privacy: "private")
        server.add(["session_id": "s1", "has_stored_chunks": true], to: "")
        server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
        server.answer("POST /api/drafts/streaming/s1/transcribe-remaining", 200, "{}")
        server.answer("GET /api/drafts/streaming/s1/status", 200,
                      #"{"session_id":"s1","streaming_status":"recording","content":"The first part","chunks":[]}"#)
        let model = await open(newEntry)
        let recovering = Task { await recover(model) }
        let come = await eventually { model.content == "The first part" }
        XCTAssertTrue(come)
        XCTAssertEqual(shown(model), "private chat")
        model.chooseAIUsage(.off)
        await leave(model)
        await app.recordingSettings.arrived()
        XCTAssertEqual(saves.count, 0)
        XCTAssertEqual(recordingSaves, ["private none"])
        server.answer("GET /api/drafts/streaming/s1/status", 200,
                      #"{"session_id":"s1","streaming_status":"completed","content":"The first part, and the rest.","chunks":[]}"#)
        await recovering.value
        XCTAssertEqual(model.content, "The first part, and the rest.")
        await leave(model)
        XCTAssertEqual(saves.map(settings), ["private none"])
    }

    /// Nor does one whose text was discarded or sent.
    func testAFinishedRecordingTakesNoLaterChoice() async {
        server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
        server.answer("POST /api/drafts/streaming/s1/save-as-node", 201, #"{"id":20}"#)
        for sends in [false, true] {
            let model = await open(newEntry)
            model.dictationStarted()
            model.dictationSession("s1")
            model.dictationFinished(sessionId: "s1", transcript: "Spoken.")
            if sends { await model.submit() } else { model.discardDraft() }
            model.chooseAIUsage(.off)
            await leave(model)
        }
        XCTAssertTrue(calls.contains("POST /api/drafts/streaming/s1/save-as-node"))
        XCTAssertEqual(recordingSaves, [])
    }

    func testOneRequestAtATimeWithTheNewestChoiceNext() async {
        server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
        server.delay("POST /api/drafts/streaming/s1/settings", 0.3)
        let model = await open(newEntry)
        model.dictationStarted()
        model.dictationSession("s1")
        model.chooseAIUsage(.off)
        let first = await eventually { recordingSaves == ["- none"] }
        XCTAssertTrue(first)
        model.chooseAIUsage(.train)
        model.chooseAIUsage(.chat)
        try? await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(recordingSaves.count, 1, "the first is not answered yet")
        await app.recordingSettings.arrived()
        XCTAssertEqual(recordingSaves, ["- none", "- chat"])
    }

    /// Continued on another device, or found there when it was to be recovered here.
    func testAnotherDevicesRecordingTakesNoChoiceFromHere() async {
        server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
        let model = await open(newEntry)
        model.dictationStarted()
        model.dictationSession("s1")
        model.dictationOver()
        model.dictationFailed(RecordingDevice.takenOverMessage, spendCapped: false)
        try? await Task.sleep(nanoseconds: 100_000_000)
        model.choosePrivacy(.private)
        try? await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(recordingSaves, [])
        XCTAssertEqual(shown(model), "private chat")

        server[""] = Row(content: "")
        server.add(["session_id": "s1", "has_stored_chunks": true], to: "")
        server.answer("POST /api/drafts/streaming/s1/transcribe-remaining", 200, "{}")
        server.answer("GET /api/drafts/streaming/s1/status", 200,
                      #"{"session_id":"s1","streaming_status":"recording","live":true,"content":"Still speaking","chunks":[]}"#)
        let opened = await open(newEntry)
        await recover(opened)
        XCTAssertEqual(opened.content, "")
        XCTAssertNil(opened.streamingSessionId)
        opened.choosePrivacy(.private)
        try? await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(recordingSaves, [])
    }

    /// Chosen before the recording was known to the form, and while its text is made.
    func testAChoiceDuringARecoveryGoesToTheRecordingsOwnDraft() async {
        server[""] = Row(content: "", privacy: "private")
        server.add(["session_id": "s1", "has_stored_chunks": true], to: "")
        server.delay("GET /api/drafts/", 0.3)
        server.answer("POST /api/drafts/streaming/s1/transcribe-remaining", 200, "{}")
        server.delay("POST /api/drafts/streaming/s1/transcribe-remaining", 0.5)
        server.answer("POST /api/drafts/streaming/s1/settings", 200, "{}")
        server.answer("GET /api/drafts/streaming/s1/status", 200,
                      #"{"session_id":"s1","streaming_status":"completed","content":"Spoken.","completed_chunks":1,"failed_chunks":0,"chunks":[]}"#)
        server.delay("GET /api/drafts/streaming/s1/status", 0.3)
        let model = form(newEntry)
        let opening = Task { await model.start() }
        let asked = await eventually { calls.contains("GET /api/drafts/") }
        XCTAssertTrue(asked)
        model.chooseAIUsage(.off)
        await opening.value
        await recover(model)
        XCTAssertEqual(recordingSaves, ["private none"], "with what the recording brought")
        XCTAssertEqual(model.content, "Spoken.")
        XCTAssertEqual(shown(model), "private none")
        await leave(model)
        XCTAssertEqual(server[""], Row(content: "Spoken.", privacy: "private", aiUsage: "none"))
    }

    // MARK: Without craft mode

    /// The person sees what will be used, and can change it, until Discard draft.
    func testTheSimplifiedFormShowsItsSelectorsForADraftThatBringsASetting() async throws {
        try account("public", "chat", craftMode: false)
        server[""] = Row(content: "A first line.", aiUsage: "none")
        let model = await open(WriteNewEntrySheet.config(craftMode: false))
        XCTAssertEqual(shown(model), "public none")
        XCTAssertTrue(model.showsSelectors)
        XCTAssertNil(model.hiddenPrivacyNotice, "the selector shows Public")
        XCTAssertEqual(model.audioDisabledReason, NodeFormModel.aiOffReason)
        XCTAssertFalse(model.showsAgenticToggles)
        model.chooseAIUsage(.chat)
        XCTAssertNil(model.audioDisabledReason)
        XCTAssertFalse(model.showsAgenticToggles)
        model.discardDraft()
        XCTAssertFalse(model.showsSelectors)
        XCTAssertEqual(shown(model), "public chat")
        XCTAssertEqual(model.hiddenPrivacyNotice, NodeFormModel.publicEntryNotice)
    }

    func testADraftWithoutSettingsLeavesTheSimplifiedFormAsItIs() async throws {
        try account("public", "chat", craftMode: false)
        server[""] = Row(content: "A first line.")
        let model = await open(WriteNewEntrySheet.config(craftMode: false))
        XCTAssertEqual(model.content, "A first line.")
        XCTAssertFalse(model.showsSelectors)
        XCTAssertEqual(shown(model), "public chat")
        XCTAssertEqual(model.hiddenPrivacyNotice, NodeFormModel.publicEntryNotice)
    }
}
