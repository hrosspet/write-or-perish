import AVFoundation
import os

/// The live recorder: a PCM source (microphone, or the Debug file) → converter →
/// fMP4 writer → persisted upload queue. Used by voice mode and, from M2's
/// writing form, by dictation (design doc §8 "Dictation"). Stop, leave and
/// cancel end a recording: Stop queues everything and settles the uploads for
/// finalize; leave queues everything for recovery (#753); cancel drops the
/// segment not yet cut.
///
/// Pauses keep the capture running and drop the samples (map C §8.5: the audio
/// session stays alive, so a lock-screen resume works); a system interruption
/// stops capture, and `resume()` restarts it. Timestamps stay continuous, so a
/// pause needs no new initialization segment. If the writer died (media
/// services reset), a new one goes on at once, or at `resume()`: its first chunk
/// carries `ftyp` and the server opens a subsession (#124). What was in no piece
/// is lost, and said (`onGap`, #1089).
///
/// A live conversation runs along with the recording (`startAlong`,
/// docs/LIVE-CALL.md): both take the same microphone's sound. While it goes on
/// the chunks are only stored; whatever happens to it, the recording has what was
/// said since the last answer, and goes on as any other (`goOn`).
@MainActor
final class VoiceRecorder: VoiceRecording {
    var onSourceEnded: (() -> Void)?
    var onFatal: ((String) -> Void)?
    var onLimit: ((String) -> Void)?
    var onSourceFailed: (() -> Void)?
    var onGap: ((_ seconds: Double, _ place: RecordingGap) -> Void)?
    var onEncoderStopped: (() -> Void)?
    /// Sees every chunk in order (dictation keeps a local copy for "Save audio").
    var chunkObserver: ((RecordedChunk) -> Void)?

    private let uploader: ChunkUploader
    private let debugFile: URL?
    private var source: PCMSource?
    private var writer: FMP4SegmentWriter?
    private var sessionId: String?
    private var uploadURL: URL?
    private var elapsedOffset: Double = 0
    private var secondsBeforeWriter: Double = 0
    private let gate = SampleGate()
    /// One per recording (`begin`, `leave`): a recording left behind finishes
    /// its own chunks while the next one starts (#753).
    private var inbox = ChunkInbox()
    private let log = Logger(subsystem: "org.loore.app", category: "recorder")
    private let recordingLog: RecordingLog
    /// #388: a continued recording keeps its chunks on the phone until its claim
    /// answered (`releaseHeldChunks`). The uploader is not opened before, so
    /// nothing reaches the server while another device is the session's writer.
    private var holdingChunks = false
    /// The index the writer numbers from while holding (the listed chunk count);
    /// the claim's index replaces it, and the difference is added to every chunk.
    private var heldFirstIndex = 0
    private var indexShift = 0
    /// Which recording owns each session on this phone (#753 review). Every
    /// start takes a new token, in any recorder (Voice's, a dictation's). A
    /// recording left mid-way keeps its token until its uploads settle; its
    /// clean-up (forget, release, discard) runs only if the token is still the
    /// session's, so it never touches a session continued meanwhile.
    private static var owners: [String: UUID] = [:]
    private var ownerToken: UUID?

    /// What a live conversation makes of this recording; nil: an ordinary one.
    private enum Live {
        /// It goes on: the sound is only stored.
        case live
        /// Stop was pressed: the server ends the session with its answer.
        case stopping
        /// The recording goes on without it, or was given Stop.
        case alone
    }
    private var live: Live?
    /// The last piece is on its way out of the writer (`endSound`).
    private var finishing: Task<Void, Never>?
    /// Who waits until the chunks before a number are queued.
    private var waiting: [(before: Int, told: CallLater<Bool>)] = []
    /// One past the highest chunk that was queued.
    private var queued = 0
    var onDiscard: ((String) -> Void)?
    /// When encoders of this recording failed.
    private var failures: [Date] = []
    /// Seconds that are in no piece, and nobody was told.
    private var unsaid = 0.0
    /// Those before a live conversation's last turn: they are in the thread once it is
    /// answered. If it is refused, the recording has to say it all.
    private var unsaidBefore = 0.0
    /// And of the failed writer's.
    private var missingBefore = 0.0
    private var isHeldForEncoder = false
    /// INTRODUCED HEURISTICS (#1089). A shorter gap isn't said: about as much stays in the
    /// encoder anyway. And after so many failures within so many seconds no new one is
    /// tried: the recording is held.
    static let shortestGap = 0.5
    static let failuresAllowed = (count: 3, within: 30.0)

    /// INTRODUCED HEURISTIC (#753 review): the least audio a recording left
    /// mid-way keeps when it has no earlier piece (none cut yet, not a
    /// continued session). Below it the leave is taken as a Record tapped by
    /// accident: the session is discarded as before #753, so Voice does not
    /// offer it and Text mode does not transcribe it. 2 s tells a tap followed
    /// by Back from a spoken sentence. Peter's call (PR #764).
    static let shortestKeptRecording: Double = 2

    init(uploader: ChunkUploader? = nil, debugFile: URL? = nil, recordingLog: RecordingLog = .shared) {
        self.uploader = uploader ?? .shared
        self.debugFile = debugFile
        self.recordingLog = recordingLog
    }

    var elapsed: Double {
        elapsedOffset + secondsBeforeWriter + (writer?.secondsWritten ?? 0)
    }

    var isRecording: Bool { source != nil }

    func start(sessionId: String, uploadURL: URL, firstChunkIndex: Int, elapsedOffset: Double) throws {
        try begin(sessionId: sessionId, uploadURL: uploadURL, firstChunkIndex: firstChunkIndex,
                  elapsedOffset: elapsedOffset, holdChunks: false)
    }

    func startHoldingChunks(sessionId: String, uploadURL: URL, firstChunkIndex: Int,
                            elapsedOffset: Double) throws {
        try begin(sessionId: sessionId, uploadURL: uploadURL, firstChunkIndex: firstChunkIndex,
                  elapsedOffset: elapsedOffset, holdChunks: true)
    }

    func startAlong(sessionId: String, uploadURL: URL, source: PCMSource) throws {
        try begin(sessionId: sessionId, uploadURL: uploadURL, firstChunkIndex: 0, elapsedOffset: 0,
                  holdChunks: false, source: source)
        live = .live
    }

    func releaseHeldChunks(firstChunkIndex: Int) {
        guard holdingChunks, let sessionId, let uploadURL else { return }
        holdingChunks = false
        // Past the pieces of the session still queued on this phone, if any (#754).
        let first = uploader.open(sessionId: sessionId, uploadURL: uploadURL, firstIndex: firstChunkIndex)
        indexShift = first - heldFirstIndex
        recordingLog.note("claim answered: chunks from \(firstChunkIndex)"
                          + (first == firstChunkIndex ? "" : "; this phone still holds earlier ones, so from \(first)"))
        drainInbox()
        // It was held before the screen could say so: until the claim is answered, it only starts.
        if isHeldForEncoder {
            DispatchQueue.main.async { [weak self] in
                MainActor.assumeIsolated { if self?.isHeldForEncoder == true { self?.onEncoderStopped?() } }
            }
        }
    }

    private func begin(sessionId: String, uploadURL: URL, firstChunkIndex: Int, elapsedOffset: Double,
                       holdChunks: Bool, source given: PCMSource? = nil) throws {
        cancel()
        inbox = ChunkInbox()
        queued = 0
        (failures, unsaid, unsaidBefore, missingBefore, isHeldForEncoder) = ([], 0, 0, 0, false)
        self.sessionId = sessionId
        let token = UUID()
        ownerToken = token
        Self.owners[sessionId] = token
        self.uploadURL = uploadURL
        self.elapsedOffset = elapsedOffset
        secondsBeforeWriter = 0
        holdingChunks = holdChunks
        heldFirstIndex = firstChunkIndex
        indexShift = 0
        uploader.onFatal = { [weak self] sid, message in
            guard let self, sid == self.sessionId else { return }
            self.onFatal?(message)
        }
        uploader.onLimit = { [weak self] sid, message in
            guard let self, sid == self.sessionId else { return }
            self.onLimit?(message)
        }
        if !holdChunks {
            indexShift = uploader.open(sessionId: sessionId, uploadURL: uploadURL, firstIndex: firstChunkIndex)
                - firstChunkIndex
        }
        recordingLog.note("recorder start: session \(sessionId.prefix(8)), first chunk \(firstChunkIndex)"
                          + (holdChunks ? " (held until the claim answers)" : ""))
        writer = try makeWriter(firstIndex: firstChunkIndex)
        let source = given ?? makeSource()
        let converter = PCMConverter()
        let gate = gate
        source.onBuffer = { [weak self] buffer in
            guard gate.isOpen, let out = converter.convert(buffer) else { return }
            self?.currentWriter.withLock { $0 }?.append(out)
        }
        source.onEnd = { [weak self] in self?.onSourceEnded?() }
        gate.set(open: true)
        do {
            try source.start()
        } catch {
            gate.set(open: false)
            writer = nil
            releaseOwnership()
            throw error
        }
        self.source = source
    }

    /// This recorder no longer records its session (stopped, cancelled).
    private func releaseOwnership() {
        if let sessionId, let ownerToken, Self.owners[sessionId] == ownerToken {
            Self.owners[sessionId] = nil
        }
        ownerToken = nil
    }

    /// Read from the capture thread, replaced on the main actor.
    nonisolated private let currentWriter = OSAllocatedUnfairLock<FMP4SegmentWriter?>(initialState: nil)

    private func makeWriter(firstIndex: Int) throws -> FMP4SegmentWriter {
        #if DEBUG
        if refusesEncoders { throw FMP4SegmentWriter.WriterError.encoderUnavailable }
        #endif
        let inbox = inbox
        let writer = try FMP4SegmentWriter(firstChunkIndex: firstIndex, realTime: true, onFailure: { error in
            DispatchQueue.main.async { [weak self] in
                MainActor.assumeIsolated { self?.encoderFailed(error) }
            }
        }, onChunk: { chunk in
            inbox.push(chunk)
            DispatchQueue.main.async { [weak self] in
                MainActor.assumeIsolated { self?.drainInbox() }
            }
        })
        currentWriter.withLock { $0 = writer }
        return writer
    }

    // MARK: The encoder fails (#1089)

    /// It has stopped working: a new one goes on. While nothing is recorded (paused, muted)
    /// the next `resume` or `mute(false)` makes it.
    private func encoderFailed(_ error: String) {
        recordingLog.note("the encoder has failed (\(error))")
        guard source != nil, gate.isOpen, writerFailed, !renewWriter() else { return }
        if !isOnlyStored { hold() }
    }

    /// Nothing can be recorded for now. Not beside a live conversation: it goes on with the
    /// microphone they share, and its words don't come from here.
    private func hold() {
        isHeldForEncoder = true
        interrupt()
        onEncoderStopped?()
    }

    /// A new stream after the one that has failed. `isAsked`: the recording needs it now
    /// (Resume, or it goes on alone), however often others have failed.
    private func renewWriter(isAsked: Bool = false) -> Bool {
        failures.removeAll { $0.timeIntervalSinceNow < -Self.failuresAllowed.within }
        failures.append(Date())
        let missing = secondsMissing
        guard isAsked || failures.count < Self.failuresAllowed.count,
              let new = try? makeWriter(firstIndex: nextIndex) else {
            recordingLog.note("no new encoder")
            return false
        }
        secondsBeforeWriter += writer?.secondsWritten ?? 0
        writer = new
        (unsaid, missingBefore) = (unsaid + missing, 0)
        recordingLog.note("a new encoder; \(String(format: "%.1f", missing)) s are missing")
        sayGap(.goesOn)
        return true
    }

    /// Of a writer that has failed: the seconds that are in no piece, since the last turn.
    private var secondsMissing: Double {
        guard let writer, writer.hasFailed else { return 0 }
        return max(0, writer.secondsNotOut - missingBefore)
    }

    /// Beside a live conversation nothing is said: its words don't come from here. If the
    /// recording has to go on alone, it is said then (`goOn`).
    private func sayGap(_ place: RecordingGap) {
        guard !isOnlyStored, unsaid >= Self.shortestGap else { return }
        onGap?(unsaid, place)
        unsaid = 0
    }

    /// After Stop: whether the last sound came out.
    private func sayEnd() {
        let missing = secondsMissing
        if missing > 0 { recordingLog.note("the last \(String(format: "%.1f", missing)) s are missing") }
        let isWithin = unsaid >= Self.shortestGap
        unsaid += missing
        sayGap(isWithin ? .within : .end)
    }

    /// The web's sentence (`useStreamingTranscription`), and the same for the end.
    static func gapMessage(_ seconds: Double, _ place: RecordingGap) -> String {
        let whole = max(1, Int(seconds.rounded()))
        let long = whole == 1 ? "1 second" : whole < 90 ? "\(whole) seconds" : "\(Int((seconds / 60).rounded())) minutes"
        switch place {
        case .goesOn: return "The recording stopped for about \(long) and goes on now. What you said in that time was not recorded."
        case .end: return "The recording stopped about \(long) before the end. What you said in that time was not recorded."
        case .within: return "About \(long) of what you said \(whole == 1 ? "was" : "were") not recorded."
        }
    }

    static let encoderStoppedMessage = "Recording paused — the phone stopped recording. Press Resume to continue."

    #if DEBUG
    /// The next ones can't be made.
    var refusesEncoders = false
    /// As when the encoder fails by itself.
    func breakEncoder() { writer?.breakDown() }
    #endif

    private func makeSource() -> PCMSource {
        #if DEBUG
        if let debugFile { return AudioFileSource(url: debugFile) }
        #endif
        let mic = MicrophoneSource()
        mic.onFailure = { [weak self] _ in
            self?.interrupt()
            self?.onSourceFailed?()
        }
        return mic
    }

    private func drainInbox() {
        guard let sessionId, !holdingChunks else { return }
        queued = max(queued, drain(inbox, sessionId: sessionId, indexShift: indexShift, storeOnly: isOnlyStored))
        let known = waiting.filter { $0.before <= queued }
        waiting.removeAll { $0.before <= queued }
        known.forEach { $0.told.set(true) }
    }

    /// One past the highest chunk that was queued now (0: none).
    @discardableResult
    private func drain(_ inbox: ChunkInbox, sessionId: String, indexShift: Int, storeOnly: Bool) -> Int {
        var next = 0
        for var chunk in inbox.popAll() {
            chunk.index += indexShift
            recordingLog.note("chunk \(chunk.index): \(String(format: "%.1f", chunk.duration)) s, \(chunk.data.count / 1024) KB")
            chunkObserver?(chunk)
            uploader.enqueue(sessionId: sessionId, chunk: chunk, storeOnly: storeOnly)
            next = max(next, chunk.index + 1)
        }
        return next
    }

    func pause() {
        recordingLog.note("recorder pause (samples dropped, microphone on)")
        gate.set(open: false)
        writer?.flush()
        if debugFile != nil { source?.pause() }
    }

    func resume() throws {
        guard let source else { return }
        if writer == nil || writerFailed {
            // The old writer is gone (media services reset): a new stream.
            guard renewWriter(isAsked: true) else { throw FMP4SegmentWriter.WriterError.encoderUnavailable }
        }
        isHeldForEncoder = false
        try source.resume()
        gate.set(open: true)
        recordingLog.note("recorder resume")
        sayGap(.goesOn)
    }

    func interrupt() {
        recordingLog.note("recorder interrupt (microphone stopped)")
        gate.set(open: false)
        writer?.flush()
        source?.pause()
    }

    // MARK: Along with a live conversation

    /// The recording as the live conversation knows it.
    var along: CallAlong? { live == nil ? nil : sessionId.map { RecorderAlong(self, sessionId: $0) } }
    fileprivate func isAlong(_ sessionId: String) -> Bool { live != nil && self.sessionId == sessionId }
    /// A live conversation runs along, or ran.
    var ranAlong: Bool { live != nil }
    /// Stop was pressed, and the conversation hasn't said yet how it goes on.
    var isStoppedAlong: Bool { live == .stopping }
    /// Its words come from the conversation.
    private var isOnlyStored: Bool { live == .live || live == .stopping }

    /// The recording is cut here: the number of the chunk that begins now.
    fileprivate func cut() -> Int { (writer?.cut() ?? 0) + indexShift }

    /// The same for a turn: it has what was said until now, also what is in no piece.
    fileprivate func cutForTurn() -> Int {
        if gate.isOpen, writerFailed { _ = renewWriter() }
        (unsaid, unsaidBefore) = (0, unsaidBefore + unsaid + secondsMissing)
        if let writer, writer.hasFailed { missingBefore = writer.secondsNotOut }
        return cut()
    }

    fileprivate func turnAnswered() { unsaidBefore = 0 }

    /// Stop: nothing more is recorded. True when the last piece is queued.
    fileprivate func endSound() -> CallLater<Bool> {
        live = .stopping
        gate.set(open: false)
        source?.stop()
        source = nil
        let done = CallLater<Bool>()
        guard let writer else { done.set(true); return done }
        let finishing = Task { await writer.finish() }
        self.finishing = finishing
        Task { [weak self] in
            await finishing.value
            self?.drainInbox()
            done.set(true)
        }
        return done
    }

    /// Everything recorded until now is on the server, or was given up for now.
    fileprivate func saved() -> CallLater<Bool> {
        let done = CallLater<Bool>()
        guard let sessionId else { done.set(false); return done }
        let before = cut()
        let isQueued = CallLater<Bool>()
        isQueued.then { [uploader] _ in Task { done.set(await uploader.sent(sessionId: sessionId)) } }
        if before <= queued { isQueued.set(true) } else { waiting.append((before, isQueued)) }
        return done
    }

    /// Muted: nothing is recorded, the microphone stays.
    func mute(_ on: Bool) {
        guard source != nil else { return }
        gate.set(open: !on)
        if on { writer?.flush() } else { needEncoder() }
    }

    /// The sound is gone for a moment (a phone call): what there is goes out.
    func flush() { writer?.flush() }

    /// The live conversation ended, the recording goes on as any other does.
    func goOn(isEnding: Bool = false) {
        guard live != nil else { return }
        live = .alone
        (unsaid, unsaidBefore) = (unsaid + unsaidBefore, 0)
        // Paused: said at Resume. At Stop: with what else is missing (`sayEnd`).
        guard !isEnding, source != nil, gate.isOpen else { return }
        needEncoder()
        sayGap(.goesOn)
    }

    private func needEncoder() {
        guard writerFailed, !renewWriter(isAsked: true), !isOnlyStored else { return }
        hold()
    }

    /// The live conversation ended in the thread. Nothing is finalized; what is
    /// queued is still sent (the server drops what it doesn't need), and stays on the
    /// phone until then.
    func over() {
        guard let left = detach() else { return cancel() }
        recordingLog.note("recorder: the live conversation is over")
        Task { @MainActor in
            await queueRest(left)
            let outcome = await uploader.settle(sessionId: left.sessionId)
            guard Self.owners[left.sessionId] == left.token else { return }
            Self.owners[left.sessionId] = nil
            // Ended by Stop's answer before its last piece came: the words are in the thread.
            if outcome.failed.isEmpty || outcome.fatalMessage != nil || outcome.isEnded {
                uploader.forget(sessionId: left.sessionId)
            }
        }
    }

    /// Another recording may begin on this recorder while this one is still being sent.
    func stop() async -> ChunkUploader.Outcome {
        gate.set(open: false)
        source?.stop()
        source = nil
        let inbox = inbox, sessionId = sessionId, indexShift = indexShift, token = ownerToken, held = holdingChunks
        let writer = writer, finishing = finishing, storeOnly = isOnlyStored
        self.finishing = nil
        await finishing?.value
        if let writer { await writer.finish() }
        if held {
            // Stopped before the claim answered (the turn does not allow it):
            // nothing was sent, nothing is finalized (#388).
            cancel()
            return ChunkUploader.Outcome(produced: 0, stored: 0, failed: [],
                                         fatalMessage: VoiceTurnController.claimFailedMessage,
                                         prior: heldFirstIndex)
        }
        guard let sessionId else {
            return ChunkUploader.Outcome(produced: 0, stored: 0, failed: [], fatalMessage: nil)
        }
        if ownerToken == token {
            drainInbox()
            sayEnd()
        } else {
            drain(inbox, sessionId: sessionId, indexShift: indexShift, storeOnly: storeOnly)
        }
        let outcome = await uploader.settle(sessionId: sessionId)
        recordingLog.note("recorder stop: \(outcome.produced) chunks produced, \(outcome.stored) stored, failed \(outcome.failed)")
        guard ownerToken == token else { return outcome }
        self.writer = nil
        currentWriter.withLock { $0 = nil }
        live = nil
        releaseOwnership()
        return outcome
    }

    func cancel() {
        if source != nil { recordingLog.note("recorder cancel") }
        gate.set(open: false)
        source?.stop()
        source = nil
        writer = nil
        currentWriter.withLock { $0 = nil }
        live = nil
        finishing = nil
        waiting = []
        if holdingChunks {
            // Never sent: a continue whose claim failed or was abandoned (#388).
            _ = inbox.popAll()
            holdingChunks = false
        }
        if let sessionId { uploader.close(sessionId: sessionId) }
        releaseOwnership()
    }

    /// Leaving mid-recording (the Voice screen or the writing form went away,
    /// #753): capture stops, and the unfinished segment is cut and queued with
    /// the others, as Stop does, so recovery gets everything that was said.
    /// Nothing is finalized. `cancel()` dropped that segment: up to 15 s.
    ///
    /// The recorder is free for a new recording at once; the returned task
    /// finishes this one (its writer, inbox and session go with it) and says
    /// what became of it. Then, unless a recorder on this phone has opened the
    /// session again meanwhile (`.reopened`), its upload state is forgotten and
    /// - `discard` is called for a recording under `shortestKeptRecording`
    ///   with no earlier piece (`.empty`, as before #753);
    /// - `release` is called once the server has every piece (`.stored`).
    /// Chunks still on the phone stay queued (`.pending`). A continued
    /// recording still held for its claim sends nothing (#388), and nothing
    /// running is only cancelled: `.nothing`.
    @discardableResult
    func leave(release: @escaping @MainActor (String) async -> Void,
               discard: @escaping @MainActor (String) async -> Void) -> Task<RecordingLeft, Never> {
        guard source != nil || live == .stopping, !holdingChunks, let rest = detach() else {
            cancel()
            return Task { .nothing }
        }
        recordingLog.note("recorder leave: the unfinished segment is queued")
        let (sessionId, token) = (rest.sessionId, rest.token)
        let uploader = uploader
        let recordingLog = recordingLog
        let recorded = rest.recorded
        // Worth keeping: an earlier piece (cut already, or a continued session,
        // which numbers after its stored chunks), or enough audio not cut yet.
        let keep = (rest.writer?.nextChunkIndex ?? 0) > 0 || recorded >= Self.shortestKeptRecording
        return Task { @MainActor in
            let left: RecordingLeft
            if keep {
                await queueRest(rest)
                let outcome = await uploader.settle(sessionId: sessionId)
                recordingLog.note("recorder left: \(outcome.produced) chunks produced, \(outcome.stored) stored, failed \(outcome.failed)")
                if outcome.fatalMessage != nil || outcome.produced == 0 {
                    // Nothing queued at all: the queue was deleted meanwhile (sign-out).
                    left = .nothing
                } else {
                    left = outcome.failed.isEmpty ? .stored(sessionId: sessionId) : .pending(sessionId: sessionId)
                }
            } else {
                recordingLog.note("recorder left: \(String(format: "%.1f", recorded)) s, not kept")
                left = .empty(sessionId: sessionId)
            }
            // Opened again on this phone while the uploads settled (Continue
            // recording): the session is that recording's now.
            guard Self.owners[sessionId] == token else {
                recordingLog.note("recorder left: the session was opened again; left as it is")
                return .reopened(sessionId: sessionId)
            }
            Self.owners[sessionId] = nil
            switch left {
            case .empty:
                uploader.forget(sessionId: sessionId)
                await discard(sessionId)
            case .stored:
                uploader.forget(sessionId: sessionId)
                await release(sessionId)
            case .pending, .nothing, .reopened:
                break
            }
            return left
        }
    }

    /// What is left of a recording that this recorder has let go of.
    private struct Rest {
        var sessionId: String
        var token: UUID
        var writer: FMP4SegmentWriter?
        var finishing: Task<Void, Never>?
        var inbox: ChunkInbox
        var shift: Int
        var recorded: Double
        var storeOnly: Bool
    }

    /// Capture stops, and the recorder is free for a new recording. A chunk the
    /// writer hands over from now on lands in its own inbox, never in the next
    /// recording's. The session stays the rest's (its token) until it is done with.
    private func detach() -> Rest? {
        guard let sessionId, let token = ownerToken else { return nil }
        gate.set(open: false)
        source?.stop()
        source = nil
        let rest = Rest(sessionId: sessionId, token: token, writer: writer, finishing: finishing, inbox: inbox,
                        shift: indexShift, recorded: secondsBeforeWriter + (writer?.secondsWritten ?? 0),
                        storeOnly: isOnlyStored)
        writer = nil
        currentWriter.withLock { $0 = nil }
        inbox = ChunkInbox()
        live = nil
        finishing = nil
        waiting = []
        self.sessionId = nil
        ownerToken = nil
        return rest
    }

    private func queueRest(_ rest: Rest) async {
        await rest.finishing?.value
        if let writer = rest.writer { await writer.finish() }
        for var chunk in rest.inbox.popAll() {
            chunk.index += rest.shift
            recordingLog.note("chunk \(chunk.index): \(String(format: "%.1f", chunk.duration)) s, \(chunk.data.count / 1024) KB (left)")
            uploader.enqueue(sessionId: rest.sessionId, chunk: chunk, storeOnly: rest.storeOnly)
        }
    }

    func forget(sessionId: String) {
        uploader.forget(sessionId: sessionId)
        if self.sessionId == sessionId { self.sessionId = nil }
    }

    private var nextIndex: Int { writer?.nextChunkIndex ?? 0 }
    private var writerFailed: Bool { writer?.hasFailed ?? true }
}

/// The recording a live conversation runs along with, one per conversation: one that
/// was left asks nothing of the next.
@MainActor
private final class RecorderAlong: CallAlong {
    let sessionId: String
    private weak var recorder: VoiceRecorder?
    private var last = 0

    init(_ recorder: VoiceRecorder, sessionId: String) {
        self.recorder = recorder
        self.sessionId = sessionId
    }

    private var mine: VoiceRecorder? {
        recorder?.isAlong(sessionId) == true ? recorder : nil
    }

    func next() -> CallLater<Int> {
        if let mine { last = mine.cutForTurn() }
        return CallLater(last)
    }

    func answered() { mine?.turnAnswered() }
    func stop() -> CallLater<Bool> { mine?.endSound() ?? CallLater(true) }
    func saved() -> CallLater<Bool> { mine?.saved() ?? CallLater(false) }
    func discard() { recorder?.onDiscard?(sessionId) }
}

/// Open/closed flag read on the capture thread.
final class SampleGate: @unchecked Sendable {
    private let lock = NSLock()
    private var open = false

    var isOpen: Bool {
        lock.lock()
        defer { lock.unlock() }
        return open
    }

    func set(open value: Bool) {
        lock.lock()
        open = value
        lock.unlock()
    }
}

/// Chunks produced on the writer's queue, handed to the main actor in order.
final class ChunkInbox: @unchecked Sendable {
    private let lock = NSLock()
    private var items: [RecordedChunk] = []

    func push(_ chunk: RecordedChunk) {
        lock.lock()
        items.append(chunk)
        lock.unlock()
    }

    func popAll() -> [RecordedChunk] {
        lock.lock()
        defer { lock.unlock() }
        let out = items
        items = []
        return out.sorted { $0.index < $1.index }
    }
}
