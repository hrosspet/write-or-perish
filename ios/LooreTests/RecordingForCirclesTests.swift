import XCTest
@testable import Loore

/// A recording made for Circles that waits in the form's place, and the people kept on this phone for
/// the place (`DraftReaders`): it comes back with them, unless its form may not have Circles now, or
/// they were chosen for another text.
@MainActor
final class RecordingForCirclesTests: StubbedAppTestCase {
    private final class Server: @unchecked Sendable {
        private let lock = NSLock()
        private var _place = "", _status = 200, _sent: [String] = [], _level = "circles"
        /// What the recording has when its text comes (utils/draft_settings.recorded_for_form).
        var level: String {
            get { lock.withLock { _level } }
            set { lock.withLock { _level = newValue } }
        }
        var place: (Int, String) {
            get { lock.withLock { (_status, _place) } }
            set { lock.withLock { (_status, _place) = newValue } }
        }
        var sent: [String] { lock.withLock { _sent } }

        func respond(_ request: URLRequest) -> StubResponse {
            let path = request.url?.path(percentEncoded: true) ?? "", method = request.httpMethod ?? ""
            let data = request.httpBody ?? Data()
            let body = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
            switch (method, path) {
            case ("GET", "/api/circles"):
                return .json(200, #"{"circles":[{"id":3,"name":"Close friends","members":[{"username":"ben"}],"shared_count":1}]}"#)
            case ("POST", "/api/circles/audience-preview"):
                return .json(200, (body["circle_ids"] as? [Int] ?? []).isEmpty ? #"{"readers":[]}"# : #"{"readers":["ben"]}"#)
            case ("GET", "/api/nodes/7"):
                return .json(200, #"{"id":7,"content":"above","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"private","ai_usage":"chat","reply_ai_usage":"chat","child_count":0,"children":[],"ancestors":[]}"#)
            case ("GET", "/api/drafts/"):
                let now = place
                return .json(now.0, now.1)
            case ("POST", "/api/drafts/"):
                return .json(200, #"{"id":3,"content":"","updated_at":"2026-12-25T00:20:00Z"}"#)
            case ("DELETE", "/api/drafts/"), ("POST", "/api/drafts/streaming/s1/transcribe-remaining"),
                 ("POST", "/api/drafts/streaming/s1/settings"):
                return .json(200, "{}")
            case ("GET", "/api/drafts/streaming/s1/status"):
                return .json(200, #"{"session_id":"s1","streaming_status":"completed","content":"Spoken words.","chunks":[],"recorded":{"privacy_level":"\#(level)","ai_usage":"chat"}}"#)
            case ("POST", "/api/drafts/streaming/s1/save-as-node"), ("POST", "/api/nodes/"):
                lock.withLock { _sent.append("\(body["privacy_level"] ?? "-") \(body["circle_ids"] ?? "-")") }
                return .json(201, #"{"id":30,"content":"","node_type":"user","privacy_level":"private"}"#)
            default: return .json(404, #"{"error":"Not found"}"#)
            }
        }
    }

    private var server: Server!

    override func setUp() async throws {
        try await super.setUp()
        try account(craft: true)
        server = Server()
        StubURLProtocol.install { [server = server!] in server.respond($0) }
    }

    private func account(craft: Bool) throws {
        app.useForTesting(api: makeStubbedClient(environment: .local), user: try decode(CurrentUser.self, """
        {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha","craft_mode":\(craft),
         "default_privacy_level":"private","default_ai_usage":"chat","circles_enabled":true,"timezone":"UTC"}
        """))
    }

    /// `level`: what the server answers for the form (utils/draft_settings.settings_for_form). nil: the
    /// form's own start, and the recording is no more open than that.
    private func left(_ level: String?, id: Int = 9) -> String {
        #"{"id":\#(id),"content":"","session_id":"s1","has_stored_chunks":true,"updated_at":"2026-12-25T06:20:00Z","#
            + #""privacy_level":\#(level.map { "\"\($0)\"" } ?? "null"),"ai_usage":null,"recorded":{"privacy_level":"\#(level ?? "private")","ai_usage":"chat"}}"#
    }

    private func keep(_ parent: Int?) {
        DraftReaders.keep(DraftReaders(user: 5, circleIds: [3], namesText: "", threadOnly: false, sharePath: false),
                          parentId: parent, defaults: defaults)
    }

    private func opened(_ config: NodeFormConfig) async -> NodeFormModel {
        let model = NodeFormModel(config: config, app: app, defaults: defaults, saveDelay: 60, firstRetry: 60, lookInterval: 0.02)
        await model.start()
        return model
    }

    private func recover(_ model: NodeFormModel) async {
        XCTAssertNotNil(model.offer)
        model.takeRecording()
        await model.offerTask?.value
        XCTAssertEqual(model.content, "Spoken words.")
    }

    private func shown(_ model: NodeFormModel) -> String { "\(model.privacy.rawString) \(model.audience.circleIds)" }

    func testItComesBackWithItsPeople() async {
        keep(nil)
        server.place = (200, left("circles"))
        let model = await opened(WriteNewEntrySheet.config(craftMode: true))
        await recover(model)
        XCTAssertEqual(shown(model), "circles [3]")
    }

    /// Circles is the stricter of the two: it is for the people kept here, as on the web.
    func testWhereEveryoneWasChosenHereItComesBackWithItsPeople() async {
        keep(nil)
        server.place = (200, left("circles"))
        let model = await opened(WriteNewEntrySheet.config(craftMode: true))
        model.choosePrivacy(.public)
        await recover(model)
        XCTAssertEqual(shown(model), "circles [3]")
    }

    func testWherePrivateWasChosenHereItIsPrivate() async {
        keep(nil)
        server.place = (200, left("circles"))
        let model = await opened(WriteNewEntrySheet.config(craftMode: true))
        model.choosePrivacy(.circles)
        model.choosePrivacy(.private)
        await recover(model)
        XCTAssertEqual(model.privacy, .private)
    }

    /// The entry above changed since the recording began: the server answers null, the form's own start.
    func testWhereTheEntryAboveChangedItIsPrivate() async {
        keep(7)
        server.place = (200, left(nil))
        server.level = "private"
        let model = await opened(NodeFormConfig(parentId: 7, parentPrivacy: .private, parentAIUsage: .chat, parentOwned: true))
        XCTAssertEqual(shown(model), "private []")
        await recover(model)
        XCTAssertEqual(shown(model), "private []")
        for _ in 0..<60 where model.audience.pending { try? await Task.sleep(nanoseconds: 25_000_000) }
        await model.submit()
        XCTAssertEqual(server.sent, ["private -"], model.error ?? "")
    }

    func testWithCraftModeOffItIsPrivate() async throws {
        try account(craft: false)
        keep(nil)
        server.place = (200, left(nil))
        server.level = "private"
        let model = await opened(WriteNewEntrySheet.config(craftMode: false))
        await recover(model)
        XCTAssertEqual(shown(model), "private []")
    }

    /// A text for Close friends lies there, and a recording made for others.
    func testThePeopleOfADiscardedTextDontGoToTheRecordingBesideIt() async {
        keep(nil)
        server.place = (200, #"{"id":3,"content":"For my friends.","updated_at":"2026-12-25T07:20:00Z","version":"a","privacy_level":"circles","ai_usage":null,"interrupted":\#(left("circles"))}"#)
        let model = await opened(WriteNewEntrySheet.config(craftMode: true))
        XCTAssertEqual(model.content, "For my friends.")
        XCTAssertEqual(shown(model), "circles [3]")
        server.place = (200, left("circles"))
        model.discardDraft()
        XCTAssertEqual(shown(model), "private []")
        XCTAssertNil(DraftReaders.copy(parentId: nil, user: 5, defaults: defaults))
        await recover(model)
        XCTAssertEqual(shown(model), "circles []")
    }

    /// The entry above changed after the form was offered the recording: the server says so with its text.
    func testWhereTheEntryAboveChangesNowItIsPrivate() async {
        keep(7)
        server.place = (200, left("circles"))
        server.level = "private"
        let model = await opened(NodeFormConfig(parentId: 7, parentPrivacy: .private, parentAIUsage: .chat, parentOwned: true))
        await recover(model)
        XCTAssertEqual(shown(model), "private []")
    }

    /// Two forms of the place are open: what was discarded in one is forgotten in the other.
    func testASecondFormForgetsThePeopleToo() async {
        keep(nil)
        server.place = (200, left("circles"))
        let first = await opened(WriteNewEntrySheet.config(craftMode: true))
        let second = await opened(WriteNewEntrySheet.config(craftMode: true))
        first.content = "Something else."
        first.contentChanged(from: "", to: "Something else.")
        first.discardDraft()
        await recover(second)
        XCTAssertEqual(shown(second), "circles []")
    }
}
