import AVFoundation
import XCTest
@testable import Loore

/// A recording that is a live conversation, too (docs/LIVE-CALL.md): what the turn
/// does with Record, Stop and all the ways the conversation can end. The conversation
/// is pretended (`CallControllerTests` have the real one).
@MainActor
final class VoiceLiveTests: XCTestCase {
    private final class Microphone: PCMSource, EarlySound {
        func takeKept() -> [AVAudioPCMBuffer] { [AVAudioPCMBuffer()] }
        var onBuffer: ((AVAudioPCMBuffer) -> Void)?
        var onEnd: (() -> Void)?
        func start() throws {}
        func pause() {}
        func resume() throws {}
        func stop() {}
    }

    private final class Live: VoiceLive {
        var isOn = false
        var isMuted = false
        var isHeld = false
        var isOffered = true
        var log: [String] = []
        var onNode: ((Int) -> Void)?
        var onOver: ((CallOutcome) -> Void)?
        var onLeft: (() -> Void)?
        var onMicrophoneFailed: (() -> Void)?
        var onChange: (() -> Void)?

        private(set) weak var microphone: Microphone?

        func press(nodeId: Int?) -> PCMSource? {
            log.append("press \(nodeId ?? 0)")
            isOn = isOffered
            guard isOffered else { return nil }
            let microphone = Microphone()
            self.microphone = microphone
            return microphone
        }
        func open(along: CallAlong, nodeId: Int?, entry: String?) {
            log.append("open \(along.sessionId) \(nodeId ?? 0)" + (entry.map { " \($0)" } ?? ""))
        }
        func stop() -> Bool { log.append("stop"); return isOn }
        var letsAnswerEnd = false
        var hasAnswered = false
        func stopEarly() { log.append("stopEarly") }
        func mute(_ on: Bool) { log.append("mute \(on)"); isMuted = on }
        func goOn() -> Bool { log.append("goOn"); isHeld = false; return true }
        func reset() { log.append("reset"); isOn = false }

        /// As `CallController.over`: muted and held are told before they are forgotten.
        func over(_ how: CallPicture.Over, parentId: Int? = nil, node: Int? = nil) {
            isOn = false
            onOver?(CallOutcome(how: how, parentId: parentId, node: node))
            (isHeld, isMuted) = (false, false)
        }

        /// Stop's answer is Loore's closing turn.
        func closes(_ replyId: Int, entryId: Int? = nil, after parentId: Int? = nil, aloud: Bool = true,
                    why: CallEndReason = .stopped) {
            isOn = false
            if let entryId { onNode?(entryId) }
            onOver?(CallOutcome(how: .answered(replyId: replyId, entryId: entryId, closing: .init(aloud: aloud, why: why)),
                                parentId: parentId, node: entryId ?? parentId, hasAnswered: true))
        }
    }

    private final class Kept: KeepsUnopened {
        var log: [String] = []
        var isLongEnough = true
        var account: Int? = 5
        var accounts: [Int?] = []
        func keep(_ sound: [AVAudioPCMBuffer], of press: RecordPress) -> Bool {
            accounts.append(press.account)
            if isLongEnough { log.append("\(sound.count) under \(press.parentId ?? 0) \(press.aiUsage)") }
            return isLongEnough
        }
    }

    private let kept = Kept()
    private var backend: FakeVoiceBackend!
    private var recorder: FakeRecorder!
    private var audio: FakeAudio!
    private var notices: FakeNotices!
    private var live: Live!
    private var turn: VoiceTurnController!

    override func setUp() async throws {
        backend = FakeVoiceBackend()
        recorder = FakeRecorder()
        audio = FakeAudio()
        recorder.audio = audio
        notices = FakeNotices()
        live = Live()
        turn = VoiceTurnController(backend: backend, recorder: recorder, audio: audio, notices: notices, parentId: 50)
        turn.live = live
        turn.unopened = kept
        turn.timings = .init(statusPoll: 0.01, statusGiveUp: 5, llmPoll: 0.01, llmGiveUp: 5, reconcile: 0.05,
                             triggerWatchdog: 0.2, catchUpGrace: 0.05, errorDot: 0.05, tick: 0.01,
                             longRecording: 59 * 60, errorSound: 0.05)
    }

    private func wait(_ what: String, _ condition: () -> Bool) async {
        let deadline = Date().addingTimeInterval(2)
        while !condition() && Date() < deadline { try? await Task.sleep(nanoseconds: 5_000_000) }
        XCTAssertTrue(condition(), "timed out waiting: \(what)")
    }

    private func record() async {
        turn.start()
        await wait("recording") { turn.state == .recording }
    }

    private func answered(_ id: Int) throws {
        backend.llmStatuses[id] = [try decode(LLMStatus.self, #"""
            {"node_id":\#(id),"status":"completed","tts_streaming":false,"warnings":[],"tts_task_status":"pending","content":"Yes."}
            """#)]
    }

    private var finalized: [String] { backend.log.filter { $0.hasPrefix("finalize") } }

    // MARK: Record

    func testRecordStartsBothOnOneMicrophone() async {
        turn.start()
        XCTAssertEqual(live.log, ["press 50"], "with the press, not after the server's answer")
        await wait("recording") { turn.state == .recording }
        XCTAssertEqual(live.log, ["press 50", "open sid-1 50"])
        XCTAssertEqual(recorder.calls, ["start sid-1 along"])
        XCTAssertFalse(audio.events.contains("activate.record"), "the conversation's session is the recording's")
    }

    func testWithoutALiveConversationTheRecordingIsTheUsualOne() async throws {
        live.isOffered = false
        backend.statuses = [try decode(StreamingSessionStatus.self, #"""
            {"session_id":"sid-1","streaming_status":"completed","content":"hello","chunks":[],"llm_node_id":101}
            """#)]
        try answered(101)
        await record()
        XCTAssertEqual(recorder.calls, ["start sid-1 from 0"])
        XCTAssertTrue(audio.events.contains("activate.record"))
        XCTAssertFalse(live.log.contains { $0.hasPrefix("open") })
        turn.stop()
        await wait("the reply") { backend.streams[101] != nil }
        XCTAssertEqual(finalized, ["finalize total=2 parent=50 model=nil"])
    }

    func testAStartTheServerRefusesEndsBoth() async {
        backend.startResult = .failure(APIError.server(status: 500, body: nil))
        turn.start()
        await wait("failed") { turn.state != .starting }
        XCTAssertEqual(live.log, ["press 50", "reset"])
        XCTAssertFalse(live.isOn)
        await wait("what it had kept is let go of") { live.microphone == nil }
    }

    /// What is said while the server opens the recording is heard, so Stop counts, too.
    func testStopBeforeTheRecordingIsOpenIsRemembered() async throws {
        try answered(101)
        backend.startDelay = 0.3
        turn.start()
        turn.stop()
        turn.stop()
        XCTAssertEqual(live.log, ["press 50", "stopEarly"])
        XCTAssertEqual(turn.state, .starting)
        XCTAssertTrue(turn.isStopping, "the button says that it was pressed")
        await wait("stopped") { turn.state == .stopping }
        XCTAssertEqual(live.log, ["press 50", "stopEarly", "open sid-1 50", "stop"])
        live.over(.answered(replyId: 101, entryId: 100), node: 101)
        XCTAssertEqual(turn.state, .awaitingAudio)
    }

    /// Voice is left, with or without Stop, before the server has opened the recording.
    func testLeavingBeforeTheRecordingIsOpenKeepsWhatWasSaid() async throws {
        backend.startDelay = 0.2
        turn.start()
        turn.stop()
        turn.tearDown()
        XCTAssertEqual(kept.log, ["1 under 50 none"])
        XCTAssertFalse(live.isOn)
        await wait("the session that comes too late is given back") { backend.log.contains("discard") }
        XCTAssertFalse(recorder.calls.contains { $0.hasPrefix("start") })

        // Open already: it is left as ever.
        backend.startDelay = 0
        turn = VoiceTurnController(backend: backend, recorder: recorder, audio: audio, notices: notices, parentId: 50)
        turn.live = live
        turn.unopened = kept
        await record()
        turn.tearDown()
        XCTAssertEqual(kept.log.count, 1)
    }

    /// The server can't be reached, and the person is still there: kept, and said.
    func testAStartThatFailsKeepsWhatWasSaid() async {
        func fails(_ error: APIError) async {
            backend.startResult = .failure(error)
            turn.start()
            await wait("failed") { turn.state == .idle }
        }
        func tooMany(_ code: String?) -> APIError {
            var body = ServerErrorBody(extra: [:])
            body.code = code
            return .server(status: 429, body: body)
        }
        await fails(.transport(code: NSURLErrorNotConnectedToInternet, description: "offline"))
        await fails(.server(status: 502, body: nil))
        await fails(tooMany(nil))
        XCTAssertEqual(kept.log, Array(repeating: "1 under 50 none", count: 3))
        XCTAssertEqual(notices.toasts, Array(repeating: VoiceTurnController.startKeptMessage, count: 3))
        await wait("said aloud") {
            audio.events.filter { $0 == "speak: Loore can't be reached. What you said is kept." }.count == 3
        }
        XCTAssertFalse(live.isOn)

        // Refused, or too short: as ever.
        await fails(tooMany("too_many_recordings"))
        kept.isLongEnough = false
        await fails(.server(status: 502, body: nil))
        XCTAssertEqual(kept.log.count, 3)
        XCTAssertEqual(notices.toasts.count, 5)
        XCTAssertFalse(notices.toasts[3...].contains(VoiceTurnController.startKeptMessage))
    }

    /// The server ends the sign-in with its answer to the start: kept under the account that
    /// pressed Record, whether the sign-out closes Voice before the answer is handled or after.
    func testTheSignInEndsAtTheStart() async {
        backend.startResult = .failure(APIError.unauthorized())
        turn.start()
        await wait("failed") { turn.state == .idle }
        XCTAssertEqual(notices.toasts, [UnopenedRecordings.signedOutMessage])
        XCTAssertFalse(audio.events.contains { $0.hasPrefix("speak") })
        turn.tearDown()
        XCTAssertEqual(kept.accounts, [5], "once")

        backend.startDelay = 0.1
        turn.start()
        turn.tearDown()
        kept.account = nil
        XCTAssertEqual(kept.accounts, [5, 5])
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(kept.accounts, [5, 5])
        XCTAssertEqual(kept.log, ["1 under 50 none", "1 under 0 none"], "Voice opened again: a new thread")
    }

    func testMuteBeforeTheRecordingIsOpen() async {
        backend.startDelay = 0.2
        turn.start()
        turn.pauseRecording()
        XCTAssertEqual(live.log, ["press 50", "mute true"])
        await wait("recording") { turn.state == .recording }
        XCTAssertEqual(recorder.calls, ["start sid-1 along", "mute true"], "it stays muted")
        turn.resumeRecording()
        XCTAssertEqual(live.log.last, "mute false")
        XCTAssertEqual(recorder.calls.last, "mute false")
    }

    func testStopAndTheRecordingNeverOpens() async {
        backend.startDelay = 0.1
        backend.startResult = .failure(APIError.server(status: 500, body: nil))
        turn.start()
        turn.stop()
        await wait("failed") { turn.state != .starting }
        XCTAssertFalse(turn.isStopping)
        XCTAssertEqual(live.log, ["press 50", "stopEarly", "reset"])
        XCTAssertFalse(live.isOn)
        live.isOn = false
        turn.stop()
        XCTAssertFalse(turn.isStopping)
    }

    // MARK: Stop

    func testStopIsAnsweredWithTheUsualSpokenReply() async throws {
        try answered(101)
        await record()
        turn.stop()
        XCTAssertTrue(turn.isStopping)
        XCTAssertTrue(audio.cueOn, "no silence between the microphone and the reply")
        XCTAssertEqual(live.log.last, "stop")
        XCTAssertFalse(recorder.calls.contains("stop"), "the conversation says how it goes on")

        live.over(.answered(replyId: 101, entryId: 100), node: 101)
        XCTAssertEqual(turn.state, .awaitingAudio)
        XCTAssertEqual(recorder.calls.last, "over")
        XCTAssertTrue(audio.events.contains("category.playback"))
        await wait("the reply's sound") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4}"#)
        await wait("playing") { turn.state == .playing }
        XCTAssertEqual(finalized, [])
        XCTAssertEqual(turn.lastReplyNodeId, 101)

        // The next recording is live again, under this reply.
        backend.push(101, "all_complete", #"{"continuation_node_id":null}"#)
        await wait("generated") { !audio.fakeQueue.generatingTTS }
        turn.queueFinished()
        turn.start()
        await wait("recording") { turn.state == .recording }
        XCTAssertTrue(live.log.contains("press 101"))
    }

    /// Stop, as the answer that was waited for begins: the turn goes on until it was heard.
    func testStopAsLooreBegins() async throws {
        try answered(101)
        await record()
        live.letsAnswerEnd = true
        turn.stop()
        XCTAssertEqual(live.log.last, "stop")
        XCTAssertEqual(turn.state, .recording)
        XCTAssertFalse(turn.isStopping)
        XCTAssertFalse(audio.cueOn, "Loore speaks")
        // Said to its end, and nothing is left to answer.
        live.over(.finished(.stopped, message: nil, code: nil), node: 101)
        XCTAssertEqual(turn.state, .idle)
        XCTAssertEqual(recorder.calls.last, "over")
        XCTAssertEqual(turn.threadParentId, 101)

        // Pressed once more: as any Stop.
        await record()
        turn.stop()
        live.letsAnswerEnd = false
        turn.stop()
        XCTAssertTrue(turn.isStopping)
        XCTAssertEqual(live.log.suffix(2), ["stop", "stop"])
    }

    /// What was said last has no words here: the recording is transcribed.
    func testStopWhoseWordsAreOnlyInTheRecording() async throws {
        backend.statuses = [try decode(StreamingSessionStatus.self, #"""
            {"session_id":"sid-1","streaming_status":"completed","content":"the rest","chunks":[],"llm_node_id":101}
            """#)]
        try answered(101)
        await record()
        turn.stop()
        live.over(.recording(.finalize), parentId: 60)
        await wait("the reply") { backend.streams[101] != nil }
        XCTAssertTrue(recorder.calls.contains("goOn"))
        XCTAssertEqual(finalized, ["finalize total=2 parent=60 model=nil"], "under the last answer")
        XCTAssertEqual(audio.events.filter { $0 == "cue.start" }.count, 1)
    }

    func testAnswersThatAreRefusedAreSaid() async {
        await record()
        turn.stop()
        live.over(.refused(message: "You have used up this month's AI usage.", code: "monthly_spend_limit_reached",
                           entryId: 100), node: 100)
        XCTAssertEqual(notices.toasts, ["You have used up this month's AI usage."])
        XCTAssertEqual(notices.capped, 1)
        XCTAssertTrue(turn.hasRecordedMessage, "the entry is saved")
        XCTAssertEqual(turn.threadParentId, 100)
        await wait("said") { audio.events.contains("speak: \(SpokenRefusal.usageLimit.text)") }
        XCTAssertEqual(finalized, [])
        XCTAssertEqual(recorder.calls.last, "over")
    }

    /// Stop was answered, and the answer never came here: its recording says so.
    func testARecordingThatEndedWithItsConversationNamesItsReply() async throws {
        backend.finalizeError = APIError.server(status: 400, body: nil)
        backend.statuses = [try decode(StreamingSessionStatus.self, #"""
            {"session_id":"sid-1","streaming_status":"completed","content":"","chunks":[],"llm_node_id":101,"user_node_id":100}
            """#)]
        try answered(101)
        await record()
        turn.stop()
        live.over(.recording(.finalize), parentId: 60)
        await wait("the reply") { backend.streams[101] != nil }
        XCTAssertEqual(notices.toasts, [])
    }

    /// Stop's answer is lost, and the last piece of sound comes after it: the server refuses
    /// it, because Stop has ended the recording there. Every word is in the thread.
    func testStopsAnswerAndTheLastPieceAreBothLost() async throws {
        recorder.outcome = .init(produced: 2, stored: 1, failed: [1], fatalMessage: nil, isEnded: true)
        backend.statuses = [try decode(StreamingSessionStatus.self, #"""
            {"session_id":"sid-1","streaming_status":"completed","content":"","chunks":[],"llm_node_id":101,"user_node_id":100}
            """#)]
        try answered(101)
        await record()
        turn.stop()
        live.over(.recording(.finalize), parentId: 60)
        await wait("the reply") { backend.streams[101] != nil }
        XCTAssertEqual(notices.toasts, [], "nothing is missing")
        XCTAssertFalse(audio.events.contains("sound.error"))
        XCTAssertEqual(finalized, [], "it is over there")
        XCTAssertEqual(recorder.forgotten, ["sid-1"], "the piece doesn't wait on the phone any more")
    }

    /// The same refusal, but something else ended the recording: another device finished it
    /// (it has its text, and a reply), or nobody did. The server doesn't have the piece.
    func testAPieceRefusedAfterAnotherEndIsMissing() async throws {
        for left in [#""content":"What I said before.","llm_node_id":101,"user_node_id":100"#, #""content":"""#] {
            try await setUp()
            recorder.outcome = .init(produced: 2, stored: 1, failed: [1], fatalMessage: nil, isEnded: true)
            backend.statuses = [try decode(StreamingSessionStatus.self, """
                {"session_id":"sid-1","streaming_status":"completed","chunks":[],\(left)}
                """)]
            await record()
            turn.stop()
            live.over(.recording(.finalize), parentId: 60)
            await wait("said") { audio.events.contains("sound.error") }
            XCTAssertEqual(recorder.forgotten, [], "the piece stays on the phone")
            XCTAssertNil(backend.streams[101])
            XCTAssertEqual(finalized, [])
        }
    }

    /// The recording has no row there any more. The server still knows where it went, or it
    /// doesn't: then the phone says what it says after any recording that is gone.
    func testARecordingThatIsGoneAfterStop() async throws {
        let gone = ChunkUploader.sessionNotFoundMessage
        for named in [true, false] {
            try await setUp()
            recorder.outcome = .init(produced: 2, stored: 1, failed: [], fatalMessage: gone)
            backend.statusError = APIError.server(status: 404, body: ServerErrorBody(
                extra: named ? ["llm_node_id": .number(101), "user_node_id": .number(100)] : [:]))
            try answered(101)
            await record()
            turn.stop()
            live.over(.recording(.finalize), parentId: 60)
            if named {
                await wait("the reply") { backend.streams[101] != nil }
                XCTAssertEqual(notices.toasts, [])
                XCTAssertEqual(recorder.forgotten, ["sid-1"])
            } else {
                await wait("said") { audio.events.contains("sound.error") }
                XCTAssertNil(backend.streams[101])
            }
        }
    }

    func testAnEntryThatNobodyAnswers() async throws {
        backend.statuses = [try decode(StreamingSessionStatus.self, #"""
            {"session_id":"sid-1","streaming_status":"completed","content":"","chunks":[],"user_node_id":100}
            """#)]
        await record()
        turn.stop()
        live.over(.recording(.finalize), parentId: 60)
        await wait("said") { !notices.toasts.isEmpty }
        XCTAssertEqual(notices.toasts, [VoiceTurnController.savedWithoutReplyMessage])
        XCTAssertTrue(turn.hasRecordedMessage)
    }

    // MARK: The recording goes on alone

    func testItGoesOnAsAUsualRecordingUnderTheLastAnswer() async throws {
        backend.statuses = [try decode(StreamingSessionStatus.self, #"""
            {"session_id":"sid-1","streaming_status":"completed","content":"more","chunks":[],"llm_node_id":101}
            """#)]
        try answered(101)
        await record()
        live.onNode?(60)
        live.over(.recording(.lost), parentId: 60)
        XCTAssertEqual(turn.state, .recording)
        XCTAssertEqual(recorder.calls.last, "goOn")
        XCTAssertEqual(notices.toasts, [], "nobody is alarmed: nothing is lost")
        turn.stop()
        await wait("the reply") { backend.streams[101] != nil }
        XCTAssertEqual(finalized, ["finalize total=2 parent=60 model=nil gaveWay"])
    }

    /// It has no live conversation any more, and the screen says that Loore answers after Stop.
    func testARecordingThatIsContinuedLater() async throws {
        backend.statuses = [try decode(StreamingSessionStatus.self, #"""
            {"session_id":"old","streaming_status":"completed","content":"more","chunks":[],"llm_node_id":101}
            """#)]
        try answered(101)
        turn.resumeInterrupted(try decode(InterruptedDraft.self, #"""
            {"id":3,"session_id":"old","parent_id":60,"label":"Voice","content":"","chunk_count":1,
             "has_stored_chunks":true,"streaming_mime_type":"audio/mp4"}
            """#))
        await wait("recording") { turn.state == .recording }
        turn.stop()
        await wait("the reply") { backend.streams[101] != nil }
        XCTAssertEqual(finalized.count, 1)
        XCTAssertTrue(finalized[0].hasSuffix("gaveWay"))
    }

    func testMutedItStaysMuted() async {
        await record()
        turn.pauseRecording()
        XCTAssertEqual(live.log.last, "mute true")
        XCTAssertEqual(recorder.calls.last, "mute true")
        XCTAssertTrue(turn.isMuted)
        live.over(.recording(.lost), parentId: 60)
        XCTAssertTrue(turn.isMuted)
        XCTAssertTrue(turn.isPaused)
        turn.resumeRecording()
        XCTAssertFalse(turn.isMuted)
        XCTAssertEqual(recorder.calls.last, "resume")
    }

    /// A phone call that lasted: the recording waits as after any phone call.
    func testDuringAPhoneCallItIsPaused() async {
        await record()
        live.isHeld = true
        turn.systemInterruptionBegan()
        XCTAssertEqual(recorder.calls.last, "flush")
        XCTAssertFalse(turn.isInterrupted, "the conversation waits by itself")
        turn.resumeRecording()
        XCTAssertEqual(live.log.last, "goOn")

        live.isHeld = true
        live.over(.recording(.hidden), parentId: 60)
        XCTAssertTrue(turn.isInterrupted)
        XCTAssertTrue(recorder.calls.contains("interrupt"))
        turn.resumeRecording()
        XCTAssertFalse(turn.isInterrupted)
        XCTAssertEqual(turn.state, .recording)
    }

    func testAMicrophoneThatStopsIsSaid() async {
        await record()
        live.over(.recording(.refused), parentId: 50)
        live.onMicrophoneFailed?()
        XCTAssertTrue(turn.isInterrupted)
    }

    /// While Loore answers, an hour is no reason for a warning: little is unanswered.
    func testTheWarningCountsOnlyWhatIsNotAnswered() async throws {
        turn.timings.longRecording = 100
        await record()
        recorder.elapsed = 1000
        try await Task.sleep(nanoseconds: 60_000_000)
        XCTAssertFalse(audio.events.contains("sound.59"))
        live.over(.recording(.lost), parentId: 60)
        recorder.elapsed = 1050
        try await Task.sleep(nanoseconds: 60_000_000)
        XCTAssertFalse(audio.events.contains("sound.59"))
        recorder.elapsed = 1101
        await wait("warned") { audio.events.contains("sound.59") }
    }

    // MARK: Loore's closing turn

    /// The closing reply `id` is being made; `written`: it is.
    private func closing(_ id: Int, written: String? = nil) throws {
        let status = written == nil ? "processing" : "completed"
        backend.llmStatuses[id] = [try decode(LLMStatus.self, """
            {"node_id":\(id),"status":"\(status)","tts_streaming":false,"warnings":[],"tts_task_status":"pending",
             "content":"\(written ?? "")"}
            """)]
    }

    private func stopAfterAnAnswer() async {
        await record()
        live.onNode?(60)
        live.hasAnswered = true
        turn.stop()
    }

    func testAfterAnAnswerStopEndsItAtOnceAndTheClosingWordsAreSaid() async throws {
        try closing(101)
        await stopAfterAnAnswer()
        XCTAssertEqual(turn.phase, .ready, "Record is back with the press")
        XCTAssertTrue(turn.isNoting)
        XCTAssertFalse(audio.cueOn, "nobody waits")
        XCTAssertTrue(turn.hasJustStopped, "the second tap of a double tap on Stop is no Record")

        live.closes(101, entryId: 100, after: 60)
        XCTAssertEqual(turn.phase, .ready)
        XCTAssertTrue(turn.isNoting)
        XCTAssertEqual(turn.textModeNodeId, 100, "it has no word yet, and may go away")
        await wait("its sound") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4}"#)
        await wait("playing") { turn.state == .playing }
        backend.push(101, "all_complete", #"{"continuation_node_id":null}"#)
        await wait("said") { !audio.fakeQueue.generatingTTS }
        XCTAssertTrue(turn.isNoting, "the tools run after the words, in silence")
        turn.queueFinished()
        XCTAssertEqual(turn.phase, .playback)
        backend.llmStatuses[101] = [try decode(LLMStatus.self, #"""
            {"node_id":101,"status":"processing","tts_streaming":true,"warnings":[],"content":"It is noted."}
            """#)]
        await wait("its words") { turn.closingText == "It is noted." }
        XCTAssertTrue(turn.isNoting)
        try closing(101, written: "It is noted. **Rest well.**")
        await wait("written") { !turn.isNoting }
        XCTAssertEqual(turn.closingText, "It is noted. **Rest well.**")
        XCTAssertEqual(turn.textModeNodeId, 101)
        XCTAssertEqual(turn.phase, .playback)
        XCTAssertEqual(turn.threadParentId, 101)
        XCTAssertFalse(audio.events.contains("cue.start"))
        XCTAssertEqual(backend.announcementRequests, [], "nothing is said after them")

        turn.continueConversation()
        XCTAssertFalse(turn.isClosing)
        await wait("recording") { turn.state == .recording }
        XCTAssertTrue(live.log.contains("press 101"))
    }

    /// The recording's log says when what came, and no word of it.
    func testTheLogOfAClosingTurn() async throws {
        var log: [String] = []
        turn.onNote = { log.append($0.components(separatedBy: ", ")[0].replacingOccurrences(of: "closing turn: ", with: "")) }
        try closing(101)
        await stopAfterAnAnswer()
        live.closes(101, after: 60)
        await wait("its sound") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4}"#)
        await wait("playing") { turn.state == .playing }
        turn.queueStartedPlaying()
        turn.queueStartedPlaying()
        try closing(101, written: "It is noted.")
        await wait("written") { !turn.isNoting }
        turn.continueConversation()
        XCTAssertEqual(log, ["the server has the end", "its first sound is there", "it is heard", "its words are there",
                             "all is noted", "silenced by Record"])
        XCTAssertFalse(log.joined().contains("It is noted"))

        log = []
        await wait("recording") { turn.state == .recording }
        live.hasAnswered = true
        turn.stop()
        live.closes(102, after: 101)
        backend.llmStatusError = APIError.server(status: 404, body: nil)
        await wait("over") { turn.state == .idle }
        XCTAssertEqual(log, ["the server has the end", "nothing to say"])
    }

    func testClosingWordsThatAreNotToBeSaid() async throws {
        try closing(101)
        await stopAfterAnAnswer()
        live.closes(101, after: 60, aloud: false)
        try closing(101, written: "It is noted.")
        await wait("written") { turn.closingText != nil }
        XCTAssertEqual(turn.state, .idle)
        XCTAssertEqual(turn.phase, .ready, "its words stand above Record")
        XCTAssertNil(backend.streams[101])
        XCTAssertFalse(backend.log.contains { $0.hasPrefix("tts") })
        turn.start()
        XCTAssertNil(turn.closingText)
        await wait("recording") { turn.state == .recording }
        XCTAssertTrue(live.log.contains("press 101"))
    }

    /// Nothing to add: the server takes its node away.
    func testAClosingTurnWithNothingToSay() async throws {
        try closing(101)
        await stopAfterAnAnswer()
        live.closes(101, after: 60)
        backend.llmStatusError = APIError.server(status: 404, body: nil)
        await wait("over") { turn.state == .idle }
        XCTAssertFalse(turn.isClosing)
        XCTAssertEqual(turn.threadParentId, 60)
        XCTAssertEqual(turn.textModeNodeId, 60)
        XCTAssertEqual(notices.toasts, [])
        XCTAssertFalse(turn.hasError)
        XCTAssertFalse(audio.events.contains("sound.error"))
    }

    func testAClosingTurnThatFailsIsNotSaid() async throws {
        backend.llmStatuses[101] = [try decode(LLMStatus.self, #"""
            {"node_id":101,"status":"failed","error":"No answer.","tts_streaming":false,"warnings":[]}
            """#)]
        await stopAfterAnAnswer()
        live.closes(101, entryId: 100, after: 60)
        await wait("over") { turn.state == .idle }
        XCTAssertEqual(turn.threadParentId, 100, "the entry has everything")
        XCTAssertEqual(notices.toasts, [])
        XCTAssertFalse(turn.hasError)
        XCTAssertFalse(audio.events.contains("sound.error"))
    }

    func testClosingWordsWithoutTheirVoiceAreShown() async throws {
        try closing(101)
        await stopAfterAnAnswer()
        live.closes(101, after: 60)
        await wait("its sound") { backend.streams[101] != nil }
        backend.push(101, "error", #"{"error":"no voice"}"#)
        try? await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertTrue(turn.isNoting)
        try closing(101, written: "It is noted.")
        await wait("written") { turn.closingText == "It is noted." }
        XCTAssertEqual(turn.phase, .ready)
        XCTAssertFalse(audio.events.contains("sound.error"))
    }

    func testRecordBeforeTheClosingWordsKeepsThemSilent() async throws {
        try closing(101)
        await stopAfterAnAnswer()
        live.closes(101, after: 60)
        await wait("its sound") { backend.streams[101] != nil }
        turn.start()
        XCTAssertFalse(turn.isClosing)
        await wait("recording") { turn.state == .recording }
        XCTAssertTrue(live.log.contains("press 101"), "they stand in the thread above what is said now")
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4}"#)
        try? await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertEqual(turn.state, .recording)
    }

    /// Until the server has the end of the conversation there is no Record: nothing could be
    /// recorded, and a press that is only remembered would lose what is said with it.
    func testRecordIsThereWhenItCanRecord() async throws {
        try closing(101)
        await stopAfterAnAnswer()
        XCTAssertTrue(turn.isHandingOver)
        let presses = live.log.filter { $0.hasPrefix("press") }.count
        turn.start()
        XCTAssertEqual(live.log.filter { $0.hasPrefix("press") }.count, presses)
        live.closes(101, after: 60)
        XCTAssertFalse(turn.isHandingOver)
        XCTAssertEqual(turn.phase, .ready)

        // The recording supplies the words: cancelled, or its transcription fails.
        for fails in [false, true] {
            backend.statuses = [try decode(StreamingSessionStatus.self, #"""
                {"session_id":"sid-1","streaming_status":"finalizing","content":"","chunks":[]}
                """#)]
            turn.cancelProcessing()
            await stopAfterAnAnswer()
            live.over(.recording(.finalize), parentId: 60, node: 60)
            await wait("transcribed") { turn.state == .transcribing }
            XCTAssertTrue(turn.isHandingOver)
            if fails {
                backend.statuses = [try decode(StreamingSessionStatus.self, #"""
                    {"session_id":"sid-1","streaming_status":"failed","content":"","chunks":[]}
                    """#)]
                await wait("said") { !notices.toasts.isEmpty }
            } else {
                turn.cancelProcessing()
            }
            XCTAssertEqual(turn.state, .idle)
            XCTAssertFalse(turn.isHandingOver)
            XCTAssertFalse(turn.isNoting)
        }
    }

    /// The first words arrive between the tap on Record and its being carried out.
    func testRecordInTheMomentTheClosingWordsBegin() async throws {
        try closing(101)
        await stopAfterAnAnswer()
        live.closes(101, after: 60)
        await wait("its sound") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4}"#)
        await wait("playing") { turn.state == .playing }
        turn.start()
        await wait("recording") { turn.state == .recording }
        XCTAssertTrue(live.log.contains("press 101"))
        XCTAssertFalse(turn.isClosing)
    }

    func testTheServerDecidesWhetherItIsTheClosingTurn() async throws {
        try answered(101)
        await stopAfterAnAnswer()
        live.over(.answered(replyId: 101, entryId: 100), node: 101)
        XCTAssertEqual(turn.phase, .processing, "asked only to listen: this reply is waited for")
        XCTAssertFalse(turn.isClosing)
        XCTAssertTrue(audio.cueOn)

        turn.cancelProcessing()
        try closing(102)
        live.hasAnswered = false
        await record()
        turn.stop()
        XCTAssertEqual(turn.phase, .recording, "Stopping")
        live.closes(102, after: 101)
        XCTAssertEqual(turn.phase, .ready)
        XCTAssertFalse(audio.cueOn)
    }

    func testWithTheScreenLockedTheCueKeepsTheAppRunning() async throws {
        try closing(101)
        var isActive = false
        turn.appIsActive = { isActive }
        await stopAfterAnAnswer()
        XCTAssertTrue(audio.cueOn)
        live.closes(101, after: 60)
        XCTAssertTrue(audio.cueOn)
        isActive = true
        turn.appDidBecomeActive()
        XCTAssertFalse(audio.cueOn)
        isActive = false
        turn.appDidEnterBackground()
        XCTAssertTrue(audio.cueOn)

        // The phone is locked between two sentences.
        isActive = true
        turn.appDidBecomeActive()
        await wait("its sound") { backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4}"#)
        await wait("playing") { turn.state == .playing }
        audio.fakeQueue.waitingForChunks = true
        turn.queueDrained()
        XCTAssertFalse(audio.cueOn)
        isActive = false
        turn.appDidEnterBackground()
        XCTAssertTrue(audio.cueOn)
    }

    func testWithTheScreenLockedNothingSoundsForWordsThatAreNotSaid() async throws {
        try closing(101)
        turn.appIsActive = { false }
        await stopAfterAnAnswer()
        live.closes(101, after: 60, aloud: false)
        XCTAssertFalse(audio.cueOn)
        turn.appDidEnterBackground()
        XCTAssertFalse(audio.cueOn)
    }

    /// What was said last is only in the recording, and the same holds for its reply.
    func testTheClosingTurnAfterARecordingThatHadToAnswer() async throws {
        backend.statuses = [try decode(StreamingSessionStatus.self, #"""
            {"session_id":"sid-1","streaming_status":"completed","content":"hello","chunks":[],
             "user_node_id":100,"llm_node_id":101,"closing":true,"aloud":true,"warning":"A sound was kept."}
            """#)]
        try closing(101)
        await stopAfterAnAnswer()
        live.over(.recording(.finalize), parentId: 60, node: 60)
        XCTAssertEqual(turn.phase, .ready)
        await wait("its sound") { backend.streams[101] != nil }
        XCTAssertTrue(turn.isNoting)
        XCTAssertEqual(turn.phase, .ready)
        XCTAssertFalse(audio.events.contains("cue.start"))
        XCTAssertEqual(turn.threadParentId, 101)
        XCTAssertEqual(notices.toasts, ["A sound was kept."])
    }

    /// The recording supplied the end, nothing new was in it, and Loore's last answer had not
    /// begun to sound: that one is heard now, as a usual reply.
    func testAnAnswerThatWasNeverHeardComesAfterAll() async throws {
        backend.statuses = [try decode(StreamingSessionStatus.self, #"""
            {"session_id":"sid-1","streaming_status":"completed","content":"","chunks":[],
             "user_node_id":90,"llm_node_id":101}
            """#)]
        try answered(101)
        await stopAfterAnAnswer()
        live.over(.recording(.finalize), parentId: 60, node: 95)
        await wait("the reply") { backend.streams[101] != nil }
        XCTAssertEqual(finalized, ["finalize total=2 parent=60 model=nil"], "the last answer that was heard")
        XCTAssertFalse(turn.isClosing)
        XCTAssertEqual(turn.phase, .processing)
        XCTAssertTrue(audio.cueOn)
    }

    /// A change waits in the thread: its dialog, and nothing is said.
    func testAClosingTurnLeftOutForAChangeThatWaits() async {
        await stopAfterAnAnswer()
        live.over(.ended(.stopped, entryId: nil, code: "approval_pending"), node: 60)
        XCTAssertEqual(turn.state, .idle)
        await wait("asked for") { backend.approvalRequests == [60] }
        XCTAssertEqual(notices.toasts, [])
    }

    /// It was left out (the usage limit), or had nothing to say: no error, and no usual reply.
    func testAClosingTurnThatNeverWas() async throws {
        await stopAfterAnAnswer()
        live.over(.ended(.stopped, entryId: 100, code: "usage_limit"), node: 100)
        XCTAssertEqual(turn.phase, .ready)
        XCTAssertFalse(turn.isClosing)

        backend.statuses = [try decode(StreamingSessionStatus.self, #"""
            {"session_id":"sid-1","streaming_status":"completed","content":"hello","chunks":[],
             "user_node_id":110,"closing":true}
            """#)]
        await stopAfterAnAnswer()
        live.over(.recording(.finalize), parentId: 100, node: 100)
        await wait("over") { turn.state == .idle }
        XCTAssertFalse(backend.log.contains("legacy"))
        XCTAssertEqual(notices.toasts, [])
        XCTAssertEqual(turn.threadParentId, 110)
    }

    /// A change that Loore has promised is refused, or a piece of the recording never came, and
    /// there is no entry: it is said, and Record is there.
    func testAWarningThatComesAloneIsSaid() async throws {
        backend.statuses = [try decode(StreamingSessionStatus.self, #"""
            {"session_id":"sid-1","streaming_status":"completed","content":"","chunks":[],"warning":"A piece never came."}
            """#)]
        await stopAfterAnAnswer()
        live.over(.recording(.finalize), parentId: 60, node: 60)
        await wait("said") { !notices.toasts.isEmpty }
        XCTAssertEqual(notices.toasts, ["A piece never came."])
        XCTAssertEqual(turn.state, .idle)
        XCTAssertFalse(turn.isClosing)
        XCTAssertFalse(turn.hasError)
        XCTAssertEqual(turn.threadParentId, 60)
        XCTAssertFalse(backend.log.contains("legacy"))

        backend.statuses = [try decode(StreamingSessionStatus.self, #"""
            {"session_id":"sid-1","streaming_status":"completed","content":"","chunks":[],
             "warning":"The limit.","warning_code":"monthly_spend_limit_reached"}
            """#)]
        await stopAfterAnAnswer()
        live.over(.recording(.finalize), parentId: 60, node: 60)
        await wait("said") { notices.toasts.count == 2 }
        XCTAssertEqual(notices.toasts.last, "The limit.")
        await wait("aloud, too") { audio.events.contains { $0.contains(SpokenRefusal.usageLimit.text) } }
        XCTAssertEqual(turn.phase, .ready)
    }

    // MARK: It ends by itself, and leaving

    func testNobodySpoke() async {
        turn.appIsActive = { false }
        await record()
        live.onNode?(60)
        live.over(.finished(.quiet, message: nil, code: nil), node: 60)
        XCTAssertEqual(turn.state, .idle)
        XCTAssertEqual(notices.toasts, [VoiceTurnController.nobodySpokeMessage])
        XCTAssertEqual(notices.notified, [.recordingStopped], "the phone may be locked")
        XCTAssertEqual(notices.notifiedBodies, [VoiceTurnController.nobodySpokeMessage])
        XCTAssertEqual(turn.threadParentId, 60)
        XCTAssertEqual(finalized, [])
    }

    /// Three minutes without a word count as Stop.
    func testNobodySpokeAfterAnAnswer() async throws {
        try closing(101)
        await record()
        live.closes(101, after: 60, why: .quiet)
        XCTAssertEqual(notices.toasts, [VoiceTurnController.nobodySpokeMessage])
        XCTAssertEqual(turn.phase, .ready)
        XCTAssertTrue(turn.isNoting)
        XCTAssertFalse(audio.cueOn)
    }

    func testTheThreadsNewestNodeIsKnownWhileItGoesOn() async {
        await record()
        XCTAssertFalse(turn.hasRecordedMessage)
        live.onNode?(60)
        XCTAssertEqual(turn.threadParentId, 60)
        XCTAssertEqual(turn.lastReplyNodeId, 60)
        XCTAssertTrue(turn.hasRecordedMessage)
        XCTAssertEqual(turn.state, .recording)
    }

    func testLeavingKeepsTheRecordingUntilTheServerHasIt() async {
        await record()
        turn.tearDown()
        XCTAssertFalse(live.isOn)
        XCTAssertTrue(recorder.calls.contains("leave"))
        XCTAssertEqual(finalized, [])
    }

    func testLeavingWhileStopIsAnswered() async {
        await record()
        turn.stop()
        recorder.isStoppedAlong = true
        turn.tearDown()
        XCTAssertTrue(recorder.calls.contains("over"), "the last piece still goes out")
        XCTAssertFalse(recorder.calls.contains("leave"))
        live.onOver?(CallOutcome(how: .answered(replyId: 101, entryId: 100), node: 101))
        XCTAssertEqual(turn.state, .idle, "nothing begins to play when the screen is gone")
    }

    func testWordsThatAreOnlyInAnInterruptedRecordingAreOffered() async {
        let before = turn.interruptedLeft
        live.onLeft?()
        XCTAssertEqual(turn.interruptedLeft, before + 1)
    }
}

/// The lock screen's card and the screen's words for a live conversation.
@MainActor
final class LiveStateTests: XCTestCase {
    private func card(_ live: VoiceLiveActivity.Live, turn: VoiceTurnController.State = .recording)
        -> VoiceActivityAttributes.ContentState {
        VoiceLiveActivity.state(turn: turn, isPaused: false, isInterrupted: false, awaitingNextNode: false,
                                elapsed: 12, live: live)
    }

    func testTheCard() {
        XCTAssertEqual(card(.init(state: .listening)).phase, .listening)
        XCTAssertEqual(card(.init(state: .speaking)).phase, .speaking)
        XCTAssertEqual(card(.init(state: .thinking)).phase, .considering)
        XCTAssertNil(card(.init(state: .listening)).clockStart, "a conversation has no clock")
        let muted = card(.init(state: .muted, muted: true))
        XCTAssertEqual(muted.phase, .listening)
        XCTAssertTrue(muted.muted)
        XCTAssertEqual(card(.init(state: .noMicrophone, held: true)).phase, .held)
        XCTAssertTrue(card(.init(state: .speaking, last: true)).last, "no Mute")
        XCTAssertFalse(card(.init(state: .speaking)).last)
        XCTAssertEqual(card(.init(state: .listening), turn: .stopping).phase, .sending)
        XCTAssertEqual(card(.init(state: .listening), turn: .starting).phase, .starting)
    }

    private func screen(_ phase: CallController.Phase?, alone: CallPlainReason? = nil,
                        picture: CallPicture.State? = nil, held: Bool = false, starting: Bool = false,
                        stopping: Bool = false, interrupted: Bool = false, muted: Bool = false) -> LiveState {
        LiveState.of(phase: phase, alone: alone, picture: picture, isHeld: held, isStarting: starting,
                     isStopping: stopping, isInterrupted: interrupted, isMuted: muted)
    }

    func testTheScreen() {
        XCTAssertEqual(screen(.starting, starting: true), .starting)
        XCTAssertEqual(screen(.live, picture: .listening), .listening)
        XCTAssertEqual(screen(.live, picture: .speaking), .speaking)
        XCTAssertEqual(screen(.live, picture: .noMicrophone, held: true), .noMicrophone)
        XCTAssertEqual(screen(.stopping, picture: .ending, stopping: true), .stopping)
        // Alone: asked to only listen, or for any other reason, as a recording.
        XCTAssertEqual(screen(nil, alone: .untilStop), .untilStop)
        XCTAssertEqual(screen(nil, alone: .lost), .recording)
        XCTAssertEqual(screen(nil, alone: .refused, muted: true), .muted)
        XCTAssertEqual(screen(nil, alone: .hidden, interrupted: true), .paused)
        XCTAssertNil(LiveState.untilStop.explanation())
        XCTAssertEqual(LiveState.recording.explanation(.lost), "Loore answers when you press Stop.")
        XCTAssertEqual(LiveState.recording.explanation(.slow), "The connection is slow. Loore answers after Stop.")
        XCTAssertFalse(LiveState.speaking.isSaidAloud, "not over Loore's own voice")
    }
}
