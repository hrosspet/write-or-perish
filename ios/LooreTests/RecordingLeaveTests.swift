import AVFoundation
import XCTest
@testable import Loore

/// A 440 Hz tone, 48 kHz mono, played by `AudioFileSource` in real time.
private func toneFile(in root: URL, seconds: Double) throws -> URL {
    let url = root.appendingPathComponent("tone-\(UUID().uuidString).caf")
    let format = AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 1)!
    let file = try AVAudioFile(forWriting: url, settings: format.settings)
    let frames = AVAudioFrameCount(seconds * 48_000)
    if frames > 0 {
        let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: frames)!
        buffer.frameLength = frames
        let samples = buffer.floatChannelData![0]
        for i in 0..<Int(frames) {
            samples[i] = Float(sin(2 * Double.pi * 440 * Double(i) / 48_000) * 0.3)
        }
        try file.write(from: buffer)
    }
    return url
}

/// A field in an upload's multipart body.
private func field(_ name: String, _ body: Data) -> String? {
    let text = String(decoding: body, as: UTF8.self)
    guard let r = text.range(of: "name=\"\(name)\"\r\n\r\n") else { return nil }
    return String(text[r.upperBound...].prefix { $0.isLetter || $0.isNumber })
}

/// The chunk index in an upload's multipart body.
private func chunkIndex(_ body: Data) -> Int { field("chunk_index", body).flatMap { Int($0) } ?? -1 }

private struct StoredChunk {
    var session: String
    var index: Int
    var body: Data
}

/// Holds the fake server's answers while closed (a slow network).
private final class Gate: @unchecked Sendable {
    private let lock = NSLock()
    private var isOpen = true
    var open: Bool {
        get { lock.lock(); defer { lock.unlock() }; return isOpen }
        set { lock.lock(); isOpen = newValue; lock.unlock() }
    }
}

/// A test upload queue whose fake server stores every chunk.
@MainActor
private func makeUploader(root: URL, gate: Gate, stored: @escaping @MainActor (StoredChunk) -> Void) -> ChunkUploader {
    let uploader = ChunkUploader(root: root.appendingPathComponent("uploads"), useBackgroundSession: false)
    uploader.delay = { _ in 0.001 }
    uploader.cookieHeader = { _ in [:] }
    uploader.transport = { request, file in
        while !gate.open { try await Task.sleep(nanoseconds: 20_000_000) }
        let body = try Data(contentsOf: file)
        stored(StoredChunk(session: request.url!.pathComponents[1], index: chunkIndex(body), body: body))
        return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil,
                                                 headerFields: nil)!)
    }
    return uploader
}

/// #753: leaving mid-recording (the Voice screen or the writing form went away)
/// keeps the piece recorded since the last 15-second cut. The real recorder,
/// encoder and upload queue, with a tone file as the microphone and a fake
/// server that stores every chunk.
@MainActor
final class RecordingLeaveTests: XCTestCase {
    private var root: URL!
    private var uploader: ChunkUploader!
    private var log: RecordingLog!
    private let gate = Gate()
    private var stored: [StoredChunk] = []
    private var released: [String] = []
    private var discarded: [String] = []

    override func setUp() async throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent("leave-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        uploader = makeUploader(root: root, gate: gate) { [unowned self] in self.stored.append($0) }
        log = RecordingLog(directory: root.appendingPathComponent("logs"))
    }

    override func tearDown() async throws {
        gate.open = true
        try? FileManager.default.removeItem(at: root)
    }

    private func url(_ session: String) -> URL {
        URL(string: "http://test/\(session)/audio-chunk")!
    }

    private func recorder(seconds: Double = 6) throws -> VoiceRecorder {
        VoiceRecorder(uploader: uploader, debugFile: try toneFile(in: root, seconds: seconds), recordingLog: log)
    }

    /// `leave()` as Voice and the dictation call it, noting releases and discards.
    private func leave(_ recorder: VoiceRecorder) -> Task<RecordingLeft, Never> {
        recorder.leave(release: { [unowned self] in self.released.append($0) },
                       discard: { [unowned self] in self.discarded.append($0) })
    }

    private func wait(_ what: String, timeout: Double = 10, _ condition: () -> Bool) async {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() && Date() < deadline {
            try? await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertTrue(condition(), "timed out waiting: \(what)")
    }

    private func hasFtyp(_ data: Data) -> Bool { data.range(of: Data("ftyp".utf8)) != nil }

    private func queued(_ session: String) -> Bool {
        FileManager.default.fileExists(atPath: root.appendingPathComponent("uploads/\(session)").path)
    }

    func testLeavingMidRecordingQueuesTheUnfinishedPiece() async throws {
        let recorder = try recorder()
        try recorder.start(sessionId: "s1", uploadURL: url("s1"), firstChunkIndex: 0, elapsedOffset: 0)
        await wait("2.5 s recorded") { recorder.elapsed >= 2.5 }
        XCTAssertTrue(stored.isEmpty, "nothing is cut before 15 s")

        let left = leave(recorder)
        XCTAssertFalse(recorder.isRecording, "capture stops at once")
        let result = await left.value

        XCTAssertEqual(result, .stored(sessionId: "s1"))
        XCTAssertEqual(stored.map(\.session), ["s1"])
        XCTAssertEqual(stored.map(\.index), [0])
        XCTAssertTrue(hasFtyp(stored[0].body), "chunk 0 carries the init segment")
        // 2.5 s of AAC at 64 kbps is about 20 KB.
        XCTAssertGreaterThan(stored[0].body.count, 12_000)
        XCTAssertEqual(released, ["s1"], "offered for recovery at once")
        XCTAssertEqual(discarded, [])
        XCTAssertFalse(queued("s1"), "nothing of it left in the queue")
    }

    // #753 review: a Record tapped by accident and Back. Under
    // `shortestKeptRecording`, with no earlier piece, the session is discarded
    // as before #753 (not offered, not transcribed by Text mode).
    func testALeftRecordingUnderTheMinimumWithNoEarlierPieceIsDiscarded() async throws {
        XCTAssertEqual(VoiceRecorder.shortestKeptRecording, 2)
        let recorder = try recorder()
        try recorder.start(sessionId: "s1", uploadURL: url("s1"), firstChunkIndex: 0, elapsedOffset: 0)
        await wait("1 s recorded") { recorder.elapsed >= 1 }

        let result = await leave(recorder).value

        XCTAssertEqual(result, .empty(sessionId: "s1"))
        XCTAssertEqual(discarded, ["s1"])
        XCTAssertEqual(released, [])
        XCTAssertTrue(stored.isEmpty, "nothing uploaded")
        XCTAssertFalse(queued("s1"))
    }

    // Continuing an existing recording is kept however short the new part is.
    func testAContinuedRecordingIsKeptHoweverShort() async throws {
        let recorder = try recorder()
        try recorder.startHoldingChunks(sessionId: "s5", uploadURL: url("s5"), firstChunkIndex: 4, elapsedOffset: 60)
        recorder.releaseHeldChunks(firstChunkIndex: 4)
        await wait("0.5 s recorded") { recorder.elapsed >= 60.5 }

        let result = await leave(recorder).value

        XCTAssertEqual(result, .stored(sessionId: "s5"))
        XCTAssertEqual(stored.map(\.index), [4])
        XCTAssertEqual(released, ["s5"])
        XCTAssertEqual(discarded, [])
    }

    // What `cancel()` (and leaving before #753) did: the piece since the last
    // cut never reaches the queue. Sign-out still cancels.
    func testCancelDropsTheUnfinishedPiece() async throws {
        let recorder = try recorder()
        try recorder.start(sessionId: "s1", uploadURL: url("s1"), firstChunkIndex: 0, elapsedOffset: 0)
        await wait("2.5 s recorded") { recorder.elapsed >= 2.5 }
        recorder.cancel()
        try await Task.sleep(nanoseconds: 300_000_000)
        XCTAssertTrue(stored.isEmpty)
    }

    // #388: a continued recording sends nothing before its claim answered.
    func testLeavingAContinueHeldForItsClaimSendsNothing() async throws {
        let recorder = try recorder()
        try recorder.startHoldingChunks(sessionId: "s2", uploadURL: url("s2"), firstChunkIndex: 4, elapsedOffset: 60)
        await wait("1 s recorded") { recorder.elapsed >= 61 }

        let result = await leave(recorder).value
        try await Task.sleep(nanoseconds: 200_000_000)

        XCTAssertEqual(result, .nothing)
        XCTAssertFalse(recorder.isRecording)
        XCTAssertTrue(stored.isEmpty)
        XCTAssertEqual(released + discarded, [])
    }

    func testLeavingWithoutAnyAudioDiscardsTheSession() async throws {
        let recorder = try recorder(seconds: 0)
        try recorder.start(sessionId: "s3", uploadURL: url("s3"), firstChunkIndex: 0, elapsedOffset: 0)
        try await Task.sleep(nanoseconds: 300_000_000)

        let result = await leave(recorder).value

        XCTAssertEqual(result, .empty(sessionId: "s3"))
        XCTAssertEqual(discarded, ["s3"])
        XCTAssertTrue(stored.isEmpty)
    }

    func testNothingRecordingIsNothingToLeave() async {
        let recorder = VoiceRecorder(uploader: uploader, recordingLog: log)
        let result = await leave(recorder).value
        XCTAssertEqual(result, .nothing)
        XCTAssertEqual(released + discarded, [])
    }

    // The recorder is free at once: the next recording starts while the left
    // one still finishes, and each keeps its own chunks.
    func testTheNextRecordingStartsAtOnceAndKeepsItsOwnChunks() async throws {
        let recorder = try recorder()
        try recorder.start(sessionId: "a", uploadURL: url("a"), firstChunkIndex: 0, elapsedOffset: 0)
        await wait("2.5 s recorded") { recorder.elapsed >= 2.5 }

        let left = leave(recorder)
        try recorder.start(sessionId: "b", uploadURL: url("b"), firstChunkIndex: 0, elapsedOffset: 0)
        await wait("b records") { recorder.elapsed >= 1 }
        let leftResult = await left.value
        let outcome = await recorder.stop()

        XCTAssertEqual(leftResult, .stored(sessionId: "a"))
        XCTAssertEqual(outcome.produced, 1)
        XCTAssertEqual(outcome.failed, [])
        XCTAssertEqual(stored.filter { $0.session == "a" }.map(\.index), [0])
        XCTAssertEqual(stored.filter { $0.session == "b" }.map(\.index), [0])
        XCTAssertTrue(stored.allSatisfy { hasFtyp($0.body) })
    }

    // #753 review, must-fix: the left recording's uploads are slow, and the
    // person continues the same session on this phone before they land (as
    // Voice's Continue recording does: held, then the claim answers). The late
    // leave does nothing to the session: no forget, no release, no discard.
    // The continuation's pieces are queued, and nothing is lost.
    func testALateLeaveLeavesAContinuedRecordingAlone() async throws {
        gate.open = false
        let recorder = try recorder(seconds: 10)
        try recorder.start(sessionId: "s1", uploadURL: url("s1"), firstChunkIndex: 0, elapsedOffset: 0)
        await wait("2.5 s recorded") { recorder.elapsed >= 2.5 }
        let left = leave(recorder)

        try recorder.startHoldingChunks(sessionId: "s1", uploadURL: url("s1"), firstChunkIndex: 1, elapsedOffset: 15)
        recorder.releaseHeldChunks(firstChunkIndex: 1)
        await wait("1 s more recorded") { recorder.elapsed >= 16 }
        gate.open = true
        let result = await left.value

        XCTAssertEqual(result, .reopened(sessionId: "s1"))
        XCTAssertEqual(released, [])
        XCTAssertEqual(discarded, [])
        XCTAssertTrue(recorder.isRecording)

        let outcome = await recorder.stop()
        XCTAssertEqual(outcome.failed, [])
        XCTAssertEqual(outcome.totalForFinalize, 2)
        XCTAssertEqual(stored.filter { $0.session == "s1" }.map(\.index).sorted(), [0, 1])
    }

    // The writing form holds this next to its dictation: SwiftUI releases it
    // when the form goes away for good, and the dictation leaves then.
    func testTheFormsDictationLeavesWhenTheFormsStateIsReleased() async {
        let ended = Counter()
        var lifetime: DictationLifetime? = DictationLifetime { ended.count += 1 }
        try? await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertNotNil(lifetime)
        XCTAssertEqual(ended.count, 0, "not while the form is there")

        lifetime = nil
        await wait("left") { ended.count == 1 }
        try? await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(ended.count, 1, "once")
    }

    // Sign-out deletes the queue before the left recording's last piece is
    // handed over: nothing of it is written or sent, and nothing is released.
    func testALeaveFinishingAfterTheQueueWasDeletedKeepsNothing() async throws {
        let recorder = try recorder()
        try recorder.start(sessionId: "s4", uploadURL: url("s4"), firstChunkIndex: 0, elapsedOffset: 0)
        await wait("2.5 s recorded") { recorder.elapsed >= 2.5 }

        let left = leave(recorder)
        uploader.reset(account: nil)
        let result = await left.value

        XCTAssertEqual(result, .nothing)
        XCTAssertTrue(stored.isEmpty)
        XCTAssertEqual(released + discarded, [])
        let leftovers = (try? FileManager.default.contentsOfDirectory(
            atPath: root.appendingPathComponent("uploads").path)) ?? []
        XCTAssertEqual(leftovers, [])
    }
}

/// `DictationController.leave()`: the writing form went away for good. The
/// real controller and recorder, a tone file as the microphone, a stubbed
/// server and a test upload queue.
@MainActor
final class DictationLeaveTests: XCTestCase {
    private var root: URL!
    private var app: AppState!
    private var uploader: ChunkUploader!
    private let gate = Gate()
    private var stored: [StoredChunk] = []
    /// Seconds the session's init takes.
    private var initDelay: TimeInterval = 0
    /// Whose account a sign-in loads.
    private var dashboard = "{}"
    /// What the server says about the recording after its Stop.
    private var status = "completed"

    override func setUp() async throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent("dictation-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        var launch = LaunchOptions()
        // Longer than any test needs: a Mac of GitHub's sometimes stands still
        // for seconds, and a recording ends by itself with its sound.
        launch.debugAudioFile = try toneFile(in: root, seconds: 60).path
        app = AppState(launch: launch, secureStore: InMemorySecureStore(),
                       defaults: UserDefaults(suiteName: "loore-tests-\(UUID().uuidString)")!)
        app.useForTesting(api: makeStubbedClient(environment: .local),
                          user: try decode(CurrentUser.self, StubbedAppTestCase.userJSON))
        uploader = makeUploader(root: root, gate: gate) { [unowned self] in self.stored.append($0) }
        StubURLProtocol.install { [unowned self] request in
            let path = request.url?.path(percentEncoded: true) ?? ""
            switch (request.httpMethod ?? "", path) {
            case ("POST", APIPath.streamingInit):
                return StubResponse(status: 200, chunks: [Data(#"{"session_id":"d1","draft_id":5}"#.utf8)],
                                    chunkDelay: self.initDelay)
            case ("GET", APIPath.dashboard):
                return .json(200, self.dashboard)
            case ("GET", APIPath.streamingStatus("d1")):
                return .json(200, #"{"session_id":"d1","streaming_status":"\#(self.status)","content":"hello","chunks":[]}"#)
            case (_, _) where path.contains("/sse/"):
                return .eventStream(": waiting\n\n", delay: 30)
            default:
                return .json(200, "{}")
            }
        }
    }

    override func tearDown() async throws {
        StubURLProtocol.reset()
        try? FileManager.default.removeItem(at: root)
    }

    private var calls: [String] {
        StubURLProtocol.requests.map { "\($0.httpMethod ?? "") \($0.url?.path(percentEncoded: true) ?? "")" }
    }

    private func wait(_ what: String, timeout: Double = 10, _ condition: () -> Bool) async {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() && Date() < deadline {
            try? await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertTrue(condition(), "timed out waiting: \(what)")
    }

    private func start() -> (DictationController, Counter) {
        let dictation = DictationController(app: app, uploader: uploader)
        let ended = Counter()
        dictation.callbacks.failed = { message, _ in if message == nil { ended.count += 1 } }
        dictation.start(parentId: nil, privacy: "private", aiUsage: "chat")
        return (dictation, ended)
    }

    func testLeavingWhileRecordingKeepsTheRecordingAndReleasesIt() async throws {
        let (dictation, ended) = start()
        await wait("recording") { dictation.state == .recording }
        await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }

        let left = dictation.leave()
        XCTAssertEqual(dictation.state, .idle, "capture stops at once")
        XCTAssertEqual(ended.count, 1, "the form hears it ended")
        XCTAssertNil(app.audio.activeDictation)
        XCTAssertTrue(VoiceRecorder.hasInHand("d1"), "its last piece is on its way: no form takes its draft (#1002)")
        let result = await left?.value

        XCTAssertFalse(VoiceRecorder.hasInHand("d1"))
        XCTAssertEqual(result, .stored(sessionId: "d1"))
        XCTAssertEqual(stored.map(\.index), [0])
        await wait("released") { calls.contains("POST /api/drafts/streaming/d1/release") }
        let release = StubURLProtocol.requests.last { $0.url?.path(percentEncoded: true) == "/api/drafts/streaming/d1/release" }
        let body = (try? JSONSerialization.jsonObject(with: release?.httpBody ?? Data())) as? [String: Any]
        XCTAssertEqual(body?["device_key"] as? String, RecordingDevice.key)
        XCTAssertFalse(calls.contains { $0.hasSuffix("/finalize") || $0.hasSuffix("/discard") })
    }

    func testLeavingAShortAccidentalRecordingDiscardsIt() async throws {
        let (dictation, _) = start()
        await wait("recording") { dictation.state == .recording }
        await wait("0.5 s recorded") { dictation.elapsed >= 0.5 }

        let result = await dictation.leave()?.value

        XCTAssertEqual(result, .empty(sessionId: "d1"))
        await wait("discarded") { calls.contains("DELETE /api/drafts/streaming/d1/discard") }
        XCTAssertTrue(stored.isEmpty)
        XCTAssertFalse(calls.contains { $0.hasSuffix("/release") })
    }

    // The form closed while the session was being made: no recording starts,
    // and the session made for it is discarded.
    func testLeavingWhileStartingDiscardsTheNewSession() async throws {
        initDelay = 0.5
        let (dictation, ended) = start()
        await wait("init sent") { calls.contains("POST /api/drafts/streaming/init") }
        XCTAssertEqual(dictation.state, .initializing)

        XCTAssertNil(dictation.leave())
        XCTAssertEqual(dictation.state, .idle)
        XCTAssertEqual(ended.count, 1)

        await wait("discarded") { calls.contains("DELETE /api/drafts/streaming/d1/discard") }
        try await Task.sleep(nanoseconds: 300_000_000)
        XCTAssertEqual(dictation.state, .idle, "no recording started")
        XCTAssertTrue(stored.isEmpty)
        XCTAssertFalse(calls.contains { $0.contains("/sse/") })
    }

    // A Stop already on its way finishes: finalize, then the transcript.
    func testLeavingWhileFinalizingLetsTheStopFinish() async throws {
        let (dictation, _) = start()
        var transcript: String?
        dictation.callbacks.finished = { _, content in transcript = content }
        StubURLProtocol.install { request in
            switch request.url?.path(percentEncoded: true) {
            case APIPath.streamingInit: return .json(200, #"{"session_id":"d1","draft_id":5}"#)
            case APIPath.streamingFinalize("d1"): return StubResponse(status: 202, chunks: [Data("{}".utf8)], chunkDelay: 1)
            case APIPath.streamingStatus("d1"):
                return .json(200, #"{"session_id":"d1","streaming_status":"completed","content":"hello","chunks":[]}"#)
            default: return .json(404, "{}")
            }
        }
        await wait("recording") { dictation.state == .recording }
        await wait("0.5 s recorded") { dictation.elapsed >= 0.5 }
        dictation.stop()
        XCTAssertEqual(dictation.state, .finalizing)

        XCTAssertNil(dictation.leave())
        XCTAssertEqual(dictation.state, .finalizing)

        // No form takes its draft until the server was told; then one opened again shows the
        // text as it comes (#1002).
        await wait("Stop's request") { calls.contains("POST /api/drafts/streaming/d1/finalize") }
        XCTAssertTrue(VoiceRecorder.hasInHand("d1"))
        await wait("told") { !VoiceRecorder.hasInHand("d1") }
        XCTAssertEqual(dictation.state, .finalizing)
        await wait("transcript") { transcript == "hello" }
        XCTAssertTrue(calls.contains("POST /api/drafts/streaming/d1/finalize"))
        XCTAssertFalse(calls.contains { $0.hasSuffix("/release") || $0.hasSuffix("/discard") })
    }

    // A.249: no wait after Stop ends without a word, or never: the server gives
    // the recording back, or its text takes too long.
    func testAWaitForTheTextThatEndsWithoutItIsSaid() async throws {
        for (answer, sentence) in [("recording", VoiceTurnController.givenBackMessage),
                                   ("finalizing", VoiceTurnController.transcriptionSlowMessage)] {
            status = answer
            let dictation = DictationController(app: app, uploader: uploader)
            dictation.statusPoll = 0.05
            dictation.statusGiveUp = 0.5
            var said: [String?] = []
            dictation.callbacks.failed = { message, _ in said.append(message) }
            dictation.start(parentId: nil, privacy: "private", aiUsage: "chat")
            await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }
            dictation.stop()
            await wait(answer) { !said.isEmpty }
            XCTAssertEqual(said, [sentence])
            XCTAssertNotEqual(dictation.state, .finalizing)
        }
    }

    // A.249: said while it lasts, not only when the phone gives up.
    func testATextThatIsLateIsShownUntilItIsThere() async throws {
        status = "finalizing"
        let dictation = DictationController(app: app, uploader: uploader)
        dictation.statusPoll = 0.05
        dictation.textLateAfter = 0.2
        var text: String?
        dictation.callbacks.finished = { _, content in text = content }
        dictation.start(parentId: nil, privacy: "private", aiUsage: "chat")
        await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }
        dictation.stop()
        await wait("said") { !app.toasts.toasts.isEmpty }
        try await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(app.toasts.toasts.map(\.message), [RecordingLimits.textLateMessage], "once")
        XCTAssertEqual(dictation.state, .finalizing)
        status = "completed"
        await wait("the text") { text != nil }
        await wait("gone") { app.toasts.toasts.isEmpty }
    }

    // #768: Logout while a recording runs asks first, and what was said since
    // the last cut piece reaches the server before the sign-in ends.
    func testLogoutWhileRecordingAsksAndSendsTheLastPieceFirst() async throws {
        app.audio.uploader = uploader
        XCTAssertNil(app.logoutQuestion)
        let (dictation, _) = start()
        await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }
        XCTAssertTrue(app.signOutDeletesUnsentAudio)
        XCTAssertEqual(app.logoutQuestion, .whileRecording(.audio))

        await app.signOut()

        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertEqual(stored.map(\.index), [0])
        XCTAssertTrue(calls.contains("POST /api/drafts/streaming/d1/release"), "offered at the next sign-in")
    }

    // Offline: Logout does not wait for longer than it says, and nothing of the
    // recording stays on the phone (the question named it).
    func testLogoutWhileRecordingWithoutAConnectionDeletesWhatIsLeft() async throws {
        app.audio.uploader = uploader
        app.audio.signOutWait = 0.3
        gate.open = false
        let (dictation, _) = start()
        await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }

        await app.signOut()

        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertTrue(stored.isEmpty)
        try await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertFalse(uploader.holdsUnsentAudio(account: nil))
    }

    /// A recording made earlier whose audio did not reach Loore.
    private func queueEarlierRecording() {
        uploader.resumePending(account: 5)
        uploader.open(sessionId: "old", uploadURL: URL(string: "http://x/old/c")!)
        uploader.enqueue(sessionId: "old", chunk: RecordedChunk(index: 0, data: Data(repeating: 9, count: 32), duration: 15))
    }

    // An earlier recording waits on this phone (refused, or stopped without a
    // connection): the question names it, and it is tried before it is deleted.
    func testLogoutWhileRecordingSendsAnEarlierRecordingToo() async throws {
        app.audio.uploader = uploader
        let works = uploader.transport
        uploader.transport = { _, _ in throw URLError(.notConnectedToInternet) }
        queueEarlierRecording()
        let outcome = await uploader.settle(sessionId: "old")
        XCTAssertEqual(outcome.failed, [0])
        uploader.transport = works
        let (dictation, _) = start()
        await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }
        let question = try XCTUnwrap(app.logoutQuestion)
        XCTAssertTrue(question.message.hasSuffix("is deleted from this phone, also from earlier recordings."))

        await app.signOut()

        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertEqual(stored.filter { $0.session == "old" }.map(\.index), [0])
        XCTAssertEqual(stored.count, 2, "and the running recording")
        XCTAssertFalse(uploader.holdsUnsentAudio(account: nil))
    }

    // The connection came back during the 16 s before the next attempt: Logout
    // does not wait for them, for this recording and for an earlier one.
    func testLogoutWhileRecordingDoesNotWaitForTheRetryPause() async throws {
        app.audio.uploader = uploader
        let works = uploader.transport
        var attempts = 0
        uploader.transport = { _, _ in
            attempts += 1
            throw URLError(.notConnectedToInternet)
        }
        uploader.delay = { _ in 16 }
        uploader.resumePending(account: 5)
        let (dictation, _) = start()
        await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }
        // A piece of the running recording that was cut before.
        uploader.enqueue(sessionId: "d1", chunk: RecordedChunk(index: 7, data: Data(repeating: 9, count: 32), duration: 15))
        queueEarlierRecording()
        uploader.close(sessionId: "old")
        await wait("both wait for their next attempt") { attempts == 2 }
        uploader.transport = works
        let began = Date()

        // Measured until all of it is on the server: WebKit, which forgets the web sheets' sign-in
        // after that, takes up to ten seconds on GitHub's Macs.
        let signingOut = Task { await app.signOut() }
        await wait("sent") { stored.count >= 3 }
        XCTAssertLessThan(Date().timeIntervalSince(began), 4)
        await signingOut.value
        XCTAssertEqual(stored.filter { $0.session == "old" }.map(\.index), [0])
        XCTAssertEqual(stored.filter { $0.session != "old" }.map(\.index).sorted(), [0, 7])
    }

    /// Account 5 records, account 7's unsent audio is on this phone too, and the
    /// person logs out while the last piece cannot go: Logout waits.
    private func logOutAndWait() async throws -> Task<Void, Never> {
        app.audio.uploader = uploader
        gate.open = false
        uploader.resumePending(account: 7)
        uploader.open(sessionId: "s7", uploadURL: URL(string: "http://x/s7/c")!)
        uploader.enqueue(sessionId: "s7", chunk: RecordedChunk(index: 0, data: Data(repeating: 7, count: 32), duration: 15))
        uploader.hold()
        uploader.resumePending(account: 5)
        let (dictation, _) = start()
        await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }
        let signOut = Task { await app.signOut() }
        await wait("Logout waits for the last piece") { dictation.state == .idle && uploader.holdsUnsentAudio(account: 5) }
        XCTAssertEqual(app.phase, .signedIn)
        return signOut
    }

    // The sign-in ends by itself during that wait (a 401): only this account's
    // audio goes, as the person agreed.
    func testASignInThatEndsWhileLogoutWaitsDeletesOnlyItsOwnAudio() async throws {
        let signOut = try await logOutAndWait()

        await app.signOutLocally()
        await signOut.value

        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 7), "another account's audio is never this Logout's")
        XCTAssertFalse(uploader.holdsUnsentAudio(account: 5))
        XCTAssertEqual(app.toasts.toasts, [], "nothing says that it is kept (A.249)")
    }

    // ...and another account signs in meanwhile: its session and its audio are
    // left alone.
    func testANewSignInWhileLogoutWaitsIsLeftAlone() async throws {
        dashboard = #"{"user":\#(StubbedAppTestCase.userJSON.replacingOccurrences(of: "\"id\":5", with: "\"id\":7"))}"#
        let signOut = try await logOutAndWait()

        await app.signOutLocally()
        await app.signInCompleted()
        XCTAssertEqual(app.user?.id, 7)
        await signOut.value

        XCTAssertEqual(app.phase, .signedIn)
        XCTAssertEqual(app.user?.id, 7)
        XCTAssertEqual(uploader.account, 7)
        gate.open = true
        await wait("its audio is sent") { stored.contains { $0.session == "s7" } }
    }

    // A sign-out the person did not ask for (a 401) keeps the last piece of a
    // running dictation for the next sign-in, as Voice's.
    func testASignOutByTheServerKeepsARunningDictationsLastPiece() async throws {
        app.audio.uploader = uploader
        let (dictation, _) = start()
        await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }

        await app.signOutLocally()
        // On a slow Mac that takes longer than a piece, and the first one is cut and sent meanwhile.
        let sent = stored.map(\.index)

        await wait("the last piece queued") { uploader.holdsUnsentAudio(account: nil) }
        XCTAssertEqual(stored.map(\.index), sent, "held until the account signs in again")
    }

    // ...and says so on the sign-in screen, once, however many requests were
    // refused at that moment, until somebody signs in (A.249).
    func testASignInThatEndsDuringARecordingIsSaidUntilTheNextSignIn() async throws {
        app.audio.uploader = uploader
        uploader.resumePending(account: 5)
        dashboard = #"{"user":\#(StubbedAppTestCase.userJSON)}"#
        let (dictation, _) = start()
        await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }

        async let one: Void = app.signOutLocally()
        async let two: Void = app.signOutLocally()
        _ = await (one, two)
        app.handle(.unauthorized())

        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertEqual(app.toasts.toasts.map(\.message), [
            "You’ve been signed out, so recording stopped here. What you recorded is kept on this phone; sign in again to send it to Loore.",
        ])
        XCTAssertEqual(app.toasts.toasts.map(\.lasting), [true])

        await app.signInCompleted()
        XCTAssertEqual(app.toasts.toasts, [])
        await wait("sent") { stored.map(\.index) == [0] }
    }

    // Audio of an earlier recording that waits on this phone is named too.
    func testASignInThatEndsWithUnsentAudioOnThePhoneSaysThatItIsKept() async throws {
        app.audio.uploader = uploader
        gate.open = false
        uploader.resumePending(account: 5)
        uploader.open(sessionId: "s5", uploadURL: URL(string: "http://x/s5/c")!)
        uploader.enqueue(sessionId: "s5", chunk: RecordedChunk(index: 0, data: Data(repeating: 5, count: 32), duration: 15))

        await app.signOutLocally()

        XCTAssertEqual(app.toasts.toasts.map(\.message), ["You’ve been signed out. " + AudioCenter.keptAfterSignOut])
        XCTAssertEqual(LocalNotice.signedOut.title, "You’ve been signed out")
        XCTAssertEqual(LocalNotice.signedOut.body, AudioCenter.keptAfterSignOut)
    }

    func testASignInThatEndsWithNothingUnsentSaysNothing() async throws {
        app.audio.uploader = uploader
        await app.signOutLocally()
        XCTAssertEqual(app.toasts.toasts, [])
    }

    // A.249: a dictation says where its text ends when it gets there, not only
    // when the server's next batch is refused; that adds nothing.
    func testADictationSaysWhenItsTextEnds() async throws {
        XCTAssertEqual(DictationController(app: app).untranscribedAfter, 2 * 60 * 60)
        let dictation = DictationController(app: app, uploader: uploader)
        dictation.untranscribedAfter = 1
        dictation.start(parentId: nil, privacy: "private", aiUsage: "chat")
        await wait("said") { !app.toasts.toasts.isEmpty }
        XCTAssertGreaterThanOrEqual(dictation.elapsed, 1)
        dictation.noticeUntranscribed("recording_too_long")

        XCTAssertEqual(app.toasts.toasts.map(\.message), [RecordingLimits.tooLongMessage])
        XCTAssertEqual(dictation.state, .recording, "the recording goes on")
        await dictation.leave()?.value
    }

    // #755: the server refuses the first piece. The dictation stops at once with
    // the server's sentence, nothing is finalized, and everything said stays on
    // the phone.
    func testARefusedFirstPieceStopsTheDictationInTheServersWords() async throws {
        let words = "You have several recordings that are not finished. Save, finish or discard one of them, then start a new one."
        uploader.transport = { request, _ in
            (Data(#"{"error":"\#(words)","code":"too_many_recordings"}"#.utf8),
             HTTPURLResponse(url: request.url!, statusCode: 429, httpVersion: nil, headerFields: nil)!)
        }
        var toasts: [String] = []
        uploader.onRefused = { _, message in toasts.append(message) }
        let (dictation, _) = start()
        var failure: String?
        dictation.callbacks.failed = { message, _ in failure = message }
        await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }

        // A call takes the microphone: the first piece is cut and sent now.
        dictation.systemInterruptionBegan()

        await wait("stopped") { dictation.state == .error }
        XCTAssertEqual(failure, words + " What you recorded is kept on this phone, and Loore tries again later.")
        XCTAssertEqual(toasts, [], "said once")
        XCTAssertFalse(calls.contains { $0.hasSuffix("/finalize") || $0.hasSuffix("/discard") })
        XCTAssertTrue(uploader.holdsUnsentAudio(account: nil), "the audio stays on the phone")
        XCTAssertTrue(dictation.hasRecording, "and can be saved")
    }

    // MARK: Ended or continued elsewhere, and a full storage (A.247)

    /// A dictation of 2.5 s whose pieces the server takes and answers like this.
    private func dictate(_ state: String, _ words: String?) async -> (DictationController, () -> String?) {
        uploader.transport = { [unowned self] request, file in
            let body = try Data(contentsOf: file)
            self.stored.append(StoredChunk(session: "d1", index: chunkIndex(body), body: body))
            var answer: [String: Any] = ["sha256": field("sha256", body) ?? "", "recording": state]
            answer["message"] = words
            return (try JSONSerialization.data(withJSONObject: answer),
                    HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
        }
        let (dictation, _) = start()
        var failure: String?
        dictation.callbacks.failed = { message, _ in failure = message }
        await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }
        return (dictation, { failure })
    }

    /// The app asked the server to finalize, release or discard a recording.
    private var askedToClose: Bool {
        calls.contains { $0.hasSuffix("/finalize") || $0.hasSuffix("/release") || $0.hasSuffix("/discard") }
    }

    func testADictationAnotherDeviceGoesOnWithStopsInTheServersWords() async throws {
        let words = "This recording goes on elsewhere. What you said here is part of it."
        let (dictation, failure) = await dictate("continued_elsewhere", words)

        // A call takes the microphone: the first piece is cut and sent now.
        dictation.systemInterruptionBegan()

        await wait("stopped") { dictation.state == .error }
        XCTAssertEqual(failure(), words)
        XCTAssertNil(app.audio.activeDictation)
        await wait("its last piece is sent too") { !VoiceRecorder.hasInHand("d1") }
        await wait("nothing of it is left here") { !uploader.holdsUnsentAudio(account: nil) }
        XCTAssertEqual(stored.first?.index, 0)
        XCTAssertTrue(dictation.hasRecording, "and can be saved")
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertFalse(askedToClose, "it is the other device's")
    }

    func testAStopThatHearsOfTheEndFinalizesNothing() async throws {
        let words = "This recording was ended elsewhere. What you said here is kept as a draft of its own."
        let (dictation, failure) = await dictate("ended", words)

        dictation.stop()

        await wait("said") { dictation.state == .error }
        XCTAssertEqual(failure(), words)
        XCTAssertEqual(stored.map(\.index), [0], "what was said is sent first")
        XCTAssertFalse(uploader.holdsUnsentAudio(account: nil))
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertFalse(askedToClose)
    }

    func testAStopRefusedForAnEndedRecordingSaysWhereTheWordsAre() async throws {
        let (dictation, failure) = await dictate("open", nil)
        StubURLProtocol.install { request in
            request.url?.path(percentEncoded: true) == APIPath.streamingFinalize("d1")
                ? .json(409, #"{"code":"session_ended","error":"It was ended elsewhere. What you said is kept on Loore."}"#)
                : .json(200, "{}")
        }

        dictation.stop()

        await wait("said") { dictation.state == .error }
        XCTAssertEqual(failure(), "It was ended elsewhere. What you said is kept on Loore.")
        XCTAssertFalse(VoiceRecorder.hasInHand("d1"))
    }

    func testADictationTheStorageHasNoRoomForStopsAndItsTextComes() async throws {
        uploader.writeFile = { _, _ in throw CocoaError(.fileWriteOutOfSpace) }
        uploader.memoryTransport = { [unowned self] request, body in
            self.stored.append(StoredChunk(session: "d1", index: chunkIndex(body), body: body))
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
        }
        let (dictation, _) = start()
        var text: String?
        dictation.callbacks.finished = { _, content in text = content }
        await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }

        dictation.systemInterruptionBegan()

        await wait("its text") { text == "hello" }
        XCTAssertEqual(app.toasts.toasts.map(\.message).filter { $0 == ChunkUploader.storageFullMessage }.count, 1)
        XCTAssertEqual(stored.first?.index, 0)
        XCTAssertTrue(calls.contains("POST /api/drafts/streaming/d1/finalize"))
    }

    func testLeavingAnIdleFormDoesNothing() {
        let dictation = DictationController(app: app, uploader: uploader)
        XCTAssertNil(dictation.leave())
        XCTAssertEqual(dictation.state, .idle)
        XCTAssertTrue(calls.isEmpty)
    }
}

@MainActor
private final class Counter {
    var count = 0
}
