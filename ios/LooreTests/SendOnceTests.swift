import XCTest
@testable import Loore

/// Send pressed again after a lost answer saves the entry once (#1008, `docs/SEND-ONCE.md`).
/// The server here saves an entry before it answers and can cut the answer off; like Loore's,
/// it knows a press by its key together with the place, the text and the settings.
@MainActor
final class SendOnceTests: StubbedAppTestCase {
    /// Asked from the network's own thread.
    private final class Server: @unchecked Sendable {
        struct Send { let path: String; let body: [String: String]; let raw: Data; let keysOnThePhone: [String] }
        private let lock = NSRecursiveLock()
        private var _saved: [(id: Int, press: [String])] = []
        private var _sends: [Send] = []
        private var _keysAtDelete: [[String]] = []
        private var _next: [(StubResponse) -> StubResponse] = []
        private var _draft: String?
        private var _draftAnswer: StubResponse?
        private var _refusesReplies = false
        private var _deleteAnswer: ((Server) -> StubResponse)?
        let keys: () -> [String]

        init(keys: @escaping () -> [String]) { self.keys = keys }

        private func safely<T>(_ work: () -> T) -> T { lock.lock(); defer { lock.unlock() }; return work() }
        var saved: Int { safely { _saved.count } }
        var sends: [Send] { safely { _sends } }
        var sentKeys: [String?] { sends.map { $0.body["send_key"] } }
        /// The keys the phone held each time a saved entry's draft was deleted.
        var keysAtDelete: [[String]] { safely { _keysAtDelete } }
        /// How the server treats the next entries, in order; then each answer arrives.
        func treatNext(_ how: @escaping (StubResponse) -> StubResponse) { safely { _next.append(how) } }
        /// The place's draft, as `GET /api/drafts/` gives it.
        var draft: String? { get { safely { _draft } } set { safely { _draft = newValue } } }
        /// Instead of the usual answer to `GET /api/drafts/`.
        var draftAnswer: StubResponse? { get { safely { _draftAnswer } } set { safely { _draftAnswer = newValue } } }
        /// The automatic reply can't be asked for.
        var refusesReplies: Bool { get { safely { _refusesReplies } } set { safely { _refusesReplies = newValue } } }
        /// Instead of the usual answer to `DELETE /api/drafts/`.
        func answerDelete(_ how: ((Server) -> StubResponse)?) { safely { _deleteAnswer = how } }
        func clear() { safely { _saved = []; _sends = []; _keysAtDelete = []; _next = []; _draft = nil } }

        func answer(_ request: URLRequest) -> StubResponse {
            safely {
                let path = request.url?.path(percentEncoded: true) ?? "", method = request.httpMethod ?? ""
                let makesEntry = path == "/api/nodes/" || path == "/api/textmode/start" || path.hasSuffix("/save-as-node")
                    || path == "/api/textmode/from-node/10"
                if method == "POST", makesEntry {
                    let send = Send(path: path, body: Self.fields(request), raw: request.httpBody ?? Data(),
                                    keysOnThePhone: keys())
                    _sends.append(send)
                    let answer = save(send)
                    return _next.isEmpty ? answer : _next.removeFirst()(answer)
                }
                if path.hasSuffix("/llm") {
                    return _refusesReplies ? .json(500, "{}") : .json(202, #"{"node_id":99,"status":"pending"}"#)
                }
                if method == "GET", path == "/api/nodes/7" {
                    return .json(200, #"{"id":7,"content":"entry","node_type":"user","privacy_level":"private","ai_usage":"chat","child_count":0,"children":[],"ancestors":[]}"#)
                }
                if path.hasSuffix("/transcription-status") { return .json(200, #"{"status":"failed","error":"No speech."}"#) }
                if method == "GET", path == "/api/drafts/" {
                    if let _draftAnswer { return _draftAnswer }
                    guard let _draft else { return .json(404, #"{"error":"No draft"}"#) }
                    return .json(200, #"{"id":3,"content":"\#(_draft)","updated_at":"2026-12-24T06:00:00Z"}"#)
                }
                if method == "DELETE" {
                    _keysAtDelete.append(keys())
                    if let _deleteAnswer { return _deleteAnswer(self) }
                    _draft = nil
                    return .json(200, "{}")
                }
                return .json(404, "{}")
            }
        }

        private func save(_ send: Send) -> StubResponse {
            let agentic = send.path.hasPrefix("/api/textmode/") ? "1" : send.body["agentic"] ?? "0"
            let press = ["send_key", "parent_id", "content", "privacy_level", "ai_usage", "entry"]
                .map { send.body[$0] ?? "-" } + [agentic]
            var id = _saved.first { $0.press == press }?.id
            if id == nil || send.body["send_key"] == nil {
                id = 30 + _saved.count
                _saved.append((id!, press))
            }
            return .json(send.path.hasPrefix("/api/textmode/") ? 202 : 201,
                         #"{"id":\#(id!),"user_node_id":\#(id!),"tip_id":\#(id!),"content":"","node_type":"user","privacy_level":"private"}"#)
        }

        /// A JSON body's fields as text, or a multipart form's.
        private static func fields(_ request: URLRequest) -> [String: String] {
            let data = request.httpBody ?? Data()
            if let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                return json.compactMapValues { $0 is NSNull ? nil : "\($0)" }
            }
            var fields: [String: String] = [:]
            for part in String(decoding: data, as: UTF8.self).components(separatedBy: "\r\n--") {
                guard let name = part.range(of: #"(?<= name=")[^"]+"#, options: .regularExpression),
                      let body = part.range(of: "\r\n\r\n") else { continue }
                fields[String(part[name])] = String(part[body.upperBound...])
            }
            return fields
        }
    }

    private var server: Server!
    private var opened: [NodeFormResult] = []

    override func setUp() async throws {
        try await super.setUp()
        let defaults = self.defaults!
        server = Server { defaults.dictionaryRepresentation().filter { $0.key.hasPrefix("loore_send_key") }.values.map { "\($0)" } }
        StubURLProtocol.install { [server = server!] in server.answer($0) }
        opened = []
    }

    /// The connection is lost while the answer is on its way.
    private let lost: (StubResponse) -> StubResponse = { answer in
        var answer = answer
        answer.chunks = [Data("{".utf8)]
        answer.failWith = URLError(.networkConnectionLost)
        return answer
    }

    private func form(_ config: NodeFormConfig, recorded: Bool = false) -> NodeFormModel {
        let model = NodeFormModel(config: config, app: app, defaults: defaults)
        model.onSuccess = { [unowned self] in opened.append($0) }
        if recorded { model.writing.sessionId = "s1" }
        return model
    }

    /// What the form still had on its way is done: the draft of a saved entry is deleted, then the
    /// phone's copy of its key.
    private func settled(_ model: NodeFormModel) async {
        await app.writings.arrived(at: model.writing.place)
        for _ in 0..<100 where !server.keys().isEmpty { try? await Task.sleep(nanoseconds: 10_000_000) }
    }

    /// The app is ended and started again.
    private func restart() throws {
        app = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(), defaults: defaults)
        app.useForTesting(api: makeStubbedClient(environment: .local), user: try decode(CurrentUser.self, Self.userJSON))
    }

    private let writeNewEntry = WriteNewEntrySheet.config(craftMode: true)
    private let reply = NodeFormConfig(parentId: 7)
    private let saveAsNode = "/api/drafts/streaming/s1/save-as-node"
    private func textMode(craftMode: Bool = false, glean: Bool = false) -> NodeFormConfig {
        var config = NodeFormConfig(parentId: nil, hidePowerFeatures: !craftMode, hideAudioUpload: !craftMode)
        config.submitOverride = { [app = app!, defaults = defaults!] in
            try await TextModeView.submit($0, app: app, glean: glean, defaults: defaults)
        }
        return config
    }

    /// The reply form under a gleaning or a reading (`ThreadModel.submitReadReply`).
    private func readReply() -> NodeFormConfig {
        let thread = ThreadModel(nodeId: 10, awaitLLM: nil, app: app)
        var config = NodeFormConfig(parentId: 10)
        config.submitOverride = { try await thread.submitReadReply($0, autoGenerate: true) }
        return config
    }

    private struct Form {
        let name: String, route: String, config: NodeFormConfig
        var recorded = false, aiOff = false
    }

    /// Every form of the app that makes an entry.
    private func forms() -> [Form] {
        [Form(name: "Write", route: "/api/textmode/start", config: writeNewEntry),
         Form(name: "Write, AI usage None", route: "/api/nodes/", config: writeNewEntry, aiOff: true),
         Form(name: "Write, recorded", route: saveAsNode, config: writeNewEntry, recorded: true),
         Form(name: "Text mode", route: "/api/textmode/start", config: textMode()),
         Form(name: "Text mode, AI usage None", route: "/api/nodes/", config: textMode(craftMode: true), aiOff: true),
         Form(name: "Text mode, recorded", route: saveAsNode, config: textMode(), recorded: true),
         Form(name: "Text mode, recorded, None", route: saveAsNode, config: textMode(craftMode: true), recorded: true, aiOff: true),
         Form(name: "Glean", route: "/api/textmode/start", config: textMode(glean: true)),
         Form(name: "a reply", route: "/api/nodes/", config: reply),
         Form(name: "a reply, recorded", route: saveAsNode, config: reply, recorded: true),
         Form(name: "under a gleaning", route: "/api/textmode/from-node/10", config: readReply()),
         Form(name: "under a gleaning, None", route: "/api/nodes/", config: readReply(), aiOff: true),
         Form(name: "under a gleaning, recorded", route: saveAsNode, config: readReply(), recorded: true)]
    }

    func testASecondPressGetsTheEntryWhoseAnswerWasLost() async {
        for it in forms() {
            server.clear()
            opened = []
            server.treatNext(lost)
            let model = form(it.config, recorded: it.recorded)
            if it.aiOff { model.chooseAIUsage(.off) }
            write("Yes.", in: model)
            await model.submit()
            XCTAssertEqual(opened.count, 0, "\(it.name): nothing opens")
            XCTAssertEqual(model.content, "Yes.", "\(it.name): the text stays")
            XCTAssertNotNil(model.error, "\(it.name): the form says so")

            await model.submit()
            XCTAssertEqual(server.saved, 1, "\(it.name): one entry")
            XCTAssertEqual(server.sends.map(\.path), [it.route, it.route], it.name)
            XCTAssertEqual(server.sends.first?.body, server.sends.last?.body, "\(it.name): the same request")
            XCTAssertEqual(opened.map(\.id), [30], "\(it.name): goes on as after a first answer")
            XCTAssertNil(model.error, it.name)
            let key = server.sentKeys.first.flatMap { $0 } ?? "none"
            XCTAssertTrue(server.sends.allSatisfy { $0.keysOnThePhone == [key] }, "\(it.name): on the phone before it leaves")
            await settled(model)
            // Ended before the draft is deleted, the app finds both again; then the key is forgotten.
            XCTAssertEqual(server.keysAtDelete, [[key]], "\(it.name): the draft goes first")
            XCTAssertEqual(server.keys(), [], "\(it.name): the key is forgotten")

            // The same words sent again afterwards are an entry of their own.
            let again = form(it.config, recorded: it.recorded)
            if it.aiOff { again.chooseAIUsage(.off) }
            write("Yes.", in: again)
            await again.submit()
            XCTAssertEqual(server.saved, 2, "\(it.name): a new entry")
            await settled(again)
            [model, again].forEach { $0.closed() }
        }
    }

    /// A recorded reply names the entry it was recorded under: the server compares the place.
    func testARecordedReplySendsItsPlaceWithTheKey() async {
        for (config, parent) in [(reply, "7"), (readReply(), "10")] {
            server.clear()
            let model = form(config, recorded: true)
            write("Said aloud.", in: model)
            await model.submit()
            XCTAssertEqual(server.sends.first?.body["parent_id"], parent)
            XCTAssertNotNil(server.sentKeys.first ?? nil)
            XCTAssertEqual(server.sends.first?.body["form_key"], model.writing.key)
            XCTAssertEqual(server.sends.first?.body["revision"], "1")
        }
    }

    /// Auto-generate without Agentic Reply asks for the reply itself: once, when the entry's answer is there.
    func testTheReplyTheFormAsksForIsAskedForOnce() async {
        defaults.set(false, forKey: DefaultsKey.agenticReply)
        defaults.set(true, forKey: DefaultsKey.autoGenerate)
        server.treatNext(lost)
        let model = form(writeNewEntry)
        write("Yes.", in: model)
        await model.submit()
        await model.submit()
        XCTAssertEqual(server.saved, 1)
        XCTAssertEqual(calls.filter { $0 == "POST /api/nodes/30/llm" }.count, 1)
        XCTAssertEqual(opened.first?.awaitLLM, 99)
    }

    /// An uploaded file: the key goes along as a field, and is forgotten once the server has the
    /// file, also when it can't be transcribed.
    func testAnUploadedFile() async throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("walk.m4a")
        try Data("sound".utf8).write(to: url)
        let model = form(writeNewEntry)
        server.treatNext(lost)
        model.uploadedFile = PickedAudioFile(url: url, name: "walk.m4a", size: 5)
        await model.submit()
        XCTAssertNotNil(model.error)
        XCTAssertNotNil(model.uploadedFile, "the file stays")
        await model.submit()
        XCTAssertEqual(server.sends.map(\.path), ["/api/nodes/", "/api/nodes/"])
        XCTAssertNotNil(server.sentKeys.first ?? nil)
        XCTAssertEqual(Set(server.sentKeys).count, 1)
        XCTAssertEqual(server.saved, 1)
        XCTAssertEqual(server.keys(), [])
    }

    /// The app was ended after a lost answer: the text comes back from its draft, and the key with it.
    func testTheKeyIsThereWithTheDraftWhenTheAppIsOpenedAgain() async throws {
        for config in [writeNewEntry, reply] {
            server.clear()
            server.treatNext(lost)
            let ended = form(config)
            write("Yes.", in: ended)
            await ended.submit()
            server.draft = "Yes."
            try restart()
            let again = form(config)
            await again.start()
            XCTAssertEqual(again.content, "Yes.")
            await again.submit()
            XCTAssertEqual(server.saved, 1)
            XCTAssertEqual(Set(server.sentKeys).count, 1)
        }
    }

    /// The app is ended after a saved entry, while its draft is being deleted. If the draft is still
    /// there, it comes back with its key. If it is gone, the key is forgotten when the form opens:
    /// the same words are a new entry.
    func testAnAppEndedWhileTheDraftIsDeletedLeavesNoKeyWithoutIt() async throws {
        for config in [textMode(), reply] {
            for deleted in [false, true] {
                server.clear()
                server.draft = "Good morning."
                server.answerDelete { server in
                    if deleted { server.draft = nil }
                    var slow = StubResponse.json(200, "{}")
                    slow.chunkDelay = 1
                    return slow
                }
                let ended = form(config)
                write("Good morning.", in: ended)
                let sending = Task { await ended.submit() }
                for _ in 0..<50 where server.keysAtDelete.isEmpty { try? await Task.sleep(nanoseconds: 10_000_000) }
                let left = server.keys()
                XCTAssertEqual(left.count, 1, "the key is still on the phone")
                // Ended: what the first form does after this moment never happens.
                await sending.value
                await settled(ended)
                if let key = left.first { defaults.set(key, forKey: SendKeys.name(config.parentId)) }
                server.answerDelete(nil)

                try restart()
                let again = form(config)
                await again.start()
                XCTAssertEqual(again.content, deleted ? "" : "Good morning.")
                XCTAssertEqual(server.keys().count, deleted ? 0 : 1, "the key goes with the draft")
                write("Good morning.", in: again)
                await again.submit()
                XCTAssertNil(again.error)
                XCTAssertEqual(server.saved, deleted ? 2 : 1, "\(String(describing: config.parentId)), deleted \(deleted)")
                // Its deletion is not the next round's.
                await settled(again)
            }
        }
    }

    /// Only the server's "no draft" counts: a draft that could not be read may be there.
    func testADraftThatCannotBeReadKeepsTheKey() async throws {
        for unread in [StubResponse.json(502, "{}"), lost(.json(200, "{}"))] {
            server.clear()
            server.treatNext(lost)
            let ended = form(writeNewEntry)
            write("Yes.", in: ended)
            await ended.submit()
            try restart()
            server.draftAnswer = unread
            let again = form(writeNewEntry)
            await again.start()
            write("Yes.", in: again)
            await again.submit()
            XCTAssertEqual(server.saved, 1)
            await settled(again)
            again.closed()
            server.draftAnswer = nil
        }
    }

    /// On a slow connection Send can be pressed before the server has said that there is no draft.
    func testAKeyMadeBeforeTheServerSaysThereIsNoDraftStays() async {
        server.treatNext(lost)
        var slow = StubResponse.json(404, "{}")
        slow.chunkDelay = 0.6
        server.draftAnswer = slow
        let model = form(writeNewEntry)
        let starting = Task { await model.start() }
        write("Yes.", in: model)
        await model.submit()
        XCTAssertNotNil(model.error)
        await starting.value
        XCTAssertEqual(server.keys(), server.sentKeys.compactMap { $0 }, "the phone has it too")
        await model.submit()
        XCTAssertEqual(server.saved, 1)
    }

    /// Text mode keeps its text and error while Write New Entry is opened over it. The two have one
    /// text (A.246): sent there, it gets the entry that is there and leaves Text mode too, and so does
    /// "Discard draft". What is written next in either is new.
    func testASecondFormAtTheSamePlaceSendsTheSamePress() async {
        for (first, second) in [(textMode(), writeNewEntry), (reply, reply)] {
            for discarded in [false, true] {
                server.clear()
                server.treatNext(lost)
                let waiting = form(first)
                write("Yes.", in: waiting)
                await waiting.submit()
                let other = form(second)
                await other.start()
                XCTAssertEqual(other.content, "Yes.")
                if discarded { other.discardDraft() } else { await other.submit() }
                await settled(other)
                XCTAssertEqual(server.keys(), [], "the phone's copy is gone")
                XCTAssertEqual(server.saved, 1, "discarded \(discarded)")
                XCTAssertEqual(Set(server.sentKeys).count, 1)
                XCTAssertEqual(waiting.content, "")

                write("Yes.", in: waiting)
                await waiting.submit()
                XCTAssertEqual(server.saved, 2)
                await settled(waiting)
                [waiting, other].forEach { $0.closed() }
            }
        }
    }

    /// Text mode left and opened again while Send is under way: the new form has the text and its key.
    /// The answer empties it, also when the server had named the draft before that.
    func testTextModeOpenedAgainWhileItsTextIsBeingSent() async {
        await openedAgainWhileBeingSent(textMode())
    }

    /// The same for a thread's page, left and opened again while its reply is being sent.
    func testAThreadOpenedAgainWhileItsReplyIsBeingSent() async {
        await openedAgainWhileBeingSent(reply)
    }

    private func openedAgainWhileBeingSent(_ config: NodeFormConfig) async {
        for pressedAgain in [false, true] {
            server.clear()
            opened = []
            server.treatNext { var answer = $0; answer.chunkDelay = 0.4; return answer }
            let first = form(config)
            write("Yes.", in: first)
            let sending = Task { await first.submit() }
            for _ in 0..<100 where server.sends.isEmpty { try? await Task.sleep(nanoseconds: 5_000_000) }
            first.closed()
            let second = form(config)
            await second.start()
            XCTAssertEqual(second.content, "Yes.")
            // Pressed there before the answer: the entry that is there.
            if pressedAgain { await second.submit() }
            await sending.value
            await settled(second)
            XCTAssertEqual(server.keys(), [])
            XCTAssertEqual(server.saved, 1, "pressed again \(pressedAgain)")
            XCTAssertEqual(Set(server.sentKeys).count, 1)
            XCTAssertEqual(opened.map(\.id), pressedAgain ? [30, 30] : [30])
            XCTAssertEqual(second.isGone, pressedAgain)
            XCTAssertEqual(second.content, pressedAgain ? "Yes." : "")
            second.closed()

            let next = form(config)
            await next.start()
            write("Yes.", in: next)
            await next.submit()
            XCTAssertEqual(server.saved, 2, "the same words written again are a new entry")
            await settled(next)
            next.closed()
        }
    }

    /// Where the app asks for the reply itself after the save, two forms with the entry of the same
    /// press ask for one.
    func testWriteNewEntrysReplyIsAskedForOnceByTwoForms() async {
        defaults.set(false, forKey: DefaultsKey.agenticReply)
        defaults.set(true, forKey: DefaultsKey.autoGenerate)
        await twoForms(writeNewEntry)
        XCTAssertEqual(server.saved, 1)
        XCTAssertEqual(replies(), ["POST /api/nodes/30/llm"])
        XCTAssertEqual(opened.map(\.awaitLLM), [99, 99], "both go to the reply")
    }

    func testAThreadsReplyIsAskedForOnceByTwoForms() async throws {
        await twoForms(reply)
        XCTAssertEqual(server.saved, 1)
        XCTAssertEqual(opened.map(\.id), [30, 30])
        let pages = [try await threadPage(), try await threadPage()]
        for (page, result) in zip(pages, opened) { await page.inlineReplySent(result, autoGenerate: .constant(true)) }
        XCTAssertEqual(replies(), ["POST /api/nodes/30/llm"])
        // Auto-generate off at the first, on at the second: that one still gets its reply.
        await twoForms(reply)
        let page = try await threadPage()
        await page.inlineReplySent(opened[0], autoGenerate: .constant(false))
        XCTAssertEqual(replies(), [])
        await page.inlineReplySent(opened[1], autoGenerate: .constant(true))
        XCTAssertEqual(replies(), ["POST /api/nodes/30/llm"])
    }

    /// A reply that couldn't be asked for can be asked for again.
    func testAReplyThatFailedIsAskedForAgain() async throws {
        await twoForms(reply)
        let page = try await threadPage()
        server.refusesReplies = true
        await page.inlineReplySent(opened[0], autoGenerate: .constant(true))
        server.refusesReplies = false
        await page.inlineReplySent(opened[1], autoGenerate: .constant(true))
        XCTAssertEqual(replies().count, 2)
    }

    private func replies() -> [String] { calls.filter { $0.hasSuffix("/llm") } }

    /// The page of entry 7, read from the server.
    private func threadPage() async throws -> ThreadModel {
        let page = ThreadModel(nodeId: 7, awaitLLM: nil, app: app)
        await page.load()
        XCTAssertNotNil(page.node)
        return page
    }

    /// "Yes." sent in a form, the page left and opened again while that is under way, Send again.
    private func twoForms(_ config: NodeFormConfig) async {
        StubURLProtocol.install { [server = server!] in server.answer($0) } // and forgets the requests so far
        server.clear()
        opened = []
        let first = form(config)
        await first.start()
        server.treatNext { var answer = $0; answer.chunkDelay = 0.4; return answer }
        write("Yes.", in: first)
        let sending = Task { await first.submit() }
        for _ in 0..<100 where server.sends.isEmpty { try? await Task.sleep(nanoseconds: 5_000_000) }
        first.closed()
        let second = form(config)
        await second.start()
        await second.submit()
        await sending.value
        await settled(second)
        second.closed()
    }

    func testAServerStillSavingSaysSoAndTheKeyStays() async {
        let words = "This entry is still being saved. Press Send again in a moment."
        server.treatNext(lost)
        server.treatNext { _ in .json(503, #"{"error":"\#(words)","code":"still_saving"}"#) }
        let model = form(writeNewEntry)
        write("Yes.", in: model)
        await model.submit()
        await model.submit()
        XCTAssertEqual(model.error, words)
        XCTAssertEqual(model.content, "Yes.")
        await model.submit()
        XCTAssertEqual(Set(server.sentKeys).count, 1)
        XCTAssertEqual(server.saved, 1)
        XCTAssertEqual(opened.count, 1)
    }

    /// Changed after a lost answer, a recording's text is saved as typed text at the press after the server's words.
    func testARecordingThatIsNoLongerOpenIsLetGo() async {
        let words = "This recording is already saved as an entry, as it was when you first pressed Send. "
            + "Press Send again to save this version as a new entry."
        for (config, route) in [(writeNewEntry, "/api/textmode/start"), (textMode(), "/api/textmode/start"),
                                (reply, "/api/nodes/"), (readReply(), "/api/textmode/from-node/10")] {
            server.clear()
            opened = []
            server.treatNext(lost)
            server.treatNext { _ in .json(409, #"{"error":"\#(words)","code":"recording_closed"}"#) }
            let model = form(config, recorded: true)
            write("Said aloud.", in: model)
            await model.submit()
            XCTAssertEqual(model.streamingSessionId, "s1", "a lost answer keeps the recording")
            write("Said aloud, and more.", in: model)
            await model.submit()
            XCTAssertEqual(model.error, words)
            XCTAssertEqual(model.content, "Said aloud, and more.")
            await model.submit()
            XCTAssertEqual(server.sends.map(\.path), [saveAsNode, saveAsNode, route])
            XCTAssertEqual(server.sends.last?.body["content"], "Said aloud, and more.")
            XCTAssertEqual(Set(server.sentKeys).count, 1)
            XCTAssertEqual(opened.count, 1)
            await settled(model)
            model.closed()
        }
    }

    /// What the person writes after they emptied the box is new, also with the same words.
    func testTheKeyGoesWhenTheBoxIsEmptiedOrTheDraftDiscarded() async {
        func entries(after change: (NodeFormModel) -> Void) async -> Int {
            server.clear()
            server.treatNext(lost)
            let model = form(writeNewEntry)
            write("Yes.", in: model)
            await model.submit()
            change(model)
            write("Yes.", in: model)
            await model.submit()
            XCTAssertEqual(server.sends.last?.body["content"], "Yes.")
            await settled(model)
            model.closed()
            return server.saved
        }
        let emptied = await entries { write("", in: $0) }
        XCTAssertEqual(emptied, 2, "emptied")
        let blank = await entries { write("  \n", in: $0) }
        XCTAssertEqual(blank, 2, "only blanks left")
        let discarded = await entries { $0.discardDraft() }
        XCTAssertEqual(discarded, 2, "discarded")
        let changed = await entries { write("Y", in: $0) }
        XCTAssertEqual(changed, 1, "text changed and changed back keeps the key")
    }

    func testEachPlaceHasItsOwnKey() async {
        server.treatNext(lost)
        server.treatNext(lost)
        let entry = form(writeNewEntry), answer = form(reply)
        write("Yes.", in: entry)
        write("Yes.", in: answer)
        await entry.submit()
        await answer.submit()
        XCTAssertEqual(Set(server.sentKeys).count, 2)
        await answer.submit()
        await entry.submit()
        XCTAssertEqual(server.saved, 2, "one saved entry leaves the other's key")
    }

    /// An edit repeats the same body; the server compares its text.
    func testAnEditHasNoKeyAndLeavesTheOthersAlone() async {
        server.treatNext(lost)
        let entry = form(writeNewEntry)
        write("Yes.", in: entry)
        await entry.submit()
        let key = server.keys()
        XCTAssertEqual(key.count, 1)
        let edit = form(NodeFormConfig(edit: .init(nodeId: 9, initialContent: "As it was.", initialPrivacy: .private,
                                                   initialAIUsage: .chat)))
        write("", in: edit)
        write("As it is.", in: edit)
        await edit.submit()
        edit.discardDraft()
        XCTAssertNotNil(body(of: "PUT /api/nodes/9"))
        XCTAssertNil(body(of: "PUT /api/nodes/9")?["send_key"])
        XCTAssertEqual(server.keys(), key)
    }
}
