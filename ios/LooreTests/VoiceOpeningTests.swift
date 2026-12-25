import SwiftUI
import XCTest
@testable import Loore

/// How a Voice conversation opens (2026-12-22): under the first question Loore
/// says (`/voice?resume=`), where nothing was recorded before, and from Home's
/// Glean card with Glean's own question. With `TEST_RUNNER_LOORE_SNAPSHOT_DIR`
/// set the screens are written there as PNGs.
@MainActor
final class VoiceOpeningTests: StubbedAppTestCase {
    private let backend = FakeVoiceBackend()
    private let audio = FakeAudio()
    private var turn: VoiceTurnController!
    private var pagesShown = 0
    private let question = FirstQuestion(text: "What brought you here?", audio: "/api/free-period/question.mp3?v=k", nodeId: 12)

    override func setUp() async throws {
        try await super.setUp()
        let recorder = FakeRecorder()
        recorder.audio = audio
        turn = VoiceTurnController(backend: backend, recorder: recorder, audio: audio, notices: FakeNotices(), parentId: nil)
        backend.llmStatuses[12] = [try decode(LLMStatus.self, #"{"node_id":12,"status":"completed","content":"What brought you here?","warnings":[]}"#)]
    }

    override func tearDown() async throws {
        turn.tearDown()
        try await super.tearDown()
    }

    private func wait(_ what: String, _ condition: () -> Bool) async {
        for _ in 0..<100 where !condition() { try? await Task.sleep(nanoseconds: 50_000_000) }
        XCTAssertTrue(condition(), what)
    }

    /// The question's route on the fakes, its audio played to the end or refused.
    private func openQuestion() {
        var route = VoiceRouteParameters(parentId: 12, resumeLLMId: 12)
        route.applyOnce(to: turn)
        XCTAssertEqual(turn.state, .idle, "the reply waits for the recovery check")
        route.playReplyOnce(on: turn)
    }

    // MARK: The microphone

    /// Loore speaks first here, so the first press is Continue: it asks for the
    /// microphone as Record does, and a refusal is said and starts nothing.
    func testContinueAfterTheQuestionAsksForTheMicrophoneAsRecordDoes() async throws {
        backend.ttsTrigger[12] = .ready(url: "/api/free-period/question.mp3?v=k")
        openQuestion()
        await wait("the question plays") { turn.phase == .playback }
        turn.queueFinished()

        var asked: [String] = []
        var allowed = false
        app.audio.permissions = RecordingPermissions(
            microphone: { .undetermined },
            requestMicrophone: { asked.append("microphone"); return allowed },
            requestNotifications: { asked.append("notifications") })
        await app.audio.startTurnFromScreen(turn)
        XCTAssertEqual(asked, ["microphone"])
        XCTAssertEqual(turn.phase, .playback, "refused: the question stays")
        XCTAssertFalse(backend.log.contains { $0.hasPrefix("init") })
        XCTAssertTrue(app.toasts.toasts.last?.message.hasPrefix("Microphone access is off for Loore.") ?? false)

        allowed = true
        await app.audio.startTurnFromScreen(turn)
        XCTAssertEqual(asked, ["microphone", "microphone", "notifications"])
        await wait("recording") { turn.state == .recording }
        XCTAssertTrue(backend.log.contains { $0.hasPrefix("init parent=12") })
    }

    // MARK: An unfinished first answer

    func testTheReplyNeverStartsOverARecordingTheBannerContinued() async throws {
        var route = VoiceRouteParameters(parentId: 12, resumeLLMId: 12)
        route.applyOnce(to: turn)
        turn.start()
        await wait("recording") { turn.state == .recording }
        route.playReplyOnce(on: turn)
        XCTAssertEqual(turn.state, .recording)
        XCTAssertFalse(backend.log.contains("tts 12"))
    }

    /// The screen itself: with an unfinished recording the question is not
    /// asked for; without one it is.
    func testTheQuestionWaitsForTheBannerOfAnUnfinishedAnswer() async throws {
        var drafts = #"[{"id":3,"session_id":"old","chunk_count":4,"parent_id":12,"streaming_mime_type":"audio/mp4","label":"Voice"}]"#
        StubURLProtocol.install { request in
            switch request.url?.path(percentEncoded: true) ?? "" {
            case "/api/voice/availability": return .json(200, #"{"allowed":true}"#)
            case "/api/drafts/interrupted": return .json(200, drafts)
            case "/api/tool-approvals": return .json(200, #"{"pending":[]}"#)
            case "/api/nodes/12/llm-status":
                return .json(200, #"{"node_id":12,"status":"processing","tts_task_status":"pending","warnings":[]}"#)
            default: return .json(404, #"{"error":"Not found"}"#)
            }
        }
        let asked = "GET /api/nodes/12/llm-status"
        try await show(VoiceView(parentId: 12, resumeLLMId: 12), "voice-unfinished-answer") {
            await wait("asked for unfinished recordings") { calls.contains("GET /api/drafts/interrupted") }
            try? await Task.sleep(nanoseconds: 600_000_000)
            XCTAssertFalse(calls.contains(asked), "the question does not play over the banner")
            XCTAssertEqual(app.audio.voice.state, .idle)
        }
        app.audio.voice.tearDown()
        drafts = "[]"
        try await show(VoiceView(parentId: 12, resumeLLMId: 12), nil) {
            await wait("the question is asked for") { calls.contains(asked) }
            XCTAssertEqual(app.audio.voice.state, .awaitingAudio)
        }
        app.audio.voice.tearDown()
        try? await Task.sleep(nanoseconds: 300_000_000)
        let before = calls.filter { $0 == asked }.count
        try? await Task.sleep(nanoseconds: 2_000_000_000)
        XCTAssertEqual(calls.filter { $0 == asked }.count, before, "a page that was closed asks no more")
    }

    // MARK: The question in writing

    /// Its sound missing on the server (409), or a route that does not play it.
    func testTheQuestionIsWrittenWhereItIsNotSaid() async throws {
        backend.ttsTriggerError[12] = APIError.server(status: 409, body: ServerErrorBody(code: "question_audio_missing"))
        openQuestion()
        await wait("no audio came") { turn.silentReplyId == 12 }
        XCTAssertEqual(turn.phase, .ready)
        XCTAssertEqual(VoiceView.prompt(question: question, threadId: 12, spoken: false), "What brought you here?")
        XCTAssertNil(VoiceView.prompt(question: question, threadId: 12, spoken: true))
        turn.startNewConversation(parentId: nil)
        XCTAssertNil(turn.silentReplyId)
    }

    // MARK: Glean's question (the owner's words, 2026-12-22)

    func testFromTheGleanCardTextAndVoiceAskGleansQuestion() async throws {
        XCTAssertEqual(GleanSources.question, "What are you up to today?")
        XCTAssertEqual(GleanSources.line("people"), "Loore looks through today's tweets for what could help. After Loore replies, press Glean.")
        XCTAssertEqual(GleanSources.line(nil), GleanSources.line("people"))
        XCTAssertEqual(GleanSources.line("news"), "Loore looks through today's news for what could help. After Loore replies, press Glean.")
        XCTAssertEqual(GleanSources.line("world_risks"),
                       "Loore looks through the latest world risks for what could help. After Loore replies, press Glean.")
        // In Voice until the thread has a message; never without Glean or on another screen.
        func asks(_ card: Bool = true, _ on: Bool = true, _ thread: Int? = nil, _ message: Bool = false) -> Bool {
            VoiceView.asksForGlean(fromCard: card, gleanEnabled: on, threadId: thread, hasMessage: message)
        }
        XCTAssertTrue(asks())
        XCTAssertFalse(asks(false))
        XCTAssertFalse(asks(true, false))
        XCTAssertFalse(asks(true, true, 40))
        XCTAssertFalse(asks(true, true, nil, true))

        var user = try decode(CurrentUser.self, Self.userJSON)
        user.gleanEnabled = true
        app.useForTesting(api: makeStubbedClient(environment: .local), user: user)
        StubURLProtocol.install { request in
            request.url?.path(percentEncoded: true) == "/api/drafts/interrupted" ? .json(200, "[]") : .json(404, "{}")
        }
        try await show(VoiceView(parentId: nil, resumeLLMId: nil, glean: true), "voice-glean-question") {
            await wait("checked") { calls.contains("GET /api/drafts/interrupted") }
            XCTAssertTrue(app.capabilities.gleanEnabled)
        }
        try await show(TextModeView(glean: true), "text-glean-question") {}
        app.audio.voice.tearDown()
    }

    /// The Glean button's arrow (2026-12-22): only with more than one source,
    /// and then what is waiting in each is asked for before the list opens.
    func testTheGleanButtonHasASourceArrowOnlyWithAChoice() async throws {
        for keys in [["people"], ["people", "news", "world_risks"]] {
            var user = try decode(CurrentUser.self, Self.userJSON)
            user.gleanEnabled = true
            user.gleanSources = keys.map { GleanSourceRow(key: $0) }
            user.gleanSource = "people"
            app.useForTesting(api: makeStubbedClient(environment: .local), user: user)
            StubURLProtocol.install { request in
                switch request.url?.path(percentEncoded: true) ?? "" {
                case "/api/voice/availability": return .json(200, #"{"allowed":true}"#)
                case "/api/drafts/interrupted": return .json(200, "[]")
                case "/api/tool-approvals": return .json(200, #"{"pending":[]}"#)
                case "/api/read/sources":
                    return .json(200, #"{"sources":[{"key":"people","waiting":"1,240 tweets, last day"}],"selected":"people"}"#)
                default: return .json(404, "{}")
                }
            }
            try await show(VoiceView(parentId: 12, resumeLLMId: nil, glean: true), "voice-glean-\(keys.count)") {
                await wait("Glean can be pressed") { app.audio.voice.canGlean }
                if keys.count > 1 { await wait("the lines") { app.gleanWaiting?["people"] == "1,240 tweets, last day" } }
            }
            XCTAssertEqual(calls.contains("GET /api/read/sources"), keys.count > 1)
            app.audio.voice.tearDown()
        }
    }

    /// The view in a real window while `check` runs, then its picture.
    private func show(_ view: some View, _ picture: String?, _ check: () async -> Void) async throws {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        window.frame = scene.screen.bounds
        window.overrideUserInterfaceStyle = .dark
        var shown = AnyView(view)
        // A Voice page begins only where it is the one on top (#1002), and each has a number
        // of its own: the page shown before can still be going, and would begin with this one.
        if var page = view as? VoiceView {
            pagesShown += 1
            page.opening = pagesShown
            app.router.setPath([.voice(parentId: page.parentId, resumeLLMId: page.resumeLLMId, glean: page.glean,
                                       opening: page.opening)], for: .reflect)
            shown = AnyView(page)
        }
        window.rootViewController = UIHostingController(rootView: shown.environment(app))
        window.isHidden = false
        defer {
            // Closed as Back does: a page still in its stack would begin again, and ask for
            // its reply during the next tests.
            app.router.reset()
            window.isHidden = true
            window.rootViewController = nil
        }
        await check()
        try? await Task.sleep(nanoseconds: 600_000_000)
        let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
            _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        if let picture, let dir = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !dir.isEmpty {
            try image.pngData()?.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(picture).png"))
        }
    }
}
