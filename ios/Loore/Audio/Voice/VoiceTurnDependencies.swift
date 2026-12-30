import Foundation

// What a voice turn needs from the outside world, as protocols so the turn's
// state machine is unit-tested with fakes (design doc §12).

/// The network calls of a voice turn (map C §9).
@MainActor
protocol VoiceBackend: AnyObject {
    func startSession(parentId: Int?, aiUsage: String) async throws -> StreamingInitResponse
    /// `POST …/claim` before "Continue recording" (#388): this phone becomes the
    /// session's writer, and the device that recorded it before stops.
    /// `takeOver`: also while that device holds it (A.247), since the person
    /// pressed "Continue here".
    func claimSession(sessionId: String, takeOver: Bool) async throws -> StreamingClaimResponse
    func uploadURL(sessionId: String) -> URL
    /// `POST …/finalize`. A 400 "not in recording state" (a retried finalize
    /// whose first answer was lost) must be treated as success by the caller.
    /// `entry` "glean": the first recording of a fresh Glean-card session (#435).
    /// `gaveWay`: a live conversation ran along and was over before Stop.
    func finalize(sessionId: String, totalChunks: Int, parentId: Int?, model: String?, entry: String?,
                  gaveWay: Bool) async throws
    func sessionStatus(sessionId: String) async throws -> StreamingSessionStatus
    /// Legacy `POST /api/voice` when finalize created no reply node.
    func legacyVoice(content: String, model: String?, aiUsage: String?, parentId: Int?,
                     sessionId: String?, entry: String?) async throws -> VoiceSessionResponse
    func llmStatus(nodeId: Int) async throws -> LLMStatus
    /// `POST /api/read/from-node/<id>` with `{}`: a glean under the node, a live
    /// call on the server's default model (the Voice screen has no picker, as on
    /// the web; the default is what `suggested-model?purpose=read` names).
    /// `source` (NEWS_GLEAN_V1) "news" or "world_risks" posts to that source's
    /// route instead; nil or "people" is the tweets' route.
    func startGlean(nodeId: Int, source: String?) async throws -> GleanStartResponse
    /// `POST /api/nodes/<id>/tts`: `.ready(url)` for 200, `.started` for 202.
    func requestTTS(nodeId: Int) async throws -> TTSTriggerOutcome
    func ttsStatus(nodeId: Int) async throws -> TTSStatus
    /// `GET /api/sse/nodes/<id>/tts-stream[?last_chunk=N]`, reconnecting with the
    /// highest chunk seen.
    func ttsStream(nodeId: Int, lastChunk: Int?) -> AsyncThrowingStream<SSEMessage, Error>
    func discard(sessionId: String) async
    /// `POST …/release`: this phone no longer records the session, so the
    /// server offers it for recovery now (the web's pagehide beacon, #320).
    func release(sessionId: String) async
    /// `GET /api/tool-approvals?node=<id>`: the write tool calls waiting for the
    /// user's approval in that node's thread (Peter, 2026-11-12).
    func pendingApprovals(nodeId: Int) async throws -> [ToolApproval]
    /// `GET /api/voice/approval-announcement?node=<id>`: the spoken announcement
    /// to append after the reply's audio while its changes wait.
    func approvalAnnouncement(nodeId: Int) async throws -> ApprovalAnnouncement
    /// Server clock (`GET /api/voice/timing/clock`, seconds).
    func timingClock() async throws -> Double
    func postTiming(nodeId: Int, marks: [String: Double], offsetMs: Double, rttMs: Double) async
}

enum TTSTriggerOutcome: Equatable {
    case ready(url: String)
    case started
}

/// The recorder as the turn sees it (live: `VoiceRecorder`).
@MainActor
protocol VoiceRecording: AnyObject {
    /// Seconds recorded, including an offset for a resumed session.
    var elapsed: Double { get }
    /// Debug file source reached its end (acts as "stop and send").
    var onSourceEnded: (() -> Void)? { get set }
    /// An upload failed fatally (`init_parse_failed`): the session is dead.
    var onFatal: ((String) -> Void)? { get set }
    /// The server refused a chunk as past what one recording may hold
    /// (`ChunkUploader.onLimit`), with its words: no later chunk is sent; the
    /// chunks before are on the server, so the recording stops and is finalized.
    var onLimit: ((String) -> Void)? { get set }
    /// The server refuses this recording's audio (402, 429), so nothing more of
    /// it would reach Loore: the recording stops at once, and `stop()`'s outcome
    /// has the server's words (#755). The audio stays on the phone.
    var onRefused: (() -> Void)? { get set }
    /// The recording is not this phone's any more (A.247): another device goes
    /// on with it, or it was ended there. With the server's words, when they
    /// are still to be said: the recording stops, what is left of it is sent,
    /// and nothing is finalized.
    var onOver: ((String?) -> Void)? { get set }
    /// The microphone stopped and could not be restarted (after a route change):
    /// capture is held, as after an interruption.
    var onSourceFailed: (() -> Void)? { get set }
    func start(sessionId: String, uploadURL: URL, firstChunkIndex: Int, elapsedOffset: Double) throws
    /// As `start`, but the chunks stay on the phone until `releaseHeldChunks` (#388:
    /// a continued recording sends nothing before its claim answered).
    func startHoldingChunks(sessionId: String, uploadURL: URL, firstChunkIndex: Int,
                            elapsedOffset: Double) throws
    /// The claim answered: the held chunks and every later one go to the server,
    /// numbered from `firstChunkIndex` (the index the claim named).
    func releaseHeldChunks(firstChunkIndex: Int)
    /// User pause: flushes the current segment; capture keeps the session alive.
    func pause()
    func resume() throws
    /// System interruption: flush what was captured and hold.
    func interrupt()
    /// Stops capture, uploads everything, reports what the server stored.
    func stop() async -> ChunkUploader.Outcome
    /// Abandons the recording (uploads already stored stay on the server; the
    /// segment not yet cut is dropped).
    func cancel()
    /// Leaving mid-recording (#753): capture stops, the unfinished segment is
    /// queued with the others, nothing is finalized. Free for a new recording
    /// at once; the task says what became of the session. When its uploads
    /// have settled, and only if no recorder on this phone opened the session
    /// again meanwhile, its upload state is forgotten and `discard` (nothing
    /// worth keeping) or `release` (the server has every piece) is called.
    @discardableResult
    func leave(release: @escaping @MainActor (String) async -> Void,
               discard: @escaping @MainActor (String) async -> Void) -> Task<RecordingLeft, Never>
    /// The session is finished: forget its local upload state.
    func forget(sessionId: String)
    /// Nobody here finishes the session any more (its Stop failed, or it is
    /// not this phone's to finish): offered again once the server has all of it.
    func letGo(sessionId: String)

    // A live conversation (docs/LIVE-CALL.md) runs along with the recording.

    /// As `start`, on the live conversation's microphone.
    func startAlong(sessionId: String, uploadURL: URL, source: PCMSource) throws
    /// The recording as the live conversation knows it; nil: none runs along.
    var along: CallAlong? { get }
    /// A live conversation runs along, or ran: Stop may have been answered in it.
    var ranAlong: Bool { get }
    /// Stop was pressed, and the conversation hasn't said yet how it goes on.
    var isStoppedAlong: Bool { get }
    /// The live conversation ended, and the recording goes on as any other.
    func goOn()
    /// It ended in the thread: nothing is finalized.
    func over()
    /// Returns when what `over` still had to send is sent, or can't be now.
    func overIsSent() async
    func mute(_ on: Bool)
    /// What was recorded so far goes out now.
    func flush()
    /// The recording holds nothing, and the server could not be told.
    var onDiscard: ((String) -> Void)? { get set }
}

/// Without a live conversation, as in most of the turn's tests.
extension VoiceRecording {
    func startAlong(sessionId: String, uploadURL: URL, source: PCMSource) throws {
        try start(sessionId: sessionId, uploadURL: uploadURL, firstChunkIndex: 0, elapsedOffset: 0)
    }
    var along: CallAlong? { nil }
    var ranAlong: Bool { false }
    var isStoppedAlong: Bool { false }
    func goOn() {}
    func over() { cancel() }
    func overIsSent() async {}
    func mute(_ on: Bool) {}
    func flush() {}
    var onDiscard: ((String) -> Void)? { get { nil } set {} }
}

/// The live conversation of a recording, as the turn sees it (live:
/// `CallController`; docs/LIVE-CALL.md). The press on Record starts both. Whatever
/// happens to the conversation, the recording goes on.
@MainActor
protocol VoiceLive: AnyObject {
    /// It begins, goes on, or waits for Stop's answer.
    var isOn: Bool { get }
    var isMuted: Bool { get }
    /// A phone call or another app has the sound.
    var isHeld: Bool { get }
    /// The press on Record, for a recording under `nodeId`: takes the microphone, and
    /// asks the server. nil: there is no live conversation, and the recording is an
    /// ordinary one.
    func press(nodeId: Int?) -> PCMSource?
    /// It records now: the conversation listens. `entry`: "glean" for a new thread
    /// from the Glean card.
    func open(along: CallAlong, nodeId: Int?, entry: String?)
    /// Whether it takes this Stop (`onOver` says how it goes on). If not, Stop is the
    /// recording's.
    func stop() -> Bool
    /// Loore has only just begun to speak: Stop turns the microphone off, and this answer is
    /// said to its end. `onOver` follows then.
    var letsAnswerEnd: Bool { get }
    /// Loore has given an answer that was heard: after Stop its closing turn follows. The
    /// server decides it (`CallOutcome.closing`).
    var hasAnswered: Bool { get }
    /// Stop, pressed before the server has opened the recording: the microphone goes off,
    /// and what was said since the press on Record is kept for `open`.
    func stopEarly()
    func mute(_ on: Bool)
    /// "Continue" after a phone call.
    @discardableResult func goOn() -> Bool
    /// Nothing is live any more, and nothing records.
    func reset()
    /// The newest node of the thread has changed.
    var onNode: ((Int) -> Void)? { get set }
    var onOver: ((CallOutcome) -> Void)? { get set }
    /// Something said is only in an interrupted recording: it can be offered.
    var onLeft: (() -> Void)? { get set }
    /// The conversation is over, and the recording's microphone brings nothing.
    var onMicrophoneFailed: (() -> Void)? { get set }
    /// What the lock screen shows has changed.
    var onChange: (() -> Void)? { get set }
}

/// What became of a recording left mid-way (`VoiceRecording.leave()`, #753).
enum RecordingLeft: Equatable {
    /// Nothing was recording, or a continued recording still waited for its
    /// claim (nothing of it was sent, #388).
    case nothing
    /// No earlier piece and less than `VoiceRecorder.shortestKeptRecording` of
    /// audio (a Record tapped by accident): the session is discarded, as
    /// before #753.
    case empty(sessionId: String)
    /// The server has every chunk: the session is released, so it is offered
    /// for recovery at once instead of after the server's live window.
    case stored(sessionId: String)
    /// Chunks are still on the phone (offline, refused): they stay queued, and
    /// the session is released once they are sent.
    case pending(sessionId: String)
    /// Another device goes on with it, or it was ended there (A.247): what is
    /// left of it is sent, and nothing else is done to it.
    case over(sessionId: String)
    /// A recorder on this phone opened the session again before the uploads
    /// settled (Continue recording): nothing more is done to it.
    case reopened(sessionId: String)
}

/// The queue player as the turn sees it (live: `ChunkQueuePlayer`).
@MainActor
protocol VoiceQueue: AnyObject {
    var hasAudio: Bool { get }
    var entryCount: Int { get }
    /// The user wants audio to play (false after a pause).
    var isPlaying: Bool { get }
    /// The queue ran out and waits for more chunks.
    var waitingForChunks: Bool { get }
    var generatingTTS: Bool { get set }
    func loadFirst(url: String, duration: Double?, chapterTitle: String?, onPlaying: @escaping () -> Void)
    @discardableResult func append(url: String, duration: Double?, chapterTitle: String?) -> Bool
    func renameChapter(atChunk index: Int, to title: String)
    func stop()
    func close()
}

/// Audio session, cue and chimes as the turn sees them (live: `AudioCenter`).
@MainActor
protocol VoiceAudio: AnyObject {
    var queue: VoiceQueue { get }
    func activateForRecording() throws
    func activateForReply()
    func reactivate() throws
    func switchToPlayback()
    func deactivate()
    func startCue()
    func stopCue()
    func playErrorSound()
    /// Says a refused turn's sentence aloud on an active session (#651, #648): its
    /// clip in the replies' voice, else the device's own speech. Returns when it
    /// is said.
    func speak(_ refusal: SpokenRefusal) async
    /// Says a sentence by the device's own speech, when the server can't be reached.
    func say(_ sentence: String) async
    /// Stops that sentence at once (a new recording starts); `speak` and `say` return.
    func stopSpeaking()
    func playInterruptionAlert()
    func playLongRecordingWarning()
    /// Something the lock screen shows changed.
    func refreshNowPlaying()
    /// The conversation is over (the Voice screen closed): its Live Activity goes.
    func voiceConversationEnded()
    /// The approval announcement of reply `nodeId` joined the end of the queue:
    /// it leaves the queue once none of that reply's changes waits.
    func announcementQueued(nodeId: Int, url: String)
}

/// User-facing side effects: toasts and local notifications.
@MainActor
protocol VoiceNotices: AnyObject {
    @discardableResult func toast(_ text: String, duration: TimeInterval) -> Int
    /// A message that stays until the person dismisses it (`ToastCenter.showLasting`, #736).
    func lastingToast(_ text: String)
    func dismissToast(_ id: Int)
    /// `body`: the notification's text, else the notice's own.
    func notify(_ notice: LocalNotice, body: String?)
    func withdraw(_ notice: LocalNotice)
    func spendCapped()
}

extension VoiceNotices {
    func notify(_ notice: LocalNotice) { notify(notice, body: nil) }
}

enum LocalNotice: String {
    case recordingPaused = "org.loore.voice.recording-paused"
    case longRecording = "org.loore.voice.long-recording"
    /// The server took no more of the recording, which stopped (#736; the
    /// server's words go in the body, as on the screen).
    case recordingStopped = "org.loore.voice.recording-stopped"
    case resumeFailed = "org.loore.voice.resume-failed"
    /// A lock-screen Record that could not start (the reason goes in the body).
    case recordFailed = "org.loore.voice.record-failed"
    /// A lock-screen Glean that could not start (#475; the reason goes in the body).
    case gleanFailed = "org.loore.voice.glean-failed"
    /// A lock-screen Glean of News or World risks (NEWS_GLEAN_V1) refused because
    /// the source has nothing (more) to read; the server's sentence is the body.
    case gleanNothingNew = "org.loore.voice.glean-nothing-new"
    /// Two hours of one recording are turned into text: from here on it is
    /// kept as audio (A.249).
    case textEnded = "org.loore.voice.text-ended"
    /// The text of a finished recording is late (`RecordingLimits.textLateMessage`).
    case textLate = "org.loore.voice.text-late"
    /// The server ended the sign-in while a recording ran or was being sent
    /// (A.249; `AudioCenter.sayRecordingKept`).
    case signedOut = "org.loore.voice.signed-out"

    var title: String {
        switch self {
        case .recordingPaused: return "Recording paused — tap to resume"
        case .longRecording: return RecordingLimits.longRecordingTitle
        case .recordingStopped: return "Your recording has stopped"
        case .resumeFailed: return "The recording could not resume"
        case .recordFailed: return "Loore could not start recording"
        case .gleanFailed: return "Loore could not start the glean"
        case .gleanNothingNew: return "Nothing new to glean"
        case .textEnded: return RecordingLimits.tooLongTitle
        case .textLate: return RecordingLimits.textLateTitle
        case .signedOut: return "You’ve been signed out"
        }
    }

    var body: String {
        switch self {
        case .recordingPaused:
            return "The microphone stopped (a call, or another app or device took it). Everything up to the interruption is saved."
        case .longRecording:
            return RecordingLimits.longRecordingAdvice
        case .recordingStopped:
            return ChunkUploader.longestRecordingMessage
        case .resumeFailed:
            return "The microphone did not restart. Open Loore and press Resume; everything up to the pause is saved."
        case .recordFailed, .gleanFailed:
            return "Open Loore and try again."
        case .gleanNothingNew:
            return GleanSources.nothingNewText
        case .textEnded:
            return RecordingLimits.tooLongAdvice
        case .textLate:
            return RecordingLimits.textLateAdvice
        case .signedOut:
            return AudioCenter.keptAfterSignOut
        }
    }
}

// MARK: Live backend

/// `VoiceBackend` over the app's `APIClient` and `SSEClient`.
@MainActor
final class LiveVoiceBackend: VoiceBackend, UnopenedBackend {
    private let api: () -> APIClient
    private let sse: () -> SSEClient

    init(api: @escaping () -> APIClient, sse: @escaping () -> SSEClient) {
        self.api = api
        self.sse = sse
    }

    func startSession(parentId: Int?, aiUsage: String) async throws -> StreamingInitResponse {
        var body: [String: JSONValue] = [
            "privacy_level": .string("private"),
            "ai_usage": .string(aiUsage),
            "label": .string("Voice"),
            "device_key": .string(RecordingDevice.key),
        ]
        body["parent_id"] = parentId.map { .int($0) } ?? .null
        return try await api().post(APIPath.streamingInit, json: .object(body))
    }

    func claimSession(sessionId: String, takeOver: Bool) async throws -> StreamingClaimResponse {
        // A release of it still on its way would let the recording go again.
        await ChunkUploader.shared.released(sessionId)
        return try await api().send(.streamingClaim(sessionId, takeOver: takeOver))
    }

    func uploadURL(sessionId: String) -> URL {
        api().environment.url(path: APIPath.streamingChunk(sessionId))
    }

    func finalize(sessionId: String, totalChunks: Int, parentId: Int?, model: String?, entry: String?,
                  gaveWay: Bool) async throws {
        var body: [String: JSONValue] = ["total_chunks": .int(totalChunks), "label": .string("Voice"),
                                         "device_key": .string(RecordingDevice.key)]
        if let parentId { body["parent_id"] = .int(parentId) }
        if let model { body["model"] = .string(model) }
        if let entry { body["entry"] = .string(entry) }
        if gaveWay { body["gave_way"] = true }
        var request = APIRequest.json(.post, APIPath.streamingFinalize(sessionId), .object(body))
        request.timeout = 120
        _ = try await api().data(for: request)
    }

    func sessionStatus(sessionId: String) async throws -> StreamingSessionStatus {
        try await api().get(APIPath.streamingStatus(sessionId), poll: true)
    }

    func legacyVoice(content: String, model: String?, aiUsage: String?, parentId: Int?,
                     sessionId: String?, entry: String?) async throws -> VoiceSessionResponse {
        var body: [String: JSONValue] = ["content": .string(content)]
        if let model { body["model"] = .string(model) }
        if let aiUsage { body["ai_usage"] = .string(aiUsage) }
        if let parentId { body["parent_id"] = .int(parentId) }
        if let sessionId { body["session_id"] = .string(sessionId) }
        if let entry { body["entry"] = .string(entry) }
        return try await api().post(APIPath.voice, json: .object(body))
    }

    func llmStatus(nodeId: Int) async throws -> LLMStatus {
        try await api().get(APIPath.llmStatus(nodeId), poll: true)
    }

    func startGlean(nodeId: Int, source: String?) async throws -> GleanStartResponse {
        try await api().post(GleanSources.path(source, nodeId: nodeId), json: GleanRequest.body(model: nil))
    }

    func requestTTS(nodeId: Int) async throws -> TTSTriggerOutcome {
        let (data, http) = try await api().data(for: .json(.post, APIPath.nodeTTS(nodeId), nil))
        let answer = try api().decode(TTSRequestResponse.self, from: data)
        if http.statusCode == 200, let url = answer.ttsURL { return .ready(url: url) }
        return .started
    }

    func ttsStatus(nodeId: Int) async throws -> TTSStatus {
        try await api().get(APIPath.nodeTTSStatus(nodeId), poll: true)
    }

    func ttsStream(nodeId: Int, lastChunk: Int?) -> AsyncThrowingStream<SSEMessage, Error> {
        let tracker = LastChunkTracker()
        let initial = lastChunk.map { [URLQueryItem(name: "last_chunk", value: String($0))] } ?? []
        let stream = sse().subscribe(path: APIPath.sseNodeTTS(nodeId), query: initial,
                                     resumeQuery: { tracker.resumeQuery() })
        // Track chunk indices so a dropped connection resumes after the last one.
        return AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    for try await message in stream {
                        if case .event(let e) = message { tracker.observe(e) }
                        continuation.yield(message)
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    func discard(sessionId: String) async {
        _ = try? await api().data(for: .streamingDiscard(sessionId))
    }

    func release(sessionId: String) async {
        _ = try? await api().data(for: .streamingRelease(sessionId))
    }

    func pendingApprovals(nodeId: Int) async throws -> [ToolApproval] {
        let list: ToolApprovalList = try await api().get(APIPath.toolApprovals, query: [
            URLQueryItem(name: "node", value: String(nodeId)),
        ])
        return list.pending
    }

    func approvalAnnouncement(nodeId: Int) async throws -> ApprovalAnnouncement {
        try await api().get(APIPath.voiceApprovalAnnouncement, query: [
            URLQueryItem(name: "node", value: String(nodeId)),
        ])
    }

    func timingClock() async throws -> Double {
        struct Clock: Decodable { var t: Double }
        let clock: Clock = try await api().get(APIPath.voiceTimingClock, poll: true)
        return clock.t
    }

    func postTiming(nodeId: Int, marks: [String: Double], offsetMs: Double, rttMs: Double) async {
        let body: JSONValue = .object([
            "node_id": .int(nodeId),
            "marks": .object(marks.mapValues { .double($0) }),
            "offset_ms": .double(offsetMs),
            "rtt_ms": .double(rttMs),
        ])
        _ = try? await api().data(for: .json(.post, APIPath.voiceTiming, body))
    }
}

private extension JSONValue {
    static func double(_ value: Double) -> JSONValue { .number(value) }
}

/// Requests about a recording, each with this phone's key (#388).
extension APIRequest {
    /// `POST …/release` for a recording this phone left mid-way (#753): a
    /// session another device continued meanwhile is that device's, and the
    /// server releases nothing (#388, as the web).
    @MainActor
    static func streamingRelease(_ sessionId: String) -> APIRequest {
        var request = APIRequest.json(.post, APIPath.streamingRelease(sessionId),
                                      .object(["device_key": .string(RecordingDevice.key)]))
        request.timeout = AudioCenter.releaseTimeout
        return request
    }

    /// `POST …/claim`: this phone goes on with the recording. `takeOver`: also
    /// while another device holds it (A.247).
    static func streamingClaim(_ sessionId: String, takeOver: Bool) -> APIRequest {
        var body: [String: JSONValue] = ["device_key": .string(RecordingDevice.key)]
        if takeOver { body["take_over"] = .bool(true) }
        return .json(.post, APIPath.streamingClaim(sessionId), .object(body))
    }

    /// `DELETE …/discard`. Refused (409) while another device records the
    /// recording or holds it. What this phone still sends of it is not kept.
    static func streamingDiscard(_ sessionId: String) -> APIRequest {
        APIRequest(.delete, APIPath.streamingDiscard(sessionId),
                   query: [URLQueryItem(name: "device_key", value: RecordingDevice.key)])
    }

    /// `POST …/alive` (A.247): this phone still holds the recording although no
    /// audio of it comes.
    static func streamingAlive(_ sessionId: String, _ sign: SignsOfLife.Sign) -> APIRequest {
        var body: [String: JSONValue] = ["device_key": .string(RecordingDevice.key)]
        switch sign {
        case .alive: break
        case .resumed: body["resumed"] = .bool(true)
        case .asleep: body["asleep"] = .bool(true)
        }
        var request = APIRequest.json(.post, APIPath.streamingAlive(sessionId), .object(body))
        request.timeout = APIClient.pollTimeout
        return request
    }
}
