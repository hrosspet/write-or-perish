import AVFoundation
import XCTest
@testable import Loore

final class ChunkQueueMathTests: XCTestCase {
    private let math = ChunkQueueMath(durations: [10, 5, 20])

    func testCumulativeStartsAndTotal() {
        XCTAssertEqual(math.total, 35)
        XCTAssertEqual(math.start(of: 0), 0)
        XCTAssertEqual(math.start(of: 1), 10)
        XCTAssertEqual(math.start(of: 2), 15)
        XCTAssertEqual(math.start(of: 3), 35)
        XCTAssertEqual(math.cumulative(index: 2, offset: 4.5), 19.5)
    }

    func testLocateAcrossChunks() throws {
        var spot = try XCTUnwrap(math.locate(0))
        XCTAssertEqual(spot.index, 0); XCTAssertEqual(spot.offset, 0); XCTAssertFalse(spot.atEnd)
        spot = try XCTUnwrap(math.locate(12))
        XCTAssertEqual(spot.index, 1); XCTAssertEqual(spot.offset, 2, accuracy: 1e-9)
        spot = try XCTUnwrap(math.locate(15))
        XCTAssertEqual(spot.index, 2); XCTAssertEqual(spot.offset, 0, accuracy: 1e-9)
        spot = try XCTUnwrap(math.locate(-3))
        XCTAssertEqual(spot.index, 0); XCTAssertEqual(spot.offset, 0)
        // Within 0.1 s of the end, or past it: the end (web seekToCumulativeTime).
        spot = try XCTUnwrap(math.locate(34.95))
        XCTAssertTrue(spot.atEnd); XCTAssertEqual(spot.index, 2)
        spot = try XCTUnwrap(math.locate(99))
        XCTAssertTrue(spot.atEnd)
        XCTAssertNil(ChunkQueueMath(durations: []).locate(1))
    }

    func testChapterStartsFollowLiveDurations() {
        let chapters = [QueueChapter(title: "I", chunkIndex: 0, startTime: 0),
                        QueueChapter(title: "II", chunkIndex: 2, startTime: 99),
                        QueueChapter(title: "file", chunkIndex: nil, startTime: 7)]
        XCTAssertEqual(math.chapterStart(chapters[1]), 15, "chunk-anchored: the live cumulative start")
        XCTAssertEqual(math.chapterStart(chapters[2]), 7, "single-file chapter: its stored start")
        XCTAssertEqual(math.chapterIndex(at: 3, chapters: Array(chapters.prefix(2))), 0)
        XCTAssertEqual(math.chapterIndex(at: 15, chapters: Array(chapters.prefix(2))), 1)
        XCTAssertEqual(math.chapterIndex(at: 30, chapters: Array(chapters.prefix(2))), 1)
        XCTAssertNil(math.chapterIndex(at: 3, chapters: []))
    }

    func testTimeFormats() {
        XCTAssertEqual(AudioTimeFormat.clock(0), "0:00")
        XCTAssertEqual(AudioTimeFormat.clock(65.9), "1:05")
        XCTAssertEqual(AudioTimeFormat.clock(.nan), "0:00")
        XCTAssertEqual(AudioTimeFormat.recording(3599), "59:59")
        XCTAssertEqual(AudioTimeFormat.recording(7), "00:07")
        XCTAssertEqual(NowPlayingController.recordingTitle(elapsed: 83, paused: false), "Recording 1:23")
        XCTAssertEqual(NowPlayingController.recordingTitle(elapsed: 83, paused: true), "Paused 1:23")
    }
}

final class SoundTests: XCTestCase {
    func testThinkingCueIsSoftAndLoopsCleanly() {
        let data = ToneSynth.thinkingCue()
        XCTAssertEqual(String(data: data.prefix(4), encoding: .ascii), "RIFF")
        XCTAssertEqual(ToneSynth.peakDBFS(data), -24, accuracy: 0.5)
        // Soft ≈ −30 dBFS, Very soft ≈ −38 dBFS after the player volume.
        XCTAssertEqual(ToneSynth.peakDBFS(data) + 20 * log10(Double(ThinkingCueLevel.soft.volume)), -30, accuracy: 0.6)
        XCTAssertEqual(ToneSynth.peakDBFS(data) + 20 * log10(Double(ThinkingCueLevel.verySoft.volume)), -38, accuracy: 0.6)
        // Starts and ends in silence so the loop has no click.
        let pcm = [UInt8](data.dropFirst(44))
        XCTAssertEqual(pcm.prefix(4), [0, 0, 0, 0])
        XCTAssertEqual(Array(pcm.suffix(4)), [0, 0, 0, 0])
    }

    func testChimesAreAudible() {
        XCTAssertGreaterThan(ToneSynth.peakDBFS(ToneSynth.interruptionAlert()), ToneSynth.peakDBFS(ToneSynth.errorSound()))
        XCTAssertGreaterThan(ToneSynth.peakDBFS(ToneSynth.longRecordingWarning()), -20)
    }

    func testCueLevelDefaultsToSoft() {
        let key = ThinkingCueLevel.defaultsKey
        let saved = UserDefaults.standard.string(forKey: key)
        defer { UserDefaults.standard.set(saved, forKey: key) }
        UserDefaults.standard.removeObject(forKey: key)
        XCTAssertEqual(ThinkingCueLevel.current, .soft)
        ThinkingCueLevel.current = .off
        XCTAssertEqual(ThinkingCueLevel.current, .off)
        XCTAssertEqual(ThinkingCueLevel.off.volume, 0)
    }
}

@MainActor
final class ChunkUploaderTests: XCTestCase {
    private var root: URL!
    private var uploader: ChunkUploader!
    private var sent: [(Int, Int)] = [] // (chunk index, attempt)

    override func setUp() async throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent("uploads-\(UUID().uuidString)")
        uploader = ChunkUploader(root: root, useBackgroundSession: false)
        uploader.delay = { _ in 0.001 }
        uploader.cookieHeader = { _ in ["Cookie": "session=test"] }
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: root)
    }

    private func index(of request: URLRequest, file: URL) -> Int {
        let body = (try? String(contentsOf: file, encoding: .isoLatin1)) ?? ""
        let marker = "name=\"chunk_index\"\r\n\r\n"
        guard let r = body.range(of: marker) else { return -1 }
        return Int(body[r.upperBound...].prefix { $0.isNumber }) ?? -1
    }

    private func chunk(_ i: Int) -> RecordedChunk {
        RecordedChunk(index: i, data: Data(repeating: UInt8(i), count: 32), duration: 15)
    }

    /// The audio that waits is in no backup of the phone, also in a folder that is there already.
    func testTheAudioThatWaitsIsInNoBackup() throws {
        func isKeptOut(_ folder: URL) throws -> Bool? {
            // A new URL: one that was read before keeps what it read.
            try URL(fileURLWithPath: folder.path).resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup
        }
        XCTAssertEqual(try isKeptOut(root), true)
        let old = root.appendingPathComponent("from-before", isDirectory: true)
        let recording = old.appendingPathComponent("s1", isDirectory: true)
        try FileManager.default.createDirectory(at: recording, withIntermediateDirectories: true)
        try Data("audio".utf8).write(to: recording.appendingPathComponent("0.body"))
        XCTAssertEqual(try isKeptOut(old), false)
        _ = ChunkUploader(root: old, useBackgroundSession: false)
        XCTAssertEqual(try isKeptOut(old), true)
        XCTAssertEqual(try Data(contentsOf: recording.appendingPathComponent("0.body")), Data("audio".utf8))
    }

    func testUploadsInOrderWithCookiesAndMultipartFields() async throws {
        var requests: [URLRequest] = []
        uploader.transport = { [unowned self] request, file in
            requests.append(request)
            self.sent.append((self.index(of: request, file: file), 0))
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
        }
        let url = URL(string: "http://localhost:5010/api/drafts/streaming/s1/audio-chunk")!
        uploader.open(sessionId: "s1", uploadURL: url)
        for i in 0..<3 { uploader.enqueue(sessionId: "s1", chunk: chunk(i)) }
        let outcome = await uploader.settle(sessionId: "s1")
        XCTAssertEqual(sent.map(\.0), [0, 1, 2])
        XCTAssertEqual(outcome, .init(produced: 3, stored: 3, failed: [], fatalMessage: nil, totalForFinalize: 3))
        XCTAssertEqual(requests.first?.value(forHTTPHeaderField: "Cookie"), "session=test")
        XCTAssertTrue(requests.first?.value(forHTTPHeaderField: "Content-Type")?.hasPrefix("multipart/form-data; boundary=") == true)
        XCTAssertEqual(requests.first?.url, url)
        // Stored chunks leave no files behind.
        let leftovers = try FileManager.default.contentsOfDirectory(atPath: root.appendingPathComponent("s1").path)
        XCTAssertEqual(leftovers, ["manifest.json"])
        uploader.forget(sessionId: "s1")
        XCTAssertFalse(FileManager.default.fileExists(atPath: root.appendingPathComponent("s1").path))
    }

    // The 4-hour bound of an older server (backend/utils/recording_limits, 960
    // chunks): the chunk it refuses as past what one recording may hold, and
    // every later one, wait on this phone for the next launch. The recording is
    // finalized with the chunks the server holds.
    func testAChunkPastTheRecordingsLimitWaitsForTheNextLaunch() async throws {
        let words = "This recording has reached the longest Loore takes, about four hours, and has stopped. Everything before this is saved."
        var sentIndexes: [Int] = []
        let older: (URLRequest, URL) async throws -> (Data, HTTPURLResponse) = { [unowned self] request, file in
            let i = self.index(of: request, file: file)
            sentIndexes.append(i)
            return i >= 3 ? self.answer(request, 400, #"{"error":"\#(words)","code":"chunk_index_out_of_range"}"#)
                : self.answer(request, 202)
        }
        uploader.transport = older
        var said: [String] = []
        uploader.onLimit = { sid, message in
            said.append("\(sid): \(message)")
            return true
        }
        uploader.onRefused = { _, _ in XCTFail("not a refusal to retry later") }
        uploader.onMessage = { _, message in XCTFail("the recorder says it: \(message)") }
        uploader.open(sessionId: "s20", uploadURL: URL(string: "http://x/c")!)
        for i in 0..<5 { uploader.enqueue(sessionId: "s20", chunk: chunk(i)) }
        try await waitUntil { !said.isEmpty }
        // A chunk the recorder hands over after the refusal is not sent either.
        uploader.enqueue(sessionId: "s20", chunk: chunk(5))
        let outcome = await uploader.settle(sessionId: "s20")

        XCTAssertEqual(said, ["s20: \(words)"], "said once, in the server's words")
        XCTAssertEqual(sentIndexes, [0, 1, 2, 3], "nothing after the refused chunk, and no retry at Stop")
        XCTAssertEqual(outcome.stored, 3)
        XCTAssertEqual(outcome.failed, [], "no missing chunks: the recording finalizes")
        XCTAssertEqual(outcome.beyond, 3)
        XCTAssertEqual(outcome.produced, 6)
        XCTAssertEqual(outcome.totalForFinalize, 3, "the chunks the server holds, not the ones recorded")
        // Finalized: forgotten, but for the audio the server didn't take.
        uploader.finish(sessionId: "s20")
        let kept = ["chunk_3.body", "chunk_4.body", "chunk_5.body", "manifest.json"]
        XCTAssertEqual(files("s20"), kept)

        // The next launch, the server unchanged: tried once, kept, not said again.
        sentIndexes = []
        let relaunched = ChunkUploader(root: root, useBackgroundSession: false)
        relaunched.delay = { _ in 0.001 }
        relaunched.transport = older
        relaunched.onMessage = { _, message in said.append(message) }
        await relaunched.resumePending().value
        XCTAssertEqual(sentIndexes, [3])
        XCTAssertEqual(files("s20"), kept)
        XCTAssertEqual(said.count, 1)
    }

    func testTheRecordingsByteLimitEndsItsUploadsTooAndOtherRefusalsDoNot() async throws {
        // 413 recording_too_large without words: the web's default words.
        uploader.transport = { [unowned self] request, file in
            let i = self.index(of: request, file: file)
            let body = i == 1 ? #"{"code":"recording_too_large"}"# : "{}"
            return (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: i == 1 ? 413 : 202,
                                                     httpVersion: nil, headerFields: nil)!)
        }
        var said: [String] = []
        uploader.onLimit = { _, message in
            said.append(message)
            return true
        }
        uploader.open(sessionId: "s21", uploadURL: URL(string: "http://x/c")!)
        for i in 0..<3 { uploader.enqueue(sessionId: "s21", chunk: chunk(i)) }
        let outcome = await uploader.settle(sessionId: "s21")
        XCTAssertEqual(said, [ChunkUploader.limitMessage])
        XCTAssertEqual(outcome.stored, 1)
        XCTAssertEqual(outcome.failed, [])
        XCTAssertEqual(outcome.totalForFinalize, 1)

        // Any other 400 is still a chunk the server does not have (not finalized).
        let other = ChunkUploader(root: root, useBackgroundSession: false)
        other.delay = { _ in 0.001 }
        other.transport = { request, _ in
            (Data(#"{"error":"Missing chunk_index"}"#.utf8),
             HTTPURLResponse(url: request.url!, statusCode: 400, httpVersion: nil, headerFields: nil)!)
        }
        var otherSaid: [String] = []
        other.onLimit = { _, message in
            otherSaid.append(message)
            return true
        }
        other.open(sessionId: "s22", uploadURL: URL(string: "http://x/c")!)
        other.enqueue(sessionId: "s22", chunk: chunk(0))
        let failed = await other.settle(sessionId: "s22")
        XCTAssertEqual(otherSaid, [])
        XCTAssertEqual(failed.failed, [0])
        XCTAssertEqual(failed.beyond, 0)

        // The four-hour bound without words: the same text the server sends.
        XCTAssertEqual(ChunkUploader.longestRecordingMessage,
                       "This recording has reached the longest Loore takes, about four hours, and has stopped. Everything before this is saved.")
    }

    // An older server's answer to a chunk that came after the recording's
    // finalize (`chunk_not_announced`): not the four-hour bound. Nothing is
    // said, the chunks after it still go, and it stays on the phone: a server
    // that keeps every piece (A.247) takes it at a later launch.
    func testAChunkAnOlderServerHasNoPlaceForStaysOnThePhone() async throws {
        var sentIndexes: [Int] = []
        uploader.transport = { [unowned self] request, file in
            let i = self.index(of: request, file: file)
            sentIndexes.append(i)
            return i == 1
                ? self.answer(request, 400, #"{"error":"This recording was already finished, so this part was not added to it.","code":"chunk_not_announced"}"#)
                : self.answer(request, 202)
        }
        uploader.onLimit = { _, message in
            XCTFail(message)
            return false
        }
        uploader.onRefused = { _, message in XCTFail(message) }
        uploader.onMessage = { _, message in XCTFail(message) }
        uploader.open(sessionId: "s23", uploadURL: URL(string: "http://x/c")!)
        for i in 0..<3 { uploader.enqueue(sessionId: "s23", chunk: chunk(i)) }
        try await waitUntil { uploader.outcome("s23").stored == 2 }
        XCTAssertEqual(sentIndexes, [0, 1, 2], "not tried again and again; later chunks go")
        let outcome = await uploader.settle(sessionId: "s23")
        XCTAssertEqual(outcome.failed, [1])
        XCTAssertEqual(files("s23"), ["chunk_1.body", "manifest.json"])
    }

    func testRetriesThenGivesUpAndReportsStoredCount() async throws {
        var attempts: [Int: Int] = [:]
        uploader.transport = { [unowned self] request, file in
            let i = self.index(of: request, file: file)
            attempts[i, default: 0] += 1
            let status = i == 1 ? 503 : 202
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!)
        }
        uploader.open(sessionId: "s2", uploadURL: URL(string: "http://x/c")!)
        for i in 0..<3 { uploader.enqueue(sessionId: "s2", chunk: chunk(i)) }
        let outcome = await uploader.settle(sessionId: "s2")
        XCTAssertEqual(attempts[1], 6, "4 retries = 5 attempts (web uploadChunkWithRetry), plus one more at Stop")
        XCTAssertEqual(attempts[0], 1)
        XCTAssertEqual(outcome.failed, [1])
        XCTAssertEqual(outcome.stored, 2)
    }

    func testOfflineStopDoesNotRetryEveryChunkInFull() async throws {
        var attempts: [Int: Int] = [:]
        uploader.transport = { [unowned self] request, file in
            let i = self.index(of: request, file: file)
            attempts[i, default: 0] += 1
            if i == 0 {
                return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
            }
            throw URLError(.notConnectedToInternet)
        }
        uploader.open(sessionId: "s7", uploadURL: URL(string: "http://x/c")!)
        for i in 0..<4 { uploader.enqueue(sessionId: "s7", chunk: chunk(i)) }
        let outcome = await uploader.settle(sessionId: "s7")
        XCTAssertEqual(attempts[1], 6, "5 attempts, then one more at Stop")
        XCTAssertNil(attempts[2], "the pass ends at the first piece without an answer (A.247)")
        XCTAssertNil(attempts[3])
        XCTAssertEqual(outcome.failed, [1, 2, 3])
    }

    // While recording, the connection may be back with any piece: each is
    // tried once more, and the first one the server takes brings the others.
    func testWhatGotNoAnswerWhileRecordingGoesWithTheNextPieceTheServerTakes() async throws {
        var online = false
        var stored: [Int] = []
        var refused: [Int] = []
        uploader.transport = { [unowned self] request, file in
            let i = self.index(of: request, file: file)
            if i > 0 && !online {
                refused.append(i)
                throw URLError(.notConnectedToInternet)
            }
            stored.append(i)
            return self.answer(request, 202)
        }
        uploader.open(sessionId: "s7b", uploadURL: URL(string: "http://x/c")!)
        for i in 0..<3 { uploader.enqueue(sessionId: "s7b", chunk: chunk(i)) }
        try await waitUntil { refused.contains(2) }
        try await Task.sleep(nanoseconds: 20_000_000)
        XCTAssertEqual(refused, [1, 1, 1, 1, 1, 2], "one attempt once the network is known down")
        online = true
        uploader.enqueue(sessionId: "s7b", chunk: chunk(3))
        try await waitUntil { stored.count == 4 }
        XCTAssertEqual(stored, [0, 3, 1, 2])
        XCTAssertEqual(uploader.outcome("s7b").failed, [])
    }

    // B1: a later chunk must never reach the server before chunk 0 (the init segment).
    func testChunkZeroIsNeverOvertakenOrGivenUpWhileRecording() async throws {
        var sentOrder: [Int] = []
        uploader.transport = { [unowned self] request, file in
            let i = self.index(of: request, file: file)
            sentOrder.append(i)
            let failing = i == 0 && sentOrder.filter { $0 == 0 }.count <= 7
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: failing ? 503 : 202, httpVersion: nil, headerFields: nil)!)
        }
        uploader.open(sessionId: "s8", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s8", chunk: chunk(0))
        uploader.enqueue(sessionId: "s8", chunk: chunk(1))
        let deadline = Date().addingTimeInterval(3)
        while uploader.outcome("s8").stored < 2 && Date() < deadline {
            try await Task.sleep(nanoseconds: 5_000_000)
        }
        let outcome = await uploader.settle(sessionId: "s8")
        XCTAssertEqual(sentOrder, Array(repeating: 0, count: 8) + [1], "chunk 0 retried past the 5 attempts; chunk 1 waited")
        XCTAssertEqual(outcome.stored, 2)
        XCTAssertEqual(outcome.failed, [])
    }

    // B1: chunk 0 still failing at Stop: chunk 1 (which would succeed) is held
    // back, both are reported missing and kept on disk, and the next launch sends them in order.
    func testChunkZeroFailingAtStopHoldsBackLaterChunksAndKeepsThem() async throws {
        var attempts: [Int: Int] = [:]
        uploader.transport = { [unowned self] request, file in
            let i = self.index(of: request, file: file)
            attempts[i, default: 0] += 1
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: i == 0 ? 503 : 202, httpVersion: nil, headerFields: nil)!)
        }
        uploader.open(sessionId: "s9", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s9", chunk: chunk(0))
        uploader.enqueue(sessionId: "s9", chunk: chunk(1))
        let outcome = await uploader.settle(sessionId: "s9")
        XCTAssertEqual(attempts[0], 6, "5 attempts, then one more at Stop")
        XCTAssertNil(attempts[1], "never sent before chunk 0")
        XCTAssertEqual(outcome.stored, 0)
        XCTAssertEqual(outcome.failed, [0, 1], "missing: the caller must not finalize")
        let files = try FileManager.default.contentsOfDirectory(atPath: root.appendingPathComponent("s9").path).sorted()
        XCTAssertEqual(files, ["chunk_0.body", "chunk_1.body", "manifest.json"])

        let relaunched = ChunkUploader(root: root, useBackgroundSession: false)
        relaunched.delay = { _ in 0.001 }
        var sentIndexes: [Int] = []
        relaunched.transport = { [unowned self] request, file in
            sentIndexes.append(self.index(of: request, file: file))
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
        }
        relaunched.resumePending()
        let resumed = await relaunched.settle(sessionId: "s9")
        XCTAssertEqual(sentIndexes, [0, 1])
        XCTAssertEqual(resumed.stored, 2)
        XCTAssertEqual(resumed.failed, [])
    }

    func testTransportErrorsAreRetried() async throws {
        var calls = 0
        uploader.transport = { request, _ in
            calls += 1
            if calls < 3 { throw URLError(.networkConnectionLost) }
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
        }
        uploader.open(sessionId: "s3", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s3", chunk: chunk(0))
        let outcome = await uploader.settle(sessionId: "s3")
        XCTAssertEqual(calls, 3)
        XCTAssertEqual(outcome.stored, 1)
    }

    func testInitParseFailedIsFatalAndStopsTheSession() async throws {
        var fatal: String?
        uploader.onFatal = { _, message in fatal = message }
        var calls = 0
        uploader.transport = { request, _ in
            calls += 1
            let body = #"{"error":"Could not parse init segment from first chunk","detail":"No moof/mdat","code":"init_parse_failed"}"#
            return (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: 400, httpVersion: nil, headerFields: nil)!)
        }
        uploader.open(sessionId: "s4", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s4", chunk: chunk(0))
        uploader.enqueue(sessionId: "s4", chunk: chunk(1))
        let outcome = await uploader.settle(sessionId: "s4")
        XCTAssertEqual(calls, 1, "no retry, and chunk 1 is not sent into a dead session")
        XCTAssertEqual(fatal, "Your audio recording could not be processed. Please try recording again. (No moof/mdat) "
                       + ChunkUploader.keptMessage)
        XCTAssertNotNil(outcome.fatalMessage)
        XCTAssertEqual(files("s4"), ["chunk_0.body", "chunk_1.body", "manifest.json"], "kept for the next launch")
    }

    // #388: another device continued the session, and an older server refuses
    // this phone's audio of it: the recorder is told once, nothing is finalized,
    // and the audio stays on the phone (A.247).
    func testAnOlderServerRefusesTheAudioOfARecordingContinuedElsewhereAndItIsKept() async throws {
        var over: [String?] = []
        uploader.onOver = { _, words in
            over.append(words)
            return true
        }
        var calls = 0
        var bodies: [String] = []
        uploader.transport = { [unowned self] request, file in
            calls += 1
            bodies.append((try? String(contentsOf: file, encoding: .isoLatin1)) ?? "")
            return self.answer(request, 409, #"{"error":"This recording was continued in another tab or on another device.","code":"session_taken_over"}"#)
        }
        uploader.open(sessionId: "s5", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s5", chunk: chunk(0))
        uploader.enqueue(sessionId: "s5", chunk: chunk(1))
        try await waitUntil { !over.isEmpty }
        try await Task.sleep(nanoseconds: 20_000_000)
        XCTAssertEqual(calls, 1, "no retry, and nothing more is sent into the session")
        let outcome = await uploader.settle(sessionId: "s5")
        XCTAssertEqual(over.compactMap { $0 }, [ChunkUploader.continuedKeptMessage], "said once")
        XCTAssertEqual(outcome.over, ChunkUploader.continuedKeptMessage)
        XCTAssertNil(outcome.fatalMessage)
        XCTAssertEqual(files("s5"), ["chunk_0.body", "chunk_1.body", "manifest.json"])
        // Every chunk carries this phone's key.
        XCTAssertTrue(bodies.first?.contains("name=\"device_key\"\r\n\r\n\(RecordingDevice.key)") == true)
    }

    // #388: the phone lost the session to another device, then claimed it back in
    // the same run: the continuation's chunks are sent, and what the server
    // refused before is tried again.
    func testASessionClaimedBackAfterATakeoverUploadsAgain() async throws {
        var takenOver = true
        var sent: [Int] = []
        uploader.transport = { [unowned self] request, file in
            if takenOver { return self.answer(request, 409, #"{"error":"x","code":"session_taken_over"}"#) }
            sent.append(self.index(of: request, file: file))
            return self.answer(request, 202)
        }
        uploader.open(sessionId: "s7", uploadURL: URL(string: "http://x/c")!, firstIndex: 3)
        uploader.enqueue(sessionId: "s7", chunk: chunk(3))
        let lost = await uploader.settle(sessionId: "s7")
        XCTAssertNotNil(lost.over)

        takenOver = false
        uploader.open(sessionId: "s7", uploadURL: URL(string: "http://x/c")!, firstIndex: 5)
        for i in 5...7 { uploader.enqueue(sessionId: "s7", chunk: chunk(i)) }
        let outcome = await uploader.settle(sessionId: "s7")
        XCTAssertEqual(sent, [3, 5, 6, 7])
        XCTAssertNil(outcome.over)
        XCTAssertEqual(outcome.produced, 4)
        XCTAssertEqual(outcome.totalForFinalize, 8)
    }

    // The server could not read the recording's first piece: it and what was
    // said after it stay on the phone, and the next launch tries them again.
    func testAnUnreadableFirstPieceIsTriedAgainAtTheNextLaunch() async throws {
        uploader.transport = { [unowned self] request, _ in
            self.answer(request, 400, #"{"error":"Could not parse init segment","detail":"x","code":"init_parse_failed"}"#)
        }
        uploader.open(sessionId: "s10", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s10", chunk: chunk(0))
        uploader.enqueue(sessionId: "s10", chunk: chunk(1))
        _ = await uploader.settle(sessionId: "s10")
        // The unfinished piece, cut when the recorder stopped.
        uploader.enqueue(sessionId: "s10", chunk: chunk(2))
        uploader.finish(sessionId: "s10")
        XCTAssertEqual(files("s10"), ["chunk_0.body", "chunk_1.body", "chunk_2.body", "manifest.json"])

        let relaunched = ChunkUploader(root: root, useBackgroundSession: false)
        var sent: [Int] = []
        relaunched.transport = { [unowned self] request, file in
            sent.append(self.index(of: request, file: file))
            return self.answer(request, 202)
        }
        await relaunched.resumePending().value
        XCTAssertEqual(sent, [0, 1, 2])
        XCTAssertEqual(files("s10"), [])
    }

    // M2: sign-out deletes the queue; the next user never sends (or keeps) these chunks.
    func testResetDeletesTheQueueSoTheNextUserSendsNothing() async throws {
        uploader.transport = { _, _ in
            try await Task.sleep(nanoseconds: 30_000_000_000)
            throw URLError(.timedOut)
        }
        uploader.open(sessionId: "s11", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s11", chunk: chunk(0))
        uploader.enqueue(sessionId: "s11", chunk: chunk(1))
        try await Task.sleep(nanoseconds: 20_000_000)
        uploader.reset(account: nil)
        try await Task.sleep(nanoseconds: 20_000_000)
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: root.path), [])

        let nextUser = ChunkUploader(root: root, useBackgroundSession: false)
        var sent = 0
        nextUser.transport = { request, _ in
            sent += 1
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
        }
        nextUser.resumePending()
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(sent, 0)
    }

    private func answer(_ request: URLRequest, _ status: Int, _ body: String = "{}") -> (Data, HTTPURLResponse) {
        (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!)
    }

    private func files(_ sessionId: String) -> [String] {
        ((try? FileManager.default.contentsOfDirectory(atPath: root.appendingPathComponent(sessionId).path)) ?? []).sorted()
    }

    private func waitUntil(timeout: TimeInterval = 3, _ condition: () -> Bool) async throws {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() && Date() < deadline { try await Task.sleep(nanoseconds: 5_000_000) }
    }

    // #763: the server refused the sign-in (401) and the app signed out on its
    // own. The pieces not sent stay on the phone, also one the recorder hands
    // over after the sign-out; another account that signs in never sends them
    // (not after a relaunch either); the account they were recorded under does.
    func testASignOutTheServerCausedKeepsTheAudioForTheSameAccount() async throws {
        uploader.resumePending(account: 7)
        var refused = true
        var refusals = 0
        var sent: [Int] = []
        uploader.transport = { [unowned self] request, file in
            if refused {
                refusals += 1
                return self.answer(request, 401)
            }
            sent.append(self.index(of: request, file: file))
            return self.answer(request, 202)
        }
        uploader.open(sessionId: "s30", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s30", chunk: chunk(0))
        uploader.enqueue(sessionId: "s30", chunk: chunk(1))
        // Chunk 0 refused; chunk 1 waits behind it (B1).
        try await waitUntil { refusals == 1 }
        try await Task.sleep(nanoseconds: 20_000_000)
        XCTAssertEqual(refusals, 1)

        uploader.hold()
        refused = false
        // The recorder's last piece, handed over after the sign-out.
        uploader.enqueue(sessionId: "s30", chunk: chunk(2))
        try await Task.sleep(nanoseconds: 30_000_000)
        XCTAssertEqual(sent, [], "nothing goes while nobody is signed in")
        XCTAssertEqual(files("s30"), ["chunk_0.body", "chunk_1.body", "chunk_2.body", "manifest.json"])
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 7))
        XCTAssertFalse(uploader.holdsUnsentAudio(account: 8))

        // Another account signs in, in this run and after a relaunch.
        uploader.resumePending(account: 8)
        let relaunched = ChunkUploader(root: root, useBackgroundSession: false)
        relaunched.transport = { [unowned self] request, file in
            sent.append(self.index(of: request, file: file))
            return self.answer(request, 202)
        }
        relaunched.resumePending(account: 8)
        try await Task.sleep(nanoseconds: 30_000_000)
        XCTAssertEqual(sent, [], "never sent with another account's sign-in")
        XCTAssertEqual(files("s30").count, 4, "and kept for its own")

        // The account it was recorded under signs in again.
        uploader.hold()
        uploader.resumePending(account: 7)
        let outcome = await uploader.settle(sessionId: "s30")
        XCTAssertEqual(sent, [0, 1, 2])
        XCTAssertEqual(outcome.stored, 3)
        XCTAssertEqual(outcome.failed, [])
        XCTAssertFalse(uploader.holdsUnsentAudio(account: 7))
    }

    // #763: Logout deletes the audio of the account that logs out, and only
    // that; without a known account (it could not be loaded), all of it.
    func testLogoutDeletesTheAudioOfTheAccountThatLogsOut() async throws {
        uploader.transport = { _, _ in throw URLError(.notConnectedToInternet) }
        uploader.resumePending(account: 7)
        uploader.open(sessionId: "s31", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s31", chunk: chunk(0))
        _ = await uploader.settle(sessionId: "s31")
        uploader.hold()
        uploader.resumePending(account: 8)
        uploader.open(sessionId: "s32", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s32", chunk: chunk(0))
        _ = await uploader.settle(sessionId: "s32")
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 7))
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 8))
        XCTAssertFalse(uploader.holdsUnsentAudio(account: 9))
        XCTAssertTrue(uploader.holdsUnsentAudio(account: nil))

        uploader.reset(account: 8)
        XCTAssertEqual(files("s32"), [])
        XCTAssertEqual(files("s31"), ["chunk_0.body", "manifest.json"], "another account's audio stays")
        XCTAssertFalse(uploader.holdsUnsentAudio(account: 8))
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 7))

        uploader.reset(account: nil)
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: root.path), [])
        XCTAssertFalse(uploader.holdsUnsentAudio(account: nil))
    }

    // #763: a queue left by a build that did not record accounts goes to the
    // first account that signs in (as that build would have sent it), and then
    // belongs to it.
    func testAQueueFromAnEarlierBuildGoesToTheFirstAccountThatSignsIn() async throws {
        uploader.transport = { _, _ in throw URLError(.notConnectedToInternet) }
        uploader.open(sessionId: "s33", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s33", chunk: chunk(0))
        _ = await uploader.settle(sessionId: "s33")
        let manifest = root.appendingPathComponent("s33").appendingPathComponent("manifest.json")
        XCTAssertFalse(try String(contentsOf: manifest, encoding: .utf8).contains("account"))

        let first = ChunkUploader(root: root, useBackgroundSession: false)
        first.transport = { request, _ in (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 401, httpVersion: nil, headerFields: nil)!) }
        first.resumePending(account: 7)
        _ = await first.settle(sessionId: "s33")

        var sent = 0
        let other = ChunkUploader(root: root, useBackgroundSession: false)
        other.transport = { request, _ in
            sent += 1
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
        }
        other.resumePending(account: 8)
        try await Task.sleep(nanoseconds: 30_000_000)
        XCTAssertEqual(sent, 0, "it is account 7's now")
        let owner = ChunkUploader(root: root, useBackgroundSession: false)
        owner.transport = other.transport
        owner.resumePending(account: 7)
        let outcome = await owner.settle(sessionId: "s33")
        XCTAssertEqual(sent, 1)
        XCTAssertEqual(outcome.stored, 1)
    }

    /// A recording made offline under `account`, held at a sign-out.
    private func recordOffline(_ sessionId: String, account: Int, chunks: Int = 1) async {
        uploader.transport = { _, _ in throw URLError(.notConnectedToInternet) }
        uploader.resumePending(account: account)
        uploader.open(sessionId: sessionId, uploadURL: URL(string: "http://x/c")!)
        for i in 0..<chunks { uploader.enqueue(sessionId: sessionId, chunk: chunk(i)) }
        _ = await uploader.settle(sessionId: sessionId)
        uploader.hold()
    }

    private func offlineUploader(at clock: @escaping () -> Date) -> ChunkUploader {
        let relaunched = ChunkUploader(root: root, useBackgroundSession: false)
        relaunched.transport = { _, _ in throw URLError(.notConnectedToInternet) }
        relaunched.now = clock
        return relaunched
    }

    // #777: account 7 is deleted while the phone holds its audio. The audio
    // stays while the account can be restored, through another account's
    // sign-in and relaunches, and is never sent under account 8. When the
    // 30 days end it leaves the phone; account 8's audio stays.
    func testADeletedAccountsAudioStaysUntilItsDateThenLeavesThePhone() async throws {
        var clock = Date(timeIntervalSince1970: 1_800_000_000)
        uploader.now = { clock }
        await recordOffline("s40", account: 7)
        await recordOffline("s41", account: 8)
        let deleteOn = clock.addingTimeInterval(30 * 86_400)

        // Learned after a relaunch: the manifest on disk takes the date.
        offlineUploader { clock }.accountDeleted(DeletedAccount(account: 7, deleteOn: deleteOn, restorable: true))
        XCTAssertEqual(files("s40"), ["chunk_0.body", "manifest.json"], "kept while it can be restored")
        let manifest = root.appendingPathComponent("s40").appendingPathComponent("manifest.json")
        XCTAssertTrue(try String(contentsOf: manifest, encoding: .utf8).contains("accountDeletedOn"))
        XCTAssertFalse(try String(contentsOf: root.appendingPathComponent("s41").appendingPathComponent("manifest.json"),
                                  encoding: .utf8).contains("accountDeletedOn"), "only account 7's")

        clock = deleteOn.addingTimeInterval(-1)
        var sent = 0
        let other = offlineUploader { clock }
        other.transport = { [unowned self] request, _ in
            sent += 1
            return self.answer(request, 202)
        }
        other.resumePending(account: 8)
        _ = await other.settle(sessionId: "s41")
        XCTAssertEqual(sent, 1, "account 8's own piece")
        XCTAssertEqual(files("s40").count, 2)
        offlineUploader { clock }.removeEnded()
        XCTAssertEqual(files("s40").count, 2, "a second before the date it is still here")

        // The 30 days end: the next launch removes it.
        clock = deleteOn
        let later = offlineUploader { clock }
        later.removeEnded()
        XCTAssertEqual(files("s40"), [])
        XCTAssertFalse(later.holdsUnsentAudio(account: 7))
        XCTAssertEqual(sent, 1, "never sent under account 8")
    }

    // #777: the account is restored and signs in again before its date. Its
    // audio stays without an end, as after any sign-out, and uploads.
    func testARestoredAccountsAudioUploadsAndNoLongerHasAnEnd() async throws {
        var clock = Date(timeIntervalSince1970: 1_800_000_000)
        uploader.now = { clock }
        await recordOffline("s42", account: 7, chunks: 2)
        let deleteOn = clock.addingTimeInterval(30 * 86_400)
        uploader.accountDeleted(DeletedAccount(account: 7, deleteOn: deleteOn, restorable: true))

        // Restored on day 10 and signed in while still offline, then signed
        // out by the server again (a 401 without a deletion).
        clock = clock.addingTimeInterval(10 * 86_400)
        uploader.resumePending(account: 7)
        _ = await uploader.settle(sessionId: "s42")
        uploader.hold()
        clock = deleteOn.addingTimeInterval(86_400)
        uploader.removeEnded()
        offlineUploader { clock }.removeEnded()
        XCTAssertEqual(files("s42"), ["chunk_0.body", "chunk_1.body", "manifest.json"], "no end any more")

        var sent: [Int] = []
        uploader.transport = { [unowned self] request, file in
            sent.append(self.index(of: request, file: file))
            return self.answer(request, 202)
        }
        uploader.resumePending(account: 7)
        let outcome = await uploader.settle(sessionId: "s42")
        XCTAssertEqual(sent, [0, 1])
        XCTAssertEqual(outcome.stored, 2)
        XCTAssertFalse(uploader.holdsUnsentAudio(account: 7))
    }

    // #777: a deletion that has started (or an account that is gone) removes
    // the audio at once; one whose date is not known keeps it as after any
    // sign-out; an answer about the account signed in now changes nothing.
    func testWhenTheAccountCanNoLongerBeRestoredTheAudioGoesAtOnce() async throws {
        let clock = Date(timeIntervalSince1970: 1_800_000_000)
        uploader.now = { clock }
        await recordOffline("s43", account: 7)
        await recordOffline("s44", account: 8)

        uploader.accountDeleted(DeletedAccount(account: 7, deleteOn: nil, restorable: false))
        XCTAssertEqual(files("s43"), [])
        XCTAssertEqual(files("s44").count, 2)

        uploader.accountDeleted(DeletedAccount(account: 8, deleteOn: nil, restorable: true))
        offlineUploader { clock.addingTimeInterval(400 * 86_400) }.removeEnded()
        XCTAssertEqual(files("s44").count, 2, "no date known: kept")

        uploader.resumePending(account: 8)
        uploader.accountDeleted(DeletedAccount(account: 8, deleteOn: nil, restorable: false))
        XCTAssertEqual(files("s44").count, 2, "account 8 is signed in: the answer is stale")
    }

    // #754: Stop could not send chunks 2 and 3; "Continue recording" claims the
    // session, whose server holds 0 and 1. The new chunks are numbered after
    // the ones still on the phone, those go first, and their files are the
    // audio that was recorded for them.
    func testAContinuedRecordingIsNumberedAfterThePiecesStillOnThePhone() async throws {
        var online = false
        var sent: [String] = []
        uploader.transport = { [unowned self] request, file in
            let i = self.index(of: request, file: file)
            if i >= 2 && !online { throw URLError(.notConnectedToInternet) }
            let body = try Data(contentsOf: file)
            let byte = (0...255).first { body.range(of: Data(repeating: UInt8($0), count: 32)) != nil } ?? -1
            sent.append("\(i):\(byte)")
            return self.answer(request, 202)
        }
        uploader.open(sessionId: "s40", uploadURL: URL(string: "http://x/c")!)
        for i in 0..<4 { uploader.enqueue(sessionId: "s40", chunk: chunk(i)) }
        let stopped = await uploader.settle(sessionId: "s40")
        XCTAssertEqual(stopped.failed, [2, 3])
        XCTAssertEqual(files("s40"), ["chunk_2.body", "chunk_3.body", "manifest.json"])

        online = true
        sent = []
        let first = uploader.open(sessionId: "s40", uploadURL: URL(string: "http://x/c")!, firstIndex: 2)
        XCTAssertEqual(first, 4, "after the pieces still on the phone, not the server's 2")
        for i in first..<(first + 2) {
            uploader.enqueue(sessionId: "s40", chunk: RecordedChunk(index: i, data: Data(repeating: UInt8(0x40 + i), count: 32),
                                                                     duration: 15))
        }
        let outcome = await uploader.settle(sessionId: "s40")
        XCTAssertEqual(sent, ["2:2", "3:3", "4:68", "5:69"], "the queued pieces first, with their own audio")
        XCTAssertEqual(outcome.failed, [])
        XCTAssertEqual(outcome.totalForFinalize, 6)
    }

    // #754: another device recorded into the session meanwhile, so the server
    // is ahead of the phone: the new chunks follow the server's, and finalize
    // counts the chunks the phone never had.
    func testAContinuationAfterTheServerMovedOnCountsItsChunks() async throws {
        var online = false
        var sent: [Int] = []
        uploader.transport = { [unowned self] request, file in
            let i = self.index(of: request, file: file)
            if i >= 2 && !online { throw URLError(.notConnectedToInternet) }
            sent.append(i)
            return i == 2 || i == 3 ? self.answer(request, 200, #"{"message":"Chunk already uploaded"}"#)
                                    : self.answer(request, 202)
        }
        uploader.open(sessionId: "s41", uploadURL: URL(string: "http://x/c")!)
        for i in 0..<4 { uploader.enqueue(sessionId: "s41", chunk: chunk(i)) }
        _ = await uploader.settle(sessionId: "s41")
        online = true
        let first = uploader.open(sessionId: "s41", uploadURL: URL(string: "http://x/c")!, firstIndex: 6)
        XCTAssertEqual(first, 6)
        for i in 6..<9 { uploader.enqueue(sessionId: "s41", chunk: chunk(i)) }
        let outcome = await uploader.settle(sessionId: "s41")
        XCTAssertEqual(sent.suffix(5), [2, 3, 6, 7, 8])
        XCTAssertEqual(outcome.failed, [])
        XCTAssertEqual(outcome.totalForFinalize, 9, "0-1 and 6-8 from this phone, 2-5 on the server")
    }

    // #754: a session whose queued pieces are on disk only (a relaunch that has
    // not resumed them yet) is read before it is continued, so they are kept.
    func testContinuingASessionKeptOnDiskKeepsItsQueuedPieces() async throws {
        uploader.transport = { [unowned self] request, file in
            if self.index(of: request, file: file) == 1 { throw URLError(.notConnectedToInternet) }
            return self.answer(request, 202)
        }
        uploader.open(sessionId: "s42", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s42", chunk: chunk(0))
        uploader.enqueue(sessionId: "s42", chunk: chunk(1))
        _ = await uploader.settle(sessionId: "s42")

        let relaunched = ChunkUploader(root: root, useBackgroundSession: false)
        relaunched.delay = { _ in 0.001 }
        var sent: [Int] = []
        relaunched.transport = { [unowned self] request, file in
            sent.append(self.index(of: request, file: file))
            return self.answer(request, 202)
        }
        let first = relaunched.open(sessionId: "s42", uploadURL: URL(string: "http://x/c")!, firstIndex: 1)
        XCTAssertEqual(first, 2)
        relaunched.enqueue(sessionId: "s42", chunk: chunk(2))
        let outcome = await relaunched.settle(sessionId: "s42")
        XCTAssertEqual(sent, [1, 2])
        XCTAssertEqual(outcome.totalForFinalize, 3)
    }

    // #765 with #764: Continue's claim (the server's next index is 1) can be
    // answered before the left recording's last piece (0) reaches the queue,
    // or after it. Finalize counts each index once either way.
    func testTheTotalDoesNotDependOnWhetherALatePieceOrTheClaimComesFirst() async throws {
        uploader.transport = { [unowned self] request, _ in self.answer(request, 202) }
        let url = URL(string: "http://x/c")!

        // The claim first, while the manifest holds no chunk yet.
        uploader.open(sessionId: "s44", uploadURL: url)
        XCTAssertEqual(uploader.open(sessionId: "s44", uploadURL: url, firstIndex: 1), 1)
        uploader.enqueue(sessionId: "s44", chunk: chunk(0))
        uploader.enqueue(sessionId: "s44", chunk: chunk(1))
        let claimFirst = await uploader.settle(sessionId: "s44")
        XCTAssertEqual(claimFirst.failed, [])
        XCTAssertEqual(claimFirst.totalForFinalize, 2)

        // The late piece first.
        uploader.open(sessionId: "s45", uploadURL: url)
        uploader.enqueue(sessionId: "s45", chunk: chunk(0))
        XCTAssertEqual(uploader.open(sessionId: "s45", uploadURL: url, firstIndex: 1), 1)
        uploader.enqueue(sessionId: "s45", chunk: chunk(1))
        let settled45 = await uploader.settle(sessionId: "s45")
        XCTAssertEqual(settled45.totalForFinalize, 2)

        // The server holds 0 and this phone never had it: with an empty
        // manifest from an earlier open, and without one.
        uploader.open(sessionId: "s46", uploadURL: url)
        XCTAssertEqual(uploader.open(sessionId: "s46", uploadURL: url, firstIndex: 1), 1)
        uploader.enqueue(sessionId: "s46", chunk: chunk(1))
        let settled46 = await uploader.settle(sessionId: "s46")
        XCTAssertEqual(settled46.totalForFinalize, 2)
        XCTAssertEqual(uploader.open(sessionId: "s47", uploadURL: url, firstIndex: 1), 1)
        uploader.enqueue(sessionId: "s47", chunk: chunk(1))
        let settled47 = await uploader.settle(sessionId: "s47")
        XCTAssertEqual(settled47.totalForFinalize, 2)
    }

    // The review's probes: two Continues in a row, each stopped offline, and
    // then a Continue after a relaunch. Every index is counted once.
    func testRepeatedContinuesAndARelaunchCountEveryIndexOnce() async throws {
        var online = false
        var sent: [Int] = []
        uploader.transport = { [unowned self] request, file in
            let i = self.index(of: request, file: file)
            if i >= 2 && !online { throw URLError(.notConnectedToInternet) }
            sent.append(i)
            return self.answer(request, 202)
        }
        let url = URL(string: "http://x/c")!
        uploader.open(sessionId: "s48", uploadURL: url)
        for i in 0..<4 { uploader.enqueue(sessionId: "s48", chunk: chunk(i)) }
        _ = await uploader.settle(sessionId: "s48")
        XCTAssertEqual(uploader.open(sessionId: "s48", uploadURL: url, firstIndex: 2), 4)
        for i in 4..<6 { uploader.enqueue(sessionId: "s48", chunk: chunk(i)) }
        let settled48 = await uploader.settle(sessionId: "s48")
        XCTAssertEqual(settled48.failed, [2, 3, 4, 5])

        let relaunched = ChunkUploader(root: root, useBackgroundSession: false)
        relaunched.delay = { _ in 0.001 }
        relaunched.transport = uploader.transport
        XCTAssertEqual(relaunched.open(sessionId: "s48", uploadURL: url, firstIndex: 2), 6)
        online = true
        for i in 6..<8 { relaunched.enqueue(sessionId: "s48", chunk: chunk(i)) }
        let outcome = await relaunched.settle(sessionId: "s48")
        XCTAssertEqual(sent, [0, 1, 2, 3, 4, 5, 6, 7])
        XCTAssertEqual(outcome.failed, [])
        XCTAssertEqual(outcome.totalForFinalize, 8)
    }

    // #754: a number already queued is never written again.
    func testAQueuedChunkIsNeverWrittenOver() async throws {
        uploader.transport = { _, _ in throw URLError(.notConnectedToInternet) }
        uploader.open(sessionId: "s43", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s43", chunk: chunk(1))
        _ = await uploader.settle(sessionId: "s43")
        uploader.enqueue(sessionId: "s43", chunk: RecordedChunk(index: 1, data: Data(repeating: 0xEE, count: 32), duration: 15))
        let body = try Data(contentsOf: root.appendingPathComponent("s43").appendingPathComponent("chunk_1.body"))
        XCTAssertNotNil(body.range(of: Data(repeating: 1, count: 32)), "the queued audio is still there")
        XCTAssertNil(body.range(of: Data(repeating: 0xEE, count: 32)))
        XCTAssertEqual(uploader.outcome("s43").produced, 1)
    }

    // Stop in a live conversation ends the recording on the server; a piece that comes
    // after it is refused. The turn has to know why (VoiceTurnController.finalizeRecording).
    func testAPieceAfterTheEndOfItsRecording() async throws {
        uploader.resumePending(account: 7)
        uploader.transport = { [unowned self] request, file in
            self.index(of: request, file: file) == 0 ? self.answer(request, 202)
                : self.answer(request, 400, #"{"error":"Streaming session is not active","code":"session_not_active"}"#)
        }
        uploader.open(sessionId: "s35", uploadURL: URL(string: "http://x/c")!)
        for i in 0..<2 { uploader.enqueue(sessionId: "s35", chunk: chunk(i)) }
        let outcome = await uploader.settle(sessionId: "s35")
        XCTAssertTrue(outcome.isEnded)
        XCTAssertEqual(outcome.failed, [1])
        XCTAssertNil(outcome.fatalMessage)
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 7), "kept until somebody knows that nothing is missing")
        uploader.forget(sessionId: "s35")
        XCTAssertFalse(uploader.outcome("s35").isEnded)
    }

    // An older server has no such recording any more (it was sent, or cleaned
    // up) and no place for what this phone still holds of it: the audio stays,
    // also when the answer names no code, and the next launch tries again.
    func testAudioOfARecordingTheServerNoLongerHasStaysOnThePhone() async throws {
        let bodies = [#"{"error":"Streaming session not found","code":"session_not_found"}"#: true,
                      #"{"error":"x","code":"session_unknown"}"#: false, "<html>Not Found</html>": false]
        for (n, (body, ended)) in bodies.enumerated() {
            // A queue of its own: opening a recording tries what waits of the others again.
            try await tearDown()
            try await setUp()
            uploader.resumePending(account: 7)
            let id = "s34\(n)"
            var sent: [Int] = []
            uploader.transport = { [unowned self] request, file in
                let i = self.index(of: request, file: file)
                sent.append(i)
                return i == 0 ? self.answer(request, 202) : self.answer(request, 404, body)
            }
            uploader.open(sessionId: id, uploadURL: URL(string: "http://x/c")!)
            for i in 0..<3 { uploader.enqueue(sessionId: id, chunk: chunk(i)) }
            let outcome = await uploader.settle(sessionId: id)
            XCTAssertEqual(sent, [0, 1, 1], "one more try at Stop, and nothing more is sent into it")
            XCTAssertEqual(outcome.failed, [1, 2])
            XCTAssertEqual(outcome.over, ended ? ChunkUploader.endedKeptMessage : nil)
            XCTAssertEqual(files(id), ["chunk_1.body", "chunk_2.body", "manifest.json"])
            XCTAssertTrue(uploader.holdsUnsentAudio(account: 7))
        }
    }

    // The person discarded the recording on this phone (the answer names it by
    // this phone's key): the only answer that deletes audio. What the recorder
    // still hands over goes nowhere.
    func testARecordingDiscardedOnThisPhoneLeavesIt() async throws {
        uploader.resumePending(account: 7)
        var sent: [Int] = []
        var over = 0
        uploader.onOver = { _, words in
            XCTAssertNil(words)
            over += 1
            return false
        }
        uploader.transport = { [unowned self] request, file in
            sent.append(self.index(of: request, file: file))
            return self.answer(request, 404, #"{"error":"This recording was discarded.","code":"session_discarded"}"#)
        }
        uploader.open(sessionId: "s35", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s35", chunk: chunk(0))
        uploader.enqueue(sessionId: "s35", chunk: chunk(1))
        let outcome = await uploader.settle(sessionId: "s35")
        uploader.enqueue(sessionId: "s35", chunk: chunk(2))
        XCTAssertEqual(sent, [0])
        XCTAssertEqual(over, 1)
        XCTAssertTrue(outcome.gone, "nothing to finalize, and nothing to discard")
        XCTAssertEqual(files("s35"), [])
        XCTAssertFalse(uploader.holdsUnsentAudio(account: 7))
    }

    // An answer that comes after a sign-out the server caused changes nothing
    // on the phone.
    func testAnAnswerAfterASignOutDeletesNothing() async throws {
        uploader.resumePending(account: 7)
        var inFlight = false
        uploader.transport = { [unowned self] request, _ in
            inFlight = true
            await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { done.resume() }
            }
            return self.answer(request, 404, #"{"error":"x","code":"session_not_found"}"#)
        }
        uploader.open(sessionId: "s36", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s36", chunk: chunk(0))
        try await waitUntil { inFlight }
        uploader.hold()
        try await Task.sleep(nanoseconds: 250_000_000)
        XCTAssertEqual(files("s36"), ["chunk_0.body", "manifest.json"])
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 7))
    }

    // MARK: The recorder's numbering (#754)

    /// A tone file the Debug file source reads in real time.
    private func toneFile(seconds: Double) throws -> URL {
        let url = root.appendingPathComponent("tone-\(UUID().uuidString).caf")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        let format = AVAudioFormat(standardFormatWithSampleRate: 44_100, channels: 1)!
        let frames = AVAudioFrameCount(seconds * 44_100)
        let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: frames)!
        buffer.frameLength = frames
        for i in 0..<Int(frames) {
            buffer.floatChannelData![0][i] = Float(sin(Double(i) * 2 * .pi * 440 / 44_100) * 0.2)
        }
        do {
            let file = try AVAudioFile(forWriting: url, settings: format.settings)
            try file.write(from: buffer)
        }
        return url
    }

    /// The first-run piece of a chunk body: the chunk's own byte when it is
    /// one of `chunk(i)`'s, else only its number.
    private func label(_ request: URLRequest, _ file: URL) -> String {
        let i = index(of: request, file: file)
        let body = (try? Data(contentsOf: file)) ?? Data()
        let own = body.range(of: Data(repeating: UInt8(truncatingIfNeeded: i), count: 32)) != nil
        return own ? "\(i):own" : "\(i)"
    }

    private func makeRecorder(_ file: URL, ended: @escaping () -> Void,
                          observed: @escaping (RecordedChunk) -> Void) -> VoiceRecorder {
        let recorder = VoiceRecorder(uploader: uploader, debugFile: file,
                                     recordingLog: RecordingLog(directory: root.appendingPathComponent("log")))
        recorder.onSourceEnded = ended
        recorder.chunkObserver = observed
        return recorder
    }

    // #754 through the real recorder: "Continue recording" holds its pieces
    // until the claim answers 2 (the server holds 0 and 1); this phone still
    // holds 2 and 3. The recorder's first piece becomes 4 (`releaseHeldChunks`),
    // and 2 and 3 go first with their own audio.
    func testTheRecorderNumbersAContinuationPastThePiecesStillOnThePhone() async throws {
        var online = false
        var sent: [String] = []
        uploader.transport = { [unowned self] request, file in
            if self.index(of: request, file: file) >= 2 && !online { throw URLError(.notConnectedToInternet) }
            sent.append(self.label(request, file))
            return self.answer(request, 202)
        }
        uploader.open(sessionId: "s60", uploadURL: URL(string: "http://x/c")!)
        for i in 0..<4 { uploader.enqueue(sessionId: "s60", chunk: chunk(i)) }
        let stopped = await uploader.settle(sessionId: "s60")
        XCTAssertEqual(stopped.failed, [2, 3])
        online = true
        sent = []

        var ended = false
        var observed: [RecordedChunk] = []
        let recorder = makeRecorder(try toneFile(seconds: 1), ended: { ended = true }, observed: { observed.append($0) })
        try recorder.startHoldingChunks(sessionId: "s60", uploadURL: URL(string: "http://x/c")!,
                                        firstChunkIndex: 2, elapsedOffset: 30)
        try await waitUntil(timeout: 15) { ended }
        recorder.pause()
        XCTAssertEqual(sent, [], "held until the claim answers")
        recorder.releaseHeldChunks(firstChunkIndex: 2)
        let outcome = await recorder.stop()

        XCTAssertEqual(observed.first?.index, 4)
        XCTAssertTrue(observed.first.map { MP4Boxes.startsWithFtyp($0.data) } ?? false, "a new stream's first piece")
        XCTAssertEqual(Array(sent.prefix(3)), ["2:own", "3:own", "4"])
        XCTAssertEqual(outcome.failed, [])
        XCTAssertEqual(outcome.totalForFinalize, (observed.map(\.index).max() ?? 0) + 1)
    }

    // The same for a recorder that starts without holding (`begin`): a
    // session of which this phone still holds 0 and 1 is numbered from 2.
    func testTheRecorderStartsPastThePiecesStillOnThePhone() async throws {
        var online = false
        var sent: [String] = []
        uploader.transport = { [unowned self] request, file in
            if !online { throw URLError(.notConnectedToInternet) }
            sent.append(self.label(request, file))
            return self.answer(request, 202)
        }
        uploader.open(sessionId: "s61", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s61", chunk: chunk(0))
        uploader.enqueue(sessionId: "s61", chunk: chunk(1))
        let stopped = await uploader.settle(sessionId: "s61")
        XCTAssertEqual(stopped.failed, [0, 1])
        online = true

        var ended = false
        var observed: [RecordedChunk] = []
        let recorder = makeRecorder(try toneFile(seconds: 1), ended: { ended = true }, observed: { observed.append($0) })
        try recorder.start(sessionId: "s61", uploadURL: URL(string: "http://x/c")!, firstChunkIndex: 0, elapsedOffset: 0)
        try await waitUntil(timeout: 15) { ended }
        let outcome = await recorder.stop()

        XCTAssertEqual(observed.first?.index, 2)
        XCTAssertEqual(Array(sent.prefix(3)), ["0:own", "1:own", "2"])
        XCTAssertEqual(outcome.failed, [])
        XCTAssertEqual(outcome.totalForFinalize, (observed.map(\.index).max() ?? 0) + 1)
    }

    func testDuplicateAnswerCountsAsStored() async throws {
        uploader.transport = { request, _ in
            (Data(#"{"message":"Chunk already uploaded"}"#.utf8),
             HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!)
        }
        uploader.open(sessionId: "s5", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s5", chunk: chunk(0))
        let outcome = await uploader.settle(sessionId: "s5")
        XCTAssertEqual(outcome.stored, 1)
    }

    /// A session whose recorder was running when "the app was killed": chunk 0
    /// stored, the manifest left open on disk.
    private func leaveRecordingSession(_ sid: String) async throws {
        uploader.transport = { [unowned self] request, _ in self.answer(request, 202) }
        uploader.open(sessionId: sid, uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: sid, chunk: chunk(0))
        try await waitUntil { uploader.outcome(sid).stored == 1 }
        XCTAssertEqual(uploader.outcome(sid).stored, 1)
    }

    // #423 walk test: the app crashed mid-recording and was opened again. Nothing
    // records into its session any more, so it is released and offered at once,
    // whenever that is (A.247): the server knows whether another device has it.
    // One whose Stop did not get through is released too. Both once.
    func testARelaunchReleasesTheRecordingsTheKilledAppLeft() async throws {
        try await leaveRecordingSession("s10")
        uploader.open(sessionId: "s11", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s11", chunk: chunk(0))
        _ = await uploader.settle(sessionId: "s11")
        var released: [String] = []
        func relaunch(answers: Bool = true) async {
            let relaunched = ChunkUploader(root: root, useBackgroundSession: false)
            relaunched.release = { id in
                released.append(id)
                return answers
            }
            await relaunched.resumePending().value
        }
        await relaunch(answers: false)
        XCTAssertEqual(released.sorted(), ["s10", "s11"])
        XCTAssertEqual(files("s10"), ["manifest.json"], "no answer: again at the next launch")
        released = []
        await relaunch()
        XCTAssertEqual(released.sorted(), ["s10", "s11"])
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: root.path), [])
        released = []
        await relaunch()
        XCTAssertEqual(released, [])
    }

    // Its chunks still to be sent: released only after them. A form that took it
    // before would end it without them.
    func testARelaunchReleasesARecordingOnlyOnceAllOfItIsSent() async throws {
        uploader.transport = { _, _ in
            try await Task.sleep(nanoseconds: 30_000_000_000)
            throw URLError(.timedOut)
        }
        uploader.open(sessionId: "s12", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s12", chunk: chunk(0))
        try await Task.sleep(nanoseconds: 20_000_000)
        uploader.hold()

        let relaunched = ChunkUploader(root: root, useBackgroundSession: false)
        relaunched.delay = { _ in 0.001 }
        var online = false
        var log: [String] = []
        relaunched.release = { id in
            log.append("release \(id)")
            return true
        }
        relaunched.transport = { [unowned self] request, file in
            if !online { throw URLError(.notConnectedToInternet) }
            log.append("chunk \(self.index(of: request, file: file))")
            return self.answer(request, 202)
        }
        await relaunched.resumePending().value
        XCTAssertEqual(log, [])
        // The connection is back.
        online = true
        relaunched.sendWaiting()
        try await waitUntil { files("s12").isEmpty }
        XCTAssertEqual(log, ["chunk 0", "release s12"])
    }

    func testRelaunchResumesPendingChunks() async throws {
        // The first upload never answers (the app is killed mid-request).
        uploader.transport = { _, _ in
            try await Task.sleep(nanoseconds: 30_000_000_000)
            throw URLError(.timedOut)
        }
        uploader.open(sessionId: "s6", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s6", chunk: chunk(0))
        try await Task.sleep(nanoseconds: 20_000_000)
        // The "app is killed": a new uploader over the same directory.
        let relaunched = ChunkUploader(root: root, useBackgroundSession: false)
        relaunched.delay = { _ in 0.001 }
        var sentIndexes: [Int] = []
        relaunched.transport = { [unowned self] request, file in
            sentIndexes.append(self.index(of: request, file: file))
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
        }
        relaunched.resumePending()
        let outcome = await relaunched.settle(sessionId: "s6")
        XCTAssertEqual(sentIndexes, [0])
        XCTAssertEqual(outcome.stored, 1)
        uploader.forget(sessionId: "s6")
    }
}

import MediaPlayer

@MainActor
final class NowPlayingTests: XCTestCase {
    func testLockScreenCommandsFollowThePhase() {
        let controller = NowPlayingController()
        let center = MPRemoteCommandCenter.shared()
        var calls: [String] = []
        controller.handlers = .init(play: { calls.append("play") }, pause: { calls.append("pause") },
                                    next: { calls.append("next") })

        controller.update(.recording(elapsed: 83, paused: false))
        XCTAssertEqual(MPNowPlayingInfoCenter.default().nowPlayingInfo?[MPMediaItemPropertyTitle] as? String, "Recording 1:23")
        XCTAssertTrue(center.nextTrackCommand.isEnabled && center.pauseCommand.isEnabled && center.playCommand.isEnabled)
        XCTAssertFalse(center.skipForwardCommand.isEnabled)

        controller.update(.thinking(title: "Voice…"))
        XCTAssertEqual(MPNowPlayingInfoCenter.default().nowPlayingInfo?[MPMediaItemPropertyTitle] as? String, "Voice…")
        XCTAssertFalse(center.nextTrackCommand.isEnabled, "no lock-screen cancel while thinking (#397)")
        XCTAssertFalse(center.playCommand.isEnabled || center.pauseCommand.isEnabled || center.skipForwardCommand.isEnabled)

        controller.update(.playback(title: "Voice", elapsed: 3, duration: 20, rate: 1.5, playing: true))
        let info = MPNowPlayingInfoCenter.default().nowPlayingInfo
        XCTAssertEqual(info?[MPMediaItemPropertyPlaybackDuration] as? Double, 20)
        XCTAssertEqual(info?[MPNowPlayingInfoPropertyPlaybackRate] as? Double, 1.5)
        XCTAssertTrue(center.skipForwardCommand.isEnabled && center.changePlaybackRateCommand.isEnabled)
        XCTAssertFalse(center.nextTrackCommand.isEnabled)
        XCTAssertEqual(center.skipBackwardCommand.preferredIntervals, [10])

        controller.update(.none)
        XCTAssertNil(MPNowPlayingInfoCenter.default().nowPlayingInfo)
        XCTAssertFalse(center.playCommand.isEnabled)
    }
}

// M14: unplayable audio (WebM, 404, network) is reported and skipped, not silent.
@MainActor
final class PlaybackFailureTests: XCTestCase {
    func testWebMIsRecognisedAndMessagesFollowTheWeb() {
        XCTAssertTrue(ListenFormats.isWebM("/media/nodes/5/9/chunk_0001.webm"))
        XCTAssertTrue(ListenFormats.isWebM("/media/nodes/5/9/original.WEBM.enc?v=2"))
        XCTAssertFalse(ListenFormats.isWebM("/media/nodes/5/9/batch_0-19.mp4"))
        XCTAssertEqual(ChunkQueuePlayer.playbackErrorMessage(url: URL(string: "http://x/media/a.webm"), error: nil),
                       ListenFormats.webMMessage)
        XCTAssertEqual(ChunkQueuePlayer.playbackErrorMessage(url: URL(string: "http://x/media/a.mp3"),
                                                             error: URLError(.notConnectedToInternet)),
                       "Network error loading audio. Try again.")
        XCTAssertEqual(ChunkQueuePlayer.playbackErrorMessage(url: URL(string: "http://x/media/a.mp3"), error: nil),
                       "Audio playback failed.")
    }

    /// The server's MP3 of a WebM recording: a refusal with its own words and
    /// code (429 `download_busy`) says those words; any other failure keeps the
    /// WebM message.
    func testConvertedRecordingFailureSaysTheServersWordsForARefusal() {
        let busy = "Another download of a recording is being prepared. Please try again in a few minutes."
        let body = Data("{\"error\": \"\(busy)\", \"code\": \"download_busy\"}".utf8)
        let refusal = APIError.from(status: 429, contentType: "application/json", data: body)
        XCTAssertEqual(ListenFormats.convertedRecordingMessage(for: refusal), busy)

        let noCode = APIError.from(status: 500, contentType: "application/json",
                                   data: Data("{\"error\": \"Failed to convert to MP3\"}".utf8))
        XCTAssertEqual(ListenFormats.convertedRecordingMessage(for: noCode), ListenFormats.webMMessage)
        let page = APIError.from(status: 504, contentType: "text/html", data: Data("<html></html>".utf8))
        XCTAssertEqual(ListenFormats.convertedRecordingMessage(for: page), ListenFormats.webMMessage)
        XCTAssertEqual(ListenFormats.convertedRecordingMessage(for: URLError(.timedOut)),
                       ListenFormats.webMMessage)
    }

    func testAnUnplayableItemIsReportedOnceAndTheQueueFinishes() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("playback-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let a = dir.appendingPathComponent("chunk_0000.webm")
        let b = dir.appendingPathComponent("chunk_0001.webm")
        try Data(repeating: 0x42, count: 4096).write(to: a)
        try Data(repeating: 0x42, count: 4096).write(to: b)

        let player = ChunkQueuePlayer()
        var errors: [String] = []
        let finished = expectation(description: "the queue skips unplayable chunks and ends (a voice turn reaches done)")
        player.onPlaybackError = { errors.append($0) }
        player.onFinished = { finished.fulfill() }
        player.load(urls: [a.absoluteString, b.absoluteString], durations: [15, 15], title: "Rec", source: .node(1))
        // Waits for the end itself. Under Xcode, CoreMedia's "FigFilePlayer
        // signalled err" log line goes to stderr from the player's queue before
        // the item fails; on CI that stderr stalled and the end came over 5 s
        // late. The timeout only stops a queue that never ends.
        await fulfillment(of: [finished], timeout: 60)
        XCTAssertEqual(errors, [ListenFormats.webMMessage], "one toast per queue")
        XCTAssertFalse(player.isPlaying)
    }
}

// M2: what a killed app left in tmp/ is swept at launch and sign-out.
final class PrivateFilesTests: XCTestCase {
    func testSweepRemovesOnlyTheAppsTemporaryFiles() throws {
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent("sweep-test-\(UUID().uuidString)")
        try fm.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: dir) }
        let ours = ["loore-dictation.m4a", "loore-export-2026-10-01.txt", "import-\(UUID().uuidString)",
                    UUID().uuidString, "CFNetworkDownload_abc.tmp", "org.loore.app-Inbox"]
        for name in ours + ["keep.txt"] {
            try Data("x".utf8).write(to: dir.appendingPathComponent(name))
        }
        PrivateFiles.sweepTemporary(in: dir)
        XCTAssertEqual(try fm.contentsOfDirectory(atPath: dir.path), ["keep.txt"])
    }

    func testRemovingADownloadAlsoRemovesItsFolder() throws {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        let file = folder.appendingPathComponent("node-1-tts.mp3")
        try Data("x".utf8).write(to: file)
        PrivateFiles.remove(file)
        XCTAssertFalse(fm.fileExists(atPath: folder.path))
    }
}

import SwiftUI

// #763, through the app: which sign-outs keep recorded audio that has not
// reached the server, and which delete it (after saying so).
@MainActor
final class SignOutUnsentAudioTests: StubbedAppTestCase {
    private var root: URL!
    private var uploader: ChunkUploader!

    override func setUp() async throws {
        try await super.setUp()
        root = FileManager.default.temporaryDirectory.appendingPathComponent("signout-\(UUID().uuidString)")
        uploader = ChunkUploader(root: root, useBackgroundSession: false)
        uploader.delay = { _ in 0.001 }
        app.audio.uploader = uploader
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: root)
        try await super.tearDown()
    }

    private func status(_ code: Int) -> (URLRequest, URL) async throws -> (Data, HTTPURLResponse) {
        { request, _ in (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: code, httpVersion: nil, headerFields: nil)!) }
    }

    /// A recording whose only piece the server refused with a 401.
    private func recordWhileTheSignInIsRefused(_ sessionId: String) async {
        uploader.transport = status(401)
        uploader.open(sessionId: sessionId, uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: sessionId, chunk: RecordedChunk(index: 0, data: Data(repeating: 1, count: 32), duration: 15))
        _ = await uploader.settle(sessionId: sessionId)
    }

    private func signInAgain() throws {
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, Self.userJSON))
        app.audio.didSignIn(account: 5)
    }

    func testA401KeepsTheAudioUntilTheSameAccountSignsInAgain() async throws {
        app.audio.didSignIn(account: 5)
        await recordWhileTheSignInIsRefused("s50")
        XCTAssertTrue(app.signOutDeletesUnsentAudio)

        // Any request answered 401 signs the app out on its own (`handle(.unauthorized)`).
        await app.signOutLocally()
        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertTrue(uploader.isHeld)
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5), "kept on this phone")

        // The same account signs in again: the piece goes.
        var sent = 0
        uploader.transport = { request, _ in
            sent += 1
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
        }
        try signInAgain()
        let outcome = await uploader.settle(sessionId: "s50")
        XCTAssertEqual(sent, 1)
        XCTAssertEqual(outcome.stored, 1)
        XCTAssertFalse(app.signOutDeletesUnsentAudio)
    }

    /// The technical log of recordings (no audio, no words) goes at every sign-out.
    func testTheRecordingLogGoesWhenTheServerEndsTheSignInAndWhenTheAccountIsDeleted() async throws {
        let log = RecordingLog.shared
        log.begin("recording")
        XCTAssertFalse(log.files().isEmpty, "a recording has its log")
        await app.signOutLocally()
        log.note("recorder stopped")
        XCTAssertEqual(log.files(), [])

        try signInAgain()
        log.begin("recording")
        await app.accountDeletionScheduled(deleteOn: nil)
        log.note("recorder stopped")
        XCTAssertEqual(log.files(), [])
    }

    /// A refusal for the sign-in before (A.254): the next one stays, and what it says about a deleted
    /// account counts for that one's audio.
    func testALate401EndsOnlyTheDeletedAccountsAudio() async throws {
        app.audio.didSignIn(account: 5)
        await recordWhileTheSignInIsRefused("s58")
        let before = app.signIns
        await app.signOutLocally()
        try signInAgain()
        app.handle(.unauthorized(), askedBy: before)
        try await Task.sleep(for: .milliseconds(50))
        XCTAssertEqual(app.phase, .signedIn)
        XCTAssertFalse(uploader.isHeld)

        await app.signOutLocally()
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, Self.userJSON.replacingOccurrences(of: "\"id\":5", with: "\"id\":9")))
        app.audio.didSignIn(account: 9)
        app.handle(.unauthorized(DeletedAccount(account: 5, deleteOn: nil, restorable: false)), askedBy: before)
        try await Task.sleep(for: .milliseconds(50))
        XCTAssertEqual(app.phase, .signedIn)
        XCTAssertEqual(app.user?.id, 9)
        XCTAssertFalse(uploader.holdsUnsentAudio(account: 5))
    }

    /// A 401 to the start of a recording: what was said since the press on Record is kept and
    /// said to be, and offered when the same account signs in again.
    func testA401AtTheStartKeepsWhatWasSaid() async throws {
        app.audio.didSignIn(account: 5)
        let format = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 1))
        let sound = try (0..<40).map { _ in
            let buffer = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 4800))
            buffer.frameLength = 4800
            return buffer
        }
        let press = RecordPress(parentId: nil, aiUsage: "chat", account: app.audio.unopened.account)
        XCTAssertTrue(app.audio.unopened.keep(sound, of: press))
        await app.signOutLocally()
        XCTAssertEqual(app.toasts.toasts.map(\.message), [UnopenedRecordings.signedOutMessage])
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5))

        StubURLProtocol.install { request in
            request.url?.path.hasSuffix(APIPath.streamingInit) == true
                ? .json(200, #"{"session_id":"s60","draft_id":5}"#) : .json(200, "{}")
        }
        uploader.transport = status(202)
        try signInAgain()
        let end = Date().addingTimeInterval(10)
        while uploader.holdsUnsentAudio(account: 5), Date() < end { try await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertFalse(uploader.holdsUnsentAudio(account: 5), "it is on the server")

        // Nothing waits: a sign-out says nothing.
        await app.signOutLocally()
        XCTAssertEqual(app.toasts.toasts.count, 0)
    }

    func testA401ToWhoAmIAndLeavingTheRestoreQuestionKeepTheAudioToo() async throws {
        app.audio.didSignIn(account: 5)
        await recordWhileTheSignInIsRefused("s53")
        StubURLProtocol.install { _ in .json(401, #"{"error":"Unauthorized"}"#) }
        await app.loadUser()
        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertTrue(uploader.isHeld)
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5))

        await app.leaveAccountDeletionScreen()
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5))
    }

    func testLogoutSaysTheAudioIsDeletedAndDeletesIt() async throws {
        app.audio.didSignIn(account: 5)
        // Nothing waiting: a sign-out button signs out at once.
        var asked = false
        let question = Binding(get: { asked }, set: { asked = $0 })
        StubURLProtocol.install { _ in .json(200, "{}") }
        await app.requestSignOut(question: question)?.value
        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertFalse(asked)

        try signInAgain()
        await recordWhileTheSignInIsRefused("s51")
        app.requestSignOut(question: question)
        XCTAssertTrue(asked, "the screen asks first")
        XCTAssertEqual(app.phase, .signedIn, "and nothing happens before the answer")
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5))

        await app.signOut()
        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertFalse(uploader.holdsUnsentAudio(account: nil), "confirmed: deleted")
        // Where the account is not known, the question says every account's audio goes.
        XCTAssertTrue(SignOutQuestion.everyAccount(.audio).message.contains("deletes all of it from this phone, for every account"))
    }

    /// The Terms screen's own button (#986), pressed in the real screen.
    func testTheTermsScreensSignOutAsksFirstToo() async throws {
        app.audio.didSignIn(account: 5)
        await recordWhileTheSignInIsRefused("s54")
        StubURLProtocol.install { _ in .json(200, "{}") }
        accessibility(true)
        defer { accessibility(false) }
        let window = UIWindow(frame: UIScreen.main.bounds)
        window.windowScene = UIApplication.shared.connectedScenes.first as? UIWindowScene
        window.rootViewController = UIHostingController(rootView: TermsView().environment(app))
        window.makeKeyAndVisible()
        defer { window.isHidden = true }

        var button: NSObject?
        for _ in 0..<200 where button == nil {
            try await Task.sleep(nanoseconds: 100_000_000)
            button = element("terms.signOut", in: window)
        }
        let signOut = try XCTUnwrap(button, "the button is on the screen")
        XCTAssertTrue(signOut.accessibilityActivate())
        var asked: UIAlertController?
        for _ in 0..<100 where asked == nil && app.phase == .signedIn {
            try await Task.sleep(nanoseconds: 100_000_000)
            asked = window.rootViewController?.presentedViewController as? UIAlertController
        }
        XCTAssertEqual(asked?.message, SignOutQuestion.signOut(.audio).message)
        XCTAssertEqual(app.phase, .signedIn, "nothing happens before the answer")
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5))
    }

    /// What a UI test switches on in the app it reads: SwiftUI makes its accessibility elements only then.
    private func accessibility(_ on: Bool) {
        guard let library = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let function = dlsym(library, "_AXSSetAutomationEnabled") else { return }
        unsafeBitCast(function, to: (@convention(c) (Int32) -> Void).self)(on ? 1 : 0)
    }

    private func element(_ identifier: String, in it: NSObject, depth: Int = 0) -> NSObject? {
        if it.responds(to: #selector(getter: UIAccessibilityIdentification.accessibilityIdentifier)),
           it.value(forKey: "accessibilityIdentifier") as? String == identifier { return it }
        guard depth < 60 else { return nil }
        let elements = (it.accessibilityElements ?? []).compactMap { $0 as? NSObject }
        let views = ((it as? UIView)?.subviews ?? []) as [NSObject]
        for next in elements + views {
            if let found = element(identifier, in: next, depth: depth + 1) { return found }
        }
        return nil
    }

    // MARK: #777: a deleted account's audio stays while it can be restored

    /// A launch of the app on this phone (the queue on disk stays).
    private func launchAgain() async {
        let relaunched = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(), defaults: defaults)
        relaunched.audio.uploader = uploader
        await relaunched.start()
        XCTAssertEqual(relaunched.phase, .signedOut, "nobody is signed in on that launch")
    }

    /// The 401 of a sign-in whose account (5) is deleted (backend `refused_sign_in`).
    private func deletedAnswer(deleteOn: String?, restorable: Bool = true) -> String {
        let date = deleteOn.map { "\"\($0)\"" } ?? "null"
        return #"{"error":"Unauthorized","code":"account_deleted","user_id":5,"delete_on":\#(date),"restorable":\#(restorable)}"#
    }

    /// The restore question, "Restore my account", and the sign-in after it.
    private func answerTheRestore(offer: String) {
        StubURLProtocol.install { request in
            switch (request.httpMethod ?? "", request.url?.path ?? "") {
            case ("GET", "/api/account/restore"): return .json(200, offer)
            case ("POST", "/api/account/restore"): return .json(200, #"{"status":"restored","next":"/"}"#)
            case ("POST", "/api/account/restore/decline"): return .json(200, #"{"status":"declined"}"#)
            default: return .json(200, #"{"user":\#(Self.userJSON),"nodes":[],"pinned_nodes":[]}"#)
            }
        }
    }

    private func sendEverything() -> () -> Int {
        var sent = 0
        uploader.transport = { request, _ in
            sent += 1
            return (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
        }
        return { sent }
    }

    // (1) Deleting the account on this phone keeps its unsent audio; after a
    // restore and sign-in it uploads as after any sign-in.
    func testDeletingTheAccountHereKeepsItsAudioAndARestoreSendsIt() async throws {
        let clock = try XCTUnwrap(LooreDate.parse("2026-11-23T10:00:00Z"))
        uploader.now = { clock }
        app.audio.didSignIn(account: 5)
        await recordWhileTheSignInIsRefused("s52")
        let deleteOn = clock.addingTimeInterval(30 * 86_400)
        await app.accountDeletionScheduled(deleteOn: deleteOn)
        XCTAssertEqual(app.phase, .accountDeleted(deleteOn: deleteOn))
        XCTAssertTrue(uploader.isHeld)
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5), "kept while the account can be restored")
        await app.leaveAccountDeletionScreen()
        await launchAgain()
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5))

        // The person signs in, and restores the account at the question.
        answerTheRestore(offer: #"{"username":"seowriter","user_id":5,"delete_on":"2026-12-23T10:00:00Z","restorable":true}"#)
        let sent = sendEverything()
        await app.signInCompleted(landing: "/account-restore")
        let question = AccountRestoreModel(app: app)
        await question.load()
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5))
        await question.restore()
        XCTAssertEqual(app.phase, .signedIn)
        let outcome = await uploader.settle(sessionId: "s52")
        XCTAssertEqual(sent(), 1)
        XCTAssertEqual(outcome.stored, 1)
        XCTAssertFalse(app.signOutDeletesUnsentAudio)
    }

    // (1) Without a restore, the audio leaves the phone at the first launch
    // after the 30 days (here the server's answer had no date: 30 days from
    // the request, as the page says).
    func testADeletedAccountsAudioLeavesThePhoneWhenTheThirtyDaysEnd() async throws {
        var clock = Date()
        uploader.now = { clock }
        app.audio.didSignIn(account: 5)
        await recordWhileTheSignInIsRefused("s54")
        await app.accountDeletionScheduled(deleteOn: nil)
        await app.leaveAccountDeletionScreen()

        clock = clock.addingTimeInterval(29 * 86_400)
        await launchAgain()
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5), "day 29: still restorable")
        clock = clock.addingTimeInterval(2 * 86_400)
        await launchAgain()
        XCTAssertFalse(uploader.holdsUnsentAudio(account: nil), "day 31: removed")
    }

    // (2) The deletion was scheduled elsewhere while the app runs: the
    // server's 401 says until when; the audio stays until then, and goes
    // when the app comes back after it.
    func testADeletionScheduledElsewhereKeepsTheAudioUntilItsDate() async throws {
        var clock = try XCTUnwrap(LooreDate.parse("2026-11-23T10:00:00Z"))
        uploader.now = { clock }
        app.audio.didSignIn(account: 5)
        await recordWhileTheSignInIsRefused("s55")
        let refusal = deletedAnswer(deleteOn: "2026-12-23T10:00:00Z")
        StubURLProtocol.install { _ in .json(401, refusal) }
        let _: EmptyResponse? = try? await app.api.get("/api/drafts")
        // The sign-out clears the web views' data, which a busy CI simulator
        // has taken well over 3 s to do: wait for the phase itself, up to a
        // ceiling that only a hang reaches.
        let deadline = Date().addingTimeInterval(60)
        while app.phase != .signedOut && Date() < deadline { try await Task.sleep(nanoseconds: 5_000_000) }
        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertTrue(uploader.isHeld)
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5))

        clock = try XCTUnwrap(LooreDate.parse("2026-12-23T09:59:59Z"))
        await launchAgain()
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5))
        // The app comes back to the foreground after the date.
        clock = try XCTUnwrap(LooreDate.parse("2026-12-23T10:00:00Z"))
        app.audio.appDidBecomeActive()
        XCTAssertFalse(uploader.holdsUnsentAudio(account: nil))
    }

    // (2) The same, learned by "who am I" at launch; the person restores the
    // account and signs in on the phone: the audio uploads.
    func testARestoreAfterADeletionElsewhereSendsTheAudio() async throws {
        let clock = try XCTUnwrap(LooreDate.parse("2026-11-23T10:00:00Z"))
        uploader.now = { clock }
        app.audio.didSignIn(account: 5)
        await recordWhileTheSignInIsRefused("s56")
        let refusal = deletedAnswer(deleteOn: "2026-12-23T10:00:00Z")
        StubURLProtocol.install { _ in .json(401, refusal) }
        await app.loadUser()
        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5))

        answerTheRestore(offer: #"{"username":"seowriter","user_id":5,"delete_on":"2026-12-23T10:00:00Z","restorable":true}"#)
        let sent = sendEverything()
        await app.signInCompleted(landing: "/account-restore")
        let question = AccountRestoreModel(app: app)
        await question.load()
        await question.restore()
        let outcome = await uploader.settle(sessionId: "s56")
        XCTAssertEqual(sent(), 1)
        XCTAssertEqual(outcome.stored, 1)
    }

    // (2) A deletion that has started, or an account that is gone: removed at once.
    func testASignInRefusedForAnAccountThatCannotComeBackRemovesItsAudio() async throws {
        app.audio.didSignIn(account: 5)
        await recordWhileTheSignInIsRefused("s58")
        let refusal = deletedAnswer(deleteOn: nil, restorable: false)
        StubURLProtocol.install { _ in .json(401, refusal) }
        await app.loadUser()
        XCTAssertEqual(app.phase, .signedOut)
        XCTAssertFalse(uploader.holdsUnsentAudio(account: nil))
    }

    // Audio held before the phone knew of the deletion (a plain 401, or an
    // earlier build): the restore question sets its end. "Keep it deleted"
    // keeps it until the date, and the first launch after it removes it.
    func testTheRestoreQuestionSetsTheEndOfAudioHeldBeforeThePhoneKnew() async throws {
        var clock = try XCTUnwrap(LooreDate.parse("2026-11-23T10:00:00Z"))
        uploader.now = { clock }
        app.audio.didSignIn(account: 5)
        await recordWhileTheSignInIsRefused("s57")
        await app.signOutLocally()

        answerTheRestore(offer: #"{"username":"seowriter","user_id":5,"delete_on":"2026-12-23T10:00:00Z","restorable":true}"#)
        await app.signInCompleted(landing: "/account-restore")
        let question = AccountRestoreModel(app: app)
        await question.load()
        await question.keepDeleted()
        await app.leaveAccountDeletionScreen()
        XCTAssertTrue(uploader.holdsUnsentAudio(account: 5), "still restorable")

        clock = try XCTUnwrap(LooreDate.parse("2026-12-23T10:00:00Z"))
        await launchAgain()
        XCTAssertFalse(uploader.holdsUnsentAudio(account: nil))
    }
}
