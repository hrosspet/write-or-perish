import XCTest
@testable import Loore

// #651: every refusal of a Voice turn is said aloud, as the thread's length is
// (#648): the monthly usage limit, AI usage None, a change waiting for approval.
// Its sentence comes from a cached clip in the replies' voice, else the device's
// speech; never over the reply, and a new recording stops it. The toasts, the
// banner and the blocks stay.

private func apiError(_ status: Int, _ body: String) -> APIError {
    APIError.from(status: status, contentType: "application/json", data: Data(body.utf8))
}

private let spendCap = #"{"error":"monthly_spend_limit_reached","message":"You've reached your monthly usage limit."}"#
private let aiUsageNone = #"{"error":"Voice mode needs AI.","code":"ai_usage_none","scope":"thread"}"#
private let approvalPending = #"{"error":"A change to your data waits for your approval.","code":"approval_pending","pending":1}"#

@MainActor
final class VoiceRefusalSpeechTurnTests: XCTestCase {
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

    private var spoken: [String] {
        audio.events.filter { $0.hasPrefix("speak: ") }.map { String($0.dropFirst("speak: ".count)) }
    }

    private var errorSounds: Int { audio.events.filter { $0 == "sound.error" }.count }

    private func status(warning: String, warningCode: String?) throws -> StreamingSessionStatus {
        var json = #"{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[]"#
        json += #","warning":"\#(warning)""#
        if let warningCode { json += #","warning_code":"\#(warningCode)""# }
        return try decode(StreamingSessionStatus.self, json + "}")
    }

    private func recordAndStop() async {
        turn.start()
        await wait("recording") { self.turn.state == .recording }
        turn.stop()
    }

    // MARK: A refused start

    func testAStartRefusedForTheUsageLimitIsSaid() async throws {
        backend.startResult = .failure(apiError(402, spendCap))
        turn.start()
        await wait("said") { !self.spoken.isEmpty }
        XCTAssertEqual(spoken, [SpokenRefusal.usageLimit.text])
        XCTAssertEqual(notices.toasts, [SpendCap.toastMessage(.record)], "the toast stays")
        XCTAssertEqual(notices.capped, 1, "and the banner")
        XCTAssertTrue(recorder.calls.isEmpty, "the mic never opens")
        XCTAssertEqual(turn.state, .idle)
        XCTAssertFalse(turn.hasError)
        XCTAssertEqual(errorSounds, 0, "a refusal, not a failure")
        // Said first, then the session ends.
        await wait("deactivated") { self.audio.events.last == "deactivate" }
    }

    func testAStartRefusedForAIUsageIsSaidAndBlocks() async throws {
        backend.startResult = .failure(apiError(403, aiUsageNone))
        turn.start()
        await wait("said") { !self.spoken.isEmpty }
        XCTAssertEqual(spoken, [SpokenRefusal.aiUsage.text])
        XCTAssertEqual(turn.aiBlock, VoiceAIBlock(scope: .thread))
        XCTAssertTrue(notices.toasts.isEmpty, "the screen explains")
        XCTAssertEqual(errorSounds, 0)
    }

    func testAStartRefusedForAWaitingChangeIsSaidAndListsIt() async throws {
        backend.startResult = .failure(apiError(409, approvalPending))
        backend.approvalLists[50] = [ToolApproval(id: 31, nodeId: 49, turnNodeId: 49, tool: "update_artifact",
                                                  kinds: [.otherUser], title: "Change your Memory", kind: "memory",
                                                  artifactTitle: "Memory")]
        turn.start()
        await wait("said") { !self.spoken.isEmpty }
        XCTAssertEqual(spoken, [SpokenRefusal.approvalWaiting.text])
        XCTAssertTrue(turn.approvalWaiting)
        XCTAssertEqual(errorSounds, 0)
    }

    /// No answer, or a server that can't answer now (#1032).
    func testAStartThatDidNotReachLooreIsSaid() async {
        let failures: [(Error, String)] = [
            (APIError.transport(code: NSURLErrorTimedOut, description: "The request timed out."),
             "Recording didn't start: Loore can't be reached. Check your connection and try again."),
            (APIError.server(status: 502, body: nil),
             "Recording didn't start: Loore can't be reached right now. Try again in a moment."),
            (apiError(500, #"{"error":"boom"}"#),
             "Recording didn't start: Loore can't be reached right now. Try again in a moment."),
        ]
        for (error, toast) in failures {
            (audio.events, notices.toasts) = ([], [])
            backend.startResult = .failure(error)
            turn.start()
            await wait("said") { !self.spoken.isEmpty }
            XCTAssertEqual(spoken, ["Recording didn't start. Loore can't be reached."])
            XCTAssertEqual(notices.toasts, [toast])
            XCTAssertTrue(recorder.calls.isEmpty, "the mic never opens")
            XCTAssertEqual(turn.state, .idle)
            XCTAssertTrue(turn.hasError)
            XCTAssertEqual(errorSounds, 0)
            // Said first, then the session ends.
            await wait("deactivated") { self.audio.events.last == "deactivate" }
        }
    }

    /// "Continue recording": the microphone ran already while the server was asked (#388).
    func testAContinueThatDidNotReachLooreIsSaid() async throws {
        backend.claimResult = .failure(APIError.transport(code: NSURLErrorNotConnectedToInternet, description: "offline"))
        turn.resumeInterrupted(try decode(InterruptedDraft.self,
            #"{"id":3,"session_id":"old","chunk_count":4,"streaming_mime_type":"audio/mp4"}"#))
        await wait("said") { !self.spoken.isEmpty }
        XCTAssertEqual(spoken, [SpokenRefusal.notReached.text])
        XCTAssertEqual(notices.toasts, [VoiceTurnController.claimFailedMessage])
        XCTAssertEqual(recorder.calls.last, "cancel", "it doesn't hear the sentence")
        XCTAssertEqual(turn.state, .idle)
    }

    /// Refused in the server's words, or no microphone: the toast alone, as before.
    func testAStartThatFailedForAnotherReasonSaysNothing() async throws {
        let open = "Loore is still working on your last recordings. Please try again in a few minutes."
        for error in [apiError(503, #"{"error":"\#(open)","code":"usage_catching_up"}"#), apiError(410, #"{"error":"\#(open)"}"#)] {
            notices.toasts = []
            backend.startResult = .failure(error)
            turn.start()
            await wait("idle") { self.turn.state == .idle }
            XCTAssertEqual(notices.toasts, [open])
        }
        backend.startResult = .success(StreamingInitResponse(sessionId: "sid-2", draftId: 8, sseURL: nil))
        recorder.startError = NSError(domain: "mic", code: 1)
        turn.start()
        await wait("tried") { !self.recorder.calls.isEmpty }
        await wait("idle") { self.turn.state == .idle }
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertTrue(spoken.isEmpty)
    }

    // MARK: A recording saved without a reply

    func testEachSkippedReplyIsSaidByItsCode() async throws {
        for refusal in [SpokenRefusal.usageLimit, .aiUsage, .approvalWaiting] {
            audio.events = []
            notices.toasts = []
            backend.statuses = [try status(warning: "Your recording is saved.", warningCode: refusal.rawValue)]
            await recordAndStop()
            await wait("said \(refusal)") { !self.spoken.isEmpty }
            XCTAssertEqual(spoken, [refusal.text])
            XCTAssertEqual(notices.toasts, ["Your recording is saved."], "the toast stays")
            XCTAssertEqual(turn.state, .idle)
            XCTAssertNil(turn.aiBlock, "a refused recording shows no block: the next press asks again")
            XCTAssertEqual(errorSounds, 0)
            XCTAssertFalse(audio.cueOn)
        }
    }

    func testARecordingSkippedForAWaitingChangeBringsItsDialog() async throws {
        backend.approvalLists[50] = [ToolApproval(id: 31, nodeId: 49, turnNodeId: 49, tool: "update_artifact",
                                                  kinds: [.otherUser], title: "Change your Memory", kind: "memory",
                                                  artifactTitle: "Memory")]
        backend.statuses = [try status(warning: "Your recording is saved.", warningCode: "approval_pending")]
        await recordAndStop()
        await wait("listed") { self.turn.approvalWaiting }
        await wait("dialog") { self.turn.approvalDialogDue }
    }

    // MARK: The legacy reply request

    func testTheLegacyReplyRefusedForEachReasonIsSaid() async throws {
        let cases: [(APIError, SpokenRefusal)] = [
            (apiError(402, spendCap), .usageLimit),
            (apiError(403, aiUsageNone), .aiUsage),
            (apiError(409, approvalPending), .approvalWaiting),
        ]
        for (error, refusal) in cases {
            audio.events = []
            turn.clearAIBlock()
            backend.statuses = [try decode(StreamingSessionStatus.self,
                #"{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[]}"#)]
            backend.legacyError = error
            await recordAndStop()
            await wait("said \(refusal)") { !self.spoken.isEmpty }
            XCTAssertEqual(spoken, [refusal.text])
            XCTAssertEqual(errorSounds, 0, "\(refusal) is a refusal, not a failure")
            XCTAssertFalse(turn.hasError)
            XCTAssertEqual(turn.state, .idle)
        }
    }

    // MARK: The access ended while the turn was recorded (#438)

    private static let accessEnded: [SpokenRefusal] = [.subscriptionEnded, .paymentFailed, .freeMonthEnded,
                                                       .noSubscription]

    func testARecordingKeptAfterTheAccessEndedIsSaid() async throws {
        for refusal in Self.accessEnded {
            audio.events = []
            notices.toasts = []
            backend.statuses = [try status(warning: refusal.text, warningCode: refusal.rawValue)]
            await recordAndStop()
            await wait("said \(refusal)") { !self.spoken.isEmpty }
            XCTAssertEqual(spoken, [refusal.text])
            XCTAssertEqual(notices.toasts, [refusal.text], "the toast stays")
            XCTAssertEqual(turn.state, .idle)
            XCTAssertNil(turn.aiBlock)
            XCTAssertEqual(errorSounds, 0, "a refusal, not a failure")
            XCTAssertFalse(turn.hasError)
        }
    }

    func testTheLegacyReplyKeptAfterTheAccessEndedIsSaid() async throws {
        let refusal = SpokenRefusal.paymentFailed
        backend.statuses = [try decode(StreamingSessionStatus.self,
            #"{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[]}"#)]
        backend.legacyError = apiError(402, #"""
            {"error":"subscription_required","message":"\#(refusal.text)","code":"\#(refusal.rawValue)","user_node_id":8}
            """#)
        await recordAndStop()
        await wait("said") { !self.spoken.isEmpty }
        XCTAssertEqual(spoken, [refusal.text])
        XCTAssertEqual(errorSounds, 0)
        XCTAssertFalse(turn.hasError)
        XCTAssertEqual(turn.state, .idle)
    }

    func testTheLegacyReplyRefusedForTheSubscriptionIsNotAFailure() async throws {
        // A 402 that kept nothing (no recording of the turn): the banner says why;
        // nothing is said, and no error sound.
        backend.statuses = [try decode(StreamingSessionStatus.self,
            #"{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[]}"#)]
        backend.legacyError = apiError(402, #"""
            {"error":"subscription_required","message":"Your subscription has ended, so Loore doesn't reply. Your writing is saved."}
            """#)
        await recordAndStop()
        await wait("idle") { self.turn.state == .idle }
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertTrue(spoken.isEmpty)
        XCTAssertEqual(errorSounds, 0)
        XCTAssertFalse(turn.hasError)
    }

    func testAQueuedReplyRefusedAfterTheAccessEndedIsSaid() async throws {
        let refusal = SpokenRefusal.subscriptionEnded
        backend.statuses = [try decode(StreamingSessionStatus.self,
            #"{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[],"llm_node_id":101}"#)]
        backend.llmStatuses[101] = [try decode(LLMStatus.self, #"""
            {"node_id":101,"status":"failed","error":"\#(refusal.text)","error_code":"\#(refusal.rawValue)","warnings":[]}
            """#)]
        await recordAndStop()
        await wait("said") { !self.spoken.isEmpty }
        XCTAssertEqual(spoken, [refusal.text])
        XCTAssertEqual(notices.toasts, [refusal.text])
        XCTAssertEqual(errorSounds, 0, "said instead of the error sound")
        XCTAssertFalse(turn.hasError)
        XCTAssertEqual(turn.state, .idle)
    }

    // MARK: A press refused on the phone

    func testAPressRefusedForTheKnownLimitIsSaid() async {
        await turn.announceUsageLimit()
        XCTAssertEqual(spoken, [SpokenRefusal.usageLimit.text])
        XCTAssertTrue(backend.log.isEmpty, "no request")
        XCTAssertEqual(turn.state, .idle)
    }

    func testContinueRefusedForTheLimitStopsTheReplyThenSaysIt() async throws {
        backend.statuses = [try decode(StreamingSessionStatus.self,
            #"{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[],"llm_node_id":101}"#)]
        backend.llmStatuses[101] = [try decode(LLMStatus.self,
            #"{"node_id":101,"status":"completed","tts_task_status":"processing","content":"The ice moves.","warnings":[]}"#)]
        await recordAndStop()
        await wait("attached") { self.backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4.2}"#)
        await wait("playing") { self.turn.phase == .playback }

        await turn.announceUsageLimit()

        XCTAssertEqual(spoken, [SpokenRefusal.usageLimit.text])
        XCTAssertEqual(turn.state, .idle, "the reply stopped, as Continue stops it")
        XCTAssertTrue(audio.fakeQueue.urls.isEmpty, "unloaded before the sentence")
        XCTAssertEqual(backend.log.filter { $0.hasPrefix("init") }.count, 1, "no new turn")
    }

    /// A turn whose reply played to its end (`.done`), then replayed from the
    /// player: the turn stays `.done` while the reply plays again.
    private func replayingAFinishedReply(threadLength: String? = nil) async throws {
        backend.statuses = [try decode(StreamingSessionStatus.self,
            #"{"session_id":"sid-1","streaming_status":"completed","content":"hello there","chunks":[],"llm_node_id":101}"#)]
        let length = threadLength.map { #","thread_length":"\#($0)""# } ?? ""
        backend.llmStatuses[101] = [try decode(LLMStatus.self,
            #"{"node_id":101,"status":"completed","tts_task_status":"processing","content":"The ice moves.","warnings":[]\#(length)}"#)]
        await recordAndStop()
        await wait("attached") { self.backend.streams[101] != nil }
        backend.push(101, "chunk_ready", #"{"chunk_index":0,"audio_url":"/media/a0.mp3","duration":4.2}"#)
        await wait("playing") { self.turn.state == .playing }
        backend.push(101, "all_complete", #"{"continuation_node_id":null,"preview":"The ice moves."}"#)
        await wait("generated") { !self.audio.fakeQueue.generatingTTS }
        turn.queueFinished()
        XCTAssertEqual(turn.state, .done)
        // Play pressed again on the reply.
        audio.fakeQueue.isPlaying = true
    }

    func testALimitPressDuringAReplayStopsTheReplayFirst() async throws {
        // Review of #675: Continue (or the lock screen's Record) while capped,
        // with the finished reply replaying: the sentence never plays over it.
        try await replayingAFinishedReply()
        let stopsBefore = audio.fakeQueue.stopped

        await turn.announceUsageLimit()

        XCTAssertEqual(audio.fakeQueue.stopped, stopsBefore + 1, "the replay stopped before the sentence")
        XCTAssertEqual(spoken, [SpokenRefusal.usageLimit.text])
        XCTAssertEqual(audio.fakeQueue.urls, ["/media/a0.mp3"], "still loaded: it can be replayed")
        XCTAssertEqual(turn.state, .done)
    }

    func testTheLengthPressDuringAReplayStopsTheReplayFirst() async throws {
        // The same for the thread's length said from the lock screen (#648).
        try await replayingAFinishedReply(threadLength: "limit")
        XCTAssertEqual(turn.aiBlock?.isThreadTooLong, true)
        let stopsBefore = audio.fakeQueue.stopped

        await turn.announceBlock()

        XCTAssertEqual(audio.fakeQueue.stopped, stopsBefore + 1)
        XCTAssertEqual(spoken, [ThreadLength.spokenText])
    }

    func testAPressAfterTheReplyEndedStopsNothing() async throws {
        // A control for the two above: nothing plays, nothing is stopped.
        try await replayingAFinishedReply()
        audio.fakeQueue.isPlaying = false  // heard to its end, not replayed
        let stopsBefore = audio.fakeQueue.stopped

        await turn.announceUsageLimit()

        XCTAssertEqual(audio.fakeQueue.stopped, stopsBefore)
        XCTAssertEqual(spoken, [SpokenRefusal.usageLimit.text])
    }

    func testTheLockScreensWaitingChangeIsSaidOnlyWhenNothingPlays() async throws {
        backend.approvalLists[60] = [ToolApproval(id: 40, nodeId: 58, turnNodeId: 58, tool: "update_artifact",
                                                  kinds: [.otherUser], title: "Change your Memory", kind: "memory",
                                                  artifactTitle: "Memory")]
        await turn.refreshApprovals(nodeId: 60, openDialog: false)
        XCTAssertTrue(turn.approvalWaiting)

        // A reply still plays (a replay after the announcement): it goes on.
        audio.fakeQueue.urls = ["/media/r0.mp3"]
        audio.fakeQueue.isPlaying = true
        await turn.announceApprovalWaiting()
        XCTAssertTrue(spoken.isEmpty)
        XCTAssertEqual(audio.fakeQueue.urls, ["/media/r0.mp3"])

        // Nothing plays: said.
        audio.fakeQueue.isPlaying = false
        await turn.announceApprovalWaiting()
        XCTAssertEqual(spoken, [SpokenRefusal.approvalWaiting.text])
    }

    func testANewRecordingStopsTheSentenceBeforeTheMicrophone() async throws {
        audio.holdSpeech = true
        backend.startResult = .failure(apiError(402, spendCap))
        turn.start()
        await wait("said") { self.audio.isSpeaking }

        backend.startResult = .success(StreamingInitResponse(sessionId: "sid-2", draftId: 8, sseURL: nil))
        turn.start()
        await wait("recording") { self.turn.state == .recording }
        XCTAssertFalse(audio.isSpeaking)
        let stop = try XCTUnwrap(audio.events.lastIndex(of: "speak.stop"))
        let record = try XCTUnwrap(audio.events.lastIndex(of: "activate.record"))
        XCTAssertLessThan(stop, record)
    }

    // MARK: The sentences

    func testTheSentencesAreTheServersInPlainWords() {
        // backend/utils/voice_refusals.py SPOKEN_REFUSALS, and the web's.
        XCTAssertEqual(SpokenRefusal.usageLimit.text,
                       "You've reached your monthly usage limit, so Loore can't reply until it resets.")
        XCTAssertEqual(SpokenRefusal.aiUsage.text, "AI usage is set to None, so Loore can't reply here.")
        XCTAssertEqual(SpokenRefusal.approvalWaiting.text,
                       "A change to your data is waiting for your approval. Approve or reject it on the screen to continue.")
        XCTAssertEqual(SpokenRefusal.threadTooLong.text, ThreadLength.spokenText)
        // A Glean with nothing of the day left (#717): ca_feed.GLEAN_DAY_DONE_MESSAGE.
        XCTAssertEqual(SpokenRefusal.gleanedThrough.text,
                       "You've gleaned through all of today's tweets. New ones come in once a day.")
        XCTAssertEqual(SpokenRefusal(code: "glean_day_done"), .gleanedThrough)
        // A recording kept after the access ended (#438): the server's on-screen
        // text (subscriptions.paused_message(reason, "recording")), which names the
        // state and never where or how to pay.
        XCTAssertEqual(SpokenRefusal.subscriptionEnded.text,
                       "Your subscription has ended, so Loore doesn't reply. Your recording is saved.")
        XCTAssertEqual(SpokenRefusal.paymentFailed.text,
                       "Your last payment didn't go through, so Loore doesn't reply. Your recording is saved.")
        XCTAssertEqual(SpokenRefusal.freeMonthEnded.text,
                       "Your free month has ended, so Loore doesn't reply. Your recording is saved.")
        XCTAssertEqual(SpokenRefusal.noSubscription.text,
                       "Loore doesn't reply on an account without a subscription. Your recording is saved.")
        for refusal in SpokenRefusal.allCases {
            XCTAssertNil(refusal.text.rangeOfCharacter(from: .decimalDigits), refusal.rawValue)
            let words = refusal.isAccessEnded
                ? ["$", "€", "buy", "price", "subscribe", "upgrade", "plan"]
                : ["$", "€", "buy", "pay", "price", "subscri", "upgrade", "plan"]
            for word in words {
                XCTAssertFalse(refusal.text.lowercased().contains(word), "\(refusal.rawValue): \(word)")
            }
        }
        XCTAssertEqual(SpokenRefusal(code: "subscription_required_past_due"), .paymentFailed)
        XCTAssertNil(SpokenRefusal(code: "subscription_required"), "the start's refusal has no sentence")
        XCTAssertEqual(SpokenRefusal(keptRecordingMessage: SpokenRefusal.freeMonthEnded.text), .freeMonthEnded)
        XCTAssertNil(SpokenRefusal(keptRecordingMessage: SpokenRefusal.usageLimit.text))
        XCTAssertNil(SpokenRefusal(keptRecordingMessage: nil))
        XCTAssertEqual(SpokenRefusal(code: "approval_pending"), .approvalWaiting)
        XCTAssertNil(SpokenRefusal(code: "model_read_only"))
        XCTAssertNil(SpokenRefusal(code: nil))
        // The web's own (`spokenRefusal.js`).
        XCTAssertEqual(SpokenRefusal.notReached.text, "Recording didn't start. Loore can't be reached.")
        XCTAssertEqual(SpokenRefusal.usageLimit.clipPath, "/api/voice/refusal/monthly_spend_limit_reached.mp3")
    }
}

/// The clip, else the device's speech (`RefusalVoice`, live in `AudioCenter`).
@MainActor
final class RefusalVoiceTests: XCTestCase {
    private var voice: RefusalVoice!
    private var log: [String] = []
    private var clips: [SpokenRefusal: Data] = [:]
    private var clipPlays = true
    private var fetchGate: CheckedContinuation<Void, Never>?
    private var holdFetch = false

    override func setUp() async throws {
        log = []
        clips = [.usageLimit: Data("mp3-limit".utf8), .aiUsage: Data("mp3-ai".utf8)]
        clipPlays = true
        holdFetch = false
        voice = RefusalVoice()
        voice.fetch = { [unowned self] refusal in
            self.log.append("fetch \(refusal.rawValue)")
            if self.holdFetch { await withCheckedContinuation { self.fetchGate = $0 } }
            return self.clips[refusal]
        }
        voice.playClip = { [unowned self] data in
            self.log.append("clip \(String(decoding: data, as: UTF8.self))")
            return self.clipPlays
        }
        voice.stopClip = { [unowned self] in self.log.append("clip.stop") }
        voice.sayOnDevice = { [unowned self] text in self.log.append("device \(text)") }
        voice.stopDevice = { [unowned self] in self.log.append("device.stop") }
    }

    private var said: [String] { log.filter { $0.hasPrefix("clip mp3") || $0.hasPrefix("device ") && $0 != "device.stop" } }

    func testTheClipIsPlayedAndAskedForOncePerRun() async {
        await voice.say(.usageLimit)
        await voice.say(.usageLimit)
        XCTAssertEqual(log.filter { $0.hasPrefix("fetch") }, ["fetch monthly_spend_limit_reached"])
        XCTAssertEqual(said, ["clip mp3-limit", "clip mp3-limit"])
    }

    func testNoClipMeansTheDevicesSpeech() async {
        await voice.say(.approvalWaiting)
        XCTAssertEqual(said, ["device \(SpokenRefusal.approvalWaiting.text)"])
    }

    /// There is none where the server can't be reached: nothing is waited for.
    func testOneWithoutAClipIsSaidByTheDeviceAtOnce() async {
        await voice.say(.notReached)
        XCTAssertFalse(log.contains { $0.hasPrefix("fetch") })
        XCTAssertEqual(said, ["device Recording didn't start. Loore can't be reached."])
    }

    func testAClipThatCannotPlayIsSaidByTheDevice() async {
        clipPlays = false
        await voice.say(.aiUsage)
        XCTAssertEqual(said, ["clip mp3-ai", "device \(SpokenRefusal.aiUsage.text)"])
    }

    func testStoppedWhileTheClipIsAskedForSaysNothing() async throws {
        holdFetch = true
        let saying = Task { await voice.say(.usageLimit) }
        for _ in 0..<100 where fetchGate == nil { try await Task.sleep(nanoseconds: 5_000_000) }
        voice.stop()
        fetchGate?.resume()
        await saying.value
        XCTAssertTrue(said.isEmpty, "a new recording started meanwhile")
        XCTAssertTrue(log.contains("clip.stop") && log.contains("device.stop"))
    }
}

/// The lock screen's Record and the clip's request, in the app.
@MainActor
final class VoiceRefusalSpeechAppTests: StubbedAppTestCase {
    func testTheLockScreensRecordWhileCappedIsSaid() async throws {
        let backend = FakeVoiceBackend()
        let recorder = FakeRecorder()
        let audio = FakeAudio()
        recorder.audio = audio
        let turn = VoiceTurnController(backend: backend, recorder: recorder, audio: audio, notices: FakeNotices(),
                                       parentId: nil)
        app.notifySpendBlocked()

        let body = await app.audio.recordFromLockScreen(turn)

        XCTAssertEqual(body, SpendCap.toastMessage(.record))
        XCTAssertEqual(audio.events.filter { $0.hasPrefix("speak: ") }, ["speak: \(SpokenRefusal.usageLimit.text)"])
        XCTAssertTrue(backend.log.isEmpty, "no session asked for")
        turn.tearDown()
    }

    func testTheClipIsAskedForByItsCode() async throws {
        StubURLProtocol.install { request in
            if request.url?.path(percentEncoded: true) == "/api/voice/refusal/ai_usage_none.mp3" {
                return StubResponse(status: 200, headers: ["Content-Type": "audio/mpeg"], chunks: [Data("ID3".utf8)])
            }
            return .json(503, #"{"error":"The sentence is not available."}"#)
        }
        let clip = await app.audio.refusalClip(.aiUsage)
        XCTAssertEqual(clip, Data("ID3".utf8))
        let missing = await app.audio.refusalClip(.usageLimit)
        XCTAssertNil(missing, "not made: the device says it")
    }
}
