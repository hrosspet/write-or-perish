import AVFoundation
import SwiftUI
import UIKit
import XCTest
@testable import Loore

/// What is recorded on a Voice page lands in the thread the page was opened from. The app's
/// real tabs, router, Voice page, conversation and recorder; the server is played and a tone
/// file is the microphone. Entry 12 is a reply of Loore's in one thread, 99 in another; 40 is
/// the reply to the turn spoken under 12.
@MainActor
final class VoicePageTests: StubbedAppTestCase {
    private var window: UIWindow?
    private var root: URL!
    private var voice: VoiceTurnController { app.audio.voice }
    /// Threads whose AI usage is None.
    private var closed: Set<Int> = []
    /// The server answers Stop's request after this many seconds.
    private var sending: TimeInterval = 0
    private var transport: ((URLRequest, URL) async throws -> (Data, HTTPURLResponse))?

    override func setUp() async throws {
        try await super.setUp()
        root = FileManager.default.temporaryDirectory.appendingPathComponent("voice-page-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        var launch = LaunchOptions()
        launch.debugAudioFile = try tone().path
        app = AppState(launch: launch, secureStore: InMemorySecureStore(), defaults: defaults)
        app.useForTesting(api: makeStubbedClient(environment: .local), user: try decode(CurrentUser.self, Self.userJSON))

        let node = try XCTUnwrap(JSONSerialization.jsonObject(with: try fixture("node_detail.json")) as? [String: Any])
        StubURLProtocol.install { [unowned self] request in
            let path = request.url?.path(percentEncoded: true) ?? ""
            if request.httpMethod == "GET", path.hasPrefix("/api/nodes/"), let id = Int(path.dropFirst(11)) {
                var it = node
                it["id"] = id
                return StubResponse(status: 200, chunks: [try! JSONSerialization.data(withJSONObject: it)])
            }
            switch path {
            case "/api/voice/availability":
                let parent = Int(request.url?.query()?.split(separator: "=").last ?? "") ?? 0
                return .json(200, closed.contains(parent) ? #"{"allowed":false,"code":"ai_usage_none","scope":"thread"}"#
                             : #"{"allowed":true}"#)
            case "/api/drafts/interrupted": return .json(200, "[]")
            case "/api/drafts/streaming/init": return .json(200, #"{"session_id":"s1","draft_id":5}"#)
            case "/api/drafts/streaming/s1/finalize":
                var answer = StubResponse.json(202, #"{"message":"ok","draft_id":5}"#)
                answer.chunkDelay = sending
                return answer
            case "/api/drafts/streaming/s1/status": return .json(200, #"{"streaming_status":"finalizing","content":""}"#)
            default: return .json(503, #"{"error":"not now"}"#)
            }
        }
        // The recorder's pieces have a connection of their own.
        transport = ChunkUploader.shared.transport
        ChunkUploader.shared.transport = { request, _ in
            (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!)
        }
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        window.frame = scene.screen.bounds
        window.overrideUserInterfaceStyle = .dark
        window.rootViewController = UIHostingController(rootView: MainTabView()
            .overlay(alignment: .bottom) { ToastStack(center: app.toasts).padding(.bottom, 64) }
            .environment(app))
        window.makeKeyAndVisible()
        self.window = window
    }

    override func tearDown() async throws {
        app.audio.signedOut(unsentAudio: .delete(account: nil))
        if let transport { ChunkUploader.shared.transport = transport }
        window?.isHidden = true
        window?.rootViewController = nil
        window = nil
        try? FileManager.default.removeItem(at: root)
        try await super.tearDown()
    }

    private func tone() throws -> URL {
        let url = root.appendingPathComponent("tone.caf")
        let format = AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 1)!
        let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 48_000 * 30)!
        buffer.frameLength = buffer.frameCapacity
        for i in 0..<Int(buffer.frameLength) { buffer.floatChannelData![0][i] = Float(sin(Double(i) * 0.0576) * 0.3) }
        try AVAudioFile(forWriting: url, settings: format.settings).write(from: buffer)
        return url
    }

    private func pause(_ time: Double) async { try? await Task.sleep(nanoseconds: UInt64(time * 1_000_000_000)) }

    private func wait(_ what: String, file: StaticString = #filePath, line: UInt = #line, _ condition: () -> Bool) async {
        for _ in 0..<100 where !condition() { await pause(0.05) }
        XCTAssertTrue(condition(), "not seen: \(what)", file: file, line: line)
    }

    private func picture(_ name: String) throws {
        guard let window, let dir = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !dir.isEmpty else { return }
        let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
            _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        try image.pngData()?.write(to: URL(fileURLWithPath: dir).appendingPathComponent("voice-page-\(name).png"))
    }

    // MARK: What a person does

    /// "Voice Mode" on a finished reply of Loore's in a session: the server names the reply
    /// itself, the same each time.
    private func voiceMode(on reply: Int) async {
        app.open(.voice(parentId: reply, resumeLLMId: reply))
        await pause(1.2)
    }

    /// A turn was spoken and answered: the conversation stands at `reply`.
    private func spoke(answeredBy reply: Int) {
        voice.cancelProcessing()
        voice.setThreadParent(reply)
        XCTAssertEqual(voice.threadParentId, reply)
    }

    private func show(_ reply: Int, in tab: AppTab) async {
        app.router.selectedTab = tab
        app.router.setPath([.thread(id: reply, awaitLLM: nil)], for: tab)
        await pause(0.8)
    }

    /// Voice on 12 from the Log, one turn, and back to the Log by its tab.
    private func firstConversation() async {
        await show(12, in: .log)
        await voiceMode(on: 12)
        await wait("Voice at 12") { voice.threadParentId == 12 && voice.state == .awaitingAudio }
        spoke(answeredBy: 40)
        app.router.selectedTab = .log
        await wait("the Log") { !app.audio.voiceScreenVisible }
        await pause(0.5)
    }

    /// Record, and the entry the server is told to put it under.
    private func record() async -> Int? {
        voice.cancelProcessing()
        voice.start()
        for _ in 0..<60 where voice.state != .recording { await pause(0.05) }
        return body(of: "POST /api/drafts/streaming/init")?["parent_id"] as? Int
    }

    private var asked: [String] {
        StubURLProtocol.requests.compactMap { $0.url }.filter { $0.path == "/api/voice/availability" }.compactMap { $0.query() }
    }

    // MARK: The thread it lands in

    func testVoiceModeAgainOnTheSameReplyBeginsThereAgain() async {
        await firstConversation()
        await voiceMode(on: 12)
        await wait("the reply again") { voice.threadParentId == 12 && voice.state == .awaitingAudio }
        XCTAssertTrue(app.audio.voiceScreenVisible)
        let parent = await record()
        XCTAssertEqual(parent, 12)
    }

    func testVoiceModeInAnotherThreadBeginsInThatThread() async throws {
        await firstConversation()
        await show(99, in: .log)
        await voiceMode(on: 99)
        await wait("Voice at 99") { voice.threadParentId == 99 && voice.state == .awaitingAudio }
        XCTAssertEqual(asked, ["parent=12", "parent=99"], "whether Voice may run is asked for that thread")
        XCTAssertTrue(app.audio.voiceScreenVisible)
        XCTAssertEqual(voice.textModeNodeId, 99)
        let parent = await record()
        XCTAssertEqual(parent, 99)
    }

    /// Voice is closed in the other thread: the page says so and shows nothing of the first.
    func testWhereVoiceIsClosedNothingOfTheOtherConversationShows() async throws {
        await firstConversation()
        closed = [99]
        await show(99, in: .log)
        await voiceMode(on: 99)
        XCTAssertEqual(voice.phase, .ready)
        XCTAssertEqual(voice.textModeNodeId, 99)
        try picture("closed")
        app.router.pop()
        await pause(0.8)
        XCTAssertNil(voice.page, "its page is gone, and so is the conversation")
    }

    func testBackToTheFirstOfTwoVoicePagesBeginsAtItsOwnEntry() async {
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        spoke(answeredBy: 40)
        app.router.push(.thread(id: 99, awaitLLM: nil))
        await pause(0.8)
        await voiceMode(on: 99)
        await wait("Voice at 99") { voice.threadParentId == 99 }
        spoke(answeredBy: 105)
        app.router.pop()
        await pause(0.8)
        XCTAssertFalse(app.audio.voiceScreenVisible)
        app.router.pop()
        await wait("Voice at 12 again") { voice.threadParentId == 12 && voice.state == .awaitingAudio }
        XCTAssertTrue(app.audio.voiceScreenVisible)
        XCTAssertEqual(asked.last, "parent=12")
        let parent = await record()
        XCTAssertEqual(parent, 12)
    }

    /// Voice from Home's card or a notice while one is open: the new page lies directly on the
    /// old one, and Back leads to the old one, which begins anew too.
    func testAVoicePageDirectlyOnAnother() async {
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        spoke(answeredBy: 40)
        app.open(.voice(parentId: nil, resumeLLMId: nil))
        await pause(1.2)
        XCTAssertNil(voice.threadParentId)
        XCTAssertTrue(app.audio.voiceScreenVisible)
        app.router.pop()
        await wait("Voice at 12 again") { voice.threadParentId == 12 && voice.state == .awaitingAudio }
        XCTAssertTrue(app.audio.voiceScreenVisible)
    }

    // MARK: What stays

    func testAnotherTabAndBackGoesOnWithTheConversation() async {
        await firstConversation()
        app.router.selectedTab = .reflect
        await pause(0.8)
        XCTAssertTrue(app.audio.voiceScreenVisible)
        let parent = await record()
        XCTAssertEqual(parent, 40)
    }

    func testTextModeAndBackGoesOnWithTheConversation() async {
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        spoke(answeredBy: 40)
        app.router.push(.thread(id: 40, awaitLLM: nil))
        await pause(0.8)
        app.router.pop()
        await pause(0.8)
        XCTAssertTrue(app.audio.voiceScreenVisible)
        let parent = await record()
        XCTAssertEqual(parent, 40)
    }

    func testLeavingThePageEndsItsConversation() async {
        await firstConversation()
        app.router.selectedTab = .reflect
        await pause(0.5)
        app.router.pop()
        await wait("ended") { voice.threadParentId == nil && voice.page == nil }
        XCTAssertFalse(app.audio.voiceScreenVisible)
    }

    // MARK: A recording that runs

    private var line: String? { VoiceView.returnLine(voice) }

    /// "Voice Mode" in another thread while a recording runs: back to the recording's own page,
    /// over its own thread, with a sentence that says so. No reply is asked for the other entry.
    func testARunningRecordingShowsItsOwnPageAndThread() async throws {
        await firstConversation()
        app.router.selectedTab = .reflect
        await pause(0.8)
        let parent = await record()
        XCTAssertEqual(parent, 40)
        XCTAssertEqual(voice.state, .recording)
        XCTAssertNil(line)
        let stack = app.router.path(for: .reflect)
        await show(99, in: .log)

        let thread = ThreadModel(nodeId: 99, awaitLLM: nil, app: app)
        thread.startVoice()
        await pause(1.2)
        XCTAssertFalse(thread.voiceLoading)
        XCTAssertFalse(calls.contains("POST /api/voice/from-node/99"))
        XCTAssertEqual(app.router.selectedTab, .reflect)
        XCTAssertEqual(app.router.path(for: .reflect), stack)
        XCTAssertEqual(stack.first, .thread(id: 12, awaitLLM: nil), "Back leads to its thread")
        XCTAssertEqual(voice.textModeNodeId, 40, "and so does Text Mode")
        XCTAssertEqual(voice.state, .recording)
        XCTAssertEqual(line, "Your recording is still running. It goes to the conversation you began it in.")
        XCTAssertEqual(calls.filter { $0 == "POST /api/drafts/streaming/init" }.count, 1)
        try picture("recording-returned")

        // From a page over it too.
        app.router.push(.thread(id: 99, awaitLLM: nil))
        await pause(0.8)
        XCTAssertNil(line, "it goes when the page is left")
        app.open(.voice(parentId: nil, resumeLLMId: nil))
        await pause(0.8)
        XCTAssertEqual(app.router.path(for: .reflect), stack)
        XCTAssertTrue(app.audio.voiceScreenVisible)
        XCTAssertNotNil(line)
    }

    /// Record, "Text Mode", a tap on Home: the page is in no stack any more, the recording
    /// runs on (review of #1002). Voice on Home opens its page again.
    func testVoiceOnHomeOpensThePageOfARecordingThatRunsOn() async throws {
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        let parent = await record()
        XCTAssertEqual(parent, 12)
        let page = voice.page
        app.router.push(.thread(id: 12, awaitLLM: nil))
        await pause(1.2)
        app.router.popToRoot(.reflect)
        await pause(1.2)
        XCTAssertEqual(voice.state, .recording, "never ended by the way somebody walks through the app")
        try picture("recording-home")

        app.open(.voice(parentId: nil, resumeLLMId: nil))
        await pause(1.5)
        XCTAssertEqual(app.router.path(for: .reflect).count, 2)
        XCTAssertEqual(app.router.path(for: .reflect).first, .thread(id: 12, awaitLLM: nil))
        XCTAssertEqual(app.router.path(for: .reflect).last?.voiceOpening, page)
        XCTAssertEqual(voice.page, page)
        XCTAssertEqual(voice.state, .recording)
        XCTAssertNotNil(line)
        try picture("recording-reopened")

        // Stopped, it holds nothing.
        voice.stop()
        XCTAssertNil(line)
        XCTAssertFalse(app.returnToRecording())
    }

    /// Stop, and at once "Voice Mode" in another thread, on a slow connection: the recording is
    /// sent into its own thread, and the page pressed begins in its own.
    func testARecordingBeingSentHoldsNothing() async throws {
        sending = 3
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        let parent = await record()
        XCTAssertEqual(parent, 12)
        let first = voice.page
        await pause(1)
        app.router.selectedTab = .log
        await pause(0.8)
        voice.stop()
        await show(99, in: .log)
        XCTAssertEqual(voice.state, .stopping)
        await voiceMode(on: 99)
        XCTAssertEqual(app.router.path(for: .reflect).first, .thread(id: 99, awaitLLM: nil))
        XCTAssertEqual(voice.page, first, "until it is sent")
        try picture("sending")
        await wait("Voice at 99") { voice.page != first && voice.threadParentId == 99 }
        XCTAssertEqual(calls.filter { $0 == "POST /api/drafts/streaming/s1/finalize" }.count, 1)
        XCTAssertEqual(body(of: "POST /api/drafts/streaming/s1/finalize")?["parent_id"] as? Int, 12)
        await wait("its own reply") { voice.state == .awaitingAudio && voice.textModeNodeId == 99 }
        let next = await record()
        XCTAssertEqual(next, 99)
        XCTAssertNil(line, "nobody was led back to this one")
    }

    /// Turned into text, or the reply awaited: Voice on Home and "Voice Mode" elsewhere begin
    /// where they were pressed. Another tab and back shows the same conversation.
    func testARecordingThatWasSentHoldsNothing() async {
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        _ = await record()
        await pause(1)
        voice.stop()
        await wait("sent") { voice.state == .transcribing }
        let first = voice.page
        app.router.selectedTab = .log
        await pause(0.8)
        app.router.selectedTab = .reflect
        await pause(0.8)
        XCTAssertEqual(voice.page, first)
        XCTAssertEqual(voice.state, .transcribing)

        await show(99, in: .log)
        await voiceMode(on: 99)
        await wait("Voice at 99") { voice.page != first && voice.threadParentId == 99 && voice.state == .awaitingAudio }
        let second = voice.page
        app.router.push(.thread(id: 99, awaitLLM: nil))
        await pause(1)
        app.router.popToRoot(.reflect)
        await pause(1)
        app.open(.voice(parentId: nil, resumeLLMId: nil))
        await wait("a new conversation") { voice.page != second && voice.threadParentId == nil && voice.state == .idle }
        XCTAssertEqual(app.router.path(for: .reflect).count, 1)
    }

    /// Paused by the person, by a call, and after Stop.
    func testTheSentenceFollowsTheRecording() async throws {
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        _ = await record()
        await pause(1)
        let paused = "Your recording is paused. It belongs to the conversation you began it in."
        voice.pauseRecording()
        await show(99, in: .log)
        XCTAssertTrue(app.returnToRecording())
        await pause(1)
        XCTAssertEqual(line, paused)
        try picture("recording-paused")
        voice.resumeRecording()
        XCTAssertEqual(line, "Your recording is still running. It goes to the conversation you began it in.")
        voice.systemInterruptionBegan()
        XCTAssertEqual(line, paused)
        await pause(0.5)
        try picture("recording-interrupted")
        voice.resumeRecording()
        await pause(1)
        voice.stop()
        XCTAssertNil(line)
        await wait("the end of it") { voice.phase != .recording }
        _ = await record()
        XCTAssertEqual(voice.state, .recording)
        XCTAssertNil(line, "not for the next recording")
    }

    /// A recording on the second of two Voice pages, a thread over it, and from Back's menu
    /// straight to the first page: the recording's page comes back.
    func testTheFirstOfTwoVoicePagesGivesWayToARunningRecording() async throws {
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        app.router.push(.thread(id: 99, awaitLLM: nil))
        await pause(0.8)
        await voiceMode(on: 99)
        let parent = await record()
        XCTAssertEqual(parent, 99)
        let page = voice.page
        app.router.push(.thread(id: 99, awaitLLM: nil))
        await pause(1)
        app.router.setPath(Array(app.router.path(for: .reflect).prefix(2)), for: .reflect)
        await wait("the recording's page") { app.router.path(for: .reflect).last?.voiceOpening == page }
        XCTAssertEqual(app.router.path(for: .reflect).first, .thread(id: 99, awaitLLM: nil))
        await pause(1)
        XCTAssertEqual(voice.state, .recording)
        XCTAssertNotNil(line)
    }

    /// Back from the Voice page itself ends its recording, which is kept and offered as
    /// unfinished (#753); the Voice page below begins anew and is not left empty.
    func testBackFromARecordingPageToAnother() async {
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        let first = voice.page
        app.router.push(.thread(id: 99, awaitLLM: nil))
        await pause(0.8)
        await voiceMode(on: 99)
        _ = await record()
        app.router.setPath(Array(app.router.path(for: .reflect).prefix(2)), for: .reflect)
        await wait("the first page's own conversation") { voice.page == first && voice.threadParentId == 12 }
        XCTAssertNotEqual(voice.phase, .recording)
    }

    /// Record from a lock-screen card after the last Voice page was left.
    func testARecordingWithoutAPageIsShownByTheNext() async {
        voice.start()
        await wait("recording") { voice.state == .recording }
        XCTAssertNil(voice.page)
        app.open(.voice(parentId: nil, resumeLLMId: nil))
        await wait("its page") { voice.page != nil && voice.page == app.router.path(for: .reflect).last?.voiceOpening }
        XCTAssertEqual(voice.state, .recording)
    }

    // MARK: The number of a page

    func testEachOpeningIsAPageOfItsOwn() {
        let router = Router()
        router.open(.voice(parentId: 12, resumeLLMId: 12), environment: .local, commonsAvailable: false)
        let first = router.path(for: .reflect).last
        router.pop()
        router.open(.voice(parentId: 12, resumeLLMId: 12), environment: .local, commonsAvailable: false)
        XCTAssertNotEqual(router.path(for: .reflect).last, first)
        router.replaceTop(with: .voice(parentId: nil, resumeLLMId: nil))
        router.reset()
        router.open(.voice(parentId: nil, resumeLLMId: nil), environment: .local, commonsAvailable: false)
        XCTAssertEqual(router.path(for: .reflect).last?.voiceOpening, 4, "never the number of an earlier page")
        XCTAssertNil(AppRoute.thread(id: 3, awaitLLM: nil).voiceOpening)
    }
}
