import XCTest
@testable import Loore

// The voice turn state machine against fakes (design doc §12): no network,
// no microphone, no audio output.

@MainActor
final class FakeVoiceBackend: VoiceBackend {
    var log: [String] = []
    var startResult: Result<StreamingInitResponse, Error> = .success(
        StreamingInitResponse(sessionId: "sid-1", draftId: 7, sseURL: nil))
    var finalizeError: Error?
    var statuses: [StreamingSessionStatus] = []
    var statusError: Error?
    var llmStatuses: [Int: [LLMStatus]] = [:]
    var ttsTrigger: [Int: TTSTriggerOutcome] = [:]
    var ttsTriggerError: [Int: Error] = [:]
    var ttsStatuses: [Int: TTSStatus] = [:]
    var streams: [Int: AsyncThrowingStream<SSEMessage, Error>.Continuation] = [:]
    var streamRequests: [(Int, Int?)] = []
    var timingPosts: [(Int, [String: Double])] = []
    var legacyResult: VoiceSessionResponse?
    var legacyError: Error?
    /// Seconds `startSession` takes (the answer arrives even if the turn is gone).
    var startDelay: Double = 0

    func startSession(parentId: Int?, aiUsage: String) async throws -> StreamingInitResponse {
        log.append("init parent=\(parentId.map(String.init) ?? "nil") ai=\(aiUsage)")
        // Throws when cancelled, as URLSession does.
        if startDelay > 0 { try await Task.sleep(nanoseconds: UInt64(startDelay * 1_000_000_000)) }
        return try startResult.get()
    }

    /// `next_chunk_index` nil: the turn continues from the listed chunk count.
    var claimResult: Result<StreamingClaimResponse, Error> = .success(StreamingClaimResponse(nextChunkIndex: nil))
    var claimed: [String] = []
    /// Of these, the ones asked for while another device holds them (A.247).
    var takenOver: [String] = []
    /// Seconds the claim takes.
    var claimDelay: Double = 0
    func claimSession(sessionId: String, takeOver: Bool) async throws -> StreamingClaimResponse {
        claimed.append(sessionId)
        if takeOver { takenOver.append(sessionId) }
        if claimDelay > 0 { try await Task.sleep(nanoseconds: UInt64(claimDelay * 1_000_000_000)) }
        return try claimResult.get()
    }

    func uploadURL(sessionId: String) -> URL { URL(string: "http://test/\(sessionId)/audio-chunk")! }

    func finalize(sessionId: String, totalChunks: Int, parentId: Int?, model: String?, entry: String?,
                  gaveWay: Bool) async throws {
        log.append("finalize total=\(totalChunks) parent=\(parentId.map(String.init) ?? "nil") model=\(model ?? "nil")"
                   + (entry.map { " entry=\($0)" } ?? "") + (gaveWay ? " gaveWay" : ""))
        if let finalizeError { throw finalizeError }
    }

    func sessionStatus(sessionId: String) async throws -> StreamingSessionStatus {
        log.append("status")
        if let statusError { throw statusError }
        return statuses.count > 1 ? statuses.removeFirst() : statuses[0]
    }

    func legacyVoice(content: String, model: String?, aiUsage: String?, parentId: Int?,
                     sessionId: String?, entry: String?) async throws -> VoiceSessionResponse {
        log.append("legacy" + (entry.map { " entry=\($0)" } ?? ""))
        if let legacyError { throw legacyError }
        guard let legacyResult else { throw APIError.server(status: 500, body: nil) }
        return legacyResult
    }

    /// Answers that fail before `llmStatuses` is used again (a dropped connection).
    var llmStatusFailures: [Int: Int] = [:]
    /// Every one fails with it.
    var llmStatusError: Error?
    func llmStatus(nodeId: Int) async throws -> LLMStatus {
        if let llmStatusError { throw llmStatusError }
        if let failures = llmStatusFailures[nodeId], failures > 0 {
            llmStatusFailures[nodeId] = failures - 1
            throw APIError.transport(code: -1009, description: "offline")
        }
        guard var list = llmStatuses[nodeId], !list.isEmpty else { throw APIError.transport(code: -1, description: "none") }
        let next = list.count > 1 ? list.removeFirst() : list[0]
        llmStatuses[nodeId] = list
        return next
    }

    var gleanResult: Result<GleanStartResponse, Error> = .success(GleanStartResponse(llmNodeId: 900))
    func startGlean(nodeId: Int, source: String?) async throws -> GleanStartResponse {
        // "glean <node>" for the tweets (People, or no source); the source after it otherwise.
        log.append(source.map { $0 == GleanSources.people ? "glean \(nodeId)" : "glean \(nodeId) \($0)" }
                   ?? "glean \(nodeId)")
        return try gleanResult.get()
    }

    func requestTTS(nodeId: Int) async throws -> TTSTriggerOutcome {
        log.append("tts \(nodeId)")
        if let error = ttsTriggerError[nodeId] { throw error }
        return ttsTrigger[nodeId] ?? .started
    }

    /// Seconds `ttsStatus` takes. The answer still comes when the asking task
    /// is cancelled meanwhile (as for the untracked foreground check).
    var ttsStatusDelay: Double = 0
    var ttsStatusCalls = 0
    var ttsStatusAnswers = 0
    func ttsStatus(nodeId: Int) async throws -> TTSStatus {
        ttsStatusCalls += 1
        if ttsStatusDelay > 0 { try? await Task.sleep(nanoseconds: UInt64(ttsStatusDelay * 1_000_000_000)) }
        guard let s = ttsStatuses[nodeId] else { throw APIError.transport(code: -1, description: "none") }
        ttsStatusAnswers += 1
        return s
    }

    func ttsStream(nodeId: Int, lastChunk: Int?) -> AsyncThrowingStream<SSEMessage, Error> {
        streamRequests.append((nodeId, lastChunk))
        log.append("attach \(nodeId)")
        return AsyncThrowingStream { continuation in
            self.streams[nodeId] = continuation
        }
    }

    var discarded: [String] = []
    func discard(sessionId: String) async {
        log.append("discard")
        discarded.append(sessionId)
    }

    var released: [String] = []
    func release(sessionId: String) async {
        log.append("release")
        released.append(sessionId)
    }

    /// `GET /api/tool-approvals?node=`: the waiting calls per node asked (none
    /// listed: nothing waits). Not in `log`, so the turn sequences stay as they were.
    var approvalLists: [Int: [ToolApproval]] = [:]
    var approvalRequests: [Int] = []
    var approvalError: Error?
    func pendingApprovals(nodeId: Int) async throws -> [ToolApproval] {
        approvalRequests.append(nodeId)
        if let approvalError { throw approvalError }
        return approvalLists[nodeId] ?? []
    }

    /// `GET /api/voice/approval-announcement?node=`: per node (none: nothing
    /// waits, no clip). `announcementDelay`: seconds the answer takes.
    var announcements: [Int: ApprovalAnnouncement] = [:]
    var announcementRequests: [Int] = []
    var announcementDelay: Double = 0
    func approvalAnnouncement(nodeId: Int) async throws -> ApprovalAnnouncement {
        announcementRequests.append(nodeId)
        if announcementDelay > 0 { try? await Task.sleep(nanoseconds: UInt64(announcementDelay * 1_000_000_000)) }
        return announcements[nodeId] ?? ApprovalAnnouncement(count: 0)
    }
    func timingClock() async throws -> Double { Date().timeIntervalSince1970 }
    func postTiming(nodeId: Int, marks: [String: Double], offsetMs: Double, rttMs: Double) async {
        timingPosts.append((nodeId, marks))
    }

    // Helpers
    func push(_ nodeId: Int, _ event: String, _ json: String) {
        streams[nodeId]?.yield(.event(SSEEvent(event: event, data: json)))
    }
}

@MainActor
final class FakeAlong: CallAlong {
    let sessionId: String
    init(sessionId: String) { self.sessionId = sessionId }
    func next() -> CallLater<Int> { CallLater(0) }
    func stop() -> CallLater<Bool> { CallLater(true) }
    func saved() -> CallLater<Bool> { CallLater(true) }
    func discard() {}
}

@MainActor
final class FakeRecorder: VoiceRecording {
    var elapsed: Double = 0
    var onSourceEnded: (() -> Void)?
    var onFatal: ((String) -> Void)?
    var onLimit: ((String) -> Void)?
    var onRefused: (() -> Void)?
    var onOver: ((String?) -> Void)?
    var onSourceFailed: (() -> Void)?
    /// `totalForFinalize` 0: a recording that began here, numbered from 0.
    var outcome = ChunkUploader.Outcome(produced: 2, stored: 2, failed: [], fatalMessage: nil)
    var startError: Error?
    weak var audio: FakeAudio?
    var calls: [String] = []

    /// The session recording now (nil: nothing runs), and whether its chunks
    /// wait for the claim.
    private var running: String?
    private var holding = false

    func start(sessionId: String, uploadURL: URL, firstChunkIndex: Int, elapsedOffset: Double) throws {
        calls.append("start \(sessionId) from \(firstChunkIndex)")
        if let startError { throw startError }
        elapsed = elapsedOffset + 3
        running = sessionId
        holding = false
    }
    func startHoldingChunks(sessionId: String, uploadURL: URL, firstChunkIndex: Int,
                            elapsedOffset: Double) throws {
        calls.append("start \(sessionId) holding from \(firstChunkIndex)")
        if let startError { throw startError }
        elapsed = elapsedOffset + 3
        running = sessionId
        holding = true
    }
    func releaseHeldChunks(firstChunkIndex: Int) {
        calls.append("release from \(firstChunkIndex)")
        holding = false
    }
    // Along with a live conversation (`VoiceLiveTests`).
    private(set) var along: CallAlong?
    var ranAlong: Bool { along != nil }
    var isStoppedAlong = false
    var onDiscard: ((String) -> Void)?
    func startAlong(sessionId: String, uploadURL: URL, source: PCMSource) throws {
        calls.append("start \(sessionId) along")
        if let startError { throw startError }
        elapsed = 3
        running = sessionId
        along = FakeAlong(sessionId: sessionId)
        microphone = source
    }
    private var microphone: PCMSource?
    func goOn() { calls.append("goOn"); isStoppedAlong = false }
    func over() {
        calls.append("over")
        running = nil
        along = nil
        isStoppedAlong = false
    }
    func mute(_ on: Bool) { calls.append("mute \(on)") }
    func flush() { calls.append("flush") }

    var resumeError: Error?
    func pause() { calls.append("pause") }
    func resume() throws {
        calls.append("resume")
        if let resumeError { throw resumeError }
        try microphone?.resume()
    }
    func interrupt() {
        calls.append("interrupt")
        microphone?.pause()
    }
    /// Seconds `stop()` takes (the last uploads).
    var stopDelay: Double = 0
    func stop() async -> ChunkUploader.Outcome {
        calls.append("stop")
        running = nil
        audio?.events.append("recorder.stop")
        if stopDelay > 0 { try? await Task.sleep(nanoseconds: UInt64(stopDelay * 1_000_000_000)) }
        var outcome = outcome
        if outcome.totalForFinalize == 0 { outcome.totalForFinalize = outcome.stored }
        return outcome
    }
    func cancel() {
        calls.append("cancel")
        running = nil
    }
    /// Whether the recording so far is worth keeping (an earlier piece, or
    /// `VoiceRecorder.shortestKeptRecording` of audio).
    var hasProducedChunks = true
    /// What a leave of a recording worth keeping reports (default: all stored).
    var leaveResult: RecordingLeft?
    /// Like the real recorder: forgets, then discards or releases the session.
    func leave(release: @escaping @MainActor (String) async -> Void,
               discard: @escaping @MainActor (String) async -> Void) -> Task<RecordingLeft, Never> {
        calls.append("leave")
        let result: RecordingLeft
        if let sid = running, !holding {
            result = hasProducedChunks ? leaveResult ?? .stored(sessionId: sid) : .empty(sessionId: sid)
        } else {
            result = .nothing
        }
        running = nil
        return Task { @MainActor in
            switch result {
            case .empty(let sid):
                self.forget(sessionId: sid)
                await discard(sid)
            case .stored(let sid):
                self.forget(sessionId: sid)
                await release(sid)
            case .pending(let sid), .over(let sid):
                self.letGo(sessionId: sid)
            case .nothing, .reopened:
                break
            }
            return result
        }
    }
    var forgotten: [String] = []
    func forget(sessionId: String) {
        calls.append("forget")
        forgotten.append(sessionId)
    }
    /// Recordings nobody on this phone finishes any more.
    var left: [String] = []
    func letGo(sessionId: String) { left.append(sessionId) }
}

@MainActor
final class FakeQueue: VoiceQueue {
    var urls: [String] = []
    var chapters: [(Int, String)] = []
    /// Set: like `ChunkQueuePlayer`, a queue that ran out finishes once
    /// nothing more is coming.
    var onFinished: (() -> Void)?
    var generatingTTS = false {
        didSet {
            if oldValue && !generatingTTS && waitingForChunks, let onFinished {
                waitingForChunks = false
                onFinished()
            }
        }
    }
    var isPlaying = true
    var waitingForChunks = false
    var stopped = 0
    var onPlaying: (() -> Void)?
    var hasAudio: Bool { !urls.isEmpty }
    var entryCount: Int { urls.count }

    func loadFirst(url: String, duration: Double?, chapterTitle: String?, onPlaying: @escaping () -> Void) {
        urls = [url]
        chapters = chapterTitle.map { [(0, $0)] } ?? []
        self.onPlaying = onPlaying
    }
    func append(url: String, duration: Double?, chapterTitle: String?) -> Bool {
        guard !urls.contains(url) else { return false }
        urls.append(url)
        if let chapterTitle { chapters.append((urls.count - 1, chapterTitle)) }
        return true
    }
    func renameChapter(atChunk index: Int, to title: String) {
        if let i = chapters.firstIndex(where: { $0.0 == index }) { chapters[i].1 = title }
    }
    func stop() { stopped += 1 }
    func close() { urls = [] }
}

@MainActor
final class FakeAudio: VoiceAudio {
    let fakeQueue = FakeQueue()
    var queue: VoiceQueue { fakeQueue }
    var events: [String] = []
    var cueOn = false

    func activateForRecording() throws { events.append("activate.record") }
    func activateForReply() { events.append("activate.reply") }
    func reactivate() throws { events.append("reactivate") }
    func switchToPlayback() { events.append("category.playback") }
    func deactivate() { events.append("deactivate") }
    func startCue() { if !cueOn { events.append("cue.start") }; cueOn = true }
    func stopCue() { if cueOn { events.append("cue.stop") }; cueOn = false }
    func playErrorSound() { events.append("sound.error") }
    /// Set: a sentence is "said" until `finishSpeech()` (or a new sentence, or
    /// `stopSpeaking()`), as `RefusalVoice` holds its caller. Unset: at once.
    /// Logged as its words (the clip's and the device's).
    var holdSpeech = false
    private var speechWaiter: CheckedContinuation<Void, Never>?
    var isSpeaking: Bool { speechWaiter != nil }
    func speak(_ refusal: SpokenRefusal) async { await say(refusal.text) }
    func say(_ sentence: String) async {
        events.append("speak: \(sentence)")
        guard holdSpeech else { return }
        // Like SentenceSpeaker: a new sentence ends the one being said.
        finishSpeech()
        await withCheckedContinuation { speechWaiter = $0 }
    }
    func finishSpeech() {
        let waiter = speechWaiter
        speechWaiter = nil
        waiter?.resume()
    }
    func stopSpeaking() {
        events.append("speak.stop")
        finishSpeech()
    }
    func playInterruptionAlert() { events.append("sound.interruption") }
    func playLongRecordingWarning() { events.append("sound.59") }
    /// How often the lock screen was told something changed.
    var nowPlayingRefreshes = 0
    func refreshNowPlaying() { nowPlayingRefreshes += 1 }
    func voiceConversationEnded() { events.append("conversation.ended") }
    func announcementQueued(nodeId: Int, url: String) { events.append("announcement \(nodeId) \(url)") }
}

@MainActor
final class FakeNotices: VoiceNotices {
    var toasts: [String] = []
    /// Messages that stay until dismissed (#736), in order.
    var lasting: [String] = []
    var notified: [LocalNotice] = []
    /// The body each notification was posted with (nil: the notice's own).
    var notifiedBodies: [String?] = []
    var capped = 0
    func toast(_ text: String, duration: TimeInterval) -> Int { toasts.append(text); return toasts.count }
    func lastingToast(_ text: String) { lasting.append(text) }
    func dismissToast(_ id: Int) { dismissed.append(id) }
    var dismissed: [Int] = []
    func notify(_ notice: LocalNotice, body: String?) {
        notified.append(notice)
        notifiedBodies.append(body)
    }
    func withdraw(_ notice: LocalNotice) { withdrawn.append(notice) }
    var withdrawn: [LocalNotice] = []
    func spendCapped() { capped += 1 }
}

@MainActor
final class VoiceTurnTests: XCTestCase {
    var backend: FakeVoiceBackend!
    var recorder: FakeRecorder!
    var audio: FakeAudio!
    var notices: FakeNotices!
    var turn: VoiceTurnController!

    override func setUp() async throws {
        backend = FakeVoiceBackend()
        recorder = FakeRecorder()
        audio = FakeAudio()
        recorder.audio = audio
        notices = FakeNotices()
        turn = VoiceTurnController(backend: backend, recorder: recorder, audio: audio, notices: notices, parentId: 50)
        turn.model = { "gpt-6-luna" }
        turn.aiUsage = { "chat" }
        turn.timings = .init(statusPoll: 0.01, statusGiveUp: 5, llmPoll: 0.01, llmGiveUp: 5, reconcile: 0.05,
                             triggerWatchdog: 0.2, catchUpGrace: 0.05, errorDot: 0.05, tick: 0.01,
                             longRecording: 59 * 60, errorSound: 0.05)
    }

    private func wait(_ what: String = "", timeout: Double = 2, _ condition: () -> Bool) async {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() && Date() < deadline {
            try? await Task.sleep(nanoseconds: 5_000_000)
        }
        XCTAssertTrue(condition(), "timed out waiting: \(what)")
    }

    private func status(_ s: String, llm: Int? = nil, user: Int? = nil, content: String = "hello there", warning: String? = nil,
                        warningCode: String? = nil) throws -> StreamingSessionStatus {
        var json = #"{"session_id":"sid-1","streaming_status":"\#(s)","content":"\#(content)","chunks":[]"#
        if let llm { json += #","llm_node_id":\#(llm)"# }
        if let user { json += #","user_node_id":\#(user)"# }
        if let warning { json += #","warning":"\#(warning)""# }
        if let warningCode { json += #","warning_code":"\#(warningCode)""# }
        return try decode(StreamingSessionStatus.self, json + "}")
    }

    private func llm(_ id: Int, _ status: String, tts: String? = "pending", streaming: Bool = false,
                     content: String? = nil, continuation: Int? = nil, error: String? = nil,
                     errorCode: String? = nil) throws -> LLMStatus {
        var json = #"{"node_id":\#(id),"status":"\#(status)","tts_streaming":\#(streaming),"warnings":[]"#
        if let tts { json += #","tts_task_status":"\#(tts)""# }
        if let content { json += #","content":"\#(content)""# }
        if let continuation { json += #","continuation_node_id":\#(continuation)"# }
        if let error { json += #","error":"\#(error)""# }
        if let errorCode { json += #","error_code":"\#(errorCode)""# }
        return try decode(LLMStatus.self, json + "}")
    }

    private func recordAndStop() async {
        turn.start()
        await wait("recording") { turn.state == .recording }
        turn.stop()
    }

    // MARK: Happy path

    func testFullTurnFromRecordToPlaybackToDone() async throws {
        backend.statuses = [try status("finalizing"), try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing"),
                                    try llm(101, "completed", tts: "processing", content: "## Rivers\\nThe ice moves.")]
        XCTAssertEqual(turn.phase, .ready)

        turn.start()
        XCTAssertEqual(turn.phase, .recording)
        await wait("recording") { turn.state == .recording }
        XCTAssertEqual(backend.log.first, "init parent=50 ai=chat")
        XCTAssertEqual(recorder.calls, ["start sid-1 from 0"])

        turn.stop()
        XCTAssertTrue(turn.isStopping)
        await wait("attached") { backend.streams[101] != nil }
        // The cue started before the recorder stopped, and the session switched to playback.
        let cue = try XCTUnwrap(audio.events.firstIndex(of: "cue.start"))
        let stop = try XCTUnwrap(audio.events.firstIndex(of: "recorder.stop"))
        XCTAssertLessThan(cue, stop)
        XCTAssertTrue(audio.events.contains("category.playback"))
        XCTAssertTrue(backend.log.contains("finalize total=2 parent=50 model=gpt-6-luna"))
        XCTAssertEqual(turn.phase, .processing)
        XCTAssertEqual(turn.state, .awaitingAudio)
        XCTAssertTrue(recorder.calls.contains("forget"))

        await wait("completed") { turn.lastReplyNodeId == 101 }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4.2}"#)
        await wait("playing") { turn.state == .playing }
        XCTAssertEqual(turn.phase, .playback)
        XCTAssertEqual(audio.fakeQueue.urls, ["/media/a0.mp3"])
        XCTAssertTrue(audio.fakeQueue.generatingTTS)
        XCTAssertEqual(audio.fakeQueue.chapters.first?.1, "Rivers The ice moves.")

        // Replayed chunk (reconnect) is ignored; the next one is appended.
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4.2}"#)
        backend.push(101, "chunk_ready", #"{"chunk_index":1,"audio_url":"/media/a1.mp3","duration":3}"#)
        await wait("appended") { audio.fakeQueue.urls.count == 2 }

        // First audio playing: the cue stops and the timing marks go out.
        audio.fakeQueue.onPlaying?()
        turn.queueStartedPlaying()
        XCTAssertFalse(audio.cueOn)
        await wait("timing") { !backend.timingPosts.isEmpty }
        guard let marks = backend.timingPosts.first?.1 else { return }
        for stage in ["rec_stop", "finalize_acked", "llm_node_known", "tts_attach", "chunk_ready", "playing"] {
            XCTAssertNotNil(marks[stage], stage)
        }
        XCTAssertEqual(backend.timingPosts[0].0, 101)

        backend.push(101, "all_complete", #"{"tts_url":"/media/tts.mp3","continuation_node_id":null,"preview":"The ice"}"#)
        await wait("generation over") { !audio.fakeQueue.generatingTTS }
        XCTAssertEqual(turn.state, .playing)
        turn.queueFinished()
        XCTAssertEqual(turn.state, .done)
        XCTAssertEqual(turn.phase, .playback)
        XCTAssertEqual(turn.threadParentId, 101, "the next turn replies to this reply")
        XCTAssertTrue(audio.events.last == "deactivate")
    }

    func testContinueStartsANewTurnOnTheSameThread() async throws {
        try await runToDone()
        backend.startResult = .success(StreamingInitResponse(sessionId: "sid-2", draftId: 8, sseURL: nil))
        turn.continueConversation()
        await wait("recording") { turn.state == .recording }
        XCTAssertEqual(backend.log.filter { $0.hasPrefix("init") }.last, "init parent=101 ai=chat")
        XCTAssertGreaterThan(audio.fakeQueue.stopped, 0)
    }

    private func runToDone() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "completed", content: "Short.")]
        await recordAndStop()
        await wait("attached") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/b0.mp3","duration":2}"#)
        backend.push(101, "all_complete", #"{"continuation_node_id":null}"#)
        await wait("not generating") { turn.state == .playing && !audio.fakeQueue.generatingTTS }
        turn.queueFinished()
    }

    // MARK: Chains, drains, streaming placeholders

    func testChainAppendsTheContinuationToTheSameQueue() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "processing", streaming: true)]
        backend.llmStatuses[102] = [try llm(102, "processing", tts: "processing", streaming: true)]
        await recordAndStop()
        await wait("attached 101") { backend.streams[101] != nil }

        // Spoken while written: placeholder chapter, renamed at all_complete.
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/i0.mp3","duration":2}"#)
        await wait("playing") { turn.state == .playing }
        XCTAssertEqual(audio.fakeQueue.chapters.first?.1, "…")
        backend.push(101, "all_complete", #"{"continuation_node_id":102,"preview":"On it, looking that up"}"#)
        await wait("advanced") { backend.streams[102] != nil }
        XCTAssertEqual(audio.fakeQueue.chapters.first?.1, "On it, looking that up")
        XCTAssertTrue(turn.awaitingNextNode)
        XCTAssertTrue(audio.fakeQueue.generatingTTS)

        // The interim audio ran out before the answer's audio: Thinking + cue.
        turn.queueDrained()
        XCTAssertEqual(turn.state, .draining)
        XCTAssertEqual(turn.phase, .processing)
        XCTAssertTrue(audio.cueOn)

        backend.push(102, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/c0.mp3","duration":5}"#)
        await wait("second node") { audio.fakeQueue.urls.count == 2 }
        XCTAssertEqual(turn.phase, .playback)
        XCTAssertEqual(audio.fakeQueue.chapters.map(\.0), [0, 1])
        turn.queueStartedPlaying()
        XCTAssertFalse(audio.cueOn)
        backend.push(102, "all_complete", #"{"continuation_node_id":null,"preview":"The answer"}"#)
        await wait("done generating") { !audio.fakeQueue.generatingTTS }
        XCTAssertEqual(audio.fakeQueue.chapters.map(\.1), ["On it, looking that up", "The answer"])
    }

    func testDrainMidReplyKeepsThePlayerAndPlaysTheCue() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "processing", streaming: true)]
        await recordAndStop()
        await wait("attached") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/d0.mp3","duration":2}"#)
        await wait("playing") { turn.state == .playing }
        turn.queueStartedPlaying()
        turn.queueDrained()
        XCTAssertEqual(turn.phase, .playback, "a drain inside one node keeps the player")
        XCTAssertTrue(audio.cueOn)
        backend.push(101, "chunk_ready", #"{"chunk_index":1,"audio_url":"/media/d1.mp3","duration":2}"#)
        await wait("resumed") { turn.state == .playing }
        turn.queueStartedPlaying()
        XCTAssertFalse(audio.cueOn)
    }

    // MARK: Stream answers JSON; REST delivery

    func testStreamJSONAnswerDeliversTheWholeFile() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing")]
        await recordAndStop()
        await wait("attached") { backend.streams[101] != nil }
        backend.streams[101]?.yield(.response(status: 200, body: Data(#"{"status":"completed","tts_url":"/media/full.mp3"}"#.utf8)))
        await wait("delivered") { audio.fakeQueue.urls == ["/media/full.mp3"] }
        XCTAssertEqual(turn.state, .playing)
        // Nothing more comes once the approval announcement's answer is in
        // (`finishReply` waits for it in its own task).
        await wait("done generating") { !audio.fakeQueue.generatingTTS }
        XCTAssertEqual(turn.state, .playing)
        XCTAssertEqual(audio.fakeQueue.urls, ["/media/full.mp3"])
    }

    func testPostTTSReadyDeliversWhenTheStreamIsNotAttached() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "completed", tts: nil, content: "Done.")]
        backend.ttsTrigger[101] = .ready(url: "/media/ready.mp3")
        await recordAndStop()
        await wait("delivered") { audio.fakeQueue.urls == ["/media/ready.mp3"] }
        XCTAssertTrue(backend.log.contains("tts 101"))
        XCTAssertFalse(backend.log.contains("attach 101"))
    }

    // M9: POST /tts at completion must not duplicate or cut a reply whose stream is attached.

    func testStreamedReplySkipsPostTTS() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "processing", streaming: true),
                                    try llm(101, "completed", tts: "processing", streaming: true, content: "Done.")]
        await recordAndStop()
        await wait("attached") { backend.streams[101] != nil }
        await wait("completed") { turn.lastReplyNodeId == 101 }
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertFalse(backend.log.contains("tts 101"), "the web skips POST /tts for a streamed node")
    }

    func testPostTTSAnsweringReadyAfterStreamedChunksDoesNotDuplicateTheReply() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "pending")]
        backend.ttsTrigger[101] = .ready(url: "/media/full.mp3")
        await recordAndStop()
        await wait("attached") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/e0.mp3","duration":2}"#)
        await wait("playing") { turn.state == .playing }
        // The TTS finished before the stream's all_complete reached the app.
        backend.llmStatuses[101] = [try llm(101, "completed", tts: "completed", content: "Done.")]
        await wait("triggered") { backend.log.contains("tts 101") }
        await wait("reattached") { backend.streamRequests.count == 2 }
        XCTAssertEqual(backend.streamRequests.last?.1, 0, "resumes after the last chunk it has")
        XCTAssertEqual(audio.fakeQueue.urls, ["/media/e0.mp3"], "the whole file is not appended after the chunks")
        XCTAssertTrue(audio.fakeQueue.generatingTTS)
        backend.push(101, "chunk_ready", #"{"chunk_index":1,"audio_url":"/media/e1.mp3","duration":2}"#)
        backend.push(101, "all_complete", #"{"tts_url":"/media/full.mp3","continuation_node_id":null}"#)
        await wait("done generating") { !audio.fakeQueue.generatingTTS }
        XCTAssertEqual(audio.fakeQueue.urls, ["/media/e0.mp3", "/media/e1.mp3"])
    }

    func testPostTTSErrorWhileTheStreamIsAttachedKeepsTheReply() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "pending")]
        backend.ttsTriggerError[101] = APIError.spendCap(message: "capped")
        await recordAndStop()
        await wait("attached") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/f0.mp3","duration":2}"#)
        await wait("playing") { turn.state == .playing }
        backend.llmStatuses[101] = [try llm(101, "completed", tts: "processing", content: "Done.")]
        await wait("triggered") { backend.log.contains("tts 101") }
        try await Task.sleep(nanoseconds: 30_000_000)
        XCTAssertEqual(turn.state, .playing, "a 402 on POST /tts does not cut a reply that is streaming")
        XCTAssertFalse(turn.hasError)
        backend.push(101, "chunk_ready", #"{"chunk_index":1,"audio_url":"/media/f1.mp3","duration":2}"#)
        await wait("second chunk") { audio.fakeQueue.urls.count == 2 }
    }

    // M13: a first chunk that arrives long after completion (slow TTS) still plays.
    func testLateFirstChunkAfterCompletionStillPlays() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "pending"),
                                    try llm(101, "completed", tts: "processing", content: "Slow.")]
        backend.ttsTrigger[101] = .started
        await recordAndStop()
        await wait("completed") { turn.lastReplyNodeId == 101 }
        // Longer than the old 60 s net at test scale (1 s); reconcile keeps running.
        try await Task.sleep(nanoseconds: 1_300_000_000)
        XCTAssertEqual(turn.state, .awaitingAudio)
        XCTAssertTrue(audio.cueOn, "still thinking, still audible")
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/late0.mp3","duration":2}"#)
        await wait("playing") { turn.state == .playing }
        XCTAssertEqual(audio.fakeQueue.urls, ["/media/late0.mp3"])
    }

    // M12: the thinking cue cannot loop forever.

    func testReplyDeadlineEndsTheTurn() async throws {
        turn.timings.llmGiveUp = 0.15
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing")]
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertFalse(audio.cueOn)
        XCTAssertEqual(notices.toasts, ["The reply is taking too long. It will be in the thread once it's ready."])
        XCTAssertEqual(errorSounds, 1)
    }

    func testUnreachableReplyStatusEndsTheTurn() async throws {
        turn.timings.llmErrorGiveUp = 0.15
        backend.statuses = [try status("completed", llm: 101)]
        // No llm-status answers for 101: every poll fails.
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertFalse(audio.cueOn)
        XCTAssertEqual(notices.toasts, ["Can't reach Loore to get the reply. It will be in the thread once it's ready."])
        XCTAssertEqual(errorSounds, 1)
    }

    func testCueTimeIsCappedPerWait() async throws {
        turn.timings.cueCap = 0.2
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing")]
        await recordAndStop()
        await wait("thinking") { turn.state == .awaitingAudio }
        XCTAssertTrue(audio.cueOn)
        await wait("cue capped") { !audio.cueOn }
        XCTAssertEqual(turn.state, .awaitingAudio, "the turn still waits, silently")
        turn.systemInterruptionEnded()
        XCTAssertFalse(audio.cueOn, "the budget is spent for this wait")
    }

    func testAWaitAfterPlaybackGetsAFreshCueBudget() async throws {
        turn.timings.cueCap = 0.2
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "processing", streaming: true)]
        await recordAndStop()
        await wait("cue capped") { !audio.cueOn && turn.state == .awaitingAudio }
        await wait("attached") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/g0.mp3","duration":2}"#)
        await wait("playing") { turn.state == .playing }
        turn.queueStartedPlaying()
        audio.fakeQueue.waitingForChunks = true
        turn.queueDrained()
        XCTAssertTrue(audio.cueOn, "a new wait after audio played gets its own cue budget")
    }

    func testPausingDuringADrainSilencesTheCue() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "processing", streaming: true)]
        await recordAndStop()
        await wait("attached") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/g0.mp3","duration":2}"#)
        await wait("playing") { turn.state == .playing }
        turn.queueStartedPlaying()
        audio.fakeQueue.waitingForChunks = true
        turn.queueDrained()
        XCTAssertTrue(audio.cueOn)
        // AirPods out / lock-screen pause.
        audio.fakeQueue.isPlaying = false
        turn.playbackPaused()
        XCTAssertFalse(audio.cueOn)
        turn.systemInterruptionEnded()
        XCTAssertFalse(audio.cueOn, "an interruption ending does not restart the cue under a paused reply")
        audio.fakeQueue.isPlaying = true
        turn.playbackResumed()
        XCTAssertTrue(audio.cueOn, "play while still waiting: the cue again")
    }

    // M11: a "next" (cancel) while Stop uploads the last chunks must not drop the recording.
    func testCancelDuringStopIsIgnoredAndTheTurnFinalizes() async throws {
        recorder.stopDelay = 0.1
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing")]
        await recordAndStop()
        XCTAssertEqual(turn.state, .stopping)
        turn.cancelProcessing()
        XCTAssertEqual(turn.state, .stopping)
        await wait("finalized") { backend.log.contains { $0.hasPrefix("finalize") } }
        await wait("thinking") { turn.state == .awaitingAudio }
    }

    /// Review of #682: a pause longer than the server's 45 s liveness window
    /// (nothing is sent while paused). Nothing here depends on how long the pause
    /// was: after Resume and Stop the turn is finalized with every chunk, so what
    /// was recorded before and after the pause is transcribed. The server now
    /// takes those chunks also from an account that stopped being let in during
    /// the pause (test_not_let_in_recording_and_export, TestALongGap).
    func testALongPauseThenStopFinalizesTheWholeRecording() async throws {
        recorder.outcome = ChunkUploader.Outcome(produced: 4, stored: 4, failed: [], fatalMessage: nil)
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing")]
        turn.start()
        await wait("recording") { turn.state == .recording }
        turn.pauseRecording()
        XCTAssertTrue(turn.isPaused)
        try await Task.sleep(nanoseconds: 50_000_000)
        turn.resumeRecording()
        XCTAssertFalse(turn.isPaused)
        turn.stop()
        await wait("finalized") { backend.log.contains { $0.hasPrefix("finalize total=4") } }
        await wait("thinking") { turn.state == .awaitingAudio }
        XCTAssertFalse(turn.hasError)
        XCTAssertEqual(recorder.calls.filter { $0 == "pause" }.count, 1)
    }

    func testLeavingDuringStopDoesNotReactivateTheSession() async throws {
        recorder.stopDelay = 0.1
        await recordAndStop()
        turn.tearDown()
        XCTAssertEqual(Array(audio.events.suffix(2)), ["deactivate", "conversation.ended"])
        try await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertFalse(audio.events.contains("category.playback"))
    }

    // MARK: What was finished with Stop goes on being sent (#1002)

    private var finalized: [String] { backend.log.filter { $0.hasPrefix("finalize") } }

    /// Stop under entry 50 with the model of then, and at once another conversation at 60.
    private func stopHereAndRecordElsewhere() async {
        backend.statuses = [try! status("finalizing")]
        recorder.stopDelay = 0.4
        await recordAndStop()
        await wait("on its way") { recorder.calls.last == "stop" }
        turn.model = { "claude-opus-5-6" }
        turn.startNewConversation(parentId: 60)
        XCTAssertEqual(turn.state, .idle)
        recorder.stopDelay = 0
        backend.startResult = .success(StreamingInitResponse(sessionId: "sid-2", draftId: 8, sseURL: nil))
        turn.start()
        await wait("recording again") { turn.state == .recording }
    }

    func testLeavingVoiceRightAfterStopStillSendsTheRecording() async throws {
        recorder.stopDelay = 0.1
        await recordAndStop()
        turn.tearDown()
        XCTAssertTrue(VoiceRecorder.hasInHand("sid-1"))
        await wait("sent") { !VoiceRecorder.hasInHand("sid-1") }
        XCTAssertEqual(finalized, ["finalize total=2 parent=50 model=gpt-6-luna"])
        XCTAssertFalse(recorder.calls.contains("cancel"))
        XCTAssertEqual(turn.state, .idle)
        XCTAssertFalse(backend.log.contains("status"), "nobody waits for its reply")
        XCTAssertEqual(notices.toasts, [])
    }

    /// Two at once: each lands in its thread with its model, also when the second is sent
    /// first, and only the second's reply is read.
    func testTwoRecordingsAreSentAtOnceEachIntoItsOwnThread() async throws {
        await stopHereAndRecordElsewhere()
        backend.statuses = [try status("completed", llm: 201)]
        backend.llmStatuses[201] = [try llm(201, "processing", tts: "processing", streaming: true)]
        turn.stop()
        await wait("the second's reply") { backend.streams[201] != nil }
        XCTAssertEqual(finalized, ["finalize total=2 parent=60 model=claude-opus-5-6"])
        XCTAssertTrue(VoiceRecorder.hasInHand("sid-1"))
        backend.push(201, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/r0.mp3","duration":2}"#)
        await wait("playing") { turn.state == .playing }
        await wait("the first is sent") { !VoiceRecorder.hasInHand("sid-1") }
        XCTAssertEqual(finalized, ["finalize total=2 parent=60 model=claude-opus-5-6",
                                   "finalize total=2 parent=50 model=gpt-6-luna"])
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(turn.state, .playing)
        XCTAssertEqual(audio.fakeQueue.urls, ["/media/r0.mp3"])
        XCTAssertEqual(backend.streamRequests.map(\.0), [201])
    }

    /// The first can't be sent while the second is being recorded: said without a sound, the
    /// second goes on, and the first is kept.
    func testARefusedRecordingDoesNotDisturbTheNextOne() async throws {
        await stopHereAndRecordElsewhere()
        backend.finalizeError = APIError.server(status: 503, body: nil)
        await wait("refused") { !notices.toasts.isEmpty }
        XCTAssertEqual(notices.toasts, ["Your recording could not be sent. It is kept on the server: open Voice again to continue or discard it."])
        XCTAssertEqual(turn.state, .recording)
        XCTAssertFalse(turn.hasError)
        XCTAssertFalse(turn.isPaused)
        XCTAssertFalse(audio.events.contains("sound.error"))
        XCTAssertEqual(audio.events.last, "activate.record")
        XCTAssertEqual(backend.discarded, [])
        XCTAssertEqual(recorder.forgotten, [])
        XCTAssertFalse(VoiceRecorder.hasInHand("sid-1"), "offered as unfinished from now on")
        XCTAssertEqual(recorder.left, ["sid-1"])

        backend.finalizeError = nil
        turn.stop()
        await wait("the second") { finalized.count == 2 }
        XCTAssertEqual(finalized.last, "finalize total=2 parent=60 model=claude-opus-5-6")
        await wait("sent") { !VoiceRecorder.hasInHand("sid-2") }
        XCTAssertEqual(recorder.left, ["sid-1"], "the second is finished")
    }

    /// The server refused the first one's audio (#755) while the second is being recorded:
    /// its words stand until dismissed, with the notification and without a sound.
    func testTheServersRefusalIsSaidWhileTheNextOneIsRecorded() async throws {
        recorder.outcome = .init(produced: 2, stored: 0, failed: [0, 1], fatalMessage: nil, refusal: "No more this month.")
        await stopHereAndRecordElsewhere()
        await wait("said") { !notices.lasting.isEmpty }
        XCTAssertEqual(notices.lasting, ["No more this month."])
        XCTAssertEqual(notices.notified, [.recordingStopped])
        XCTAssertEqual(notices.notifiedBodies, ["No more this month."])
        XCTAssertEqual(notices.toasts, [], "nothing about the connection")
        XCTAssertEqual(turn.state, .recording)
        XCTAssertFalse(turn.hasError)
        XCTAssertFalse(audio.events.contains("sound.error"))
        XCTAssertEqual(finalized, [])
        XCTAssertEqual(recorder.forgotten, [], "the audio stays on the phone")
    }

    /// Its limit was found while it was sent, after its page was left.
    func testTheLimitIsSaidAfterVoiceWasLeft() async {
        recorder.stopDelay = 0.1
        await recordAndStop()
        turn.tearDown()
        recorder.onLimit?("The longest.")
        XCTAssertEqual(notices.lasting, ["The longest."])
        await wait("sent") { finalized.count == 1 }
    }

    func testNothingIsSentAfterASignOut() async throws {
        recorder.stopDelay = 0.1
        recorder.outcome = .init(produced: 2, stored: 1, failed: [1], fatalMessage: nil)
        await recordAndStop()
        turn.stopSending()
        turn.tearDown()
        await wait("over") { !VoiceRecorder.hasInHand("sid-1") }
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(finalized, [])
        XCTAssertEqual(notices.toasts, [])
    }

    // Left during Stop, opened again and recording before the last uploads are through:
    // the late end of the first turn changes nothing of the second.
    func testTheEndOfALeftStopLeavesTheNextRecordingAlone() async throws {
        recorder.stopDelay = 0.3
        await recordAndStop()
        turn.tearDown()
        turn.start()
        await wait("recording again") { turn.state == .recording }
        let events = audio.events
        let requests = backend.log
        try await Task.sleep(nanoseconds: 400_000_000)
        XCTAssertEqual(turn.state, .recording)
        XCTAssertFalse(turn.hasError)
        XCTAssertEqual(audio.events, events, "neither the session nor a sound")
        XCTAssertEqual(backend.log, requests + ["finalize total=2 parent=50 model=gpt-6-luna"],
                       "the first is finished under its own entry (#1002), and nothing else is sent")
    }

    // M10: returning to the Voice screen must not apply its route parameters again.

    // Device test: a new Voice screen continued the last thread, which had been deleted.
    func testANewVoiceScreenWithoutParentStartsANewConversation() async throws {
        var first = VoiceRouteParameters(parentId: 7, resumeLLMId: nil)
        first.applyOnce(to: turn)
        try await runToDone()
        XCTAssertEqual(turn.threadParentId, 101)
        var fresh = VoiceRouteParameters(parentId: nil, resumeLLMId: nil)
        fresh.applyOnce(to: turn)
        XCTAssertNil(turn.threadParentId, "the next recording must not reply to the old thread")
    }

    // Device test: "Voice Mode" on an earlier node showed the old session instead of branching.
    func testVoiceModeOnAnEarlierNodeBranchesFromIt() async throws {
        try await runToDone()
        XCTAssertEqual(turn.state, .done)
        backend.llmStatuses[201] = [try llm(201, "completed", content: "Branch.")]
        var branch = VoiceRouteParameters(parentId: 50, resumeLLMId: 201)
        branch.applyOnce(to: turn)
        branch.playReplyOnce(on: turn)
        XCTAssertEqual(turn.state, .awaitingAudio, "the new reply is awaited, not the old session shown")
        XCTAssertEqual(turn.threadParentId, 50)
        XCTAssertTrue(audio.fakeQueue.urls.isEmpty, "the old reply is not part of the new conversation")
        await wait("the new reply's audio is requested") { backend.log.contains("tts 201") }
    }

    func testANewVoiceScreenKeepsARecordingInProgress() async throws {
        var first = VoiceRouteParameters(parentId: 7, resumeLLMId: nil)
        first.applyOnce(to: turn)
        turn.start()
        await wait("recording") { turn.state == .recording }
        var other = VoiceRouteParameters(parentId: 9, resumeLLMId: nil)
        other.applyOnce(to: turn)
        XCTAssertEqual(turn.state, .recording)
        XCTAssertEqual(turn.threadParentId, 7)
    }

    func testLeavingVoiceForgetsTheThread() async throws {
        try await runToDone()
        XCTAssertNotNil(turn.lastReplyNodeId)
        turn.tearDown()
        XCTAssertNil(turn.threadParentId)
        XCTAssertNil(turn.lastReplyNodeId)
        XCTAssertNil(turn.textModeNodeId, "the next Voice screen's Text Mode starts afresh")
    }

    /// An uninvited person's first question (Peter, 2026-12-22: "It should be
    /// read out loud as Loore's first message"): a completed reply whose speech
    /// the server answers at once, played as any reply; then the record button.
    func testTheFirstQuestionIsPlayedAsAReplyThenVoiceWaitsForTheAnswer() async throws {
        let audioPath = "/api/free-period/question.mp3?v=abc"
        backend.llmStatuses[12] = [try llm(12, "completed", tts: nil, content: "What brought you here?")]
        backend.ttsTrigger[12] = .ready(url: audioPath)
        var saved = 0
        turn.onEntrySaved = { saved += 1 }
        var route = VoiceRouteParameters(parentId: 12, resumeLLMId: 12)
        route.applyOnce(to: turn)
        route.playReplyOnce(on: turn)
        await wait("the question is queued") { audio.fakeQueue.urls == [audioPath] }
        XCTAssertEqual(turn.phase, .playback)
        turn.queueFinished()
        XCTAssertEqual(turn.state, .done)
        XCTAssertFalse(turn.hasError)
        XCTAssertEqual(turn.threadParentId, 12, "the answer goes under the question")
        XCTAssertEqual(saved, 0)
        turn.continueConversation()
        await wait("recording") { turn.state == .recording }
        XCTAssertEqual(turn.threadParentId, 12)
        backend.statuses = [try status("completed", llm: 101, user: 100)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "processing", streaming: true)]
        turn.stop()
        await wait("the reply") { backend.streams[101] != nil }
        XCTAssertEqual(saved, 1, "the person has written something")
    }

    // MARK: Text Mode (2026-12-15)

    // The owner's report: a Voice turn, the reply heard, Text Mode at once, and
    // a fresh Text mode screen instead of the reply. A reply spoken while it is
    // written (#367) plays before its text is done, and Text Mode waited for the
    // finished text (`lastReplyNodeId`).

    /// A new conversation's first reply, spoken while it is written: the server
    /// has named it, its text is still coming.
    private func streamFirstReply() async throws {
        turn.startNewConversation(parentId: nil)
        backend.statuses = [try status("completed", llm: 101, user: 100)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "processing", streaming: true)]
        await recordAndStop()
        await wait("attached") { backend.streams[101] != nil }
    }

    func testTextModeWhileTheReplyIsWrittenOpensIt() async throws {
        try await streamFirstReply()
        XCTAssertEqual(turn.phase, .processing)
        XCTAssertNil(turn.lastReplyNodeId, "its text is still being written")
        XCTAssertEqual(turn.textModeNodeId, 101, "the reply's page, not a fresh Text mode")
    }

    func testTextModeWhileTheReplyIsSpokenOpensIt() async throws {
        try await streamFirstReply()
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/s0.mp3","duration":3}"#)
        await wait("playing") { turn.state == .playing }
        XCTAssertEqual(turn.phase, .playback)
        XCTAssertNil(turn.lastReplyNodeId, "heard before its text is done")
        XCTAssertEqual(turn.textModeNodeId, 101)
    }

    func testTextModeOnceTheReplyIsWrittenAndHeardOpensIt() async throws {
        try await streamFirstReply()
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/s0.mp3","duration":3}"#)
        await wait("playing") { turn.state == .playing }
        backend.llmStatuses[101] = [try llm(101, "completed", tts: "processing", streaming: true, content: "Short.")]
        await wait("written") { turn.lastReplyNodeId == 101 }
        XCTAssertEqual(turn.textModeNodeId, 101, "written, still spoken")
        backend.push(101, "all_complete", #"{"continuation_node_id":null}"#)
        await wait("all audio in") { !audio.fakeQueue.generatingTTS }
        turn.queueFinished()
        XCTAssertEqual(turn.state, .done)
        XCTAssertEqual(turn.textModeNodeId, 101, "heard to its end")
    }

    func testTextModeInAThreadOpensItBeforeTheFirstReply() async throws {
        // Voice from a thread's page (`?parent=50`).
        var route = VoiceRouteParameters(parentId: 50, resumeLLMId: nil)
        route.applyOnce(to: turn)
        XCTAssertEqual(turn.textModeNodeId, 50, "nothing recorded yet: the thread the screen opened on")
        backend.statuses = [try status("completed", llm: 101, user: 100)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "processing", streaming: true)]
        turn.start()
        await wait("recording") { turn.state == .recording }
        XCTAssertEqual(turn.textModeNodeId, 50, "while recording")
        turn.stop()
        await wait("attached") { backend.streams[101] != nil }
        XCTAssertEqual(turn.textModeNodeId, 101, "the reply being written")
    }

    func testTextModeInALaterTurnOpensThatTurnsReply() async throws {
        turn.startNewConversation(parentId: nil)
        try await runToDone()
        XCTAssertEqual(turn.textModeNodeId, 101)
        backend.startResult = .success(StreamingInitResponse(sessionId: "sid-2", draftId: 8, sseURL: nil))
        backend.statuses = [try status("completed", llm: 103, user: 102)]
        backend.llmStatuses[103] = [try llm(103, "processing", tts: "processing", streaming: true)]
        turn.continueConversation()
        await wait("recording") { turn.state == .recording }
        XCTAssertEqual(turn.textModeNodeId, 101, "the new message is not saved yet: the last reply")
        turn.stop()
        await wait("attached 103") { backend.streams[103] != nil }
        XCTAssertEqual(turn.textModeNodeId, 103, "this turn's reply, not the last one")
    }

    func testTextModeOnAResumedReplyOpensIt() async throws {
        // `/voice?resume=300&parent=9`: a reply still being written when Voice opened.
        backend.llmStatuses[300] = [try llm(300, "processing", tts: "processing", streaming: true)]
        var route = VoiceRouteParameters(parentId: 9, resumeLLMId: 300)
        route.applyOnce(to: turn)
        route.playReplyOnce(on: turn)
        await wait("attached") { backend.streams[300] != nil }
        XCTAssertEqual(turn.textModeNodeId, 300)
    }

    func testTextModeWithNothingSavedYetIsAFreshTextMode() async throws {
        turn.startNewConversation(parentId: nil)
        XCTAssertNil(turn.textModeNodeId)
        turn.start()
        await wait("recording") { turn.state == .recording }
        XCTAssertNil(turn.textModeNodeId, "the recording is not a message yet")
    }

    // Review of PR 931: a failed reply stayed named, and Record did not clear it,
    // so Text Mode opened the failed reply during the next turn.
    func testAFailedReplyIsNeverWhatTextModeOpensAlsoAfterRecord() async throws {
        turn.startNewConversation(parentId: nil)
        try await runToDone()
        XCTAssertEqual(turn.textModeNodeId, 101)
        backend.startResult = .success(StreamingInitResponse(sessionId: "sid-2", draftId: 8, sseURL: nil))
        backend.statuses = [try status("completed", llm: 103, user: 102)]
        backend.llmStatuses[103] = [try llm(103, "failed", tts: nil, error: "boom")]
        turn.continueConversation()
        await wait("recording") { turn.state == .recording }
        turn.stop()
        await wait("failed") { turn.state == .idle }
        XCTAssertEqual(notices.toasts, ["boom"])
        XCTAssertEqual(turn.textModeNodeId, 101, "the last finished reply, not the failed one")

        // Record again, then Text Mode while recording and while the next reply is named.
        backend.startResult = .success(StreamingInitResponse(sessionId: "sid-3", draftId: 9, sseURL: nil))
        backend.statuses = [try status("completed", llm: 105, user: 104)]
        backend.llmStatuses[105] = [try llm(105, "processing", tts: "processing", streaming: true)]
        turn.start()
        await wait("recording again") { turn.state == .recording }
        XCTAssertEqual(turn.textModeNodeId, 101, "while recording after the failure")
        turn.stop()
        await wait("attached 105") { backend.streams[105] != nil }
        XCTAssertEqual(turn.textModeNodeId, 105, "the next reply once it is named")
    }

    func testAFailedFirstReplyLeavesAFreshTextModeAlsoAfterRecord() async throws {
        turn.startNewConversation(parentId: nil)
        backend.statuses = [try status("completed", llm: 101, user: 100)]
        backend.llmStatuses[101] = [try llm(101, "failed", tts: nil, error: "boom")]
        await recordAndStop()
        await wait("failed") { turn.state == .idle }
        XCTAssertNil(turn.textModeNodeId, "no finished reply and no thread: a fresh Text mode")
        turn.start()
        await wait("recording") { turn.state == .recording }
        XCTAssertNil(turn.textModeNodeId)
    }

    // Device test: after a cancel, the lock screen offered the previous reply and played it.
    func testCancelUnloadsThePreviousReply() async throws {
        try await runToDone()
        XCTAssertFalse(audio.fakeQueue.urls.isEmpty)
        turn.continueConversation()
        await wait("recording") { turn.state == .recording }
        turn.stop()
        await wait("thinking") { turn.state == .awaitingAudio }
        turn.cancelProcessing()
        XCTAssertTrue(audio.fakeQueue.urls.isEmpty, "nothing left to replay")
    }

    func testRouteParentIsAppliedOncePerScreen() async throws {
        var route = VoiceRouteParameters(parentId: 7, resumeLLMId: nil)
        route.applyOnce(to: turn)
        XCTAssertEqual(turn.threadParentId, 7)
        try await runToDone()
        XCTAssertEqual(turn.threadParentId, 101)
        // Turn 2 is cancelled, then the screen appears again (tab switch).
        turn.continueConversation()
        await wait("recording") { turn.state == .recording }
        turn.stop()
        await wait("thinking") { turn.state == .awaitingAudio }
        turn.cancelProcessing()
        XCTAssertEqual(turn.state, .idle)
        route.applyOnce(to: turn)
        XCTAssertEqual(turn.threadParentId, 101, "turn 3 still replies under turn 1's reply")
    }

    func testRouteResumeIsNotReplayedOnReturn() async throws {
        backend.llmStatuses[300] = [try llm(300, "processing", tts: "processing")]
        var route = VoiceRouteParameters(parentId: 9, resumeLLMId: 300)
        route.applyOnce(to: turn)
        route.playReplyOnce(on: turn)
        await wait("attached") { backend.streams[300] != nil }
        XCTAssertEqual(turn.threadParentId, 9)
        turn.cancelProcessing()
        let requests = backend.streamRequests.count
        route.applyOnce(to: turn)
        route.playReplyOnce(on: turn)
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(turn.state, .idle, "no cue, no replay of reply 300")
        XCTAssertEqual(backend.streamRequests.count, requests)
        XCTAssertFalse(audio.cueOn)
    }

    // MARK: Endings

    func testEmptyTranscriptReturnsToReady() async throws {
        backend.statuses = [try status("completed", content: " ")]
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertFalse(audio.cueOn)
        XCTAssertTrue(notices.toasts.isEmpty)
    }

    func testServerWarningIsToasted() async throws {
        backend.statuses = [try status("completed", warning: "Monthly limit reached")]
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertEqual(notices.toasts, ["Monthly limit reached"])
    }

    func testSpendCapOnInitNeverOpensTheMic() async throws {
        backend.startResult = .failure(APIError.spendCap(message: "capped"))
        turn.start()
        await wait("idle") { turn.state == .idle }
        XCTAssertTrue(recorder.calls.isEmpty)
        XCTAssertEqual(notices.capped, 1)
        XCTAssertTrue(notices.toasts.first?.hasPrefix("You've reached your monthly limit on AI use") == true)
    }

    // AI usage `none` (server code ai_usage_none): the screen explains, nothing records.

    private func aiUsageNone(scope: String?) -> APIError {
        var body = #"{"error":"Voice mode needs AI to listen and reply.","code":"ai_usage_none""#
        if let scope { body += #","scope":"\#(scope)""# }
        return APIError.from(status: 403, contentType: "application/json", data: Data((body + "}").utf8))
    }

    func testAIUsageNoneOnInitNeverOpensTheMic() async throws {
        backend.startResult = .failure(aiUsageNone(scope: "thread"))
        turn.start()
        await wait("idle") { turn.state == .idle }
        XCTAssertTrue(recorder.calls.isEmpty, "the mic never opens")
        XCTAssertEqual(turn.aiBlock, VoiceAIBlock(scope: .thread))
        XCTAssertTrue(notices.toasts.isEmpty, "the screen explains instead of a toast")
        XCTAssertFalse(turn.hasError)
        XCTAssertEqual(turn.phase, .ready)
        XCTAssertFalse(backend.log.contains("discard"), "no draft was created")
    }

    func testAIUsageNoneWithoutScopeFallsBackByThread() async throws {
        let fresh = VoiceTurnController(backend: backend, recorder: recorder, audio: audio, notices: notices)
        fresh.aiUsage = { "none" }
        backend.startResult = .failure(aiUsageNone(scope: nil))
        fresh.start()
        await wait("idle") { fresh.state == .idle && fresh.aiBlock != nil }
        XCTAssertEqual(fresh.aiBlock, VoiceAIBlock(scope: .account))
        XCTAssertEqual(backend.log.first, "init parent=nil ai=none")

        backend.startResult = .failure(aiUsageNone(scope: nil))
        turn.start()
        await wait("idle") { turn.state == .idle && turn.aiBlock != nil }
        XCTAssertEqual(turn.aiBlock, VoiceAIBlock(scope: .thread), "a turn under a parent is a thread")
    }

    func testAIBlockClearsForAFreshCheckAndOnTearDown() async throws {
        backend.startResult = .failure(aiUsageNone(scope: "account"))
        turn.start()
        await wait("blocked") { turn.aiBlock != nil }
        turn.clearAIBlock()
        XCTAssertNil(turn.aiBlock)

        turn.start()
        await wait("blocked again") { turn.aiBlock != nil }
        turn.tearDown()
        XCTAssertNil(turn.aiBlock)

        // Allowed again (the setting changed): the next start records.
        backend.startResult = .success(StreamingInitResponse(sessionId: "sid-2", draftId: 8, sseURL: nil))
        turn.start()
        await wait("recording") { turn.state == .recording }
        XCTAssertNil(turn.aiBlock)
    }

    func testLegacyReplyRefusedForAIUsageNoneBlocksQuietly() async throws {
        backend.statuses = [try status("completed")]
        backend.legacyError = aiUsageNone(scope: "thread")
        await recordAndStop()
        await wait("idle") { turn.state == .idle && turn.aiBlock != nil }
        XCTAssertTrue(backend.log.contains("legacy"))
        XCTAssertEqual(turn.aiBlock, VoiceAIBlock(scope: .thread))
        XCTAssertTrue(notices.toasts.isEmpty)
        XCTAssertFalse(audio.cueOn)
        XCTAssertEqual(errorSounds, 0, "a blocked state with its own screen, not a failure")
    }

    func testRecordingSavedWithoutAReplyIsToasted() async throws {
        // Finalize of a Voice draft whose reply is not allowed (the setting changed
        // mid-recording): the entry is saved, no reply node, the server's warning.
        let warning = "Your recording is saved. Loore didn't reply because AI usage is set to None."
        backend.statuses = [try status("completed", warning: warning)]
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertEqual(notices.toasts, [warning])
        XCTAssertFalse(backend.log.contains("legacy"))
        XCTAssertNil(turn.aiBlock)
    }

    // MARK: A thread too long for another reply (#648)

    private func threadTooLong(status: Int = 409, extra: String = "") -> APIError {
        let body = #"{"error":"This thread is too long for another AI reply.","code":"thread_too_long"\#(extra)}"#
        return APIError.from(status: status, contentType: "application/json", data: Data(body.utf8))
    }

    private var spoken: [String] {
        audio.events.filter { $0.hasPrefix("speak: ") }.map { String($0.dropFirst("speak: ".count)) }
    }

    func testThreadTooLongOnInitIsSaidAloudAndBlocks() async throws {
        backend.startResult = .failure(threadTooLong())
        turn.start()
        await wait("said") { !self.spoken.isEmpty }
        XCTAssertEqual(spoken, [ThreadLength.spokenText])
        XCTAssertTrue(recorder.calls.isEmpty, "the mic never opens")
        XCTAssertEqual(turn.state, .idle)
        XCTAssertEqual(turn.aiBlock, .threadTooLong(message: "This thread is too long for another AI reply."))
        XCTAssertTrue(turn.aiBlock?.isThreadTooLong == true)
        XCTAssertEqual(turn.phase, .ready)
        XCTAssertTrue(notices.toasts.isEmpty, "the screen explains")
        XCTAssertFalse(turn.hasError, "not a failure: no red dot")
        XCTAssertEqual(errorSounds, 0)
        XCTAssertFalse(backend.log.contains("discard"), "no draft was created")
        // Said first, then the session ends.
        await wait("deactivated") { self.audio.events.last == "deactivate" }
        let said = try XCTUnwrap(audio.events.firstIndex(of: "speak: \(ThreadLength.spokenText)"))
        XCTAssertEqual(audio.events.lastIndex(of: "deactivate").map { $0 > said }, true)
    }

    func testARecordingThatReachedTheLimitIsKeptToastedAndSaidAloud() async throws {
        let warning = "Your recording is saved. Loore didn't reply because this thread is too long for another AI reply. "
            + "Start a new thread to keep talking."
        backend.statuses = [try status("completed", warning: warning, warningCode: "thread_too_long")]
        await recordAndStop()
        await wait("said") { !self.spoken.isEmpty }
        XCTAssertEqual(notices.toasts, [warning], "the server's warning, as today")
        XCTAssertEqual(spoken, [ThreadLength.spokenText])
        XCTAssertEqual(turn.aiBlock?.isThreadTooLong, true)
        XCTAssertEqual(turn.state, .idle)
        XCTAssertFalse(audio.cueOn)
        XCTAssertEqual(errorSounds, 0, "no error sound")
        XCTAssertFalse(backend.log.contains("legacy"))
    }

    func testASkipThatNamesNoRefusalStaysQuiet() async throws {
        // A warning without a refusal's code (nothing heard, #513) stays a toast.
        // The refusals the server names are said: VoiceRefusalSpeechTests (#651).
        let warning = "Loore didn't hear any words in this recording. It's saved with its audio, without a reply."
        backend.statuses = [try status("completed", warning: warning)]
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(notices.toasts, [warning])
        XCTAssertTrue(spoken.isEmpty)
        XCTAssertNil(turn.aiBlock)
    }

    func testAReplyTheServerRefusedIsSaidAloudInsteadOfTheErrorSound() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "failed", tts: nil, error: "This thread is too long for another AI reply.",
                                            errorCode: "thread_too_long")]
        await recordAndStop()
        await wait("said") { !self.spoken.isEmpty }
        XCTAssertEqual(spoken, [ThreadLength.spokenText])
        XCTAssertEqual(errorSounds, 0)
        XCTAssertEqual(turn.aiBlock?.isThreadTooLong, true)
        XCTAssertEqual(turn.aiBlock?.body, "This thread is too long for another AI reply.")
        XCTAssertEqual(turn.state, .idle)
        XCTAssertFalse(turn.hasError)
        XCTAssertFalse(audio.cueOn)

        // Any other failure keeps the error sound.
        let other = VoiceTurnController(backend: backend, recorder: recorder, audio: audio, notices: notices, parentId: 50)
        other.timings = turn.timings
        backend.statuses = [try status("completed", llm: 102)]
        backend.llmStatuses[102] = [try llm(102, "failed", tts: nil, error: "Response generation failed")]
        other.start()
        await wait("recording") { other.state == .recording }
        other.stop()
        await wait("sounded") { self.errorSounds == 1 }
        XCTAssertEqual(spoken.count, 1)
        XCTAssertNil(other.aiBlock)
    }

    func testLegacyReplyRefusedForLengthSavesTheEntryAndIsSaidAloud() async throws {
        backend.statuses = [try status("completed")]
        backend.legacyError = threadTooLong(extra: #","user_node_id":88"#)
        await recordAndStop()
        await wait("said") { !self.spoken.isEmpty }
        XCTAssertTrue(backend.log.contains("legacy"))
        XCTAssertEqual(turn.aiBlock?.isThreadTooLong, true)
        XCTAssertTrue(turn.hasRecordedMessage)
        XCTAssertEqual(errorSounds, 0)
    }

    func testTheBlockClearsForANewThreadAndTheLockScreenSaysItAgain() async throws {
        backend.startResult = .failure(threadTooLong())
        turn.start()
        await wait("blocked") { turn.aiBlock != nil && self.spoken.count == 1 }
        await turn.announceBlock()
        XCTAssertEqual(spoken.count, 2)

        turn.clearAIBlock()
        turn.startNewConversation(parentId: nil)
        XCTAssertNil(turn.aiBlock)
        XCTAssertNil(turn.threadParentId)
        await turn.announceBlock()  // nothing to say any more
        backend.startResult = .success(StreamingInitResponse(sessionId: "sid-2", draftId: 8, sseURL: nil))
        turn.start()
        await wait("recording") { turn.state == .recording }
        XCTAssertEqual(backend.log.last, "init parent=nil ai=chat")
        XCTAssertEqual(spoken.count, 2)
    }

    // Review of #650: sentences, recordings and the session.

    private func events(after marker: String) -> [String] {
        guard let i = audio.events.lastIndex(of: marker) else { return [] }
        return Array(audio.events[(i + 1)...])
    }

    func testASecondRefusalsSentenceKeepsTheSessionUntilItIsSaid() async throws {
        // Review 7: the first sentence's end (cut short by the second) must not
        // deactivate the session while the second is being said.
        audio.holdSpeech = true
        backend.startResult = .failure(threadTooLong())
        turn.start()
        await wait("first said") { self.spoken.count == 1 && self.audio.isSpeaking }
        let lockScreen = Task { await turn.announceBlock() }
        await wait("second said") { self.spoken.count == 2 && self.audio.isSpeaking }
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertFalse(events(after: "speak: \(ThreadLength.spokenText)").contains("deactivate"),
                       "the session stays while the second sentence is said")

        audio.finishSpeech()
        await lockScreen.value
        XCTAssertEqual(events(after: "speak: \(ThreadLength.spokenText)"), ["deactivate"],
                       "then it ends, once")
    }

    func testANewRecordingStopsTheSentenceFirst() async throws {
        // Review 8: the sentence is never recorded into the new entry.
        audio.holdSpeech = true
        backend.startResult = .failure(threadTooLong())
        turn.start()
        await wait("said") { self.audio.isSpeaking }

        backend.startResult = .success(StreamingInitResponse(sessionId: "sid-2", draftId: 8, sseURL: nil))
        turn.clearAIBlock()
        turn.start()
        await wait("recording") { turn.state == .recording }
        XCTAssertFalse(audio.isSpeaking)
        let stop = try XCTUnwrap(audio.events.lastIndex(of: "speak.stop"))
        let record = try XCTUnwrap(audio.events.lastIndex(of: "activate.record"))
        XCTAssertLessThan(stop, record, "stopped before the session turns to recording")
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertFalse(events(after: "activate.record").contains("deactivate"),
                       "the stopped sentence leaves the recording's session alone")
        XCTAssertEqual(turn.state, .recording)
    }

    func testTheLockScreenWaitsUntilTheSentenceIsSaid() async throws {
        // Review 10: the intent returns only after the sentence, so the app is not
        // suspended mid-sentence; a refused start is waited for the same way.
        audio.holdSpeech = true
        backend.startResult = .failure(threadTooLong())
        turn.start()
        await wait("said") { self.audio.isSpeaking }
        final class Flag { var done = false }
        let refusedDone = Flag()
        let refused = Task { await turn.untilSpoken(); refusedDone.done = true }
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertFalse(refusedDone.done, "still being said")
        audio.finishSpeech()
        await refused.value
        XCTAssertTrue(refusedDone.done)

        let announced = Flag()
        let press = Task { await turn.announceBlock(); announced.done = true }
        await wait("said again") { self.spoken.count == 2 && self.audio.isSpeaking }
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertFalse(announced.done, "the press waits for the sentence")
        audio.finishSpeech()
        await press.value
        XCTAssertTrue(announced.done)
        await turn.untilSpoken()  // nothing being said: returns at once
    }

    func testAPressDuringTheReplyAtTheLimitStopsItAndSaysWhy() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try decode(LLMStatus.self, #"""
            {"node_id":101,"status":"completed","tts_task_status":"processing","content":"The ice moves.",
             "warnings":[],"thread_length":"limit"}
            """#)]
        await recordAndStop()
        await wait("limit known") { turn.aiBlock?.isThreadTooLong == true }
        XCTAssertTrue(spoken.isEmpty, "known, not refused: nothing said yet")
        XCTAssertEqual(turn.phase, .processing)
        await wait("attached") { self.backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4.2}"#)
        await wait("playing") { turn.phase == .playback }

        await turn.announceBlock()
        XCTAssertEqual(spoken, [ThreadLength.spokenText])
        XCTAssertEqual(turn.state, .idle, "the reply stopped, as Continue stops it")
        XCTAssertTrue(audio.fakeQueue.urls.isEmpty)
    }

    // MARK: The thread's length after a reply (#648, review 11)

    func testAReplyIntoTheNoticeRangeShowsTheLine() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try decode(LLMStatus.self, #"""
            {"node_id":101,"status":"completed","tts_task_status":"processing","content":"Hello.",
             "warnings":[],"thread_length":"notice"}
            """#)]
        XCTAssertFalse(turn.lengthNotice)
        await recordAndStop()
        await wait("notice") { turn.lengthNotice }
        XCTAssertNil(turn.aiBlock, "not the limit")
        XCTAssertTrue(spoken.isEmpty)

        // A new conversation starts without it.
        turn.tearDown()
        XCTAssertFalse(turn.lengthNotice)
    }

    func testAReplyAtTheLimitShowsTheBlockNotAnEmptyLine() async throws {
        turn.noteThreadLength(.notice)
        XCTAssertTrue(turn.lengthNotice)
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try decode(LLMStatus.self, #"""
            {"node_id":101,"status":"completed","tts_task_status":"processing","content":"Hello.",
             "warnings":[],"thread_length":"limit"}
            """#)]
        await recordAndStop()
        await wait("limit") { turn.aiBlock != nil }
        XCTAssertEqual(turn.aiBlock, .threadTooLong())
        XCTAssertEqual(turn.aiBlock?.body, ThreadLength.limitText)
        XCTAssertFalse(turn.lengthNotice, "the block replaces the line")
        XCTAssertTrue(spoken.isEmpty, "shown, not said: nothing was refused yet")
    }

    func testAReplyUnderTheNoticeClearsTheLineAndRecordingIgnoresIt() async throws {
        turn.noteThreadLength(.notice)
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "completed", tts: "processing", content: "Hello.")]
        await recordAndStop()
        await wait("completed") { turn.lastReplyNodeId == 101 }
        XCTAssertFalse(turn.lengthNotice, "an answer without thread_length (an older server too): no line")

        let other = VoiceTurnController(backend: backend, recorder: recorder, audio: audio, notices: notices, parentId: 50)
        other.start()
        await wait("recording") { other.state == .recording }
        other.noteThreadLength(.limit)
        XCTAssertNil(other.aiBlock, "not while a recording runs")
    }

    // MARK: Leaving the screen (Peter, 2026-10-06: a session left before its
    // first chunk stayed in 'recording' and came back in Text mode)

    // #753: even after the leave's flush no audio reached a chunk.
    func testLeavingBeforeAnyAudioDiscardsTheSession() async throws {
        recorder.hasProducedChunks = false
        turn.start()
        await wait("recording") { turn.state == .recording }
        turn.tearDown()
        await wait("discard") { backend.log.contains("discard") }
        XCTAssertEqual(backend.discarded, ["sid-1"])
        XCTAssertEqual(recorder.forgotten, ["sid-1"])
        XCTAssertEqual(backend.released, [])
    }

    // #753: leaving mid-recording queues the unfinished piece (the recorder's
    // leave, not cancel) and, once the server has every chunk, releases the
    // session so the next Voice screen offers it at once.
    func testLeavingMidRecordingKeepsEverythingAndReleasesTheSession() async throws {
        turn.start()
        await wait("recording") { turn.state == .recording }
        turn.tearDown()
        XCTAssertEqual(recorder.calls.first { $0 == "leave" || $0 == "cancel" }, "leave")
        XCTAssertEqual(turn.state, .idle)
        await wait("released") { backend.released == ["sid-1"] }
        XCTAssertEqual(recorder.forgotten, ["sid-1"])
        XCTAssertFalse(backend.log.contains("discard"))
        XCTAssertFalse(backend.log.contains { $0.hasPrefix("finalize") }, "left, not finished")
    }

    func testLeavingWhilePausedKeepsEverythingToo() async throws {
        turn.start()
        await wait("recording") { turn.state == .recording }
        turn.pauseRecording()
        turn.tearDown()
        await wait("released") { backend.released == ["sid-1"] }
        XCTAssertTrue(recorder.calls.contains("leave"))
    }

    // #753: pieces still on the phone (offline) stay queued; released before
    // they land, the session could be continued over their numbers.
    func testLeavingWithPiecesStillOnThePhoneDoesNotReleaseTheSession() async throws {
        recorder.leaveResult = .pending(sessionId: "sid-1")
        turn.start()
        await wait("recording") { turn.state == .recording }
        turn.tearDown()
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(backend.released, [])
        XCTAssertEqual(backend.discarded, [])
        XCTAssertEqual(recorder.forgotten, [], "its queued pieces stay")
    }

    // #753 with #388: a continue still waiting for its claim sends nothing,
    // releases nothing and discards nothing (the session has audio).
    func testLeavingAContinueWaitingForItsClaimSendsNothing() async throws {
        backend.claimDelay = 0.3
        let draft = try decode(InterruptedDraft.self,
            #"{"id":3,"session_id":"old","parent_id":9,"label":"Voice","content":"","chunk_count":4,"has_stored_chunks":true,"streaming_mime_type":"audio/mp4"}"#)
        turn.resumeInterrupted(draft)
        await wait("claiming") { backend.claimed == ["old"] }
        XCTAssertEqual(turn.state, .starting)
        turn.tearDown()
        try await Task.sleep(nanoseconds: 400_000_000)
        XCTAssertTrue(recorder.calls.contains("leave"))
        XCTAssertFalse(recorder.calls.contains { $0.hasPrefix("release from") }, "the held chunks never go")
        XCTAssertEqual(backend.released, [])
        XCTAssertEqual(backend.discarded, [])
        XCTAssertEqual(recorder.forgotten, [])
    }

    func testLeavingWhileTheSessionIsCreatedDiscardsIt() async throws {
        backend.startDelay = 0.2
        turn.start()
        await wait("starting") { turn.state == .starting }
        turn.tearDown()
        await wait("discard") { backend.log.contains("discard") }
        XCTAssertFalse(recorder.calls.contains { $0.hasPrefix("start ") })
    }

    // Review of #428: in `.starting`, the last turn's session id is still set.
    func testLeavingWhileTheNextRecordingStartsKeepsTheLastTurnsSession() async throws {
        recorder.outcome = .init(produced: 4, stored: 3, failed: [2], fatalMessage: nil)
        await recordAndStop()
        await wait("turn 1 ended") { turn.state == .idle || turn.state == .done }
        recorder.hasProducedChunks = false  // the real recorder after stop
        backend.startResult = .success(StreamingInitResponse(sessionId: "sid-2", draftId: 8, sseURL: nil))
        backend.startDelay = 0.2
        turn.start()
        await wait("starting") { turn.state == .starting }
        turn.tearDown()
        await wait("sid-2 discarded") { backend.discarded == ["sid-2"] }
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(backend.discarded, ["sid-2"], "the kept session sid-1 must survive")
        XCTAssertFalse(recorder.calls.contains("forget"))
    }

    func testMicrophoneFailureDiscardsTheDraft() async throws {
        recorder.startError = NSError(domain: "mic", code: 1)
        turn.start()
        await wait("idle") { turn.state == .idle }
        XCTAssertTrue(backend.log.contains("discard"))
        XCTAssertTrue(turn.hasError)
    }

    func testReplyFailureToastsTheServerMessage() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "failed", error: "Please break the request into smaller steps")]
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertEqual(notices.toasts, ["Please break the request into smaller steps"])
        XCTAssertFalse(audio.cueOn)
        XCTAssertEqual(errorSounds, 1)
    }

    func testFatalUploadEndsTheTurn() async throws {
        recorder.outcome = .init(produced: 1, stored: 0, failed: [0], fatalMessage: "Your audio recording could not be processed.")
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertEqual(notices.toasts, ["Your audio recording could not be processed."])
        XCTAssertTrue(audio.events.contains("sound.error"))
        XCTAssertFalse(backend.log.contains { $0.hasPrefix("finalize") })
    }

    // B1: a chunk the server does not have is never left out of a finalize.
    func testMissingChunksKeepTheRecordingInsteadOfFinalizing() async throws {
        recorder.outcome = .init(produced: 4, stored: 3, failed: [2], fatalMessage: nil)
        backend.statuses = [try status("completed", content: "")]
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertFalse(backend.log.contains { $0.hasPrefix("finalize") })
        XCTAssertFalse(backend.log.contains("discard"))
        XCTAssertFalse(recorder.calls.contains("forget"), "the queued chunks stay on the phone")
        XCTAssertEqual(notices.toasts, [VoiceTurnController.missingChunksMessage])
        XCTAssertFalse(audio.cueOn)
    }

    // The server took no more of the recording (past what one recording may
    // hold, four hours; backend/utils/recording_limits): the turn stops at once,
    // says it in the server's words, and is finalized with the chunks the server
    // holds, never with the ones it refused, and without the "no connection?" text.
    func testReachingTheRecordingsLimitStopsAndFinalizesWhatTheServerHolds() async throws {
        let words = "This recording has reached the longest Loore takes, about four hours, and has stopped. Everything before this is saved."
        recorder.outcome = .init(produced: 962, stored: 960, failed: [], fatalMessage: nil, beyond: 2)
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing")]
        turn.start()
        await wait("recording") { turn.state == .recording }

        recorder.onLimit?(words)

        XCTAssertEqual(turn.state, .stopping)
        await wait("finalized") { backend.log.contains { $0.hasPrefix("finalize") } }
        XCTAssertTrue(recorder.calls.contains("stop"))
        XCTAssertTrue(backend.log.contains { $0.hasPrefix("finalize total=960") }, "\(backend.log)")
        await wait("thinking") { turn.state == .awaitingAudio }
        // #736: the words stay until dismissed (no ten-second toast), with the
        // error sound and a notification in the same words.
        XCTAssertEqual(notices.lasting, [words])
        XCTAssertEqual(notices.toasts, [], "no toast that goes by itself")
        XCTAssertFalse(notices.toasts.contains(VoiceTurnController.missingChunksMessage))
        XCTAssertEqual(errorSounds, 1)
        XCTAssertEqual(notices.notified, [.recordingStopped])
        XCTAssertEqual(notices.notifiedBodies, [words])
        XCTAssertFalse(turn.hasError)
    }

    // #755: the server refused the recording's audio (the usage limit, too many
    // open recordings). The turn stops at once and says why in the server's
    // words, on the screen until dismissed and as a notification; never as a
    // missing connection. Nothing is finalized: the audio stays on the phone.
    func testARefusedRecordingStopsAtOnceInTheServersWords() async throws {
        let words = "You have several recordings that are not finished. Save, finish or discard one of them, then start a new one."
        recorder.outcome = .init(produced: 2, stored: 0, failed: [0, 1], fatalMessage: nil, refusal: words)
        turn.start()
        await wait("recording") { turn.state == .recording }

        recorder.onRefused?()

        XCTAssertEqual(turn.state, .stopping)
        await wait("ended") { turn.state == .idle }
        XCTAssertTrue(recorder.calls.contains("stop"))
        XCTAssertFalse(backend.log.contains { $0.hasPrefix("finalize") }, "\(backend.log)")
        XCTAssertEqual(notices.lasting, [words])
        XCTAssertEqual(notices.toasts, [], "nothing about the connection")
        XCTAssertEqual(notices.notified, [.recordingStopped])
        XCTAssertEqual(notices.notifiedBodies, [words])
        XCTAssertEqual(errorSounds, 1)
        XCTAssertTrue(turn.hasError)
    }

    // #736 (Peter, 2026-11-21: "it should stay there until the user sees it and
    // dismisses; it should also make the sound"): the message does not stop the
    // turn. The reply after the stop plays to its end, through the app's time in
    // the background, and nothing in the turn takes the message away.
    func testTheStopMessageStaysThroughTheReplyAndTheBackground() async throws {
        let words = ChunkUploader.longestRecordingMessage
        recorder.outcome = .init(produced: 961, stored: 960, failed: [], fatalMessage: nil, beyond: 1)
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "processing", streaming: true),
                                    try llm(101, "completed", tts: "processing", streaming: true, content: "A reply")]
        turn.start()
        await wait("recording") { turn.state == .recording }

        recorder.onLimit?(words)
        turn.appDidEnterBackground()
        await wait("attached") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/r0.mp3","duration":2}"#)
        await wait("playing") { turn.state == .playing }
        turn.appDidBecomeActive()
        backend.push(101, "all_complete", #"{"tts_url":"/media/tts.mp3","continuation_node_id":null,"preview":"A reply"}"#)
        await wait("generation over") { !audio.fakeQueue.generatingTTS }
        turn.queueFinished()

        XCTAssertEqual(turn.state, .done)
        XCTAssertEqual(audio.fakeQueue.urls, ["/media/r0.mp3"])
        XCTAssertEqual(notices.lasting, [words], "said once, and nothing took it away")
        XCTAssertEqual(errorSounds, 1, "the sound for the stop only: the reply did not fail")
        XCTAssertEqual(notices.notified, [.recordingStopped])
        XCTAssertFalse(turn.hasError)
    }

    // Found at Stop (the last chunk was the one refused): said the same way, and
    // the turn stops once.
    func testTheLimitFoundAtStopIsSaidTheSameWay() async throws {
        let words = ChunkUploader.longestRecordingMessage
        recorder.outcome = .init(produced: 961, stored: 960, failed: [], fatalMessage: nil, beyond: 1)
        recorder.stopDelay = 0.2
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing")]
        await recordAndStop()
        XCTAssertEqual(turn.state, .stopping)

        recorder.onLimit?(words)

        await wait("finalized") { backend.log.contains { $0.hasPrefix("finalize total=960") } }
        XCTAssertEqual(recorder.calls.filter { $0 == "stop" }.count, 1)
        XCTAssertEqual(notices.lasting, [words])
        XCTAssertEqual(errorSounds, 1)
        XCTAssertEqual(notices.notified, [.recordingStopped])
        XCTAssertEqual(notices.notifiedBodies, [words])
    }

    // #736: Voice does not read the transcription stream, so it says the
    // two-hour message itself once its recording holds two hours of audio
    // (backend MAX_TRANSCRIBED_SECONDS). Once per recording, with the chime and
    // a notification (A.249); the recording goes on; not a failure, so no error
    // sound.
    func testPastTwoHoursOfAudioVoiceSaysTheRestIsNotTurnedIntoText() async throws {
        XCTAssertEqual(VoiceTurnController.Timings().untranscribed, 2 * 60 * 60)
        XCTAssertEqual(RecordingLimits.transcribedSeconds, 2 * 60 * 60)
        turn.timings.untranscribed = 10
        turn.start()
        await wait("recording") { turn.state == .recording }
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(notices.lasting, [], "3 s of audio: not yet")

        recorder.elapsed = 10
        await wait("said") { !notices.lasting.isEmpty }
        try await Task.sleep(nanoseconds: 50_000_000)

        XCTAssertEqual(notices.lasting, [RecordingLimits.tooLongMessage], "once")
        XCTAssertEqual(RecordingLimits.untranscribedMessage(RecordingLimits.tooLongCode),
                       RecordingLimits.tooLongMessage, "the words dictation and the web say")
        XCTAssertEqual(turn.state, .recording)
        XCTAssertEqual(errorSounds, 0)
        XCTAssertEqual(audio.events.filter { $0 == "sound.59" }.count, 1, "one chime")
        XCTAssertEqual(notices.notified, [.textEnded])
        XCTAssertEqual("\(LocalNotice.textEnded.title). \(LocalNotice.textEnded.body)", RecordingLimits.tooLongMessage)
        XCTAssertEqual(notices.toasts, [])
    }

    // A recording continued past two hours (its earlier chunks count) says it
    // at once, and only it: not the 59-minute warning too (A.249).
    func testAContinuedRecordingPastTwoHoursSaysItAtOnce() async throws {
        turn.timings.untranscribed = 60
        turn.timings.longRecording = 30
        let draft = try decode(InterruptedDraft.self,
            #"{"id":3,"session_id":"old","parent_id":9,"label":"Voice","content":"","chunk_count":9,"recorded_seconds":60,"has_stored_chunks":true,"streaming_mime_type":"audio/mp4"}"#)
        turn.resumeInterrupted(draft)  // a minute in nine short chunks, then 3 s here
        await wait("said") { notices.lasting == [RecordingLimits.tooLongMessage] }
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(turn.elapsed, 63, "the length the server measured, not 15 s a chunk")
        XCTAssertEqual(audio.events.filter { $0 == "sound.59" }.count, 1)
        XCTAssertEqual(notices.toasts, [])
        XCTAssertEqual(notices.notified, [.textEnded])
    }

    // Each recording of the conversation says it when it gets there.
    func testTheTwoHourMessageIsSaidPerRecording() async throws {
        turn.timings.untranscribed = 3
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "completed", content: "Short.")]
        turn.start()
        await wait("said") { notices.lasting.count == 1 }
        turn.stop()
        await wait("attached") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/b0.mp3","duration":2}"#)
        backend.push(101, "all_complete", #"{"continuation_node_id":null}"#)
        await wait("not generating") { turn.state == .playing && !audio.fakeQueue.generatingTTS }
        turn.queueFinished()

        backend.startResult = .success(StreamingInitResponse(sessionId: "sid-2", draftId: 8, sseURL: nil))
        turn.continueConversation()
        await wait("said again") { notices.lasting.count == 2 }
        XCTAssertEqual(notices.lasting, [RecordingLimits.tooLongMessage, RecordingLimits.tooLongMessage])
    }

    func testRetriedFinalizeAnsweringNotRecordingCountsAsSuccess() async throws {
        backend.finalizeError = APIError.server(status: 400,
                                                body: ServerErrorBody(error: "Streaming session is not in recording state"))
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing")]
        await recordAndStop()
        await wait("awaiting audio") { turn.state == .awaitingAudio }
    }

    func testCancelWhileThinkingIgnoresLateEvents() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing")]
        await recordAndStop()
        await wait("attached") { backend.streams[101] != nil }
        turn.cancelProcessing()
        XCTAssertEqual(turn.state, .idle)
        XCTAssertFalse(audio.cueOn)
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/late.mp3","duration":2}"#)
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertTrue(audio.fakeQueue.urls.isEmpty)
        XCTAssertEqual(turn.state, .idle)
    }

    // MARK: A reply's audio fails (Peter, 2026-10-13): the error sound says so
    // to someone who is not looking at the screen.

    private var errorSounds: Int { audio.events.filter { $0 == "sound.error" }.count }

    private func ttsStatus(_ s: String) throws -> TTSStatus {
        try decode(TTSStatus.self, #"{"node_id":101,"status":"\#(s)","progress":0}"#)
    }

    private func failTTS(_ nodeId: Int = 101) {
        backend.push(nodeId, "error", #"{"message":"TTS generation failed"}"#)
    }

    /// Reply 101 is speaking (one chunk queued and playing) while it is written.
    private func playFirstChunk() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "processing", streaming: true)]
        await recordAndStop()
        await wait("attached") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/h0.mp3","duration":2}"#)
        await wait("playing") { turn.state == .playing }
        turn.queueStartedPlaying()
    }

    private func deactivatedAfterTheSound() -> Bool {
        guard let sound = audio.events.firstIndex(of: "sound.error"),
              let off = audio.events.lastIndex(of: "deactivate") else { return false }
        return off > sound
    }

    func testTTSFailureBeforeAnyAudioSoundsAtOnce() async throws {
        turn.timings.errorDot = 5
        turn.timings.errorSound = 0.3
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "processing")]
        await recordAndStop()
        await wait("attached") { backend.streams[101] != nil }
        failTTS()
        await wait("idle") { turn.state == .idle }
        XCTAssertEqual(errorSounds, 1)
        XCTAssertTrue(turn.hasError, "the red dot as before")
        XCTAssertFalse(audio.cueOn)
        XCTAssertEqual(audio.events.last, "sound.error", "the session stays while the sound plays")
        await wait("deactivated after the sound") { deactivatedAfterTheSound() }
    }

    func testRefusedTTSRequestSoundsAtOnce() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "completed", tts: nil, content: "Done.")]
        backend.ttsTriggerError[101] = APIError.server(status: 500, body: nil)
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertTrue(backend.log.contains("tts 101"))
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(errorSounds, 1)
    }

    func testTTSFailureAfterSomeAudioSoundsOnceThatAudioHasPlayed() async throws {
        turn.timings.errorDot = 5
        try await playFirstChunk()
        failTTS()
        await wait("generation over") { !audio.fakeQueue.generatingTTS }
        XCTAssertEqual(errorSounds, 0, "not over the reply's voice")
        XCTAssertTrue(turn.hasError, "the red dot as before")
        XCTAssertEqual(turn.state, .playing)
        turn.queueFinished()
        XCTAssertEqual(errorSounds, 1)
        XCTAssertEqual(turn.state, .done)
        await wait("deactivated after the sound") { deactivatedAfterTheSound() }
    }

    func testTTSFailureAfterTheQueueRanOutSoundsAtOnce() async throws {
        let controller = turn!
        audio.fakeQueue.onFinished = { [weak controller] in controller?.queueFinished() }
        try await playFirstChunk()
        audio.fakeQueue.waitingForChunks = true
        turn.queueDrained()
        failTTS()
        await wait("sounded") { errorSounds == 1 }
        XCTAssertEqual(turn.state, .done)
        XCTAssertFalse(audio.cueOn)
    }

    func testTTSFailureSeenTwiceSoundsOnce() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing", tts: "processing")]
        await recordAndStop()
        await wait("attached") { backend.streams[101] != nil }
        // A REST check (the app came back to the foreground) is still waiting
        // for its answer when the stream reports the failure.
        backend.ttsStatuses[101] = try ttsStatus("failed")
        backend.ttsStatusDelay = 0.1
        backend.ttsStatusCalls = 0
        turn.appDidBecomeActive()
        await wait("a REST check in flight") { backend.ttsStatusCalls > 0 }
        failTTS()
        await wait("idle") { turn.state == .idle }
        await wait("the REST check answered: failed") { backend.ttsStatusAnswers > 0 }
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(errorSounds, 1)
    }

    func testCancellingDropsAPendingErrorSound() async throws {
        try await playFirstChunk()
        failTTS()
        await wait("generation over") { !audio.fakeQueue.generatingTTS }
        turn.cancelProcessing()
        turn.queueFinished()
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(errorSounds, 0)
    }

    func testLeavingVoiceDropsAPendingErrorSound() async throws {
        try await playFirstChunk()
        failTTS()
        await wait("generation over") { !audio.fakeQueue.generatingTTS }
        turn.tearDown()
        turn.queueFinished()
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(errorSounds, 0)
    }

    func testANewTurnDropsTheLastTurnsPendingErrorSound() async throws {
        try await playFirstChunk()
        failTTS()
        await wait("generation over") { !audio.fakeQueue.generatingTTS }
        // Record again while the failed reply is still playing.
        backend.startResult = .success(StreamingInitResponse(sessionId: "sid-2", draftId: 8, sseURL: nil))
        backend.statuses = [try status("completed", llm: 102)]
        backend.llmStatuses[102] = [try llm(102, "processing", tts: "processing", streaming: true)]
        turn.continueConversation()
        await wait("recording") { turn.state == .recording }
        turn.stop()
        await wait("attached 102") { backend.streams[102] != nil }
        backend.push(102, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/j0.mp3","duration":2}"#)
        backend.push(102, "all_complete", #"{"continuation_node_id":null}"#)
        await wait("not generating") { turn.state == .playing && !audio.fakeQueue.generatingTTS }
        turn.queueFinished()
        XCTAssertEqual(turn.state, .done)
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(errorSounds, 0, "the new reply played whole")
        XCTAssertEqual(audio.events.last, "deactivate")
    }

    // Every voice turn that ends in a failure sounds (coordinator, 2026-10-13,
    // under Peter's Q1 "yes"), except a blocked AI usage and a cancelled reply.

    func testTranscriptionTakingTooLongSounds() async throws {
        turn.timings.statusGiveUp = 0.15
        backend.statuses = [try status("finalizing")]
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertEqual(notices.toasts, ["Transcription is taking too long. Your recording is saved; try again in a moment."])
        XCTAssertEqual(errorSounds, 1)
        await wait("deactivated after the sound") { deactivatedAfterTheSound() }
    }

    // A.249: Loore has the recording, but its text is not there a minute later.
    func testATextThatIsLateIsSaidOnce() async throws {
        turn.timings.textLate = 0.1
        backend.statuses = [try status("finalizing")]
        await recordAndStop()
        await wait("said") { !notices.toasts.isEmpty }
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(turn.state, .transcribing)
        XCTAssertEqual(notices.toasts, ["The text of your recording is taking longer than usual. What you said is saved, and Loore keeps trying. You don't have to wait here."])
        XCTAssertEqual(audio.events.filter { $0 == "sound.59" }.count, 1, "the chime, once")
        XCTAssertEqual(errorSounds, 0, "nothing failed")
        XCTAssertEqual(notices.notified, [.textLate])
        XCTAssertEqual("\(LocalNotice.textLate.title). \(LocalNotice.textLate.body)", RecordingLimits.textLateMessage)
        XCTAssertEqual(notices.dismissed, [])
        XCTAssertFalse(notices.withdrawn.contains(.textLate))

        backend.statuses = [try status("completed", llm: 101)]
        await wait("the text is there") { turn.state != .transcribing }
        XCTAssertEqual(notices.dismissed, [1], "it goes with the wait")
        XCTAssertEqual(notices.withdrawn.last, .textLate)
    }

    // The server could not finish it and offers it as an unfinished one (A.249).
    func testARecordingTheServerGaveBackSounds() async throws {
        backend.statuses = [try status("finalizing"), try status("recording")]
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertEqual(notices.toasts, ["Loore couldn't finish your recording. What you said is kept: open Voice to continue or discard it."])
        XCTAssertEqual(errorSounds, 1)
    }

    func testReplyThatCannotStartWithAMessageSounds() async throws {
        backend.statuses = [try status("completed")]
        backend.legacyError = APIError.server(status: 400, body: ServerErrorBody(error: "The reply template is broken."))
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertEqual(notices.toasts, ["The reply template is broken."])
        XCTAssertEqual(errorSounds, 1)
    }

    func testReplyThatCannotStartSounds() async throws {
        backend.statuses = [try status("completed")]
        backend.legacyError = APIError.server(status: 500, body: nil)
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertEqual(errorSounds, 1)
    }

    func testReplyTextFailureAfterSomeAudioSoundsOnceThatAudioHasPlayed() async throws {
        try await playFirstChunk()
        backend.llmStatuses[101] = [try llm(101, "failed", error: "The provider failed.")]
        await wait("toasted") { notices.toasts == ["The provider failed."] }
        await wait("generation over") { !audio.fakeQueue.generatingTTS }
        XCTAssertEqual(errorSounds, 0, "not over the reply's voice")
        XCTAssertEqual(turn.state, .playing, "what came still plays")
        turn.queueFinished()
        XCTAssertEqual(errorSounds, 1)
    }

    func testGivingUpAfterSomeAudioSoundsOnceThatAudioHasPlayed() async throws {
        turn.timings.llmGiveUp = 0.3
        try await playFirstChunk()
        await wait("gave up") { notices.toasts == ["The reply is taking too long. It will be in the thread once it's ready."] }
        XCTAssertEqual(errorSounds, 0, "not over the reply's voice")
        XCTAssertEqual(turn.state, .playing)
        turn.queueFinished()
        XCTAssertEqual(errorSounds, 1)
    }

    func testAudioAndTextFailingForOneReplySoundOnce() async throws {
        try await playFirstChunk()
        failTTS()
        await wait("generation over") { !audio.fakeQueue.generatingTTS }
        // The reply's text then fails too (it was still being written).
        backend.llmStatuses[101] = [try llm(101, "failed", error: "The provider failed.")]
        await wait("toasted") { notices.toasts == ["The provider failed."] }
        XCTAssertEqual(turn.state, .playing, "the second failure does not end the turn under the audio")
        turn.queueFinished()
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(errorSounds, 1)
    }

    func testCancelledReplyStaysSilent() async throws {
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "cancelled")]
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(errorSounds, 0)
    }

    // MARK: Recording controls

    func testInterruptionPausesAlertsAndNotifies() async throws {
        turn.start()
        await wait("recording") { turn.state == .recording }
        turn.systemInterruptionBegan()
        XCTAssertTrue(turn.isPaused)
        XCTAssertTrue(turn.isInterrupted)
        XCTAssertEqual(recorder.calls.last, "interrupt")
        XCTAssertEqual(notices.notified, [.recordingPaused])
        XCTAssertTrue(audio.events.contains("sound.interruption"))
        XCTAssertTrue(notices.toasts.last?.hasPrefix("Recording paused") == true)
        turn.resumeRecording()
        XCTAssertFalse(turn.isPaused)
        XCTAssertFalse(turn.isInterrupted)
        XCTAssertTrue(audio.events.contains("reactivate"))
    }

    // M15: a microphone that cannot restart after a route change is reported, not silent.
    func testFailedMicrophoneRestartIsReportedAsAnInterruption() async throws {
        turn.start()
        await wait("recording") { turn.state == .recording }
        recorder.onSourceFailed?()
        XCTAssertTrue(turn.isInterrupted)
        XCTAssertTrue(turn.isPaused, "the screen shows Resume, not Recording")
        XCTAssertEqual(recorder.calls.last, "interrupt")
        XCTAssertTrue(audio.events.contains("sound.interruption"))
        XCTAssertEqual(notices.notified, [.recordingPaused])
        XCTAssertTrue(notices.toasts.last?.hasPrefix("Recording paused — the microphone stopped") == true)
        turn.resumeRecording()
        XCTAssertFalse(turn.isInterrupted)
        XCTAssertEqual(recorder.calls.last, "resume")
    }

    // #423: the headphones' mic went away; the phone's mic must not take over unnoticed.
    func testLostHeadsetMicPausesWithTheMicrophoneOnAndWaitsForResume() async throws {
        turn.start()
        await wait("recording") { turn.state == .recording }
        turn.headsetMicLost()
        XCTAssertTrue(turn.isInterrupted)
        XCTAssertTrue(turn.isPaused)
        XCTAssertEqual(recorder.calls.last, "pause", "samples dropped, microphone kept for a lock-screen Resume")
        XCTAssertFalse(recorder.calls.contains("interrupt"))
        XCTAssertTrue(audio.events.contains("sound.interruption"))
        XCTAssertEqual(notices.notified, [.recordingPaused])
        XCTAssertTrue(notices.toasts.last?.hasPrefix("Recording paused — the headphones’ microphone disconnected") == true)
        turn.headsetMicLost()
        XCTAssertEqual(audio.events.filter { $0 == "sound.interruption" }.count, 1, "one alert per episode")
        turn.resumeRecording()
        XCTAssertFalse(turn.isInterrupted)
        XCTAssertFalse(turn.isPaused)
        XCTAssertEqual(recorder.calls.last, "resume")
    }

    // A call during a lost-headset hold stops capture, without a second alert.
    func testCallDuringALostHeadsetHoldStopsCapture() async throws {
        turn.start()
        await wait("recording") { turn.state == .recording }
        XCTAssertTrue(turn.headsetMicLost())
        XCTAssertFalse(turn.headsetMicLost(), "already held")
        turn.systemInterruptionBegan()
        XCTAssertEqual(recorder.calls.suffix(2), ["pause", "interrupt"])
        XCTAssertEqual(audio.events.filter { $0 == "sound.interruption" }.count, 1)
        turn.systemInterruptionBegan()
        XCTAssertEqual(recorder.calls.filter { $0 == "interrupt" }.count, 1)
        turn.resumeRecording()
        XCTAssertFalse(turn.isInterrupted)
        XCTAssertEqual(recorder.calls.last, "resume")
    }

    // The 2026-10-07 walk with the crash fixed: the headphones go off (hold, mic
    // on), the phone's mic then cannot be restarted (reported after the retries),
    // and Resume pressed on the lock screen starts it again. One alert.
    func testMicrophoneFailureDuringAHeadsetHoldWaitsForResume() async throws {
        turn.start()
        await wait("recording") { turn.state == .recording }
        XCTAssertTrue(turn.headsetMicLost())
        recorder.onSourceFailed?()
        XCTAssertEqual(recorder.calls.suffix(2), ["pause", "interrupt"])
        XCTAssertEqual(audio.events.filter { $0 == "sound.interruption" }.count, 1)
        XCTAssertEqual(notices.notified, [.recordingPaused])
        XCTAssertTrue(turn.isInterrupted)
        turn.resumeRecording()
        XCTAssertFalse(turn.isInterrupted)
        XCTAssertFalse(turn.isPaused)
        XCTAssertTrue(audio.events.contains("reactivate"))
        XCTAssertEqual(recorder.calls.last, "resume")
    }

    func testLostHeadsetMicOutsideRecordingDoesNothing() async throws {
        turn.headsetMicLost()
        XCTAssertFalse(turn.isInterrupted)
        backend.statuses = [try status("finalizing")]
        await recordAndStop()
        turn.headsetMicLost()
        XCTAssertFalse(turn.isInterrupted, "Stop switches the session to playback: not a lost mic")
        XCTAssertFalse(audio.events.contains("sound.interruption"))
        await wait("transcribing") { turn.state == .transcribing }
        turn.cancelProcessing()
    }

    // #397: a resume pressed on the lock screen that fails is not only a toast
    // (nobody sees it there): a notification says so, and goes once it works.
    func testFailedResumeNotifiesAndAWorkingOneWithdrawsIt() async throws {
        turn.start()
        await wait("recording") { turn.state == .recording }
        turn.pauseRecording()
        recorder.resumeError = NSError(domain: NSOSStatusErrorDomain, code: 561_145_187)
        turn.resumeRecording()
        XCTAssertTrue(turn.isPaused, "still paused: the microphone did not restart")
        XCTAssertEqual(notices.notified, [.resumeFailed])
        XCTAssertTrue(notices.toasts.last?.hasPrefix("The microphone could not restart") == true)
        recorder.resumeError = nil
        turn.resumeRecording()
        XCTAssertFalse(turn.isPaused)
        XCTAssertTrue(notices.withdrawn.contains(.resumeFailed))
    }

    func testLeavingVoiceEndsTheLockScreenActivity() async throws {
        turn.start()
        await wait("recording") { turn.state == .recording }
        turn.tearDown()
        XCTAssertTrue(audio.events.contains("conversation.ended"))
    }

    func testLongRecordingWarningAt59Minutes() async throws {
        turn.timings.longRecording = 2
        turn.start()
        await wait("recording") { turn.state == .recording }
        await wait("warned") { notices.notified.contains(.longRecording) }
        XCTAssertTrue(audio.events.contains("sound.59"))
        XCTAssertEqual(audio.events.filter { $0 == "sound.59" }.count, 1)
        // Nothing ends at an hour: the words name the two-hour transcription
        // limit (Peter, 2026-11-21), not a stop.
        XCTAssertTrue(notices.toasts.contains(RecordingLimits.longRecordingWarning), "\(notices.toasts)")
        XCTAssertTrue(RecordingLimits.longRecordingWarning.contains("up to two hours"))
        XCTAssertFalse(RecordingLimits.longRecordingWarning.contains("stopping soon"))
        XCTAssertEqual(LocalNotice.longRecording.body, RecordingLimits.longRecordingAdvice)
    }

    func testResumingAnInterruptedDraftContinuesItsNumbering() async throws {
        let draft = try decode(InterruptedDraft.self,
            #"{"id":3,"session_id":"old","parent_id":9,"label":"Voice","content":"","chunk_count":4,"has_stored_chunks":true,"streaming_mime_type":"audio/mp4"}"#)
        turn.resumeInterrupted(draft)
        await wait("recording") { turn.state == .recording }
        // #388: the recorder starts holding its chunks, then the claim releases them.
        XCTAssertEqual(recorder.calls, ["start old holding from 4", "release from 4"])
        XCTAssertFalse(backend.log.contains { $0.hasPrefix("init") })
        XCTAssertEqual(turn.threadParentId, 9)
        XCTAssertEqual(backend.claimed, ["old"])
    }

    // #388: the claim names where the continuation starts (a chunk stored
    // since the listing, or a hole left by a failed upload).
    func testResumingContinuesFromTheIndexTheClaimNames() async throws {
        backend.claimResult = .success(StreamingClaimResponse(nextChunkIndex: 6))
        let draft = try decode(InterruptedDraft.self,
            #"{"id":3,"session_id":"old","parent_id":9,"label":"Voice","content":"","chunk_count":4,"has_stored_chunks":true,"streaming_mime_type":"audio/mp4"}"#)
        turn.resumeInterrupted(draft)
        await wait("recording") { turn.state == .recording }
        XCTAssertEqual(recorder.calls, ["start old holding from 4", "release from 6"])
    }

    // #388: a continue whose microphone cannot start never claims the session,
    // so the device that has it keeps it.
    func testAMicrophoneThatCannotStartNeverClaims() async throws {
        recorder.startError = NSError(domain: "mic", code: 1)
        let draft = try decode(InterruptedDraft.self,
            #"{"id":3,"session_id":"old","chunk_count":4,"streaming_mime_type":"audio/mp4"}"#)
        turn.resumeInterrupted(draft)
        await wait("back to idle") { turn.state == .idle }
        XCTAssertEqual(backend.claimed, [])
    }

    // #388: another device is still recording it: the held chunks are dropped.
    func testARefusedClaimSendsNothing() async throws {
        let body = ServerErrorBody(error: "This recording is still in progress in another tab or on another device.",
                                   code: "session_live")
        backend.claimResult = .failure(APIError.server(status: 409, body: body))
        let draft = try decode(InterruptedDraft.self,
            #"{"id":3,"session_id":"old","chunk_count":4,"streaming_mime_type":"audio/mp4"}"#)
        turn.resumeInterrupted(draft)
        await wait("back to idle") { turn.state == .idle }
        XCTAssertEqual(recorder.calls, ["start old holding from 4", "cancel"])
        XCTAssertEqual(notices.toasts, ["This recording is still in progress in another tab or on another device."])
    }

    // A.247: a recording another device still holds (paused, or without a
    // connection) is taken over when the person continues it here.
    func testContinuingARecordingThatAnotherDeviceHoldsTakesItOver() async throws {
        let ordinary = try decode(InterruptedDraft.self,
            #"{"id":3,"session_id":"old","chunk_count":4,"streaming_mime_type":"audio/mp4"}"#)
        turn.resumeInterrupted(ordinary)
        await wait("recording") { turn.state == .recording }
        XCTAssertEqual(backend.takenOver, [])
        turn.tearDown()

        backend.claimResult = .success(StreamingClaimResponse(nextChunkIndex: 20_000))
        let held = try decode(InterruptedDraft.self,
            #"{"id":4,"session_id":"held","chunk_count":7,"streaming_mime_type":"audio/mp4","live_elsewhere":true}"#)
        turn.resumeInterrupted(held)
        await wait("recording") { turn.state == .recording }
        XCTAssertEqual(backend.takenOver, ["held"])
        XCTAssertEqual(recorder.calls.last, "release from 20000")
    }

    // #388, A.247: another device goes on with the recording, or it was ended
    // there, while this phone records. It stops at once, what was said is kept
    // with the rest, nothing is finalized, and the server's words stay until
    // dismissed, with the sound and a notification: the phone may be in a pocket.
    func testARecordingThatIsOverStopsInTheServersWords() async throws {
        recorder.leaveResult = .over(sessionId: "sid-1")
        turn.start()
        await wait("recording") { turn.state == .recording }

        recorder.onOver?(RecordingDevice.takenOverMessage)

        XCTAssertEqual(turn.state, .idle)
        XCTAssertEqual(recorder.calls.filter { ["leave", "cancel", "stop"].contains($0) }, ["leave"])
        XCTAssertEqual(notices.lasting, [RecordingDevice.takenOverMessage])
        XCTAssertEqual(notices.notified, [.recordingStopped])
        XCTAssertEqual(notices.notifiedBodies, [RecordingDevice.takenOverMessage])
        await wait("let go") { recorder.left == ["sid-1"] }
        XCTAssertEqual(errorSounds, 1)
        XCTAssertEqual(notices.toasts, [])
        XCTAssertFalse(backend.log.contains { $0.hasPrefix("finalize") || $0 == "release" || $0 == "discard" })
    }

    // The same words are said once per recording: a second stop only sounds.
    func testWordsSaidBeforeAreNotSaidAgain() async throws {
        turn.start()
        await wait("recording") { turn.state == .recording }
        recorder.onOver?(nil)
        XCTAssertEqual(turn.state, .idle)
        XCTAssertEqual(notices.lasting, [])
        XCTAssertEqual(notices.notified, [])
        XCTAssertEqual(errorSounds, 1)
    }

    // Found at Stop, with the last piece's answer or the finalize's.
    func testARecordingFoundOverAtStopIsNotFinalized() async throws {
        recorder.outcome = .init(produced: 2, stored: 2, failed: [], fatalMessage: nil, over: RecordingDevice.endedMessage)
        await recordAndStop()
        await wait("ended") { turn.state == .idle }
        XCTAssertEqual(finalized, [])
        XCTAssertEqual(notices.lasting, [RecordingDevice.endedMessage])
        XCTAssertEqual(notices.notified, [.recordingStopped])
        XCTAssertEqual(recorder.left, ["sid-1"])
        XCTAssertEqual(recorder.forgotten, [])
    }

    func testAFinalizeRefusedBecauseTheRecordingIsOverSaysSo() async throws {
        let discarded = "This recording was ended in another tab or on another device."
        let cases: [(ServerErrorBody, String)] = [
            (ServerErrorBody(error: "x", code: RecordingDevice.takenOverCode), RecordingDevice.takenOverMessage),
            (ServerErrorBody(error: discarded, code: RecordingDevice.endedCode), discarded),
        ]
        for (n, (body, words)) in cases.enumerated() {
            backend.finalizeError = APIError.server(status: 409, body: body)
            await recordAndStop()
            await wait("ended") { turn.state == .idle && notices.lasting.count == n + 1 }
            XCTAssertEqual(notices.lasting.last, words)
            XCTAssertEqual(notices.toasts, [], "not as a failure")
            XCTAssertEqual(recorder.left.count, n + 1)
        }
    }

    // Its queue went away (discarded on this phone, or signed out): nothing is
    // finalized, and nothing discarded.
    func testARecordingWhoseQueueIsGoneEndsQuietly() async throws {
        recorder.outcome = .init(produced: 0, stored: 0, failed: [], fatalMessage: nil, gone: true)
        await recordAndStop()
        await wait("ended") { turn.state == .idle }
        XCTAssertFalse(backend.log.contains { $0.hasPrefix("finalize") || $0 == "discard" })
        XCTAssertEqual(notices.toasts + notices.lasting, [])
    }

    // "Continue recording" and Stop before anything was said: the recording had
    // audio, so it is finalized, not discarded.
    func testAContinuedRecordingWithNothingNewIsFinalized() async throws {
        backend.claimResult = .success(StreamingClaimResponse(nextChunkIndex: 10_000))
        backend.statuses = [try status("finalizing")]
        recorder.outcome = .init(produced: 0, stored: 0, failed: [], fatalMessage: nil, totalForFinalize: 10_000, continued: true)
        turn.resumeInterrupted(try decode(InterruptedDraft.self,
            #"{"id":3,"session_id":"old","chunk_count":4,"streaming_mime_type":"audio/mp4"}"#))
        await wait("recording") { turn.state == .recording }
        turn.stop()
        await wait("finalized") { finalized.count == 1 }
        XCTAssertTrue(finalized[0].hasPrefix("finalize total=10000 "))
        XCTAssertFalse(backend.log.contains("discard"))
    }

    func testWebMDraftCannotBeResumedNatively() throws {
        let draft = try decode(InterruptedDraft.self,
            #"{"id":3,"session_id":"old","chunk_count":4,"streaming_mime_type":"audio/webm"}"#)
        turn.resumeInterrupted(draft)
        XCTAssertEqual(turn.state, .idle)
        XCTAssertEqual(notices.toasts.count, 1)
    }

    // MARK: Glean (#435, #475)

    private func gleanSession(parentId: Int? = nil, glean: Bool = true, gleanEnabled: Bool = true) {
        var route = VoiceRouteParameters(parentId: parentId, resumeLLMId: nil, glean: glean)
        route.applyOnce(to: turn, gleanEnabled: gleanEnabled)
        turn.timings.gleanPoll = 0.01
    }

    func testGleanCardSessionMarksTheNewThread() async throws {
        gleanSession()
        try await runToDone()
        XCTAssertTrue(backend.log.contains("finalize total=2 parent=nil model=gpt-6-luna entry=glean"),
                      "\(backend.log)")
    }

    func testAContinuedThreadIsNotMarkedAgain() async throws {
        gleanSession(parentId: 7)
        try await runToDone()
        XCTAssertTrue(backend.log.contains("finalize total=2 parent=7 model=gpt-6-luna"), "\(backend.log)")
    }

    func testTheLegacyPathMarksTheNewThreadToo() async throws {
        gleanSession()
        backend.statuses = [try status("completed")]
        backend.legacyResult = try decode(VoiceSessionResponse.self, #"{"llm_node_id": 101, "user_node_id": 100}"#)
        backend.llmStatuses[101] = [try llm(101, "processing")]
        await recordAndStop()
        await wait("legacy") { backend.log.contains { $0.hasPrefix("legacy") } }
        XCTAssertTrue(backend.log.contains("legacy entry=glean"), "\(backend.log)")
    }

    func testReflectSessionHasNoGleanButtonAndNoMark() async throws {
        gleanSession(glean: false)
        try await runToDone()
        XCTAssertFalse(turn.showsGleanButton)
        XCTAssertNil(turn.lockScreenGlean)
        XCTAssertFalse(backend.log.contains { $0.contains("entry=") })
    }

    func testAUserWithoutGleanGetsNone() async throws {
        gleanSession(gleanEnabled: false)
        try await runToDone()
        XCTAssertFalse(turn.showsGleanButton)
        XCTAssertFalse(backend.log.contains { $0.contains("entry=") })
    }

    // Glean's switch on the iPhone's Account screen (Peter, 2026-12-04): a Glean
    // conversation follows it without a new conversation or a restart.

    func testGleanTurnedOffTakesTheButtonAwayAtOnceAndOnBringsItBack() async {
        var gleans = true
        turn.userGleans = { gleans }
        gleanSession(parentId: 7)
        XCTAssertTrue(turn.showsGleanButton)
        XCTAssertEqual(turn.lockScreenGlean, .ready)

        gleans = false
        let refreshes = audio.nowPlayingRefreshes
        turn.gleanSettingChanged()
        XCTAssertEqual(audio.nowPlayingRefreshes, refreshes + 1, "the lock screen is told at once")
        XCTAssertFalse(turn.showsGleanButton)
        XCTAssertFalse(turn.canGlean)
        XCTAssertNil(turn.lockScreenGlean, "no Glean button on the lock screen")
        let started = await turn.glean()
        XCTAssertFalse(started, "a stale lock-screen tap gleans nothing")
        XCTAssertFalse(backend.log.contains { $0.hasPrefix("glean") })

        gleans = true
        turn.gleanSettingChanged()
        XCTAssertTrue(turn.canGlean)
        XCTAssertEqual(turn.lockScreenGlean, .ready)
    }

    func testAReflectConversationIgnoresTheSwitch() {
        gleanSession(parentId: 7, glean: false)
        let refreshes = audio.nowPlayingRefreshes
        turn.gleanSettingChanged()
        XCTAssertEqual(audio.nowPlayingRefreshes, refreshes, "nothing Glean on its lock screen to change")
        XCTAssertFalse(turn.showsGleanButton)
    }

    func testAGleanAlreadyRunningKeepsItsGleaningWhenGleanIsTurnedOff() async throws {
        var gleans = true
        turn.userGleans = { gleans }
        gleanSession(parentId: 7)
        backend.llmStatuses[900] = [try llm(900, "processing", tts: nil)]
        let started = await turn.glean()
        XCTAssertTrue(started)
        gleans = false
        XCTAssertTrue(turn.isGleaning)
        XCTAssertTrue(turn.showsGleanButton, "its \"Gleaning\" stays until the gleaning is in")
        XCTAssertFalse(turn.canGlean)
    }

    func testWithGleanTurnedOffANewThreadIsNotMarked() async throws {
        turn.userGleans = { false }
        gleanSession()
        try await runToDone()
        XCTAssertFalse(turn.showsGleanButton)
        XCTAssertFalse(backend.log.contains { $0.contains("entry=") }, "\(backend.log)")
    }

    func testGleanShowsAfterTheFirstRecordingAndWaitsForTheReply() async throws {
        gleanSession()
        XCTAssertFalse(turn.showsGleanButton, "no Glean before the first recording")
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "processing")]
        await recordAndStop()
        await wait("entry saved") { turn.showsGleanButton }
        XCTAssertFalse(turn.canGlean, "disabled while the reply is still coming")
        XCTAssertEqual(turn.lockScreenGlean, .waiting)
        backend.llmStatuses[101] = [try llm(101, "completed", content: "Short.")]
        await wait("reply in") { turn.gleanAnchor == 101 }
        await wait("attached") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/g0.mp3","duration":2}"#)
        await wait("playing") { turn.phase == .playback }
        XCTAssertTrue(turn.canGlean, "pressable while the reply plays: it stops it")
        XCTAssertEqual(turn.lockScreenGlean, .ready)
    }

    func testAFailedReplyStopsGleanWaiting() async throws {
        gleanSession()
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "failed", error: "Provider error")]
        await recordAndStop()
        await wait("idle") { turn.state == .idle }
        XCTAssertEqual(turn.gleanAnchor, 101, "the server starts it from the failed reply's parent")
        XCTAssertTrue(turn.canGlean)
        XCTAssertEqual(turn.lockScreenGlean, .ready)
    }

    func testCancellingTheReplyStartsGleanUnderTheUsersMessage() async throws {
        gleanSession()
        backend.statuses = [try status("completed", llm: 101, user: 100)]
        backend.llmStatuses[101] = [try llm(101, "processing")]
        await recordAndStop()
        await wait("entry saved") { turn.showsGleanButton }
        XCTAssertFalse(turn.canGlean, "disabled while the reply is still coming")
        turn.cancelProcessing()
        XCTAssertEqual(turn.gleanAnchor, 100, "the reply will not be used: Glean reads the message")
        XCTAssertTrue(turn.canGlean)
    }

    func testAContinuedGleanThreadOffersGleanAtOnce() {
        gleanSession(parentId: 7)
        XCTAssertTrue(turn.showsGleanButton)
        XCTAssertTrue(turn.canGlean)
        XCTAssertEqual(turn.gleanAnchor, 7)
    }

    func testGleanStopsTheReplyAndOpensTheGleaningWithoutReadingItAloud() async throws {
        gleanSession()
        backend.statuses = [try status("completed", llm: 101)]
        backend.llmStatuses[101] = [try llm(101, "completed", content: "Short.")]
        await recordAndStop()
        await wait("attached") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/g0.mp3","duration":2}"#)
        await wait("playing") { turn.state == .playing }
        var opened: [Int] = []
        turn.onGleaningReady = { opened.append($0) }
        backend.llmStatuses[900] = [try llm(900, "processing", tts: nil), try llm(900, "completed", tts: nil, content: "Picks.")]

        let started = await turn.glean()
        XCTAssertTrue(started)
        XCTAssertTrue(backend.log.contains("glean 101"), "the glean starts under the last finished reply")
        XCTAssertTrue(audio.fakeQueue.urls.isEmpty, "the voice reply stops with its queue")
        XCTAssertEqual(turn.phase, .ready)
        XCTAssertTrue(turn.isGleaning)
        XCTAssertFalse(turn.canGlean)
        turn.start()
        XCTAssertEqual(turn.state, .idle, "no recording while the glean runs")

        await wait("opened") { opened == [900] }
        XCTAssertFalse(turn.isGleaning)
        XCTAssertFalse(backend.log.contains("tts 900"), "a gleaning is never read aloud")
        XCTAssertFalse(backend.streamRequests.contains { $0.0 == 900 })
        XCTAssertEqual(turn.threadParentId, 900, "the conversation continues under the gleaning")
        XCTAssertEqual(turn.gleanAnchor, 900)
        XCTAssertTrue(turn.gleaningDone)
    }

    func testAFailedGleaningStillOpensAndTheConversationMovesToIt() async throws {
        gleanSession(parentId: 7)
        var opened: [Int] = []
        turn.onGleaningReady = { opened.append($0) }
        backend.llmStatuses[900] = [try llm(900, "failed", tts: nil, error: "Provider error")]
        _ = await turn.glean()
        await wait("opened") { opened == [900] }
        XCTAssertEqual(turn.threadParentId, 900, "whichever way the gleaning opens, the conversation is there")
        XCTAssertEqual(turn.gleanAnchor, 900, "Glean again starts under it")
        XCTAssertFalse(turn.gleaningDone, "the lock screen does not call a failed one ready")
    }

    // #717: the thread has gleaned all of today's tweets. The server refuses the
    // Glean before any model call; the Voice screen says so, as the other
    // refusals, and stays: no gleaning opens, the conversation stays put.
    func testAGleanWithNothingOfTheDayLeftIsSaidAndTheScreenStays() async throws {
        gleanSession(parentId: 7)
        var opened: [Int] = []
        turn.onGleaningReady = { opened.append($0) }
        let text = SpokenRefusal.gleanedThrough.text
        backend.llmStatuses[900] = [try llm(900, "failed", tts: nil, error: text,
                                            errorCode: "glean_day_done")]
        _ = await turn.glean()
        await wait("said") { audio.events.contains("speak: \(text)") }
        XCTAssertTrue(opened.isEmpty, "no gleaning to open")
        XCTAssertEqual(notices.toasts, [text])
        XCTAssertFalse(turn.isGleaning)
        XCTAssertEqual(turn.gleanAnchor, 7, "Glean stays under the same message")
        XCTAssertTrue(turn.canGlean)
        XCTAssertFalse(turn.gleaningDone)
        XCTAssertFalse(audio.events.contains("sound.error"), "a refusal, not a failure")
    }

    // Glean's sources (NEWS_GLEAN_V1): the Voice screen gleans the user's chosen
    // source, as the web's Voice page; without one it is the tweets' route.
    func testAGleanReadsTheUsersChosenSource() async throws {
        gleanSession(parentId: 7)
        turn.gleanSource = { "world_risks" }
        backend.llmStatuses[900] = [try llm(900, "completed", tts: nil, content: "Picks.")]
        _ = await turn.glean()
        XCTAssertTrue(backend.log.contains("glean 7 world_risks"), "\(backend.log)")
    }

    func testWithoutASourceTheGleanIsTheTweets() async throws {
        gleanSession(parentId: 7)
        backend.llmStatuses[900] = [try llm(900, "completed", tts: nil, content: "Picks.")]
        _ = await turn.glean()
        XCTAssertTrue(backend.log.contains("glean 7"), "\(backend.log)")
    }

    // A news or World risks glean with nothing (more) to read: refused before any
    // model call. Shown and the Voice screen stays, as on the web; not said aloud
    // (the web says nothing either).
    func testANewsGleanWithNothingNewIsShownAndTheScreenStays() async throws {
        for code in ["news_glean_empty", "news_glean_done", "world_risks_empty", "world_risks_done"] {
            gleanSession(parentId: 7)
            turn.gleanSource = { "news" }
            var opened: [Int] = []
            turn.onGleaningReady = { opened.append($0) }
            let text = "You've gleaned through all of today's news. New articles come in every 30 minutes."
            backend.llmStatuses[900] = [try llm(900, "failed", tts: nil, error: text, errorCode: code)]
            _ = await turn.glean()
            await wait("shown") { !notices.toasts.isEmpty }
            XCTAssertEqual(notices.toasts, [text], code)
            XCTAssertTrue(opened.isEmpty, "no gleaning to open (\(code))")
            XCTAssertFalse(turn.isGleaning)
            XCTAssertEqual(turn.gleanAnchor, 7, "Glean stays under the same message")
            XCTAssertTrue(turn.canGlean)
            XCTAssertFalse(audio.events.contains { $0.hasPrefix("speak: ") }, "nothing said aloud")
            XCTAssertFalse(audio.events.contains("sound.error"), "a refusal, not a failure")
            XCTAssertTrue(notices.notified.isEmpty, "the app is open: the toast is seen")
            notices.toasts = []
        }
    }

    // Review of #823: from the lock screen the toast is not seen, so the refusal
    // also comes as a notification with the server's sentence, as every other
    // lock-screen Glean that does not come through does.
    func testANewsGleanWithNothingNewFromTheLockScreenNotifies() async throws {
        turn.appIsActive = { false }
        gleanSession(parentId: 7)
        turn.gleanSource = { "news" }
        var opened: [Int] = []
        turn.onGleaningReady = { opened.append($0) }
        let text = "There are no news articles from the last day yet. The collector fetches the feeds every 30 minutes."
        backend.llmStatuses[900] = [try llm(900, "failed", tts: nil, error: text, errorCode: "news_glean_empty")]
        _ = await turn.glean()
        await wait("notified") { !notices.notified.isEmpty }
        XCTAssertEqual(notices.notified, [.gleanNothingNew])
        XCTAssertEqual(notices.notifiedBodies, [text])
        XCTAssertEqual(LocalNotice.gleanNothingNew.title, "Nothing new to glean")
        XCTAssertEqual(notices.toasts, [text], "the toast too, for when the app is opened")
        XCTAssertTrue(opened.isEmpty)
        XCTAssertFalse(turn.isGleaning)
        XCTAssertTrue(turn.canGlean)
        XCTAssertFalse(audio.events.contains { $0.hasPrefix("speak: ") })
    }

    func testANewsRefusalWithoutWordsSaysThereIsNothingNew() async throws {
        gleanSession(parentId: 7)
        turn.gleanSource = { "news" }
        backend.llmStatuses[900] = [try llm(900, "failed", tts: nil, errorCode: "news_glean_empty")]
        _ = await turn.glean()
        await wait("shown") { !notices.toasts.isEmpty }
        XCTAssertEqual(notices.toasts, [GleanSources.nothingNewText])
    }

    // Review of #493: a Glean from the lock screen, Loore opened much later. The
    // suspended time must not end the wait without asking the server again.
    func testALongSuspensionDoesNotEndTheGleanWait() async throws {
        var active = false
        turn.appIsActive = { active }
        gleanSession(parentId: 7)
        turn.timings.llmGiveUp = 0.2
        var opened: [Int] = []
        turn.onGleaningReady = { opened.append($0) }
        backend.llmStatuses[900] = [try llm(900, "processing", tts: nil)]
        _ = await turn.glean()
        XCTAssertTrue(turn.gleanAccepted)
        try await Task.sleep(nanoseconds: 500_000_000)  // locked, past the 30-minute limit
        XCTAssertTrue(opened.isEmpty, "the time away does not count")
        backend.llmStatuses[900] = [try llm(900, "completed", tts: nil, content: "Picks.")]
        active = true
        turn.appDidBecomeActive()
        await wait("opened") { opened == [900] }
        XCTAssertEqual(turn.threadParentId, 900)
        XCTAssertEqual(turn.gleanAnchor, 900)
        XCTAssertTrue(turn.gleaningDone)
    }

    func testAFailedFirstPollAfterWakingDoesNotEndTheGleanWait() async throws {
        var active = false
        turn.appIsActive = { active }
        gleanSession(parentId: 7)
        turn.timings.llmErrorGiveUp = 0.2
        var opened: [Int] = []
        turn.onGleaningReady = { opened.append($0) }
        backend.llmStatuses[900] = [try llm(900, "processing", tts: nil)]
        _ = await turn.glean()
        backend.llmStatusFailures[900] = 1_000_000  // no network while locked
        try await Task.sleep(nanoseconds: 500_000_000)  // past the no-answer limit
        XCTAssertTrue(opened.isEmpty)
        backend.llmStatusFailures[900] = 1  // the first poll after waking fails
        backend.llmStatuses[900] = [try llm(900, "completed", tts: nil, content: "Picks.")]
        active = true
        turn.appDidBecomeActive()
        await wait("opened") { opened == [900] }
        XCTAssertEqual(turn.threadParentId, 900)
        XCTAssertTrue(turn.gleaningDone)
    }

    func testTheGleanWaitStillEndsWhileTheAppIsActive() async throws {
        gleanSession(parentId: 7)
        turn.timings.llmGiveUp = 0.1
        var opened: [Int] = []
        turn.onGleaningReady = { opened.append($0) }
        backend.llmStatuses[900] = [try llm(900, "processing", tts: nil)]
        _ = await turn.glean()
        await wait("gave up") { opened == [900] }
        XCTAssertEqual(turn.threadParentId, 900, "the thread page keeps watching; the conversation is there")
        XCTAssertFalse(turn.gleaningDone)
        XCTAssertFalse(turn.isGleaning)
    }

    func testAGleanThatCannotStartSaysWhy() async throws {
        gleanSession(parentId: 7)
        backend.gleanResult = .failure(APIError.server(status: 403, body: ServerErrorBody(error: "Glean is off for your account.")))
        let started = await turn.glean()
        XCTAssertFalse(started)
        XCTAssertFalse(turn.isGleaning)
        XCTAssertTrue(turn.canGlean)
        XCTAssertEqual(notices.toasts, ["Glean is off for your account."])
    }

    func testANewVoiceScreenDropsTheGleanWait() async throws {
        gleanSession(parentId: 7)
        var opened: [Int] = []
        turn.onGleaningReady = { opened.append($0) }
        backend.llmStatuses[900] = [try llm(900, "processing", tts: nil)]
        _ = await turn.glean()
        XCTAssertTrue(turn.isGleaning)
        turn.tearDown()
        XCTAssertFalse(turn.isGleaning)
        XCTAssertFalse(turn.showsGleanButton)
        backend.llmStatuses[900] = [try llm(900, "completed", tts: nil, content: "Picks.")]
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertTrue(opened.isEmpty, "nothing opens after the Voice screen closed")
    }

    func testChapterTitlesMatchTheWeb() {
        XCTAssertEqual(ChapterTitle.from(content: "## Hello *world*"), "Hello world")
        XCTAssertNil(ChapterTitle.from(content: "  # "))
        let long = "The river carried the ice past the bridge and on toward the sea at dusk"
        XCTAssertEqual(ChapterTitle.from(content: long), "The river carried the ice past the bridge…")
        XCTAssertEqual(ChapterTitle.numeral(2), "III")
        XCTAssertEqual(ChapterTitle.numeral(9), "10")
    }
}

/// The voice Live Activity's phase for each turn state (#397).
final class VoiceLiveActivityStateTests: XCTestCase {
    private typealias Phase = VoiceActivityAttributes.ContentState.Phase

    private func phase(_ turn: VoiceTurnController.State, paused: Bool = false, interrupted: Bool = false,
                       awaiting: Bool = false) -> Phase {
        VoiceLiveActivity.state(turn: turn, isPaused: paused, isInterrupted: interrupted,
                                awaitingNextNode: awaiting, elapsed: 0).phase
    }

    func testRecordingPhases() {
        XCTAssertEqual(phase(.starting), .starting, "no clock or buttons before the microphone is on")
        XCTAssertEqual(phase(.recording), .recording)
        XCTAssertEqual(phase(.recording, paused: true), .paused)
        XCTAssertEqual(phase(.recording, paused: true, interrupted: true), .interrupted)
        XCTAssertEqual(phase(.stopping), .sending)
    }

    func testReplyPhasesOfferRecordOnlyOnceLooreSpeaks() {
        XCTAssertEqual(phase(.transcribing), .thinking)
        XCTAssertEqual(phase(.awaitingAudio), .thinking)
        XCTAssertEqual(phase(.draining, awaiting: true), .thinking, "between a chain's nodes: still thinking")
        XCTAssertEqual(phase(.draining), .replying)
        XCTAssertEqual(phase(.playing), .replying)
        XCTAssertEqual(phase(.done), .finished)
        XCTAssertEqual(phase(.idle), .ready)
    }

    // #475: the Glean button sits beside Record only; a glean in flight is its own phase.
    func testGleanOnTheLockScreen() {
        func state(_ turn: VoiceTurnController.State, glean: VoiceActivityAttributes.ContentState.GleanButton? = .ready,
                   gleaning: Bool = false, gleaned: Bool = false) -> VoiceActivityAttributes.ContentState {
            VoiceLiveActivity.state(turn: turn, isPaused: false, isInterrupted: false, awaitingNextNode: false,
                                    elapsed: 0, glean: glean, gleaning: gleaning, gleaned: gleaned)
        }
        XCTAssertEqual(state(.idle).glean, .ready)
        XCTAssertEqual(state(.playing).glean, .ready)
        XCTAssertEqual(state(.done).glean, .ready)
        XCTAssertEqual(state(.done, glean: .waiting).glean, .waiting)
        XCTAssertNil(state(.recording).glean, "not while recording")
        XCTAssertNil(state(.awaitingAudio).glean, "not while thinking")
        XCTAssertNil(state(.idle, glean: nil).glean, "a Reflect conversation has none")
        XCTAssertEqual(state(.idle, gleaning: true).phase, .gleaning)
        XCTAssertNil(state(.idle, gleaning: true).glean, "no buttons while the glean runs")
        XCTAssertFalse(state(.idle, gleaning: true).gleanAccepted, "the request is still on its way")
        let accepted = VoiceLiveActivity.state(turn: .idle, isPaused: false, isInterrupted: false,
                                               awaitingNextNode: false, elapsed: 0, glean: .ready, gleaning: true,
                                               gleanAccepted: true)
        XCTAssertEqual(accepted.phase, .gleaning)
        XCTAssertTrue(accepted.gleanAccepted, "says to open Loore when it's ready: a locked app cannot update it")
        XCTAssertTrue(state(.idle, gleaned: true).gleaned)
        XCTAssertFalse(state(.playing, gleaned: true).gleaned)
    }

    func testTheRecordingClockStartsWhereTheRecordingIs() {
        let now = Date(timeIntervalSince1970: 1_000)
        let state = VoiceLiveActivity.state(turn: .recording, isPaused: false, isInterrupted: false,
                                            awaitingNextNode: false, elapsed: 42.6, now: now)
        XCTAssertEqual(state.clockStart, now.addingTimeInterval(-42.6))
        let paused = VoiceLiveActivity.state(turn: .recording, isPaused: true, isInterrupted: false,
                                             awaitingNextNode: false, elapsed: 42.6, now: now)
        XCTAssertNil(paused.clockStart)
        XCTAssertEqual(paused.elapsed, 42)
    }
}
