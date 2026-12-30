import Foundation
import Observation
import os

/// Dictation into a writing form (web `StreamingMicButton` + `useStreamingTranscription`,
/// the text-mode path, map C §3): the same recorder and upload queue as voice
/// mode, but `init` and `finalize` carry no `Voice` label, so the server only
/// transcribes (no reply). The transcript arrives in the form; Send saves it
/// with `save-as-node` (the form's job).
///
/// While recording, the draft's transcription SSE delivers `content_update`
/// (every 5-minute batch); `/status` is never called before finalize (#320).
/// After finalize, `all_complete` on the SSE or a `/status` poll ends it.
@MainActor
@Observable
final class DictationController {
    enum State: Equatable { case idle, initializing, recording, finalizing, error }

    private(set) var state: State = .idle {
        // From its first chunk to its transcript the dictation is a recording in
        // progress (`AudioCenter.recordingInProgress`, #438).
        didSet {
            guard state != oldValue else { return }
            app?.audio.dictation(self, inProgress: state == .recording || state == .finalizing)
        }
    }
    private(set) var isInterrupted = false
    private(set) var elapsed: Double = 0
    /// A recording exists for "Save audio" (kept in memory; a file is written
    /// only when the user saves it, M2).
    private(set) var hasRecording = false

    struct Callbacks {
        /// Before recording starts (the form keeps its current text).
        var started: () -> Void = {}
        /// The server has the recording's session: its id.
        var session: (String) -> Void = { _ in }
        /// The whole transcript so far.
        var transcript: (String) -> Void = { _ in }
        /// Transcription finished: the session id (for `save-as-node`) and the transcript.
        var finished: (String, String) -> Void = { _, _ in }
        /// Another device goes on with the recording, or ended it (A.247); `failed` says it next.
        var over: () -> Void = {}
        /// Failed or refused; `spendCapped` = the cap refused the start (a toast was shown).
        var failed: (String?, Bool) -> Void = { _, _ in }
        /// All of a recording left behind (`leave`) is on the server, which offers it from now
        /// on: a setting chosen for it that is still here goes first (A.245).
        var left: () async -> Void = {}
    }

    @ObservationIgnored var callbacks = Callbacks()
    @ObservationIgnored private weak var app: AppState?
    @ObservationIgnored private var recorder: VoiceRecorder?
    @ObservationIgnored private var sessionId: String?
    @ObservationIgnored private var sseTask: Task<Void, Never>?
    @ObservationIgnored private var flowTask: Task<Void, Never>?
    @ObservationIgnored private var tickTask: Task<Void, Never>?
    @ObservationIgnored private var recordedData = Data()
    @ObservationIgnored private var warned = false
    /// This recording's end of the text was said (`sayTextEnded`).
    @ObservationIgnored private var textEndedSaid = false
    /// Seconds of audio after which the rest is kept without its text (tests
    /// shorten it).
    @ObservationIgnored var untranscribedAfter = RecordingLimits.transcribedSeconds
    /// How often, and for how long at most, `/status` is asked after finalize
    /// (tests shorten both).
    @ObservationIgnored var statusPoll: TimeInterval = 2
    @ObservationIgnored var statusGiveUp: TimeInterval = 15 * 60
    /// The text is said to be late after this long (tests shorten it).
    @ObservationIgnored var textLateAfter = RecordingLimits.textLateSeconds
    @ObservationIgnored private var interruptionToast: Int?
    /// The current hold left the microphone running (a lost headset mic, #423).
    @ObservationIgnored private var holdKeepsCapture = false
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private let log = Logger(subsystem: "org.loore.app", category: "dictation")
    /// The upload queue (`.shared`; tests pass their own).
    @ObservationIgnored private let uploader: ChunkUploader?
    /// This recording's use of the audio session (`AudioSessionController.use`).
    @ObservationIgnored private var sessionUse = 0

    init(app: AppState, uploader: ChunkUploader? = nil) {
        self.app = app
        self.uploader = uploader
    }

    var isActive: Bool { state == .initializing || state == .recording || state == .finalizing }

    // MARK: Start

    /// Record press (web `handleClick` in `idle`). The caller disables the button
    /// when the form's AI usage is `none`, offline, or a file is attached.
    func start(parentId: Int?, privacy: String, aiUsage: String) {
        guard let app, state == .idle || state == .error else { return }
        if app.spendCapped {
            app.notifySpendBlocked()
            app.toasts.show(SpendCap.toastMessage(.record), duration: 8)
            return
        }
        if app.audio.hasVoiceController && app.audio.voice.isActive {
            app.toasts.show("Finish the voice conversation first.", duration: 5)
            return
        }
        generation += 1
        let gen = generation
        callbacks.started()
        state = .initializing
        hasRecording = false
        recordedData = Data()
        warned = false
        textEndedSaid = false
        elapsed = 0
        flowTask = Task { [weak self] in
            guard let self else { return }
            if !app.audio.usesDebugAudioFile {
                if AudioSessionController.recordPermission == .undetermined {
                    _ = await AudioSessionController.requestRecordPermission()
                }
                guard AudioSessionController.recordPermission == .granted else {
                    self.fail("Microphone access is off for Loore. Turn it on in Settings → Loore → Microphone, then try again.")
                    return
                }
                await LocalNotifier.requestAuthorizationIfNeeded()
            }
            guard gen == self.generation else { return }
            let sid: String
            do {
                let body: JSONValue = .object(["parent_id": .optional(parentId),
                                               "privacy_level": .string(privacy),
                                               "ai_usage": .string(aiUsage),
                                               "device_key": .string(RecordingDevice.key)])
                let answer: StreamingInitResponse = try await app.api.post(APIPath.streamingInit, json: body)
                sid = answer.sessionId
            } catch {
                guard gen == self.generation else { return }
                if SpendCap.isSpendCapError(error) {
                    app.toasts.show(SpendCap.toastMessage(.record), duration: 8)
                    self.state = .idle
                    self.callbacks.failed(nil, true)
                } else if case APIError.subscriptionRequired = error {
                    // Payments on (#438): no transcription without a
                    // subscription. Refused before the mic opened; the
                    // banner shows the server's words (APIEvent).
                    self.state = .idle
                    self.callbacks.failed(nil, true)
                } else {
                    self.fail((error as? APIError)?.userMessage(fallback: "Could not start recording.") ?? "Could not start recording.")
                }
                return
            }
            guard gen == self.generation else {
                // The form closed while the session was being made (`leave`,
                // or sign-out): nothing records into it, and kept it would stay
                // a draft that no Send or Discard removes (as Voice does).
                _ = try? await app.api.data(for: .streamingDiscard(sid))
                return
            }
            self.sessionId = sid
            self.callbacks.session(sid)
            do {
                try app.audio.session.activateForRecording(microphone: !app.audio.usesDebugAudioFile)
                self.sessionUse = app.audio.session.use
                let recorder = self.makeRecorder()
                try recorder.start(sessionId: sid, uploadURL: app.api.environment.url(path: APIPath.streamingChunk(sid)),
                                   firstChunkIndex: 0, elapsedOffset: 0)
                self.recorder = recorder
            } catch {
                _ = try? await app.api.data(for: .streamingDiscard(sid))
                app.audio.session.deactivate()
                self.fail("The microphone could not start. Close other apps using it (calls, voice memos) and try again.")
                return
            }
            self.state = .recording
            app.audio.activeDictation = self
            self.listen(sid, gen)
            self.startTicker(gen)
        }
    }

    private func makeRecorder() -> VoiceRecorder {
        let debugFile: URL? = {
            #if DEBUG
            return app?.launch.debugAudioFile.map { URL(fileURLWithPath: $0) }
            #else
            return nil
            #endif
        }()
        let recorder = VoiceRecorder(uploader: uploader, debugFile: debugFile)
        recorder.onFatal = { [weak self] message in self?.cannotGoOn(message) }
        recorder.onLimit = { [weak self] message in self?.reachedLimit(message) }
        recorder.onRefused = { [weak self] in self?.stop() }
        recorder.onOver = { [weak self] words in
            self?.cannotGoOn(words ?? RecordingDevice.takenOverMessage, isOver: true)
        }
        recorder.onSourceEnded = { [weak self] in self?.stop() }
        recorder.onSourceFailed = { [weak self] in
            self?.holdForInterruption("Recording paused — the microphone stopped after an audio device change. Everything up to here is saved. Press Resume to continue.")
        }
        recorder.chunkObserver = { [weak self] chunk in self?.keep(chunk) }
        return recorder
    }

    private func keep(_ chunk: RecordedChunk) {
        recordedData.append(chunk.data)
        hasRecording = true
    }

    /// "Save audio": the recording so far as one `.m4a` (fragmented MP4), for the
    /// share sheet; the caller deletes it when the sheet closes.
    func writeRecordingFile() -> URL? {
        guard hasRecording else { return nil }
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("loore-dictation.m4a")
        do {
            try recordedData.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
            return url
        } catch {
            return nil
        }
    }

    /// The transcription stream's options. Ends on `all_complete` and on
    /// `session_taken_over` (#388). Not on `close`: the server ends one
    /// connection after two hours (`backend/routes/sse.py`), recording or not,
    /// so the stream reconnects from the last chunk, as the web does; a
    /// dictation past two hours keeps its live text and hears the two-hour
    /// message (`RecordingLimits`).
    nonisolated static let streamOptions = SSEClient.Options(stallTimeout: 45, reconnectDelay: 3, maxReconnects: 20,
                                                 terminalEvents: ["all_complete", RecordingDevice.takenOverCode])

    /// The draft's transcription stream: live `content_update`, then `all_complete`.
    private func listen(_ sid: String, _ gen: Int) {
        guard let app else { return }
        let tracker = LastChunkTracker()
        // The device key (#388): a session another device continued answers
        // `session_taken_over` and ends the stream. The server says it only to
        // an app that keeps the audio it still holds (A.247).
        let stream = app.sse.subscribe(path: APIPath.sseDraftTranscription(sid),
                                       query: [URLQueryItem(name: "device_key", value: RecordingDevice.key),
                                               URLQueryItem(name: "keeps_audio", value: "1")],
                                       options: Self.streamOptions,
                                       resumeQuery: { tracker.resumeQuery() })
        sseTask = Task { [weak self] in
            do {
                for try await message in stream {
                    guard let self, gen == self.generation else { return }
                    guard case .event(let event) = message else { continue }
                    tracker.observe(event)
                    switch TranscriptionStreamEvent(event) {
                    case .contentUpdate(let content, _):
                        self.callbacks.transcript(content)
                    case .chunkError(_, _, let code):
                        // Audio kept without its text (past the length one recording
                        // may have transcribed): the recording goes on; said once,
                        // no error sound.
                        self.noticeUntranscribed(code)
                    case .allComplete(let done):
                        if self.state == .finalizing, let content = done.content {
                            self.complete(sid, content: content)
                        }
                        return
                    case .other(let name) where name == RecordingDevice.takenOverCode:
                        // #388: another device continued this recording; the
                        // phone learns it here even while paused.
                        self.recorder?.takenOver()
                        return
                    default:
                        continue
                    }
                }
            } catch {
                // The stream gave up; the /status poll after finalize still finishes the job.
            }
        }
    }

    /// A `chunk_error` that keeps the chunk's audio without its text says it,
    /// if this phone has not; nothing for a failure.
    func noticeUntranscribed(_ code: String?) {
        guard code == RecordingLimits.tooLongCode else { return }
        sayTextEnded()
    }

    /// From here on the recording is kept as audio, without its text: said
    /// once, with the chime and a notification (A.249; Voice says the same).
    private func sayTextEnded() {
        guard !textEndedSaid, let app else { return }
        textEndedSaid = true
        warned = true
        app.audio.sounds.playLongRecordingWarning()
        app.toasts.show(RecordingLimits.tooLongMessage, duration: 10)
        LocalNotifier.post(.textEnded)
    }

    private func startTicker(_ gen: Int) {
        tickTask?.cancel()
        tickTask = Task { [weak self] in
            while let self, !Task.isCancelled, gen == self.generation, self.state == .recording {
                self.elapsed = self.recorder?.elapsed ?? 0
                if self.elapsed >= self.untranscribedAfter {
                    self.sayTextEnded()
                } else if !self.warned && self.elapsed >= 59 * 60 {
                    self.warned = true
                    self.app?.audio.sounds.playLongRecordingWarning()
                    self.app?.toasts.show(RecordingLimits.longRecordingWarning, duration: 10)
                    LocalNotifier.post(.longRecording)
                }
                try? await Task.sleep(nanoseconds: 250_000_000)
            }
        }
    }

    // MARK: Stop

    /// Stop press (or "Stop & save" after an interruption).
    func stop() {
        guard state == .recording, let sid = sessionId, let recorder, let app else { return }
        let gen = generation
        state = .finalizing
        tickTask?.cancel()
        endInterruption()
        VoiceRecorder.finishing.insert(sid)
        flowTask = Task { [weak self] in
            var finalized = false
            defer {
                VoiceRecorder.finishing.remove(sid)
                // Nobody finishes it now: Voice offers it once all of it is on the server.
                if !finalized { recorder.letGo(sessionId: sid) }
            }
            guard let self else { return }
            let sessionUse = self.sessionUse
            let outcome = await recorder.stop()
            // The form may be closed by now, and another recording have begun.
            app.audio.session.deactivate(ifStill: sessionUse)
            if app.audio.activeDictation === self { app.audio.activeDictation = nil }
            guard gen == self.generation else { return }
            self.elapsed = recorder.elapsed
            if let message = outcome.over ?? outcome.fatalMessage {
                app.audio.sounds.playError()
                // Another device goes on with it, or ended it (A.247): as the refusal below.
                if outcome.over != nil { LocalNotifier.post(.recordingStopped, body: message) }
                self.fail(message, isOver: outcome.over != nil)
                return
            }
            if outcome.gone {
                self.reset()
                self.callbacks.failed(nil, false)
                return
            }
            if outcome.produced == 0 {
                _ = try? await app.api.data(for: .streamingDiscard(sid))
                recorder.forget(sessionId: sid)
                self.reset()
                self.callbacks.failed(nil, false)
                return
            }
            if !outcome.failed.isEmpty {
                // Finalizing now would leave those chunks out of the transcript (B1).
                app.audio.sounds.playError()
                // Refused by the server (#755): in its words, also as a
                // notification for a dictation in the background.
                if let refusal = outcome.refusal { LocalNotifier.post(.recordingStopped, body: refusal) }
                self.fail(outcome.refusal ?? VoiceTurnController.missingChunksMessage)
                return
            }
            do {
                var request = APIRequest.json(.post, APIPath.streamingFinalize(sid),
                                              .object(["total_chunks": .int(outcome.totalForFinalize),
                                                       "device_key": .string(RecordingDevice.key)]))
                request.timeout = 120
                _ = try await app.api.data(for: request)
            } catch let error as APIError where VoiceTurnController.isAlreadyFinalizing(error) {
                // A retried finalize whose first answer was lost.
            } catch {
                guard gen == self.generation else { return }
                app.audio.sounds.playError()
                // Another device went on with it, or ended it (#388, A.247): the
                // server says where what was said is.
                let over = (error as? APIError).flatMap(RecordingDevice.wordsWhenOver)
                self.fail(over ?? "Streaming transcription failed", isOver: over != nil)
                return
            }
            finalized = true
            recorder.forget(sessionId: sid)
            // On the server now: a form opened again shows the text as it comes.
            VoiceRecorder.finishing.remove(sid)
            await self.pollUntilDone(sid, gen)
        }
    }

    /// After finalize (never before, #320): `/status` until completed. How it
    /// ends otherwise is said, with the sound: the person may have put the
    /// phone away (A.249).
    private func pollUntilDone(_ sid: String, _ gen: Int) async {
        guard let app else { return }
        let began = Date()
        let deadline = began.addingTimeInterval(statusGiveUp)
        var lateToast: Int?
        defer {
            if let lateToast {
                app.toasts.dismiss(lateToast)
                LocalNotifier.withdraw(.textLate)
            }
        }
        while gen == generation, state == .finalizing, Date() < deadline, !Task.isCancelled {
            try? await Task.sleep(nanoseconds: UInt64(statusPoll * 1_000_000_000))
            guard gen == generation, state == .finalizing else { return }
            if let status: StreamingSessionStatus = try? await app.api.get(APIPath.streamingStatus(sid), poll: true) {
                if status.streamingStatus == .completed {
                    complete(sid, content: status.content)
                    return
                }
                if status.streamingStatus == .failed || status.streamingStatus == .recording {
                    app.audio.sounds.playError()
                    fail(status.streamingStatus == .failed ? "Streaming transcription failed"
                                                           : VoiceTurnController.givenBackMessage)
                    return
                }
            }
            guard gen == generation, state == .finalizing else { return }
            if lateToast == nil, Date().timeIntervalSince(began) >= textLateAfter {
                app.audio.sounds.playLongRecordingWarning()
                LocalNotifier.post(.textLate)
                lateToast = app.toasts.show(RecordingLimits.textLateMessage, duration: 24 * 60 * 60)
            }
        }
        guard gen == generation, state == .finalizing, !Task.isCancelled else { return }
        app.audio.sounds.playError()
        fail(VoiceTurnController.transcriptionSlowMessage)
    }

    private func complete(_ sid: String, content: String) {
        guard state == .finalizing else { return }
        sseTask?.cancel()
        state = .idle
        callbacks.finished(sid, content)
    }

    // MARK: Interruptions, cancel

    /// Resume after an interruption (the button reads "Resume").
    func resume() {
        guard state == .recording, isInterrupted, let recorder, let app else { return }
        do {
            try app.audio.session.reactivate()
            try recorder.resume()
            endInterruption()
        } catch {
            app.toasts.show("The microphone could not restart. Try again in a moment.", duration: 8)
        }
    }

    func systemInterruptionBegan() {
        holdForInterruption("Recording paused — another app took the microphone (phone call?). Everything up to the interruption is saved. Press Resume to continue.")
    }

    /// The headphones' mic went away (#423): hold rather than record from the
    /// phone's mic; the microphone keeps running, so Resume needs no restart.
    /// - Returns: whether the recording was paused now.
    @discardableResult
    func headsetMicLost() -> Bool {
        holdForInterruption("Recording paused — the headphones’ microphone disconnected. Everything up to here is saved. Press Resume to continue.",
                            keepCapture: true)
    }

    /// Also when the microphone could not restart after a route change (M15).
    /// - Parameter keepCapture: drop samples but keep the microphone running.
    /// - Returns: whether this began a hold.
    @discardableResult
    private func holdForInterruption(_ message: String, keepCapture: Bool = false) -> Bool {
        guard state == .recording, let app else { return false }
        guard !isInterrupted else {
            // A call during a lost-headset hold: capture stops now (no second alert).
            if holdKeepsCapture && !keepCapture {
                recorder?.interrupt()
                holdKeepsCapture = false
            }
            return false
        }
        holdKeepsCapture = keepCapture
        if keepCapture { recorder?.pause() } else { recorder?.interrupt() }
        isInterrupted = true
        app.audio.sounds.playInterruptionAlert()
        interruptionToast = app.toasts.show(message, duration: 24 * 60 * 60)
        LocalNotifier.post(.recordingPaused)
        return true
    }

    func systemInterruptionEnded() {
        if state == .recording && isInterrupted { app?.audio.sounds.playInterruptionAlert() }
    }

    private func endInterruption() {
        isInterrupted = false
        holdKeepsCapture = false
        if let id = interruptionToast { app?.toasts.dismiss(id) }
        interruptionToast = nil
        LocalNotifier.withdraw(.recordingPaused)
    }

    /// The form went away for good (web: unmount; `DictationLifetime`, #753).
    /// - Recording: capture stops at once, the unfinished piece is queued with
    ///   the others, and nothing is finalized: the Voice page's recovery banner
    ///   offers the recording. Once the server has every chunk the session is
    ///   released, so it is offered at once. A recording under
    ///   `VoiceRecorder.shortestKeptRecording` with no earlier piece is
    ///   discarded. A session continued meanwhile is left alone.
    /// - Starting: no recording starts, and the session made for it is discarded.
    /// - Finalizing: the Stop already on its way finishes, and its transcript is
    ///   saved in the form's draft, as before.
    /// - Returns: the left recording's task (tests await it), when one was left.
    @discardableResult
    func leave() -> Task<RecordingLeft, Never>? {
        switch state {
        case .recording:
            guard let app, let recorder else {
                cancel()
                return nil
            }
            generation += 1
            let api = app.api
            let callbacks = callbacks
            let left = recorder.leave(
                release: { sid in
                    await callbacks.left()
                    _ = try? await api.data(for: .streamingRelease(sid))
                },
                discard: { sid in _ = try? await api.data(for: .streamingDiscard(sid)) })
            [sseTask, flowTask, tickTask].forEach { $0?.cancel() }
            app.audio.session.deactivate()
            if app.audio.activeDictation === self { app.audio.activeDictation = nil }
            endInterruption()
            reset()
            callbacks.failed(nil, false)
            return left
        case .initializing:
            // The start flow sees the new generation and discards its session.
            generation += 1
            state = .idle
            callbacks.failed(nil, false)
            return nil
        case .finalizing, .idle, .error:
            return nil
        }
    }

    /// Everything stops at once, and the segment not yet cut is dropped. Stored
    /// chunks stay on the server. (A sign-out leaves a running recording,
    /// `leave()`, and cancels only what is not recording.)
    func cancel() {
        generation += 1
        recorder?.cancel()
        [sseTask, flowTask, tickTask].forEach { $0?.cancel() }
        if isActive { app?.audio.session.deactivate() }
        if app?.audio.activeDictation === self { app?.audio.activeDictation = nil }
        endInterruption()
        reset()
    }

    /// "Error - Retry" press.
    func clearError() {
        if state == .error { state = .idle }
    }

    private func reset() {
        state = .idle
        sessionId = nil
        recorder = nil
    }

    /// The server took no more of this recording (past what one recording may
    /// hold, `ChunkUploader.onLimit`): said in its words, then stopped and
    /// finalized with the chunks it holds, so the text comes as after Stop (web
    /// `useStreamingTranscription` at the same refusal). The whole recording
    /// stays for "Save audio". Found at Stop, it is only said.
    func reachedLimit(_ message: String) {
        guard state == .recording || state == .finalizing, let app else { return }
        app.audio.sounds.playError()
        app.toasts.show(message, duration: 10)
        if state == .recording { stop() }
    }

    /// Nothing more can be recorded into the session: the server could not read
    /// its audio, or another device goes on with it or ended it (A.247). It
    /// stops as when the form goes away, so the unfinished piece is kept with
    /// the others, and nothing is finalized. The message says what becomes of it.
    private func cannotGoOn(_ message: String, isOver: Bool = false) {
        guard state == .recording, let recorder, let app else { return }
        generation += 1
        let api = app.api
        recorder.leave(release: { sid in _ = try? await api.data(for: .streamingRelease(sid)) },
                       discard: { sid in _ = try? await api.data(for: .streamingDiscard(sid)) })
        app.audio.session.deactivate()
        if app.audio.activeDictation === self { app.audio.activeDictation = nil }
        endInterruption()
        app.audio.sounds.playError()
        LocalNotifier.post(.recordingStopped, body: message)
        fail(message, isOver: isOver)
    }

    private func fail(_ message: String, isOver: Bool = false) {
        sseTask?.cancel()
        tickTask?.cancel()
        state = .error
        if isOver { callbacks.over() }
        callbacks.failed(message, false)
    }
}

/// Held in the writing form's state next to its dictation: SwiftUI releases it
/// when the form goes away for good (popped, its sheet closed, replaced), and
/// then the dictation leaves (#753). A tab switch, a screen pushed over the
/// form, a dialog over it or a scroll keep the state, so the recording goes on
/// there, as Voice does.
final class DictationLifetime {
    private let ended: @MainActor () -> Void

    init(ended: @escaping @MainActor () -> Void) {
        self.ended = ended
    }

    deinit {
        let ended = ended
        Task { @MainActor in ended() }
    }
}
