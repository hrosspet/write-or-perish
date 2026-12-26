import XCTest
@testable import Loore

/// Send pressed again after a lost answer, for an entry shared with a circle (#1008,
/// `docs/SEND-ONCE.md`): it is shared once, what its author changed since stays, and a form opened
/// again with the draft has the draft's readers. The server here saves by key and shares an entry
/// nobody was chosen for, as Loore's does.
@MainActor
final class SendOnceSharedTests: StubbedAppTestCase {
    /// Asked from the network's own thread.
    private final class Server: @unchecked Sendable {
        private let lock = NSRecursiveLock()
        private var _sent: [[String: Any]] = []
        private var _shares: [[String: Any]] = []
        private var _shared: [Int: String] = [:]
        private var _entries: [String] = []
        private var _draft: String?
        private var _settings: [String: String] = [:]
        private var _session: String?
        private var _next: [(StubResponse) -> StubResponse] = []
        private var _parent = ""

        private func safely<T>(_ work: () -> T) -> T { lock.lock(); defer { lock.unlock() }; return work() }
        /// The requests that save an entry, and those that share one.
        var sent: [NSDictionary] { safely { _sent.map { $0 as NSDictionary } } }
        var shares: [NSDictionary] { safely { _shares.map { $0 as NSDictionary } } }
        var saved: Int { safely { _entries.count } }
        var draft: String? { get { safely { _draft } } set { safely { _draft = newValue } } }
        /// What was chosen for the draft (A.245): the form's saves bring it, and `GET` answers it.
        var settings: [String: String] { get { safely { _settings } } set { safely { _settings = newValue } } }
        /// The draft is a recording's.
        var session: String? { get { safely { _session } } set { safely { _session = newValue } } }
        /// What entry 30's readers are now, as `GET /nodes/30/audience` gives them; "null": taken back.
        var shared: String? { get { safely { _shared[30] } } set { safely { _shared[30] = newValue } } }
        /// Entry 7, above the reply.
        var parent: String { get { safely { _parent } } set { safely { _parent = newValue } } }
        /// How the server treats the next entries, in order; then each answer arrives.
        func treatNext(_ how: @escaping (StubResponse) -> StubResponse) { safely { _next.append(how) } }
        func clear() { safely { _sent = []; _shares = []; _shared = [:]; _entries = []; _draft = nil; _settings = [:]; _session = nil; _next = [] } }

        static func audience(circles: [Int] = [3], names: [String] = ["dana"], onlyThread: Bool = true) -> String {
            #"{"entry_id":30,"author":"seowriter","is_author":true,"is_entry":true,"readers":["anna","dana"],"#
                + #""circle_ids":\#(circles),"usernames":\#(names),"reads_only_thread":\#(onlyThread)}"#
        }

        func answer(_ request: URLRequest) -> StubResponse {
            safely {
                let path = request.url?.path(percentEncoded: true) ?? "", method = request.httpMethod ?? ""
                let body = (try? JSONSerialization.jsonObject(with: request.httpBody ?? Data())) as? [String: Any] ?? [:]
                switch (method, path) {
                case ("GET", "/api/circles"):
                    return .json(200, #"{"circles":[{"id":3,"name":"Close friends","members":[{"username":"anna"}],"shared_count":1}]}"#)
                case ("POST", "/api/circles/audience-preview"):
                    let nobody = (body["circle_ids"] as? [Int] ?? []).isEmpty && (body["usernames"] as? [String] ?? []).isEmpty
                    return .json(200, nobody ? #"{"readers":[]}"# : #"{"readers":["anna","dana"]}"#)
                case ("GET", "/api/nodes/7"):
                    return .json(200, #"{"id":7,"content":"above","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"private","ai_usage":"chat","child_count":0,"children":[],"ancestors":[]\#(_parent)}"#)
                case ("GET", "/api/drafts/"):
                    guard let _draft else { return .json(404, #"{"error":"No draft"}"#) }
                    let fields = [("privacy_level", _settings["privacy_level"]), ("ai_usage", _settings["ai_usage"]), ("session_id", _session)]
                        .map { #","\#($0)":\#($1.map { "\"\($0)\"" } ?? "null")"# }.joined()
                    return .json(200, #"{"id":3,"content":"\#(_draft)","updated_at":"2026-12-25T00:20:00Z"\#(fields)}"#)
                case ("POST", "/api/drafts/"):
                    for name in ["privacy_level", "ai_usage"] where body[name] != nil { _settings[name] = body[name] as? String }
                    return .json(200, #"{"id":3,"content":"","updated_at":"2026-12-25T00:20:00Z"}"#)
                case ("DELETE", "/api/drafts/"):
                    _draft = nil
                    _settings = [:]
                    return .json(200, "{}")
                case ("PUT", "/api/nodes/30/audience"):
                    _shares.append(body)
                    if _shared[30] != nil, body["if_unset"] as? Bool == true {
                        return .json(200, #"{"id":30,"already_set":true}"#)
                    }
                    _shared[30] = Self.audience(onlyThread: body["circle_reads_only_thread"] as? Bool ?? false)
                    return .json(200, #"{"id":30,"audience":\#(_shared[30]!)}"#)
                case ("GET", "/api/nodes/30/audience"):
                    return .json(200, #"{"audience":\#(_shared[30] ?? "null"),"thread_path":null,"has_recording":false}"#)
                case ("POST", "/api/nodes/"), ("POST", "/api/textmode/start"), ("POST", "/api/drafts/streaming/s1/save-as-node"):
                    _sent.append(body)
                    let press = ["send_key", "content", "privacy_level"].map { "\(body[$0] ?? "-")" }.joined(separator: " ")
                    if !_entries.contains(press) { _entries.append(press) }
                    if body["circle_ids"] != nil, _shared[30] == nil { _shared[30] = Self.audience() }
                    let set = _shared[30] != nil
                    let answer = StubResponse.json(201, #"{"id":30,"user_node_id":30,"tip_id":30,"content":"","node_type":"user","privacy_level":"circles","audience_set":\#(set)}"#)
                    return _next.isEmpty ? answer : _next.removeFirst()(answer)
                default: return .json(404, #"{"error":"Not found"}"#)
                }
            }
        }
    }

    private var server: Server!
    private var opened: [NodeFormResult] = []
    private let sharedBefore = "The entry is saved and was shared before. Open it to see who can read it."

    override func setUp() async throws {
        try await super.setUp()
        app.useForTesting(api: makeStubbedClient(environment: .local),
                          user: try decode(CurrentUser.self, CirclesFormTests.circlesUserJSON))
        server = Server()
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

    private var said: [String] { app.toasts.toasts.map(\.message) }
    private var kept: [String] {
        defaults.dictionaryRepresentation().keys.filter { $0.hasPrefix(DraftReaders.prefix) || $0.hasPrefix("loore_send_key") }
    }

    /// The key and the people go once the draft is deleted, shortly after Send.
    private func nothingIsKept(_ name: String) async {
        for _ in 0..<200 where !kept.isEmpty { try? await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertEqual(kept, [], name)
    }

    private func form(_ config: NodeFormConfig, recorded: Bool = false) -> NodeFormModel {
        let model = NodeFormModel(config: config, app: app, defaults: defaults)
        model.onSuccess = { [unowned self] in opened.append($0) }
        if recorded { model.writing.sessionId = "s1" }
        return model
    }

    private func readersAreNamed(_ model: NodeFormModel) async {
        for _ in 0..<80 where model.audience.pending || model.audience.readers.isEmpty {
            try? await Task.sleep(nanoseconds: 25_000_000)
        }
        XCTAssertEqual(model.audience.sentence, "@anna and @dana can read this entry and reply to it. No other user can.")
    }

    /// A text, the circle, a name and the tick, as a person chooses them.
    private func filled(_ config: NodeFormConfig, recorded: Bool = false) async -> NodeFormModel {
        let model = form(config, recorded: recorded)
        await model.start()
        write("To my friends.", in: model)
        model.choosePrivacy(.circles)
        await model.audience.load()
        model.audience.toggle(3)
        model.audience.namesChanged("@dana ")
        model.audience.readsOnlyThread = true
        await readersAreNamed(model)
        return model
    }

    private struct Form { let name: String, config: NodeFormConfig; var recorded = false, inOneStep = false }
    private func forms() -> [Form] {
        var textMode = NodeFormConfig(parentId: nil)
        textMode.submitOverride = { [app = app!, defaults = defaults!] in
            try await TextModeView.submit($0, app: app, defaults: defaults)
        }
        let write = WriteNewEntrySheet.config(craftMode: true)
        return [Form(name: "Write", config: write), Form(name: "Write, recorded", config: write, recorded: true),
                Form(name: "Text mode", config: textMode), Form(name: "Text mode, recorded", config: textMode, recorded: true),
                Form(name: "a reply", config: NodeFormConfig(parentId: 7), inOneStep: true)]
    }

    /// The first press saved the entry and did not come to share it: the second one shares it, once.
    func testASecondPressSharesTheEntryOnce() async {
        for it in forms() {
            server.clear()
            opened = []
            server.treatNext(lost)
            let model = await filled(it.config, recorded: it.recorded)
            await model.submit()
            XCTAssertNotNil(model.error, it.name)
            XCTAssertEqual(server.shares, [], it.name)
            await model.submit()
            XCTAssertEqual(server.saved, 1, it.name)
            XCTAssertEqual(server.shares.count, it.inOneStep ? 0 : 1, it.name)
            if let share = server.shares.first {
                XCTAssertEqual(share, ["circle_ids": [3], "circle_usernames": ["dana"],
                                       "circle_reads_only_thread": true, "if_unset": true], it.name)
            }
            XCTAssertEqual(opened.count, 1, it.name)
            XCTAssertEqual(said, [], it.name)
            await nothingIsKept(it.name)
        }
    }

    /// The first press shared the entry and its answer was lost. What the author did elsewhere since
    /// then stays; the form says to look when the readers aren't the ones it shows.
    func testAnEntrySharedBeforeIsLeftAsItIs() async {
        let changes: [(String, String, Bool)] = [
            ("as chosen", Server.audience(), false),
            ("another circle", Server.audience(circles: [4]), true),
            ("a person more", Server.audience(names: ["dana", "ben"]), true),
            ("Loore reads more", Server.audience(onlyThread: false), true),
            ("taken back", "null", true),
        ]
        for it in forms() where !it.inOneStep {
            for (change, now, says) in changes {
                server.clear()
                opened = []
                app.toasts.toasts.forEach { app.toasts.dismiss($0.id) }
                server.treatNext(lost)
                let model = await filled(it.config, recorded: it.recorded)
                await model.submit()
                server.shared = now
                await model.submit()
                XCTAssertEqual(server.shares, [], "\(it.name), \(change)")
                XCTAssertEqual(server.shared, now)
                XCTAssertEqual(opened.count, 1)
                XCTAssertEqual(said, says ? [sharedBefore] : [], "\(it.name), \(change)")
            }
        }
    }

    /// Two forms get the entry before it is shared; the other one was faster, and the author has taken
    /// the entry back since. The server changes nothing, and the form says to look.
    func testTheServerSaysThatItWasSharedMeanwhile() async {
        for (now, says) in [(Server.audience(), false), ("null", true)] {
            server.clear()
            server.treatNext { [server = server!] answer in
                server.shared = now
                return answer
            }
            let model = await filled(WriteNewEntrySheet.config(craftMode: true))
            await model.submit()
            XCTAssertEqual(server.shares.count, 1)
            XCTAssertEqual(server.shared, now)
            XCTAssertEqual(said, says ? [sharedBefore] : [])
        }
    }

    /// The app was ended (or the page left) after a lost answer, and the form is opened again: it shows
    /// the draft's readers, not only its text, and Send is the same press.
    func testAFormOpenedAgainHasTheDraftsReaders() async {
        for it in forms() where !it.recorded {
            server.clear()
            opened = []
            server.treatNext(lost)
            let ended = await filled(it.config)
            ended.chooseAIUsage(.train)
            await ended.writing.flush()
            await ended.submit()
            server.draft = "To my friends."

            let again = form(it.config)
            await again.start()
            XCTAssertEqual(again.content, "To my friends.", it.name)
            XCTAssertEqual(again.privacy, .circles, it.name)
            XCTAssertEqual(again.audience.circleIds, [3], it.name)
            XCTAssertEqual(again.audience.names, ["dana"], it.name)
            XCTAssertTrue(again.audience.readsOnlyThread, it.name)
            XCTAssertEqual(again.aiUsage, .train, it.name)
            await readersAreNamed(again)
            await again.submit()
            XCTAssertEqual(server.saved, 1, it.name)
            XCTAssertEqual(server.sent.count, 2, it.name)
            XCTAssertEqual(server.sent.first, server.sent.last, it.name)
            XCTAssertEqual(server.shares.count, it.inOneStep ? 0 : 1, it.name)
            XCTAssertEqual(said, [], it.name)
            await nothingIsKept(it.name)
        }
    }

    /// Closed and opened again while the first press is under way: one entry, shared once by the two.
    func testTwoFormsShareTheEntryOnce() async {
        for it in forms() where !it.recorded {
            server.clear()
            opened = []
            server.treatNext { var answer = $0; answer.chunkDelay = 0.6; return answer }
            let first = await filled(it.config)
            await first.writing.flush()
            let sending = Task { await first.submit() }
            for _ in 0..<200 where server.sent.isEmpty { try? await Task.sleep(nanoseconds: 5_000_000) }
            server.draft = "To my friends."
            let second = form(it.config)
            await second.start()
            await readersAreNamed(second)
            await second.submit()
            await sending.value
            XCTAssertEqual(server.saved, 1, it.name)
            XCTAssertEqual(server.shared, Server.audience(), it.name)
            // The second request, if any, asked to change nothing.
            XCTAssertTrue(server.shares.allSatisfy { $0["if_unset"] as? Bool == true }, it.name)
            XCTAssertEqual(opened.count, 2, it.name)
            XCTAssertEqual(said, [], it.name)
        }
    }

    /// The readers go with the draft, belong to the account that chose them, and come back only where
    /// the form shows the choice and the thread leaves it to the author.
    func testWhereTheReadersAreNotTaken() async throws {
        let mine = DraftReaders(user: 5, circleIds: [3], namesText: "@dana", threadOnly: false, sharePath: true)
        let write = WriteNewEntrySheet.config(craftMode: true), reply = NodeFormConfig(parentId: 7)
        var before: NodeFormModel?
        func openedWith(_ readers: DraftReaders, _ config: NodeFormConfig, draft: String? = "Later.",
                        level: String? = "circles") async -> NodeFormModel {
            // The form before is closed: while two are open, both have the same text and settings.
            before?.closed()
            DraftReaders.keep(readers, parentId: config.parentId, defaults: defaults)
            server.draft = draft
            server.settings = level.map { ["privacy_level": $0] } ?? [:]
            let model = form(config)
            before = model
            await model.start()
            return model
        }
        let own = await openedWith(mine, reply)
        XCTAssertEqual(own.privacy, .circles)
        XCTAssertTrue(own.audience.sharePath, "the discussion above goes along again")

        var others = mine
        others.user = 6
        let other = await openedWith(others, write)
        XCTAssertEqual(other.audience.circleIds, [], "another account's")
        XCTAssertEqual(other.audience.names, [])
        XCTAssertNil(defaults.data(forKey: DraftReaders.name(nil)))

        // With craft mode off the server answers no level more open than the account's.
        let simple = await openedWith(mine, WriteNewEntrySheet.config(craftMode: false), level: nil)
        XCTAssertEqual(simple.privacy, .private, "the form hides the choice")
        let elsewhere = await openedWith(mine, write, level: "private")
        XCTAssertEqual(elsewhere.privacy, .private, "Only me, chosen on another device")
        let gone = await openedWith(mine, write, draft: nil)
        XCTAssertEqual(gone.privacy, .private, "no draft")
        XCTAssertNil(defaults.data(forKey: DraftReaders.name(nil)))

        server.parent = #","audience":{"entry_id":7,"author":"anna","readers":["seowriter"],"is_author":false}"#
        let member = await openedWith(mine, reply)
        XCTAssertFalse(member.sharesEntry, "a shared thread's own people")
        XCTAssertEqual(member.audience.circleIds, [])
        server.parent = #","reply_only_private":true"#
        let alone = await openedWith(mine, reply)
        XCTAssertEqual(alone.effectivePrivacy, .private)
        XCTAssertFalse(alone.sharesEntry)
    }

    /// The people are kept on the phone that chose them. Elsewhere the form shows Circles with nobody
    /// yet, and Send asks for them.
    func testWithoutItsPeopleSendAsksForThem() async {
        server.draft = "Later."
        server.settings = ["privacy_level": "circles"]
        let model = form(WriteNewEntrySheet.config(craftMode: true))
        await model.start()
        XCTAssertEqual(model.privacy, .circles)
        XCTAssertTrue(model.audience.nothingChosen)
        await model.submit()
        XCTAssertEqual(model.error, CircleAudienceState.noReadersMessage)
        XCTAssertEqual(server.sent, [])
    }

    /// Whether a recording was for Circles is the server's to say. The phone keeps the people for the
    /// place, and they may be those of another draft.
    func testARecordingTakesThePeopleOnlyIfItWasForCircles() async {
        server.draft = "Spoken."
        server.session = "s1"
        let write = WriteNewEntrySheet.config(craftMode: true)
        DraftReaders.keep(.init(user: 5, circleIds: [3], namesText: "@dana", threadOnly: true, sharePath: false),
                          parentId: nil, defaults: defaults)
        let without = form(write)
        await without.start()
        XCTAssertEqual(without.privacy, .private)
        XCTAssertEqual(without.audience.circleIds, [])
        without.closed()
        server.settings = ["privacy_level": "circles"]
        let with = form(write)
        await with.start()
        XCTAssertEqual(with.privacy, .circles)
        XCTAssertEqual(with.audience.circleIds, [3])
        await readersAreNamed(with)
    }

    /// "Discard draft" of an edit shows the people the entry has, not the ones chosen since.
    func testDiscardingAnEditShowsTheEntrysOwnPeople() async {
        server.shared = Server.audience()
        let model = form(NodeFormConfig(edit: .init(nodeId: 30, initialContent: "To my friends.",
                                                    initialPrivacy: .circles, initialAIUsage: .chat)))
        await model.start()
        write("Changed.", in: model)
        model.audience.toggle(3)
        model.audience.namesChanged("@ben ")
        model.audience.readsOnlyThread = false
        XCTAssertTrue(model.audience.changed)
        model.discardDraft()
        XCTAssertEqual(model.audience.circleIds, [3])
        XCTAssertEqual(model.audience.names, ["dana"])
        XCTAssertTrue(model.audience.readsOnlyThread)
        XCTAssertFalse(model.audience.changed)
    }

    func testTheReadersAreForgottenWithTheChoiceOrTheText() async {
        let write = WriteNewEntrySheet.config(craftMode: true)
        func model() async -> NodeFormModel {
            let model = await filled(write)
            model.keepDraftReaders()  // the view, when the choice changes
            XCTAssertEqual(kept, [DraftReaders.name(nil)])
            return model
        }
        let emptied = await model()
        self.write("", in: emptied)
        XCTAssertEqual(kept, [])
        let discarded = await model()
        discarded.discardDraft()
        XCTAssertEqual(kept, [])
        XCTAssertEqual(discarded.privacy, .private)
        XCTAssertTrue(discarded.audience.nothingChosen)
        XCTAssertFalse(discarded.audience.readsOnlyThread)
        let changed = await model()
        changed.choosePrivacy(.private)
        changed.keepDraftReaders()
        XCTAssertEqual(kept, [])
    }

    /// The people are chosen for a text like its settings: others chosen after Send are for what is sent next.
    func testOtherPeopleChosenAfterSendAreNotTheSentEntrys() async {
        for it in forms() where !it.recorded {
            server.clear()
            opened = []
            server.treatNext { var answer = $0; answer.chunkDelay = 0.4; return answer }
            let model = await filled(it.config)
            var stayed = 0
            model.onSavedMeanwhile = { _ in stayed += 1 }
            let sending = Task { await model.submit() }
            for _ in 0..<200 where server.sent.isEmpty { try? await Task.sleep(nanoseconds: 5_000_000) }
            model.audience.namesChanged("@dana, @ben ")
            model.keepDraftReaders()  // the view, when the choice changes
            await sending.value
            let first = it.inOneStep ? server.sent.first : server.shares.first
            XCTAssertEqual(first?["circle_usernames"] as? [String], ["dana"], it.name)
            XCTAssertEqual(stayed, 1, it.name)
            XCTAssertEqual(opened.count, 0, it.name)
            XCTAssertEqual(model.content, "To my friends.", it.name)
            XCTAssertEqual(model.privacy, .circles, it.name)
            XCTAssertEqual(model.audience.names, ["dana", "ben"], it.name)
            for _ in 0..<200 where !kept.contains(DraftReaders.name(it.config.parentId)) || kept.count > 1 {
                try? await Task.sleep(nanoseconds: 5_000_000)
            }
            XCTAssertEqual(kept, [DraftReaders.name(it.config.parentId)], it.name)
            model.discardDraft()
        }
    }

    /// A recording made for Circles that is recovered into an empty box is still for its people. Beside a
    /// text for the author alone the whole is Private.
    func testARecoveredRecordingIsForCirclesOnlyWithoutAnotherText() {
        for (typed, level) in [("", PrivacyLevel.circles), ("Mine.", .private)] {
            let writing = Writing(at: .newEntry, account: 5, api: app.api, in: app.writings)
            writing.placeSettings.take(ChosenSettings(privacy: .private, aiUsage: .chat), from: .known(Writing.moment()))
            writing.content = typed
            writing.recoveryBegins("s1", has: ChosenSettings(privacy: .circles, aiUsage: .chat))
            writing.recovered("Spoken.", note: nil)
            XCTAssertEqual(writing.settings.privacy, level, typed)
        }
    }

    /// "Discard draft" while a dictation records takes the typed text alone. The people chosen are for
    /// the recording's text too, which is still to come (A.245).
    func testThePeopleStayForARecordingThatGoesOn() async {
        let model = await filled(WriteNewEntrySheet.config(craftMode: true))
        model.dictationStarted()
        model.dictationSession("s1")
        model.discardDraft()
        model.contentChanged(from: "To my friends.", to: "")  // the view, when the text changes
        XCTAssertEqual(model.content, "")
        XCTAssertEqual(model.privacy, .circles)
        XCTAssertEqual(model.audience.circleIds, [3])
        XCTAssertEqual(model.audience.names, ["dana"])
        XCTAssertTrue(model.audience.readsOnlyThread)
        model.dictationFinished(sessionId: "s1", transcript: "Spoken.")
        model.contentChanged(from: "", to: "Spoken.")
        XCTAssertEqual(model.content, "Spoken.")
        XCTAssertEqual(kept, [DraftReaders.name(nil)])
        await readersAreNamed(model)
    }

    /// The names go when a different account signs in on this phone, and stay for the same one.
    func testAnotherAccountsDraftReadersAreRemovedAtSignIn() {
        DeviceChoices.signedIn(userId: 5, defaults: defaults)
        DraftReaders.keep(.init(user: 5, circleIds: [3], namesText: "", threadOnly: false, sharePath: false),
                          parentId: 7, defaults: defaults)
        DeviceChoices.signedIn(userId: 5, defaults: defaults)
        XCTAssertEqual(kept.count, 1)
        DeviceChoices.signedIn(userId: 6, defaults: defaults)
        XCTAssertEqual(kept, [])
    }
}
