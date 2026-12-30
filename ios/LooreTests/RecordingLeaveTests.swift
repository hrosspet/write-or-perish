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

    // Stop, Voice left and opened again, Record, all while the stopped recording's
    // last piece is still being sent: its end touches nothing of the new one, which
    // had no sound from then on.
    func testARecordingBegunWhileTheStoppedOneIsStillSentKeepsItsSound() async throws {
        gate.open = false
        let recorder = try recorder(seconds: 10)
        try recorder.start(sessionId: "a", uploadURL: url("a"), firstChunkIndex: 0, elapsedOffset: 0)
        await wait("2.5 s recorded") { recorder.elapsed >= 2.5 }
        let stopping = Task { await recorder.stop() }
        await wait("the last piece is on its way") { uploader.outcome("a").produced == 1 }
        XCTAssertFalse(recorder.isRecording, "the microphone closes at Stop, not after the uploads")
        XCTAssertTrue(stored.isEmpty)

        try recorder.start(sessionId: "b", uploadURL: url("b"), firstChunkIndex: 0, elapsedOffset: 0)
        await wait("b records") { recorder.elapsed >= 1 }
        gate.open = true
        let first = await stopping.value
        XCTAssertEqual(first.stored, 1)
        XCTAssertEqual(first.failed, [])

        XCTAssertTrue(recorder.isRecording)
        await wait("b goes on") { recorder.elapsed >= 2.5 }
        let second = await leave(recorder).value
        XCTAssertEqual(second, .stored(sessionId: "b"), "b is still this recorder's: its last piece is kept")
        XCTAssertEqual(stored.filter { $0.session == "a" }.map(\.index), [0])
        let b = stored.filter { $0.session == "b" }
        XCTAssertEqual(b.map(\.index), [0])
        XCTAssertGreaterThan(b.first?.body.count ?? 0, 12_000, "2.5 s of sound")
    }

    // The same at once, before the stopped recording's last piece has left the encoder.
    func testARecordingBegunRightAfterStopLeavesTheStoppedOneItsLastPiece() async throws {
        let recorder = try recorder(seconds: 10)
        try recorder.start(sessionId: "a", uploadURL: url("a"), firstChunkIndex: 0, elapsedOffset: 0)
        await wait("2.5 s recorded") { recorder.elapsed >= 2.5 }
        let stopping = Task { await recorder.stop() }
        while recorder.isRecording { await Task.yield() }

        try recorder.start(sessionId: "b", uploadURL: url("b"), firstChunkIndex: 0, elapsedOffset: 0)
        let first = await stopping.value
        XCTAssertEqual(first.produced, 1)
        XCTAssertEqual(first.stored, 1)
        await wait("b records") { recorder.elapsed >= 1 }
        let second = await recorder.stop()
        XCTAssertEqual(second.stored, 1)
        XCTAssertEqual(stored.map(\.session), ["a", "b"])
        XCTAssertEqual(stored.map(\.index), [0, 0])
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

/// The recording that a live conversation runs along with (docs/LIVE-CALL.md): cut
/// where an answered part ends, only stored while it is live, and whole whatever
/// happens to the conversation.
@MainActor
final class RecordingAlongTests: XCTestCase {
    private var root: URL!
    private var uploader: ChunkUploader!
    private let gate = Gate()
    private var stored: [StoredChunk] = []

    override func setUp() async throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent("along-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        uploader = makeUploader(root: root, gate: gate) { [unowned self] in self.stored.append($0) }
    }

    override func tearDown() async throws {
        gate.open = true
        try? FileManager.default.removeItem(at: root)
    }

    private func wait(_ what: String, _ condition: () -> Bool) async {
        let deadline = Date().addingTimeInterval(10)
        while !condition() && Date() < deadline { try? await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertTrue(condition(), "timed out waiting: \(what)")
    }

    private func recorder() -> VoiceRecorder {
        VoiceRecorder(uploader: uploader, debugFile: nil,
                      recordingLog: RecordingLog(directory: root.appendingPathComponent("logs")))
    }

    private func start(_ recorder: VoiceRecorder, _ session: String) throws -> CallAlong {
        try recorder.startAlong(sessionId: session, uploadURL: URL(string: "http://test/\(session)/audio-chunk")!,
                                source: AudioFileSource(url: toneFile(in: root, seconds: 20)))
        return try XCTUnwrap(recorder.along)
    }

    private func known<Value>(_ later: CallLater<Value>) async -> Value? {
        var value: Value?
        later.then { value = $0 }
        await wait("an answer") { value != nil }
        return value
    }

    private func isOnlyStored(_ chunk: StoredChunk) -> Bool {
        chunk.body.range(of: Data("name=\"store_only\"\r\n\r\n1".utf8)) != nil
    }

    private func isQueued(_ session: String) -> Bool {
        FileManager.default.fileExists(atPath: root.appendingPathComponent("uploads/\(session)").path)
    }

    /// The file in an upload's multipart body.
    private func sound(_ chunk: StoredChunk) throws -> Data {
        let head = try XCTUnwrap(chunk.body.range(of: Data("Content-Type: audio/mp4\r\n\r\n".utf8)))
        let end = try XCTUnwrap(chunk.body.range(of: Data("\r\n--".utf8), options: [], in: head.upperBound..<chunk.body.endIndex))
        return chunk.body.subdata(in: head.upperBound..<end.lowerBound)
    }

    /// The last piece comes after Stop's answer, and the server refuses it: the words are in
    /// the thread, and nothing waits on the phone.
    func testAPieceAfterStopsAnswerIsNotKept() async throws {
        let recorder = recorder()
        let along = try start(recorder, "s1")
        await wait("a second") { recorder.elapsed >= 1 }
        uploader.transport = { request, _ in
            let body = Data(#"{"error":"Session is not active","code":"session_not_active"}"#.utf8)
            return (body, HTTPURLResponse(url: request.url!, statusCode: 400, httpVersion: nil, headerFields: nil)!)
        }
        _ = await known(along.stop())
        XCTAssertTrue(isQueued("s1"))
        recorder.over()
        await wait("let go") { !isQueued("s1") }
        XCTAssertFalse(uploader.holdsUnsentAudio(account: nil))
    }

    /// The server took long to open the recording: the sound since the press comes at once.
    func testWhatWasSaidBeforeTheRecordingWasOpenIsInIt() async throws {
        let outlet = CallOutlet()
        let format = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 1))
        for _ in 0..<400 { // 40 s
            let buffer = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 4800))
            buffer.frameLength = 4800
            let samples = try XCTUnwrap(buffer.floatChannelData?[0])
            for i in 0..<4800 { samples[i] = Float(sin(2 * Double.pi * 440 * Double(i) / 48_000) * 0.3) }
            outlet.give(buffer)
        }
        let recorder = recorder()
        let microphone = CallMicrophone(outlet: outlet, hold: {}, goOn: {}, end: {})
        try recorder.startAlong(sessionId: "s1", uploadURL: URL(string: "http://test/s1/audio-chunk")!, source: microphone)
        XCTAssertEqual(recorder.elapsed, 40, accuracy: 0.2, "the clock counts from the press")
        let outcome = await recorder.stop()
        XCTAssertEqual(stored.map(\.index), [0, 1, 2])
        XCTAssertEqual(outcome.totalForFinalize, 3)
        // Every second of it: the pieces one after the other are a file.
        let file = root.appendingPathComponent("all.mp4")
        try stored.map(sound).reduce(Data(), +).write(to: file)
        let seconds = try await AVURLAsset(url: file).load(.duration).seconds
        XCTAssertEqual(seconds, 40, accuracy: 0.3)
    }

    func testWhatIsAnsweredIsCutOffAndTheRestIsReadableWithoutIt() async throws {
        let recorder = recorder()
        let along = try start(recorder, "s1")
        XCTAssertTrue(recorder.ranAlong)
        await wait("1.2 s") { recorder.elapsed >= 1.2 }
        let cut = await known(along.next())
        XCTAssertEqual(cut, 1, "the second chunk begins here")
        await wait("2.4 s") { recorder.elapsed >= 2.4 }
        let isSaved = await known(along.saved())
        XCTAssertEqual(isSaved, true)
        XCTAssertEqual(stored.map(\.index), [0, 1])
        XCTAssertTrue(stored.allSatisfy(isOnlyStored), "no transcription is paid for while it is live")

        // The conversation breaks: from here on it is a recording as any other.
        recorder.goOn()
        await wait("3.4 s") { recorder.elapsed >= 3.4 }
        let outcome = await recorder.stop()
        XCTAssertEqual(stored.map(\.index), [0, 1, 2])
        XCTAssertFalse(isOnlyStored(stored[2]))
        XCTAssertEqual(outcome.totalForFinalize, 3)
        XCTAssertFalse(recorder.ranAlong)

        // The server keeps the header of chunk 0 when it lets go of its sound.
        let first = try sound(stored[0])
        let moof = try XCTUnwrap(first.range(of: Data("moof".utf8))).lowerBound - 4
        let file = root.appendingPathComponent("rest.mp4")
        try (first.prefix(upTo: moof) + sound(stored[1]) + sound(stored[2])).write(to: file)
        let rest = try AVAudioFile(forReading: file)
        XCTAssertEqual(Double(rest.length) / rest.processingFormat.sampleRate, 2.2, accuracy: 0.5)
    }

    // Stop, Voice left and opened again, Record, while the recording before is still being
    // sent (#1081): its end leaves the new one its sound and its conversation, and its last
    // piece is written down, although the new one's are only stored.
    func testTheEndOfTheLastRecordingLeavesTheNextOneItsConversation() async throws {
        for isAtOnce in [true, false] {
            stored = []
            gate.open = false
            let recorder = recorder()
            _ = try start(recorder, "a")
            await wait("1.2 s") { recorder.elapsed >= 1.2 }
            recorder.goOn()
            let stopping = Task { await recorder.stop() }
            while recorder.isRecording { await Task.yield() }
            XCTAssertTrue(stored.isEmpty, "the microphone closes at Stop, not after the uploads")
            if !isAtOnce { await wait("its last piece is on its way") { uploader.outcome("a").produced == 1 } }

            let along = try start(recorder, "b")
            await wait("b records") { recorder.elapsed >= 0.5 }
            gate.open = true
            let first = await stopping.value
            XCTAssertEqual(first.stored, 1)
            XCTAssertTrue(recorder.isRecording)
            XCTAssertTrue(recorder.ranAlong, "the conversation goes on")
            await wait("b goes on") { recorder.elapsed >= 1.5 }
            let isSaved = await known(along.saved())
            XCTAssertEqual(isSaved, true)
            XCTAssertEqual(stored.map(\.session), ["a", "b"])
            XCTAssertEqual(stored.map(\.index), [0, 0])
            XCTAssertEqual(stored.map(isOnlyStored), [false, true])
            recorder.cancel()
            uploader.forget(sessionId: "a")
            uploader.forget(sessionId: "b")
        }
    }

    func testMutedNothingIsRecorded() async throws {
        let recorder = recorder()
        _ = try start(recorder, "s1")
        await wait("0.5 s") { recorder.elapsed >= 0.5 }
        recorder.mute(true)
        try await Task.sleep(nanoseconds: 200_000_000)
        let before = recorder.elapsed
        try await Task.sleep(nanoseconds: 500_000_000)
        XCTAssertEqual(recorder.elapsed, before, accuracy: 0.05)
        recorder.mute(false)
        await wait("it goes on") { recorder.elapsed >= before + 0.3 }
        recorder.cancel()
    }

    /// Stop is answered in the conversation: nothing is finalized, but the server gets
    /// all of it, also when the network is slow and the next recording is on already.
    func testStopIsAnsweredInTheConversation() async throws {
        gate.open = false
        let recorder = recorder()
        let along = try start(recorder, "s1")
        await wait("1 s") { recorder.elapsed >= 1 }
        let isEnded = await known(along.stop())
        XCTAssertEqual(isEnded, true)
        XCTAssertTrue(recorder.isStoppedAlong)
        recorder.over()
        XCTAssertFalse(recorder.isRecording)

        let next = try start(recorder, "s2")
        await wait("0.5 s") { recorder.elapsed >= 0.5 }
        XCTAssertTrue(isQueued("s1"), "on the phone until the server has it")
        // The old conversation asks nothing of the new recording.
        let old = await known(along.next())
        XCTAssertEqual(old, 0)
        let isSaved = await known(along.saved())
        XCTAssertEqual(isSaved, false)
        let cut = await known(next.next())
        XCTAssertEqual(cut, 1, "its first cut")

        gate.open = true
        await wait("sent") { !isQueued("s1") }
        XCTAssertEqual(stored.filter { $0.session == "s1" }.map(\.index), [0])
        recorder.cancel()
    }
}

/// Voice was left before the server had opened the recording: what was said waits on the
/// phone, and is offered as unfinished when a session could be opened for it.
@MainActor
final class UnopenedRecordingsTests: XCTestCase {
    private final class Server: UnopenedBackend {
        var refusals: [Error] = [] // of the next starts, one after the other
        var parents: [Int?] = []
        var released: [String] = []
        var discarded: [String] = []
        /// What happens while the server opens it.
        var meanwhile: (() -> Void)?
        func startSession(parentId: Int?, aiUsage: String) async throws -> StreamingInitResponse {
            parents.append(parentId)
            await Task.yield()
            meanwhile?()
            if !refusals.isEmpty { throw refusals.removeFirst() }
            return StreamingInitResponse(sessionId: "s\(parents.count)", draftId: 1, sseURL: nil)
        }
        func uploadURL(sessionId: String) -> URL { URL(string: "http://test/\(sessionId)/audio-chunk")! }
        func discard(sessionId: String) async { discarded.append(sessionId) }
    }

    private var root: URL!
    private var uploader: ChunkUploader!
    private let gate = Gate()
    private let server = Server()
    private var stored: [StoredChunk] = []
    private var waits: [Double] = []
    private var offered = 0
    private var refused: [String] = []

    override func setUp() async throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent("unopened-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        uploader = queue()
        uploader.resumePending(account: 1)
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: root)
    }

    private func queue() -> ChunkUploader {
        let uploader = makeUploader(root: root, gate: gate) { [unowned self] in self.stored.append($0) }
        uploader.release = { [unowned self] in self.server.released.append($0); return true }
        return uploader
    }

    private func store(_ uploader: ChunkUploader? = nil) -> UnopenedRecordings {
        let store = UnopenedRecordings(uploader: uploader ?? self.uploader, backend: server,
                                       sleep: { [unowned self] in self.waits.append($0) })
        store.onOffered = { [unowned self] in self.offered += 1 }
        store.onRefused = { [unowned self] in self.refused.append($0) }
        return store
    }

    private func sound(_ seconds: Double) throws -> [AVAudioPCMBuffer] {
        let format = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 1))
        return try (0..<Int(seconds * 10)).map { _ in
            let buffer = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 4800))
            buffer.frameLength = 4800
            let samples = try XCTUnwrap(buffer.floatChannelData?[0])
            for i in 0..<4800 { samples[i] = Float(sin(2 * Double.pi * 440 * Double(i) / 48_000) * 0.3) }
            return buffer
        }
    }

    @discardableResult
    private func keep(_ store: UnopenedRecordings, _ sound: [AVAudioPCMBuffer], parentId: Int? = nil,
                      at: Date = Date()) -> Bool {
        store.keep(sound, of: RecordPress(parentId: parentId, aiUsage: "chat", account: store.account, at: at))
    }

    private var waiting: Int { (try? FileManager.default.contentsOfDirectory(atPath: root.appendingPathComponent("uploads").path))?.count ?? 0 }

    private func wait(_ what: String, _ condition: () -> Bool) async {
        let deadline = Date().addingTimeInterval(10)
        while !condition() && Date() < deadline { try? await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertTrue(condition(), "timed out waiting: \(what)")
    }

    func testItIsSentAndOfferedAsSoonAsTheServerOpensOne() async throws {
        let offline = APIError.transport(code: NSURLErrorNotConnectedToInternet, description: "")
        server.refusals = [offline, APIError.server(status: 502, body: nil)]
        let store = store()
        keep(store, try sound(20), parentId: 7)
        await wait("offered") { offered == 1 }
        XCTAssertEqual(server.parents, [7, 7, 7])
        XCTAssertEqual(waits, [2, 6])
        XCTAssertEqual(stored.map(\.session), ["s3", "s3"])
        XCTAssertEqual(stored.map(\.index), [0, 1])
        XCTAssertEqual(server.released, ["s3"], "offered at once, never finalized")
        XCTAssertEqual(waiting, 0)
    }

    /// No network until the app is closed: the next start of the app sends it.
    func testItOutlivesTheApp() async throws {
        server.refusals = (0..<5).map { _ in APIError.transport(code: NSURLErrorTimedOut, description: "") }
        let store = store()
        keep(store, try sound(4), parentId: 7)
        await wait("all tries") { waits == UnopenedRecordings.retry && store.sending == nil }
        XCTAssertEqual(stored.count, 0)
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 1), "Log out says that something isn't sent")

        let next = queue()
        // Somebody else signs in first.
        await next.resumePending(account: 2).value
        let again = self.store(next)
        again.send()
        XCTAssertNil(again.sending)
        await next.resumePending(account: 1).value
        XCTAssertEqual(stored.count, 0, "nothing is sent before a session is opened for it")
        again.send()
        await wait("offered") { offered == 1 }
        XCTAssertEqual(stored.map(\.index), [0])
        XCTAssertEqual(waiting, 0)
    }

    /// The usage limit, a change that waits, too many open recordings: that passes. What was
    /// said stays, is seen, and is tried again.
    func testARefusalKeepsIt() async throws {
        let why = SpendCap.toastMessage(.record)
        server.refusals = [APIError.spendCap(message: ""), APIError.spendCap(message: "")]
        let store = store()
        keep(store, try sound(4), at: Date(timeIntervalSince1970: 0))
        XCTAssertEqual(store.waiting, [], "not before a try has failed")
        await wait("refused") { store.sending == nil && server.parents.count == 1 }
        XCTAssertEqual(waits, [], "not again in this round")
        XCTAssertEqual(refused, [why])
        XCTAssertEqual(waiting, 1)
        let kept = try XCTUnwrap(store.waiting.first)
        XCTAssertEqual(kept.why, why)
        XCTAssertEqual(kept.seconds ?? 0, 4, accuracy: 0.1)
        XCTAssertEqual(kept.pressedAt, Date(timeIntervalSince1970: 0))
        XCTAssertTrue(kept.line.hasSuffix(" · 00:04"), kept.line)

        // Voice is opened: refused once more, and said once.
        store.send()
        await wait("refused again") { store.sending == nil && server.parents.count == 2 }
        XCTAssertEqual(refused, [why])
        XCTAssertEqual(store.waiting.count, 1)

        // The next start of the app, by somebody else first.
        let next = makeUploader(root: root, gate: gate) { [unowned self] in self.stored.append($0) }
        next.resumePending(account: 2)
        let again = self.store(next)
        again.send()
        XCTAssertEqual(again.waiting, [])
        XCTAssertNil(again.sending)
        next.resumePending(account: 1)
        again.send()
        XCTAssertEqual(again.waiting, [kept], "seen at once")
        await wait("offered") { offered == 1 }
        XCTAssertEqual(again.waiting, [])
        XCTAssertEqual(stored.map(\.index), [0])
        XCTAssertEqual(waiting, 0)
    }

    /// The sign-in ends while one is tried, and somebody else signs in.
    func testItIsSeenByItsAccountOnly() async throws {
        let ended: [Error] = [APIError.unauthorized(), APIError.spendCap(message: "")]
        for (i, answer) in ended.enumerated() {
            server.refusals = [APIError.server(status: 502, body: nil), answer]
            uploader.resumePending(account: 1)
            let store = store()
            var seen: UnopenedRecordings.Waiting?
            server.meanwhile = { [unowned self] in
                guard self.server.refusals.count == 1 else { return } // the second try
                seen = store.waiting.first
                self.uploader.hold()
                store.look()
            }
            keep(store, try sound(4))
            await wait("that round has ended") { server.refusals.isEmpty && store.sending == nil }
            server.meanwhile = nil
            let kept = try XCTUnwrap(seen)
            XCTAssertEqual(store.waiting, [])
            XCTAssertEqual(refused, [], "nothing is said of it any more")

            uploader.resumePending(account: 2)
            store.send()
            XCTAssertEqual(store.waiting, [])
            store.discard(kept.id)
            XCTAssertEqual(waiting, 1, "another account can't discard it")

            uploader.resumePending(account: 1)
            store.look()
            XCTAssertEqual(store.waiting.map(\.id), [kept.id])
            store.discard(kept.id)
            XCTAssertEqual(waiting, 0)
            XCTAssertEqual(offered, 0, "round \(i)")
        }
    }

    /// Kept only when the sign-out is done already: it is still the account's that pressed
    /// Record, and nobody else's.
    func testKeptAfterTheSignOut() async throws {
        let store = store()
        let press = RecordPress(parentId: nil, aiUsage: "chat", account: store.account)
        uploader.hold()
        XCTAssertTrue(store.keep(try sound(4), of: press))
        try await Task.sleep(nanoseconds: 500_000_000)
        uploader.resumePending(account: 2)
        XCTAssertFalse(uploader.holdsUnopened)
        store.send()
        XCTAssertNil(store.sending)
        XCTAssertEqual(server.parents.count, 0)
        uploader.resumePending(account: 1)
        XCTAssertTrue(uploader.holdsUnopened)
        store.send()
        await wait("offered") { offered == 1 }
        XCTAssertEqual(stored.count, 1)
    }

    /// The server's answer comes when somebody else is signed in: nothing of it is theirs.
    func testAnAnswerThatComesToAnotherAccount() async throws {
        let answers: [Error?] = [APIError.server(status: 403, body: nil), APIError.server(status: 404, body: nil),
                                 APIError.transport(code: NSURLErrorTimedOut, description: ""), nil]
        for answer in answers {
            server.refusals = [answer].compactMap { $0 }
            server.parents = []
            uploader.resumePending(account: 1)
            let store = store()
            server.meanwhile = { [unowned self] in
                self.uploader.hold()
                store.look()
                self.uploader.resumePending(account: 2)
            }
            keep(store, try sound(4), parentId: 7)
            await wait("the answer") { server.parents.count == 1 && store.sending == nil }
            server.meanwhile = nil
            XCTAssertEqual(server.parents.count, 1, "not asked again with the other sign-in")
            XCTAssertEqual(store.waiting, [])
            XCTAssertEqual(refused, [])
            XCTAssertEqual(stored.count, 0)
            XCTAssertEqual(waiting, 1)
            uploader.reset(account: 2)
            XCTAssertEqual(waiting, 1, "their own sign-out leaves it")
            uploader.reset(account: 1)
            XCTAssertEqual(waiting, 0)
        }
        XCTAssertEqual(offered, 0)
    }

    /// One that is refused doesn't keep another one from being tried.
    func testEachIsTriedForItself() async throws {
        let offline = APIError.transport(code: NSURLErrorNotConnectedToInternet, description: "")
        server.refusals = [offline]
        let store = store()
        keep(store, try sound(4), at: Date(timeIntervalSince1970: 2))
        await wait("the first try") { waits == [2] }
        await wait("offered") { offered == 1 }

        server.refusals = (0..<20).map { _ in offline }
        keep(store, try sound(4), at: Date(timeIntervalSince1970: 2))
        keep(store, try sound(4), at: Date(timeIntervalSince1970: 1))
        await wait("all tries") { store.sending == nil && store.waiting.count == 2 }
        XCTAssertEqual(store.waiting.map(\.pressedAt?.timeIntervalSince1970), [1, 2], "the oldest first")
        XCTAssertEqual(store.waiting[0].why, "It is sent when Loore can be reached.")
        XCTAssertEqual(refused, [])

        server.refusals = [APIError.server(status: 409, body: nil), offline]
        let before = server.parents.count
        store.send()
        await wait("the other is on the server") { store.sending == nil && offered == 2 }
        XCTAssertEqual(server.parents.count, before + 3)
        XCTAssertEqual(store.waiting.count, 1)
        XCTAssertNotNil(store.waiting[0].refusal)
        store.discard(store.waiting[0].id)
        XCTAssertEqual(store.waiting, [])
        XCTAssertEqual(waiting, 0)
    }

    /// Discarded while the server opens it.
    func testDiscardedMeanwhile() async throws {
        server.refusals = [APIError.spendCap(message: "")]
        let store = store()
        keep(store, try sound(4))
        await wait("refused") { store.waiting.count == 1 && store.sending == nil }
        server.meanwhile = { [unowned store] in store.discard(store.waiting[0].id) }
        store.send()
        await wait("the session is given back") { server.discarded == ["s2"] }
        XCTAssertEqual(stored.count, 0)
        XCTAssertEqual(waiting, 0)
        XCTAssertEqual(offered, 0)
    }

    /// Its thread was deleted meanwhile.
    func testWithoutItsThreadItIsKeptAllTheSame() async throws {
        server.refusals = [APIError.server(status: 404, body: nil)]
        let store = store()
        keep(store, try sound(4), parentId: 7)
        await wait("offered") { offered == 1 }
        XCTAssertEqual(server.parents, [7, nil])
    }

    func testARecordTappedByAccidentIsNotKept() throws {
        XCTAssertFalse(keep(store(), try sound(1.5)))
        XCTAssertEqual(waiting, 0)
    }

    /// Log out right after Voice was left (`AudioCenter.signedOut`), or while the server
    /// opens it.
    func testLoggingOutDeletesIt() async throws {
        let store = store()
        keep(store, try sound(4))
        uploader.reset(account: 1)
        try await Task.sleep(nanoseconds: 500_000_000)
        XCTAssertEqual(waiting, 0)
        XCTAssertEqual(server.parents.count, 0)

        uploader.resumePending(account: 1)
        server.meanwhile = { [unowned self] in self.uploader.reset(account: 1) }
        keep(store, try sound(4))
        await wait("the session is given back") { server.discarded == ["s1"] }
        XCTAssertEqual(stored.count, 0)
        XCTAssertEqual(waiting, 0)
    }

    /// The server ended the sign-in: it waits for the same account.
    func testASignInThatHasEndedKeepsIt() async throws {
        let store = store()
        keep(store, try sound(4))
        uploader.hold()
        try await Task.sleep(nanoseconds: 500_000_000)
        XCTAssertEqual(server.parents.count, 0)
        XCTAssertEqual(waiting, 1)
        uploader.resumePending(account: 1)
        store.send()
        await wait("offered") { offered == 1 }
        XCTAssertEqual(stored.count, 1)
    }
}

/// `DictationController.leave()`: the writing form went away for good. The
/// real controller and recorder, a tone file as the microphone, a stubbed
/// server and a test upload queue.
@MainActor
final class DictationLeaveTests: XCTestCase {
    /// Sessions made so far: d1, d2, …
    private var sessions = 0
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
                self.sessions += 1
                return StubResponse(status: 200, chunks: [Data(#"{"session_id":"d\#(self.sessions)","draft_id":5}"#.utf8)],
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

    // The form is closed after Stop, and another recording begins while the last piece
    // is still being sent: the audio session is that one's now, and stays on.
    func testTheEndOfAStoppedDictationLeavesTheNextRecordingItsSound() async throws {
        gate.open = false
        let (first, _) = start()
        var transcript: String?
        first.callbacks.finished = { _, content in transcript = content }
        await wait("recording") { first.state == .recording }
        await wait("0.5 s recorded") { first.elapsed >= 0.5 }
        first.stop()
        XCTAssertNil(first.leave())

        let (second, _) = start()
        await wait("the next one records") { second.state == .recording && second.elapsed >= 0.5 }
        gate.open = true
        await wait("the first one's transcript") { transcript == "hello" }

        XCTAssertEqual(app.audio.session.mode, .recording, "not switched off by the first one's end")
        XCTAssertTrue(app.audio.activeDictation === second)
        XCTAssertEqual(second.state, .recording)
        let heard = second.elapsed
        await wait("it goes on") { second.elapsed >= heard + 0.5 }

        _ = await second.leave()?.value
        XCTAssertEqual(app.audio.session.mode, .inactive, "its own end gives the session back")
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
