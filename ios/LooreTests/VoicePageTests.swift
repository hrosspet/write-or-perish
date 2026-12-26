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
    /// Seconds a piece of each recording takes to the server: the first one's, the second's…
    private var slow: [TimeInterval] = []
    /// Recordings the server refuses at Stop.
    private var refused: Set<String> = []
    /// Recordings whose audio the server refuses (#755), with its words.
    private var refusedAudio: [String: String] = [:]
    /// The pieces that arrived, by recording.
    private var arrived: [String: Int] = [:]
    /// The first recording's last piece arrived more than 45 s ago: the server gives its draft
    /// to the form that asks, and a status request then closes it (`drafts.py`).
    private var leftBehind = false
    /// What the server has of it: "recording", "finalizing" (Stop's request came) or "completed".
    private var server = "recording"
    /// No piece but the first gets through.
    private var cutOff = false
    /// Seconds Stop's request takes to the server.
    private var closing: TimeInterval = 0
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
            case "/api/drafts/" where leftBehind && request.httpMethod == "GET"
                && request.url?.query()?.hasPrefix("parent_id=12&") == true:
                return .json(200, #"{"id":5,"content":"The first part.","parent_id":12,"session_id":"s1","has_stored_chunks":true}"#)
            case "/api/drafts/streaming/s1/transcribe-remaining": return .json(202, #"{"chunk_count":1}"#)
            case "/api/drafts/streaming/s1/status" where leftBehind:
                if server == "recording" { server = "completed" }
                return .json(200, #"{"streaming_status":"\#(server)","content":"The first part."}"#)
            case "/api/drafts/streaming/s1/finalize" where closing > 0:
                Task {
                    await self.pause(self.closing)
                    if self.server == "recording" { self.server = "finalizing" }
                }
                var answer = StubResponse.json(202, #"{"message":"ok","draft_id":5}"#)
                answer.chunkDelay = closing
                return answer
            case "/api/drafts/streaming/init":
                return .json(200, #"{"session_id":"s\#(calls.filter { $0.hasSuffix("/init") }.count)","draft_id":5}"#)
            default:
                let session = path.split(separator: "/").dropLast().last.map(String.init) ?? ""
                if path.hasSuffix("/finalize") {
                    return refused.contains(session) ? .json(503, #"{"error":"not now"}"#)
                        : .json(202, #"{"message":"ok","draft_id":5}"#)
                }
                if path.hasPrefix("/api/drafts/streaming/"), path.hasSuffix("/status") {
                    return .json(200, #"{"streaming_status":"finalizing","content":""}"#)
                }
                return .json(503, #"{"error":"not now"}"#)
            }
        }
        // The recorder's pieces have a connection of their own.
        transport = ChunkUploader.shared.transport
        ChunkUploader.shared.transport = { [unowned self] request, _ in
            let session = request.url!.pathComponents.dropLast().last ?? ""
            let number = Int(session.dropFirst()) ?? 1
            if number <= slow.count { try await Task.sleep(nanoseconds: UInt64(slow[number - 1] * 1_000_000_000)) }
            if number == 1, arrived[session] != nil {
                while cutOff { try await Task.sleep(nanoseconds: 50_000_000) }
                if server != "recording" {
                    return (Data(#"{"error":"Streaming session is not active","code":"session_not_active"}"#.utf8),
                            HTTPURLResponse(url: request.url!, statusCode: 400, httpVersion: nil, headerFields: nil)!)
                }
            }
            if let words = refusedAudio[session] {
                return (Data(#"{"error":"\#(words)","code":"too_many_recordings"}"#.utf8),
                        HTTPURLResponse(url: request.url!, statusCode: 429, httpVersion: nil, headerFields: nil)!)
            }
            arrived[session, default: 0] += 1
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!)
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
        // As a sign-out does: a page still in its stack would begin again, and ask for its
        // reply during the next tests.
        app.router.reset()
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
        await wait("the Voice page is gone") { !app.audio.voiceScreenVisible }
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
        await wait("the Voice page is up") { app.audio.voiceScreenVisible }
        app.router.pop()
        await wait("Voice at 12 again") { voice.threadParentId == 12 && voice.state == .awaitingAudio }
        XCTAssertTrue(app.audio.voiceScreenVisible)
    }

    // MARK: What stays

    func testAnotherTabAndBackGoesOnWithTheConversation() async {
        await firstConversation()
        app.router.selectedTab = .reflect
        await pause(0.8)
        await wait("the Voice page is up") { app.audio.voiceScreenVisible }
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
        await wait("the Voice page is up") { app.audio.voiceScreenVisible }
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
        // SwiftUI says that a page is gone after its transition: 0.5 to 0.65 s on a busy M1 Max, more on GitHub.
        await wait("the sentence goes when the page is left") { line == nil }
        app.open(.voice(parentId: nil, resumeLLMId: nil))
        await pause(0.8)
        XCTAssertEqual(app.router.path(for: .reflect), stack)
        await wait("the Voice page is up") { app.audio.voiceScreenVisible }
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

    // MARK: A recording finished with Stop

    /// The recordings the server was told to turn into an entry, in that order.
    private var sent: [String] {
        calls.filter { $0.hasSuffix("/finalize") }.map { String($0.split(separator: "/")[4]) }
    }
    private func told(_ session: String, _ key: String) -> Int? {
        body(of: "POST /api/drafts/streaming/\(session)/finalize")?[key] as? Int
    }

    /// A recording at 12 whose pieces are slow, the Log, and Stop there.
    private func stopSlowly(_ seconds: TimeInterval = 4) async {
        slow = [seconds]
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        let parent = await record()
        XCTAssertEqual(parent, 12)
        await pause(1)
        app.router.selectedTab = .log
        await pause(0.8)
        voice.stop()
        XCTAssertTrue(VoiceRecorder.hasInHand("s1"))
    }

    /// Stop, and at once "Voice Mode" in another thread, on a slow connection: the page pressed
    /// begins at once, and the recording goes on into its own thread.
    func testARecordingBeingSentHoldsNothing() async throws {
        await stopSlowly()
        await show(99, in: .log)
        XCTAssertEqual(voice.state, .stopping)
        await voiceMode(on: 99)
        await wait("Voice at 99") { voice.threadParentId == 99 && voice.state == .awaitingAudio }
        XCTAssertEqual(app.router.path(for: .reflect).first, .thread(id: 99, awaitLLM: nil))
        XCTAssertEqual(sent, [])
        await wait("the first is sent") { sent == ["s1"] }
        XCTAssertEqual(told("s1", "parent_id"), 12)
        XCTAssertEqual(voice.state, .awaitingAudio)
        XCTAssertEqual(voice.textModeNodeId, 99)
        let next = await record()
        XCTAssertEqual(next, 99)
        XCTAssertNil(line, "nobody was led back to this one")
    }

    /// A second recording made and sent while the first is still on its way.
    func testTwoRecordingsOnTheirWayAtOnce() async throws {
        await stopSlowly(6)
        await show(99, in: .log)
        await voiceMode(on: 99)
        await wait("Voice at 99") { voice.threadParentId == 99 }
        let parent = await record()
        XCTAssertEqual(parent, 99)
        await pause(1.5)
        voice.stop()
        await wait("the second is sent") { sent == ["s2"] }
        XCTAssertTrue(VoiceRecorder.hasInHand("s1"))
        await wait("the first too") { sent == ["s2", "s1"] }
        XCTAssertEqual(told("s1", "parent_id"), 12)
        XCTAssertEqual(told("s2", "parent_id"), 99)
        for session in ["s1", "s2"] {
            XCTAssertEqual(told(session, "total_chunks"), arrived[session], "every piece of \(session)")
        }
        XCTAssertEqual(voice.threadParentId, 99)
    }

    /// The first one's pieces arrive while the second is being recorded.
    func testASendingThatEndsLeavesTheNextRecordingAlone() async throws {
        refused = ["s1"]
        await stopSlowly()
        await show(99, in: .log)
        await voiceMode(on: 99)
        _ = await record()
        XCTAssertTrue(VoiceRecorder.hasInHand("s1"))
        await wait("refused") { !VoiceRecorder.hasInHand("s1") }
        await pause(0.3)
        XCTAssertEqual(app.toasts.toasts.map(\.message).filter { $0.hasPrefix("Your recording could not be sent.") }.count, 1)
        try picture("refused-while-recording")
        XCTAssertEqual(voice.state, .recording)
        let before = voice.elapsed
        await pause(1)
        XCTAssertGreaterThan(voice.elapsed, before + 0.5, "it goes on recording")
        voice.stop()
        await wait("the second is sent") { sent.last == "s2" }
        XCTAssertEqual(told("s2", "total_chunks"), arrived["s2"])
    }

    /// #755 with #1002: the server refuses the first one's audio while the second is being
    /// recorded. Said once, in the server's words; the second is neither stopped nor blamed.
    func testARefusalOfTheOneBeingSentLeavesTheNextRecordingAlone() async throws {
        refusedAudio = ["s1": "You have several recordings that are not finished."]
        // Refused twice: a piece that is missing at the end gets one more try.
        await stopSlowly(2.5)
        await show(99, in: .log)
        await voiceMode(on: 99)
        _ = await record()
        await wait("refused") { !VoiceRecorder.hasInHand("s1") }
        await pause(0.5)
        XCTAssertEqual(app.toasts.toasts.map(\.message),
                       ["You have several recordings that are not finished. What you recorded is kept on this phone, and Loore tries again later."])
        XCTAssertEqual(voice.state, .recording)
        XCTAssertFalse(voice.hasError)
        XCTAssertEqual(sent, [], "never without its audio")
        voice.stop()
        await wait("the second is sent") { sent == ["s2"] }
    }

    /// Back, a tap on Home, another tab (third look at #1002).
    func testARecordingIsSentWhicheverWayVoiceIsLeft() async throws {
        let ways: [(String, (Router) -> Void)] = [
            ("Back", { $0.pop() }), ("Home", { $0.popToRoot(.reflect) }), ("another tab", { $0.selectedTab = .log }),
        ]
        for (number, way) in ways.enumerated() {
            slow = Array(repeating: 2, count: number + 1)
            await show(12, in: .reflect)
            await voiceMode(on: 12)
            _ = await record()
            await pause(1)
            voice.stop()
            await pause(0.3)
            way.1(app.router)
            await wait(way.0) { sent.count == number + 1 }
            XCTAssertEqual(told("s\(number + 1)", "parent_id"), 12)
        }
        XCTAssertEqual(sent, ["s1", "s2", "s3"], "each once")
        XCTAssertEqual(app.toasts.toasts.count, 0)
    }

    // MARK: Its draft, while it is on its way

    /// What stands in the reply form.
    private var form: String? {
        func fields(_ view: UIView) -> [UITextView] {
            [view as? UITextView].compactMap { $0 }.filter(\.isEditable) + view.subviews.flatMap(fields)
        }
        return window.flatMap { fields($0).first?.text }
    }
    private var recovered: Bool { calls.contains("POST /api/drafts/streaming/s1/transcribe-remaining") }
    /// The reply form at 12, opened again: what it offers, and takes.
    private func openForm() async -> NodeFormModel {
        let model = NodeFormModel(config: NodeFormConfig(parentId: 12), app: app, defaults: defaults)
        await model.start()
        return model
    }

    /// A recording at 12, Stop, Home; the server hears nothing of it for 45 s, and the thread
    /// is opened (fourth look at #1002).
    private func openItsThreadMeanwhile(after seconds: Double) async {
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        _ = await record()
        await pause(seconds)
        voice.stop()
        await pause(0.5)
        app.router.popToRoot(.reflect)
        await pause(0.5)
        leftBehind = true
        await show(12, in: .log)
        await wait("the form") { form != nil }
        await pause(2)
    }

    /// Its last piece is still on the phone.
    func testTheReplyFormLeavesARecordingAloneThatIsBeingSent() async throws {
        cutOff = true
        await openItsThreadMeanwhile(after: 17)
        XCTAssertEqual(arrived["s1"], 1, "the last piece is still on the phone")
        XCTAssertTrue(VoiceRecorder.hasInHand("s1"))
        XCTAssertEqual(form, "")
        let opened = await openForm()
        XCTAssertNil(opened.offer)
        cutOff = false
        await wait("sent") { sent == ["s1"] }
        await pause(1)
        XCTAssertEqual(sent, ["s1"], "once")
        XCTAssertEqual(arrived["s1"], 2)
        XCTAssertEqual(told("s1", "total_chunks"), 2, "whole")
        XCTAssertEqual(told("s1", "parent_id"), 12)
        XCTAssertEqual(server, "recording", "nobody closed it before")
        XCTAssertEqual(form, "")
        XCTAssertFalse(recovered)
        XCTAssertEqual(app.toasts.toasts.count, 0)
    }

    /// Only Stop's own request is still on its way.
    func testTheReplyFormLeavesARecordingAloneWhoseLastRequestIsOnItsWay() async throws {
        closing = 6
        await openItsThreadMeanwhile(after: 1.5)
        XCTAssertEqual(sent, ["s1"])
        XCTAssertTrue(VoiceRecorder.hasInHand("s1"))
        XCTAssertEqual(form, "")
        let opened = await openForm()
        XCTAssertNil(opened.offer)
        await wait("arrived") { server != "recording" }
        XCTAssertEqual(server, "finalizing", "the server makes the entry")
        XCTAssertEqual(sent, ["s1"], "once")
        XCTAssertFalse(recovered)
        XCTAssertEqual(form, "")
    }

    /// Refused: the thread's form offers it as before.
    func testTheReplyFormOffersARecordingThatCouldNotBeSent() async throws {
        refused = ["s1"]
        await openItsThreadMeanwhile(after: 1.5)
        await wait("refused") { !VoiceRecorder.hasInHand("s1") }
        app.router.popToRoot(.log)
        await pause(0.8)
        await show(12, in: .log)
        await wait("the form") { form != nil }
        let opened = await openForm()
        XCTAssertEqual(opened.offer?.goOn, "Recover")
        XCTAssertFalse(recovered, "the person is asked first")
        opened.takeRecording()
        await opened.offerTask?.value
        XCTAssertEqual(opened.content, "The first part.")
        XCTAssertTrue(recovered)
    }

    /// While it is recorded, also paused for longer than 45 s.
    func testTheReplyFormLeavesARunningRecordingAlone() async throws {
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        _ = await record()
        await pause(1)
        voice.pauseRecording()
        leftBehind = true
        app.router.push(.thread(id: 12, awaitLLM: nil))
        await wait("the form") { form != nil }
        await pause(2)
        XCTAssertEqual(form, "")
        let opened = await openForm()
        XCTAssertNil(opened.offer)
        voice.resumeRecording()
        await pause(1)
        voice.stop()
        await wait("sent") { sent == ["s1"] }
        XCTAssertEqual(told("s1", "total_chunks"), arrived["s1"])
    }

    /// Logout while a recording runs and an earlier one is still being sent (#768 with #1002):
    /// the question is the recording's, and within its few seconds both reach the server, the
    /// earlier one as an entry in its thread.
    func testLogoutDuringARecordingWaitsForTheOneBeingSent() async throws {
        closing = 1
        await stopSlowly(6)
        await wait("nothing records: its audio would be deleted") { app.logoutQuestion == .logOut(.audio) }
        await show(99, in: .log)
        await voiceMode(on: 99)
        _ = await record()
        // Long enough to be kept (`VoiceRecorder.shortestKeptRecording`).
        await wait("2.2 s recorded") { voice.elapsed >= 2.2 }
        XCTAssertEqual(app.logoutQuestion, .whileRecording(.audio))

        await app.signOut()

        XCTAssertFalse(VoiceRecorder.hasInHand("s1"), "the server was told, before the sign-in ended")
        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertEqual(sent, ["s1"])
        XCTAssertEqual(told("s1", "parent_id"), 12)
        XCTAssertNotNil(arrived["s2"], "and what was said since")
        XCTAssertTrue(calls.contains("POST /api/drafts/streaming/s2/release"), "offered at the next sign-in")
        XCTAssertEqual(app.toasts.toasts.count, 0)
    }

    func testASignOutEndsTheSending() async throws {
        await stopSlowly(2)
        app.audio.signedOut(unsentAudio: .delete(account: nil))
        await pause(3)
        XCTAssertEqual(sent, [])
        XCTAssertEqual(app.toasts.toasts.count, 0)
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

    // MARK: A live call beside it

    /// Calls are off for this account: a link to one opens Voice in that thread, as a page of its own.
    func testALinkToACallIsAVoicePageLikeAnyOther() async {
        app.open(.call(nodeId: 12))
        await wait("Voice at 12") { voice.threadParentId == 12 }
        XCTAssertNotNil(voice.page)
        XCTAssertEqual(voice.page, app.router.path(for: .reflect).last?.voiceOpening)
        let parent = await record()
        XCTAssertEqual(parent, 12)
    }

    /// "Start a call": back on the Voice page, the conversation goes on where the call ended.
    func testAfterACallThePageGoesOnWhereItEnded() async {
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        spoke(answeredBy: 40)
        await call(from: 40, to: 52)
        XCTAssertEqual(voice.threadParentId, 52)
        XCTAssertEqual(asked, ["parent=12"], "it is still the same conversation")
        let parent = await record()
        XCTAssertEqual(parent, 52)
    }

    /// A link to a call in another thread, opened over a Voice page: that page keeps its thread.
    func testACallInAnotherThreadLeavesThePageItsOwn() async {
        await show(12, in: .reflect)
        await voiceMode(on: 12)
        spoke(answeredBy: 40)
        await call(from: 99, to: 105)
        XCTAssertEqual(voice.threadParentId, 40)
        let parent = await record()
        XCTAssertEqual(parent, 40)
    }

    /// The call's page over the Voice page, what its start and its end tell the app, and Back.
    private func call(from node: Int, to last: Int) async {
        app.router.push(.call(nodeId: node))
        await wait("the call's page") { !app.audio.voiceScreenVisible && app.audio.call.nodeId == node }
        app.audio.call.willStart()
        app.audio.call.didEnd(last)
        app.router.pop()
        await wait("the Voice page") { app.audio.voiceScreenVisible }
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
