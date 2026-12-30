import Foundation
import Observation
import os

/// One voice conversation (the native `useVoiceSession`): recording → upload →
/// finalize → transcript → reply node → TTS chunks → queue, turn after turn.
///
/// States follow map C §8.5; the Voice screen reads `phase` (the web's four).
/// Audio never stops between the record tap and the end of the reply: the
/// thinking cue starts before the mic stops and whenever the queue drains
/// while TTS is still generating (design doc §9.4), so the app keeps running
/// with the phone locked.
///
/// Every async continuation checks `generation`: cancel and continue bump it,
/// so late answers from an abandoned turn change nothing.
///
/// Where the account has it, a recording is a live conversation (`live`,
/// docs/LIVE-CALL.md): the press on Record starts both, and Loore answers in the
/// pauses. For this controller that is one long `.recording`; Stop is answered as it
/// always was, and whatever breaks, the recording goes on as today's (`liveOver`).
@MainActor
@Observable
final class VoiceTurnController {
    enum State: Equatable {
        case idle
        case starting
        case recording
        case stopping
        case transcribing
        case awaitingAudio
        case playing
        /// The queue ran out while more audio is being generated.
        case draining
        case done
    }

    /// The web Voice page's phases.
    enum Phase: Equatable { case ready, recording, processing, playback }

    // MARK: Observable state

    private(set) var state: State = .idle {
        // The approval dialog waits for the reply's audio to end (or for any
        // turn in progress to settle) before it opens by itself.
        didSet {
            if !recordingRuns { ledBack = false }
            if state != oldValue { openApprovalDialogIfDue() }
        }
    }
    private(set) var isPaused = false
    private(set) var isInterrupted = false
    /// Red dot on the ready screen, cleared after 3 s (web `hasError`).
    private(set) var hasError = false
    private(set) var elapsed: Double = 0
    /// Final reply of the last turn (for the proposal card and "Text Mode").
    private(set) var lastReplyNodeId: Int?
    private(set) var replyContent: String?
    private(set) var toolCallsMeta: [ToolCallMeta]?
    private(set) var threadParentId: Int?
    /// The server refused to start because AI usage is `none` (`ai_usage_none`),
    /// or a turn met a thread too long for another reply (`thread_too_long`,
    /// #648): the Voice screen shows why instead of the record button.
    private(set) var aiBlock: VoiceAIBlock?
    /// The thread is getting long (#648): a calm line above the record button.
    private(set) var lengthNotice = false
    /// The refusal's sentence being said (#648, #651), and which one is the latest.
    @ObservationIgnored private var speechTask: Task<Void, Never>?
    @ObservationIgnored private var speechToken = 0
    /// Between an interim node's audio and its continuation's first chunk.
    private(set) var awaitingNextNode = false

    // MARK: The live conversation (docs/LIVE-CALL.md)

    /// The live conversation of each recording; nil: there is none in this app.
    @ObservationIgnored var live: VoiceLive? { didSet { listenToLive() } }
    var isLive: Bool { live?.isOn == true }
    /// The person muted the microphone (or paused from the lock screen).
    var isMuted: Bool { isLive ? live?.isMuted == true : isPaused && !isInterrupted }
    /// Counted up when something said is only in an interrupted recording, which can
    /// be offered now.
    private(set) var interruptedLeft = 0
    @ObservationIgnored private var liveEntryNoted = false
    /// How much of this recording was the live conversation's: answered, for the most
    /// part, so its length is no reason for a warning.
    @ObservationIgnored private var secondsLive: Double = 0
    /// It gave way to the recording, and the screen has said that Loore answers after Stop:
    /// the server is told, so that the usual reply comes.
    @ObservationIgnored private var liveGaveWay = false

    // MARK: The closing turn (docs/LIVE-CALL.md)

    /// After Stop in a live conversation that Loore took part in, its reply is no answer to
    /// be waited for: Record is back at once, a quiet line says that Loore notes this down,
    /// and its few closing words are said and shown when they come. The server decides
    /// whether it is so (`closing`); from Stop until it has, what the conversation knows
    /// counts (`VoiceLive.hasAnswered`).
    private(set) var isClosing = false
    /// What the server says of it (the rules are the web's).
    private var closing: ClosingTurn?
    /// The closing turn is still being made: also after its words were said, while Loore
    /// notes things down in silence.
    var isNoting: Bool { isClosing && closing?.isNoting != false }
    /// Its words, without the changes it proposes (those are cards). They are there before
    /// it has noted everything down.
    var closingText: String? {
        let text = ProposalParser.stripProposalSections(closing?.text)
        return text.isEmpty ? nil : text
    }
    /// The end of the conversation is still on its way to the server, or its last words come
    /// from the recording. Record is not there yet: nothing could be recorded.
    var isHandingOver: Bool { isClosing && (state == .stopping || state == .transcribing) }
    /// Record stands where Stop was, and is there at once: the second tap of a double tap on
    /// Stop is no Record. INTRODUCED HEURISTIC (the web's): 0.6 s.
    var hasJustStopped: Bool { stoppedAt.map { Date().timeIntervalSince($0) < 0.6 } ?? false }
    @ObservationIgnored private var stoppedAt: Date?

    // MARK: Glean (#435, #475)

    /// What a glean is doing: its request, or the wait for the gleaning.
    enum GleanPhase: Equatable {
        case idle
        case starting
        case waiting(nodeId: Int)
    }

    /// The conversation was opened from the Glean card, or continues a thread
    /// started there: it offers Glean once the thread has a recorded message.
    private(set) var gleanSession = false
    /// The thread has a recorded message (a continued thread has its messages).
    private(set) var hasRecordedMessage = false
    /// The reply that ended without any audio: the Voice screen writes the first
    /// question then (`VoiceView.prompt`).
    private(set) var silentReplyId: Int?
    /// The node a glean starts under: the last finished reply, else the node the
    /// session opened on, or the turn's failed reply. Nil while a turn's reply is
    /// still coming, so the glean reads that reply too (web `gleanAnchor`).
    private(set) var gleanAnchor: Int?
    /// The last saved entry had no transcribed text (#513): no reply, so
    /// Glean says why instead of waiting.
    private(set) var lastEntryHasNoText = false
    /// The current turn's message node, once the server has named it (#514). A
    /// cancel anchors Glean on it: the reply it waited for will not be used.
    private var turnUserNodeId: Int?
    private(set) var gleanPhase: GleanPhase = .idle
    /// The last glean finished: the lock screen says so until the next recording.
    private(set) var gleaningDone = false
    /// The gleaning finished, failed, or its wait gave up: the owner opens it in
    /// text mode (the thread page shows either and keeps watching). Never played.
    @ObservationIgnored var onGleaningReady: ((Int) -> Void)?
    /// The server saved a recording as an entry, whatever becomes of its reply.
    @ObservationIgnored var onEntrySaved: (() -> Void)?
    @ObservationIgnored private var gleanTask: Task<Void, Never>?
    /// The glean wait's limits, counted only while the app is active: a locked
    /// phone suspends the app after a lock-screen Glean, and that time must not
    /// end the wait without asking the server again (review of #493).
    @ObservationIgnored private var gleanDeadline = Date.distantFuture
    @ObservationIgnored private var gleanLastAnswer = Date()
    @ObservationIgnored private var gleanInactiveSince: Date?

    // MARK: Changes waiting for approval (Peter, 2026-11-12; `VoiceApproval`)

    /// Every write tool call of the conversation's thread that waits for the
    /// user's approval, as the server listed them (oldest first). While any
    /// waits, no new turn starts (`newTurnRefusal`).
    private(set) var waitingApprovals: [ToolApproval] = []
    /// The Voice screen opens the approval dialog now; it calls
    /// `approvalDialogOpened()` when it does. Set once the reply's audio has
    /// ended, or at once when nothing plays.
    private(set) var approvalDialogDue = false
    /// The list was asked for with the dialog to open: it opens when nothing plays.
    @ObservationIgnored private var approvalDialogWanted = false
    /// The screen's reply has yet to start (`startNewConversation(replyFollows:)`).
    @ObservationIgnored private var replyFollowing = false
    /// Bumped when the conversation changes: a list asked for an earlier one is dropped.
    @ObservationIgnored private var approvalsEpoch = 0
    /// A list arrived from the server for a node of the thread (the owner keeps
    /// the dialog's model in step).
    @ObservationIgnored var onApprovalsListed: ((Int, [ToolApproval]) -> Void)?

    var approvalWaiting: Bool { !waitingApprovals.isEmpty }

    /// Why a new turn may not start in this conversation (`newTurnRefusal`).
    enum NewTurnRefusal: Equatable {
        /// Changes in the thread wait for approval (Peter, 2026-11-12).
        case approvalWaiting(count: Int)
        /// The thread is too long for another reply (#648), as last known: a
        /// refused start, a skipped reply, or the last reply's `thread_length`.
        case threadTooLong(VoiceAIBlock)

        var message: String {
            switch self {
            case .approvalWaiting(let count): return VoiceApproval.recordRefusal(count: count)
            case .threadTooLong(let block): return block.body
            }
        }
    }

    /// Why a new turn may not start in this conversation, or nil. Checked by
    /// every way of starting one: the Voice screen's Record and Continue and
    /// the lock screen's Record all end in `start()` or `continueConversation()`.
    /// When both apply, the waiting change comes first: it needs a decision
    /// before anything else, and the thread's length is said once it is
    /// decided (the server answers `approval_pending` before `thread_too_long`
    /// the same way).
    var newTurnRefusalReason: NewTurnRefusal? {
        if approvalWaiting { return .approvalWaiting(count: waitingApprovals.count) }
        if let block = aiBlock, block.isThreadTooLong { return .threadTooLong(block) }
        return nil
    }

    /// The refusal's text (a lock-screen notification), or nil.
    var newTurnRefusal: String? { newTurnRefusalReason?.message }

    /// A node of the conversation's thread, to ask the server with.
    var approvalsNodeId: Int? { threadParentId ?? lastReplyNodeId ?? approvalsListedNode }

    /// Where the Voice screen's "Text Mode" continues this conversation, on its
    /// thread page (web VoicePage): the turn's reply from the moment the server
    /// names it, also while it is still written and already spoken (#367: its
    /// audio starts before its text is done, and `lastReplyNodeId` waits for the
    /// text; the page shows it as it is written); else the last finished reply;
    /// else the thread the screen opened on. Nil only while nothing of the
    /// conversation is saved: Text mode starts afresh then. (2026-12-15: Text Mode
    /// right after a reply was heard opened a fresh Text mode.)
    var textModeNodeId: Int? {
        // A closing turn that has no word yet may go away.
        if let closing, closing.text == nil, let place = closing.place ?? lastReplyNodeId { return place }
        return textModeReplyId ?? lastReplyNodeId ?? threadParentId
    }
    /// The turn's reply for Text Mode: named with `currentNodeId`, but dropped when
    /// the reply fails or is refused and when the next recording starts, so a
    /// failed reply is never what Text Mode opens (review of PR 931).
    @ObservationIgnored private var textModeReplyId: Int?

    /// The node the last list was asked with.
    @ObservationIgnored private var approvalsListedNode: Int?

    var isGleaning: Bool { gleanPhase != .idle }
    /// The server accepted the glean; the gleaning is being written.
    var gleanAccepted: Bool {
        if case .waiting = gleanPhase { return true }
        return false
    }
    /// The labeled Glean button under the record button (and on the lock screen),
    /// while the user gleans (`userGleans`, read live: Glean turned off in Account
    /// takes it away at once, turned on again brings it back). A glean already
    /// running keeps its "Gleaning" until the gleaning is in.
    var showsGleanButton: Bool { gleanSession && hasRecordedMessage && (userGleans() || isGleaning) }
    /// Glean may be pressed: its node is known, no glean runs, and no recording
    /// or reply wait is on (the button sits under Record or Continue).
    var canGlean: Bool {
        showsGleanButton && gleanAnchor != nil && !isGleaning && !isNoting && (phase == .ready || phase == .playback)
    }
    /// The Live Activity's Glean button: pressable, dimmed while the reply comes, or none.
    var lockScreenGlean: VoiceActivityAttributes.ContentState.GleanButton? {
        guard showsGleanButton else { return nil }
        return canGlean ? .ready : .waiting
    }

    var phase: Phase {
        switch state {
        case .idle: return .ready
        case .starting, .recording: return .recording
        case .stopping: return isClosing ? .ready : .recording
        case .transcribing, .awaitingAudio: return isClosing ? .ready : .processing
        case .draining: return awaitingNextNode ? .processing : .playback
        case .playing, .done: return .playback
        }
    }

    var isStopping: Bool { state == .stopping || (state == .starting && isStopWaiting) }
    /// Stop was pressed while the server still opened the recording. The microphone has
    /// heard everything since the press on Record: Stop follows as soon as it is open.
    private var isStopWaiting = false
    /// What was said into a recording that isn't open yet, when the screen is left or the
    /// server can't be reached.
    @ObservationIgnored var unopened: KeepsUnopened?
    @ObservationIgnored private var early: (sound: EarlySound, press: RecordPress)?
    var isActive: Bool { state != .idle && state != .done }
    /// From Record to Stop, also while paused.
    var recordingRuns: Bool { state == .starting || state == .recording }
    /// The person asked for Voice somewhere else and was led back to this recording
    /// (`AppState.returnToRecording`): its page says why, until it ends or the page is left.
    var ledBack = false

    // MARK: Configuration

    @ObservationIgnored var model: () -> String? = { nil }
    @ObservationIgnored var aiUsage: () -> String = { "none" }
    /// The source a glean reads (NEWS_GLEAN_V1): the user's chosen one, as the
    /// web's Voice page gleans it; nil is People, the only source outside the
    /// experiment.
    @ObservationIgnored var gleanSource: () -> String? = { nil }
    /// Whether the user gleans now (the rollout gate and Account's Glean switch;
    /// `AudioCenter` reads the signed-in user). A session that started as a Glean
    /// session offers Glean only while this is true.
    @ObservationIgnored var userGleans: () -> Bool = { true }
    /// Whether the app is in the foreground (live: `UIApplication`); the glean
    /// wait counts its limits only then.
    @ObservationIgnored var appIsActive: () -> Bool = { true }
    /// Intervals (tests shorten them).
    @ObservationIgnored var timings = Timings()

    struct Timings {
        var statusPoll: Double = 1
        var statusGiveUp: Double = 15 * 60
        var textLate: Double = RecordingLimits.textLateSeconds
        var llmPoll: Double = 1.5
        var llmGiveUp: Double = 30 * 60
        var reconcile: Double = 7
        var triggerWatchdog: Double = 20
        var catchUpGrace: Double = 3
        var errorDot: Double = 3
        var tick: Double = 0.25
        var longRecording: Double = 59 * 60
        /// Recorded audio past which the rest is not turned into text (#736).
        var untranscribed: Double = RecordingLimits.transcribedSeconds
        /// No llm-status answer for this long ends the turn (M12; heuristic).
        var llmErrorGiveUp: Double = 2 * 60
        /// Most thinking-cue time in one wait (Stop → first chunk, or a drain); after
        /// it that wait is silent (M12; heuristic). Per wait, not per turn: a long turn
        /// with tool rounds and slow TTS chunks must keep the cue, or iOS suspends a
        /// locked app mid-reply. Runaway turns end through the give-up timers above.
        var cueCap: Double = 10 * 60
        /// llm-status while a glean runs (the web Voice screen's 2 s).
        var gleanPoll: Double = 2
        /// The session stays active this long after an error sound starts.
        var errorSound: Double = ToneSynth.errorSoundLength
        /// The end of the reply's queue waits at most this long for the approval
        /// announcement's answer (`VoiceApproval.announcementWait`).
        var announcementWait: Double = VoiceApproval.announcementWait
    }

    // MARK: Dependencies

    @ObservationIgnored let backend: VoiceBackend
    @ObservationIgnored let recorder: VoiceRecording
    @ObservationIgnored let audio: VoiceAudio
    @ObservationIgnored let notices: VoiceNotices
    @ObservationIgnored private let log = Logger(subsystem: "org.loore.app", category: "voice")

    // MARK: Per-turn bookkeeping

    private struct NodeTrack {
        var completed = false
        var content: String?
        var continuation: Int?
        var attached = false
        var allComplete = false
        var sseDelivered = false
        var restDelivered = false
        var hadAudio = false
        var highestChunk: Int?
        var provisionalChunk: Int?
        var ttsAttemptAt: Date?
        var ttsCompletedSeenAt: Date?
        /// This node's failure was handled (and sounded).
        var failureHandled = false
    }

    @ObservationIgnored private var generation = 0
    @ObservationIgnored private var sessionId: String?
    @ObservationIgnored private var currentNodeId: Int?
    @ObservationIgnored private var nodes: [Int: NodeTrack] = [:]
    @ObservationIgnored private var receivedChunks: Set<String> = []
    @ObservationIgnored private var turnHasAudio = false
    /// The generation whose reply failed after part of its audio was queued:
    /// the error sound waits until that audio has played (`queueFinished`).
    /// Any newer generation (cancel, new turn, leaving Voice) drops it.
    @ObservationIgnored private var errorSoundAfterQueue: Int?
    @ObservationIgnored private var initialResume = false
    /// The approval announcement of the turn's final reply: the node asked for,
    /// and its answer once it came (`answered`; nil answer = no clip).
    @ObservationIgnored private var announcementNode: Int?
    @ObservationIgnored private var announcementAnswered = false
    @ObservationIgnored private var announcementAnswer: ApprovalAnnouncement?
    @ObservationIgnored private var announcementWaitTask: Task<Void, Never>?
    @ObservationIgnored private var toastedWarnings: Set<String> = []
    @ObservationIgnored private var failureToasted: Set<Int> = []
    @ObservationIgnored private var interruptionToast: Int?
    /// The current hold left the microphone running (a lost headset mic, #423).
    @ObservationIgnored private var holdKeepsCapture = false
    @ObservationIgnored private var longRecordingWarned = false
    /// This recording's two-hour message was shown (#736).
    @ObservationIgnored private var untranscribedSaid = false
    @ObservationIgnored private var flowTask: Task<Void, Never>?
    @ObservationIgnored private var tickTask: Task<Void, Never>?
    @ObservationIgnored private var llmTask: Task<Void, Never>?
    @ObservationIgnored private var sseTask: Task<Void, Never>?
    @ObservationIgnored private var reconcileTask: Task<Void, Never>?
    @ObservationIgnored private var errorDotTask: Task<Void, Never>?
    @ObservationIgnored private var cueCapTask: Task<Void, Never>?
    /// When the cue started (nil while off) and the cue time this turn used up.
    @ObservationIgnored private var cueSince: Date?
    @ObservationIgnored private var cueUsed: Double = 0
    @ObservationIgnored let timing: VoiceTiming

    init(backend: VoiceBackend, recorder: VoiceRecording, audio: VoiceAudio, notices: VoiceNotices,
         parentId: Int? = nil) {
        self.backend = backend
        self.recorder = recorder
        self.audio = audio
        self.notices = notices
        threadParentId = parentId
        timing = VoiceTiming(backend: backend)
        recorder.onSourceEnded = { [weak self] in self?.stop() }
        recorder.onFatal = { [weak self] message in self?.uploadFailedFatally(message) }
        recorder.onLimit = { [weak self] message in self?.reachedLimit(message) }
        recorder.onRefused = { [weak self] in self?.stop() }
        recorder.onOver = { [weak self] words in self?.recordingIsOver(words) }
        recorder.onSourceFailed = { [weak self] in self?.microphoneFailed() }
        recorder.onDiscard = { [weak self] sid in
            self?.recorder.forget(sessionId: sid)
            Task { [weak self] in await self?.backend.discard(sessionId: sid) }
        }
    }

    // MARK: Record

    /// The Voice page this conversation was begun on (`AppRoute.voiceOpening`), nil where
    /// none was: only that page shows it and records into it (`VoiceView.ours`).
    private(set) var page: Int?

    /// A recording that no page began (Record on a lock-screen card that should have gone)
    /// is shown by the next page that comes up.
    func adopt(page: Int) {
        if self.page == nil { self.page = page }
    }

    /// The Voice screen opened with `?parent=` (or `?resume=`), before the server has said
    /// whether Voice may run there: the next recording replies there.
    func setThreadParent(_ id: Int?) {
        guard state == .idle || state == .done else { return }
        threadParentId = id
    }

    /// A new Voice screen: whatever the last turn was doing (thinking, playing,
    /// done) is set aside, as when the web's Voice page unmounts; the server
    /// still finishes a reply it is writing. Not while recording.
    /// `replyFollows`: `resumeReply` comes once the screen's checks are done; the
    /// dialog of a waiting change opens after that reply, not before it.
    func startNewConversation(parentId: Int?, glean: Bool = false, page: Int? = nil, replyFollows: Bool = false) {
        guard !recordingRuns else { return }
        endClosing()
        self.page = page
        if state != .idle {
            timing.endTurn()
            resetTurn(keepQueue: false)
            state = .idle
            audio.deactivate()
        }
        threadParentId = parentId
        lastReplyNodeId = nil
        silentReplyId = nil
        replyFollowing = replyFollows
        // A turn that ended in an error leaves its reply named: it belongs to
        // the last conversation, not to this one's Text Mode.
        textModeReplyId = nil
        // The screen's availability says how long the thread is (#648).
        lengthNotice = false
        resetGlean(session: glean)
        // A continued thread has its messages already; a glean starts under
        // the node the screen opened on (web VoicePage).
        hasRecordedMessage = parentId != nil
        gleanAnchor = parentId
        clearApprovals()
        audio.refreshNowPlaying()
        // A thread may hold changes waiting for approval from before: the record
        // control waits for them, and the dialog opens once nothing plays.
        if let parentId {
            Task { [weak self] in await self?.refreshApprovals(nodeId: parentId, openDialog: true) }
        }
    }

    /// A Voice screen checks AI usage afresh (a new screen, or a return after the
    /// setting may have changed): a refusal from an earlier start no longer applies.
    func clearAIBlock() {
        guard state == .idle || state == .done else { return }
        aiBlock = nil
    }

    /// The proposal card changed the reply's text (it saves the node itself).
    func setReplyContent(_ content: String) {
        replyContent = content
    }

    /// Keeps `tool_calls_meta` in step after an accept on the proposal card.
    func updateToolMeta(_ name: String, _ updates: [String: JSONValue]) {
        guard var meta = toolCallsMeta else { return }
        for i in meta.indices where meta[i].name == name {
            meta[i].raw.merge(updates) { _, new in new }
        }
        toolCallsMeta = meta
    }

    /// Record tap (web `handleStart`). The caller checks the spend cap first.
    /// Refused while a change in the thread waits for approval, or once the
    /// thread is known to be too long for another reply (`newTurnRefusal`).
    func start() {
        guard !isGleaning, newTurnRefusal == nil else { return }
        // Loore's closing words are not waited for. Those that were not said yet never are, and
        // stand in the thread above what is said now. They may have begun since the press.
        if isClosing, [.awaitingAudio, .playing, .draining].contains(state) {
            timing.endTurn()
            resetTurn(keepQueue: false)
            beginRecording(resume: nil)
            return
        }
        guard state == .idle || state == .done else { return }
        beginRecording(resume: nil)
    }

    /// Record button in playback (web `handleContinue`): new turn, same thread.
    /// Refused, with the reply left playing, while a change waits for approval
    /// or when the reply took the thread to its limit (`newTurnRefusal`).
    func continueConversation() {
        guard phase == .playback, !isGleaning, newTurnRefusal == nil else { return }
        timing.endTurn()
        resetTurn(keepQueue: false)
        beginRecording(resume: nil)
    }

    /// Recovery banner "Continue recording" (web `handleResumeSession`).
    func resumeInterrupted(_ draft: InterruptedDraft) {
        guard state == .idle || state == .done else { return }
        if let mime = draft.streamingMimeType, mime != "audio/mp4" {
            notices.toast("This recording was started in a browser that records in another format, so it can only be continued there.", duration: 8)
            return
        }
        if let parent = draft.parentId { threadParentId = parent }
        beginRecording(resume: draft)
    }

    private func beginRecording(resume draft: InterruptedDraft?) {
        // A refusal's sentence still being said stops first: the new
        // recording must not hear it (#648).
        stopSpeech()
        // The last turn's reply (a failed one too) is not this turn's.
        textModeReplyId = nil
        endClosing()
        generation += 1
        let gen = generation
        replyFollowing = false
        state = .starting
        isStopWaiting = false
        hasError = false
        isPaused = false
        isInterrupted = false
        longRecordingWarned = false
        untranscribedSaid = false
        gleaningDone = false
        turnUserNodeId = nil
        elapsed = draft?.recordedSeconds ?? 0
        liveEntryNoted = false
        secondsLive = 0
        // Continued, it has no live conversation any more.
        liveGaveWay = draft != nil && live != nil
        audio.refreshNowPlaying()
        // The same press starts the live conversation, on the microphone they share.
        // Without it (or where it can't start) the recording is all there is.
        let nodeId = threadParentId
        if draft != nil { live?.reset() }
        let microphone = draft == nil ? live?.press(nodeId: nodeId) : nil
        // As they are now: a sign-out clears the account first.
        early = (microphone as? EarlySound).map {
            ($0, RecordPress(parentId: nodeId, aiUsage: aiUsage(), account: unopened?.account))
        }
        if microphone == nil {
            do {
                try audio.activateForRecording()
            } catch {
                failStart("Could not start recording. Please try again.")
                return
            }
        }
        flowTask = Task { [weak self] in
            guard let self else { return }
            let sid: String
            if let draft {
                sid = draft.sessionId
            } else {
                let parentId = self.threadParentId
                do {
                    // Its own task: leaving the screen cancels this flow, and a
                    // cancelled request could leave a session on the server whose
                    // id never arrives here, so it would never be discarded.
                    let aiUsage = self.aiUsage()
                    sid = try await Task { [backend = self.backend] in
                        try await backend.startSession(parentId: parentId, aiUsage: aiUsage)
                    }.value.sessionId
                } catch {
                    guard gen == self.generation else { return }
                    let isKept = UnopenedRecordings.refusal(error) == nil && self.keepEarlySound()
                    self.early = nil
                    self.live?.reset()
                    if SpendCap.isSpendCapError(error) {
                        self.notices.spendCapped()
                        self.notices.toast(SpendCap.toastMessage(.record), duration: 8)
                        self.state = .idle
                        self.audio.refreshNowPlaying()
                        // ...and said aloud (#651): the user may not be looking.
                        self.speakThenDeactivate(.usageLimit)
                    } else if let block = VoiceAIBlock.from(
                        error, fallback: self.threadParentId == nil ? .account : .thread) {
                        // AI usage is `none`, or the thread is too long for another
                        // reply (#648): no draft exists and the mic never opens. The
                        // screen explains instead of a toast and the red dot, and the
                        // refusal is said aloud (#651). (Where a change also waits, the
                        // server answers `approval_pending` first: the branch below.)
                        if block.isThreadTooLong {
                            self.threadTooLong(block)
                        } else {
                            self.aiBlock = block
                            self.state = .idle
                            self.audio.refreshNowPlaying()
                            self.speakThenDeactivate(.aiUsage)
                        }
                    } else if VoiceApproval.isRefusal(error) {
                        // A change in this thread waits for approval that this phone
                        // did not know of (made on another device): no session exists
                        // and the mic never opened. The list comes, and the dialog
                        // with it once the turn is back to ready. Not a failure: no
                        // sound and no red dot, but said aloud (#651). Unlisted
                        // (offline), the server's words say why.
                        await self.refreshApprovals(nodeId: parentId, openDialog: true)
                        guard gen == self.generation else { return }
                        if !self.approvalWaiting {
                            let fallback = VoiceApproval.waitingLine(count: 1) + "."
                            self.notices.toast((error as? APIError)?.userMessage(fallback: fallback) ?? fallback,
                                               duration: 8)
                        }
                        self.state = .idle
                        self.audio.refreshNowPlaying()
                        self.speakThenDeactivate(.approvalWaiting)
                    } else if isKept, case APIError.unauthorized = error {
                        // The sign-out that follows says it again: it clears the messages.
                        self.failStart(UnopenedRecordings.signedOutMessage)
                    } else if isKept {
                        self.failStart(Self.startKeptMessage, aloud: Self.startKeptSentence)
                    } else {
                        let error = APIError.from(transport: error)
                        self.failStart(Self.startFailure(error), error)
                    }
                    return
                }
            }
            guard gen == self.generation else {
                // Torn down while the session was being created: nothing records
                // into it. Its own task: this one was cancelled with the turn.
                if draft == nil { Task { [backend = self.backend] in await backend.discard(sessionId: sid) } }
                return
            }
            self.sessionId = sid
            do {
                let uploadURL = self.backend.uploadURL(sessionId: sid)
                if let draft {
                    // A continued session: its chunks wait for the claim below.
                    try self.recorder.startHoldingChunks(sessionId: sid, uploadURL: uploadURL,
                                                         firstChunkIndex: draft.chunkCount,
                                                         elapsedOffset: draft.recordedSeconds)
                } else if let microphone {
                    self.early = nil
                    try self.recorder.startAlong(sessionId: sid, uploadURL: uploadURL, source: microphone)
                    if self.live?.isMuted == true { self.recorder.mute(true) }
                } else {
                    try self.recorder.start(sessionId: sid, uploadURL: uploadURL, firstChunkIndex: 0,
                                            elapsedOffset: 0)
                }
            } catch {
                if draft == nil { await self.backend.discard(sessionId: sid) }
                guard gen == self.generation else { return }
                self.live?.reset()
                self.failStart("The microphone could not start. Close other apps using it (calls, voice memos) and try again.")
                return
            }
            if let draft {
                // #388: the recorder runs, so this phone now claims the session:
                // the device that recorded it before is refused from then on. A
                // continue whose microphone could not start never got here and
                // left the session to that device. The claim names the index the
                // held chunks are numbered from.
                do {
                    let claim = try await self.backend.claimSession(sessionId: sid, takeOver: draft.liveElsewhere)
                    guard gen == self.generation else { return }
                    self.recorder.releaseHeldChunks(firstChunkIndex: claim.nextChunkIndex ?? draft.chunkCount)
                } catch {
                    guard gen == self.generation else { return }
                    self.recorder.cancel()
                    let error = APIError.from(transport: error)
                    self.failStart(error.userMessage(fallback: Self.claimFailedMessage), error)
                    return
                }
            }
            self.state = .recording
            self.startTicker(gen)
            if microphone != nil, let along = self.recorder.along {
                self.live?.open(along: along, nodeId: nodeId, entry: self.entry)
            }
            self.audio.refreshNowPlaying()
            if self.isStopWaiting {
                self.isStopWaiting = false
                self.stop()
            }
        }
    }

    /// Why a recording didn't start: a refusal in the server's words, or that Loore wasn't reached,
    /// in the web's (`recordingLimits.js`, #1032).
    static func startFailure(_ error: APIError) -> String {
        guard error.isNotReached else {
            return error.userMessage(fallback: "Could not start recording. Please try again.")
        }
        return error.status == nil
            ? "Recording didn't start: Loore can't be reached. Check your connection and try again."
            : "Recording didn't start: Loore can't be reached right now. Try again in a moment."
    }

    /// The start failed for a reason that may pass, after something was said (the Android
    /// app says the same).
    static let startKeptMessage =
        "Loore can't be reached right now. What you said is kept and will be sent later."
    static let startKeptSentence = "Loore can't be reached. What you said is kept."

    /// What was said since the press on Record, before the recording was open: a session of
    /// its own is opened for it. False when there is nothing, or too little.
    private func keepEarlySound() -> Bool {
        defer { early = nil }
        guard state == .starting, let early, let unopened else { return false }
        return unopened.keep(early.sound.takeKept(), of: early.press)
    }

    /// - Parameter error: of the request that was to start or continue the recording. When Loore
    ///   wasn't reached, that is said aloud too (#1032), as a refusal is (#651): the person may be
    ///   talking already, and not looking.
    /// - Parameter sentence: said aloud in its place, when what was said is kept.
    private func failStart(_ message: String, _ error: APIError? = nil, aloud sentence: String? = nil) {
        notices.toast(message, duration: 8)
        let isNotReached = error?.isNotReached == true
        if sentence == nil, !isNotReached { audio.deactivate() }
        state = .idle
        flagError()
        audio.refreshNowPlaying()
        if let sentence {
            speakThenDeactivate { await $0.say(sentence) }
        } else if isNotReached {
            speakThenDeactivate(.notReached)
        }
    }

    /// Pause (lock screen or on-screen): the segment so far is flushed and uploaded.
    /// During a live conversation it is the mute button.
    func pauseRecording() {
        if state == .recording || state == .starting, isLive {
            // Also before the recording is open: what is said since the press on Record is kept.
            live?.mute(true)
            if state == .recording { recorder.mute(true) }
            return
        }
        guard state == .recording, !isPaused else { return }
        recorder.pause()
        isPaused = true
        audio.refreshNowPlaying()
    }

    /// Resume after a pause or an interruption (web `handleResumeRecording`).
    /// From the lock screen a toast is not seen, so a failure also notifies.
    func resumeRecording() {
        if state == .recording || state == .starting, let live, live.isOn {
            if live.isHeld {
                if live.goOn() { notices.withdraw(.resumeFailed) } else { sayResumeFailed() }
            } else {
                live.mute(false)
                if state == .recording { recorder.mute(false) }
            }
            return
        }
        guard state == .recording, isPaused else { return }
        do {
            if isInterrupted { try audio.reactivate() }
            try recorder.resume()
        } catch {
            log.error("resume failed: \(String(describing: error), privacy: .public)")
            sayResumeFailed()
            return
        }
        isPaused = false
        endInterruption()
        notices.withdraw(.resumeFailed)
        audio.refreshNowPlaying()
    }

    private func sayResumeFailed() {
        notices.toast("The microphone could not restart. Open Loore and press Resume.", duration: 8)
        notices.notify(.resumeFailed)
    }

    /// The OS took the microphone (call, Siri): flush, hold, tell the user (#245).
    func systemInterruptionBegan() {
        if isLive {
            // The conversation says so itself, and goes on when the sound is back.
            recorder.flush()
            return
        }
        switch state {
        case .recording, .starting:
            holdForInterruption("Recording paused — another app took the microphone (phone call?). Everything up to the interruption is saved. Press Resume to continue.")
        default:
            break
        }
    }

    /// The microphone could not restart after a route change (AirPods, CarPlay):
    /// said like an interruption, so nobody keeps talking into a dead mic (M15).
    private func microphoneFailed() {
        guard state == .recording else { return }
        holdForInterruption("Recording paused — the microphone stopped after an audio device change. Everything up to here is saved. Press Resume to continue.")
    }

    /// The headphones' mic went away mid-recording (#423). iOS would carry on with
    /// the phone's own mic, which in a pocket records almost nothing of the voice:
    /// hold instead, and wait for Resume (web parity: no automatic resume, also
    /// when the headphones come back). The microphone keeps running and only its
    /// samples are dropped, as in a user pause, so the app stays alive and Resume
    /// works from the lock screen.
    /// - Returns: whether the recording was paused now.
    @discardableResult
    func headsetMicLost() -> Bool {
        guard state == .recording else { return false }
        return holdForInterruption("Recording paused — the headphones’ microphone disconnected. Everything up to here is saved. Press Resume to continue.",
                                   keepCapture: true)
    }

    /// - Parameter keepCapture: drop samples but keep the microphone running (the
    ///   session is still ours), rather than stopping capture as for a call.
    /// - Returns: whether this began a hold (false when already held).
    @discardableResult
    private func holdForInterruption(_ message: String, keepCapture: Bool = false) -> Bool {
        guard !isInterrupted else {
            // A call or a dead microphone during a lost-headset hold: capture
            // stops now (no second alert), or the watchdog would fight the call.
            if holdKeepsCapture && !keepCapture {
                recorder.interrupt()
                holdKeepsCapture = false
            }
            return false
        }
        holdKeepsCapture = keepCapture
        if keepCapture { recorder.pause() } else { recorder.interrupt() }
        isPaused = true
        isInterrupted = true
        audio.playInterruptionAlert()
        if let id = interruptionToast { notices.dismissToast(id) }
        interruptionToast = notices.toast(message, duration: 24 * 60 * 60)
        notices.notify(.recordingPaused)
        audio.refreshNowPlaying()
        return true
    }

    /// The interruption is over. No automatic resume (web parity); the chime
    /// again, since app audio is often not routed during a call.
    func systemInterruptionEnded() {
        if state == .recording && isInterrupted {
            audio.playInterruptionAlert()
        } else if state == .awaitingAudio || state == .transcribing || state == .stopping {
            cueOn()
        } else if state == .draining && audio.queue.isPlaying {
            // Not when the reply is paused (M12); a resumed player restarts it.
            cueOn()
        }
    }

    private func endInterruption() {
        isInterrupted = false
        holdKeepsCapture = false
        if let id = interruptionToast { notices.dismissToast(id) }
        interruptionToast = nil
        notices.withdraw(.recordingPaused)
    }

    private func startTicker(_ gen: Int) {
        tickTask?.cancel()
        tickTask = Task { [weak self] in
            var lastWhole = -1
            while let self, !Task.isCancelled, gen == self.generation, self.state == .recording || self.state == .starting {
                self.elapsed = self.recorder.elapsed
                // While Loore answers in the pauses, the recording holds little.
                let held = self.isLive ? 0 : self.elapsed - self.secondsLive
                if !self.untranscribedSaid && held >= self.timings.untranscribed {
                    // Past two hours of audio the server keeps the rest without its
                    // text (#736): said when it begins, with the 59-minute warning's
                    // chime and a notification (A.249), since a recording this long
                    // often runs with the screen off. The message stays until
                    // dismissed, as the four-hour one does. A recording continued
                    // past two hours says it at once, and only it.
                    self.untranscribedSaid = true
                    self.longRecordingWarned = true
                    self.audio.playLongRecordingWarning()
                    self.notices.lastingToast(RecordingLimits.tooLongMessage)
                    self.notices.notify(.textEnded)
                } else if !self.longRecordingWarned && held >= self.timings.longRecording {
                    self.longRecordingWarned = true
                    self.audio.playLongRecordingWarning()
                    self.notices.toast(RecordingLimits.longRecordingWarning, duration: 10)
                    self.notices.notify(.longRecording)
                }
                let whole = Int(self.elapsed)
                if whole != lastWhole {
                    lastWhole = whole
                    self.audio.refreshNowPlaying()
                }
                try? await Task.sleep(nanoseconds: UInt64(self.timings.tick * 1_000_000_000))
            }
        }
    }

    // MARK: Stop → finalize → transcript

    /// Stop tap, lock-screen "next track" while recording, or the debug file's end
    /// (web `handleStop`).
    func stop() {
        if state == .starting, !isStopWaiting, let live, live.isOn {
            isStopWaiting = true
            live.stopEarly()
            audio.refreshNowPlaying()
            return
        }
        guard state == .recording, let sid = sessionId else { return }
        if let live, live.letsAnswerEnd {
            // The answer that was waited for has begun: the page stays "Speaking", and Stop
            // pressed again means silence.
            _ = live.stop()
            audio.refreshNowPlaying()
            return
        }
        beginStopping(closes: live?.hasAnswered == true)
        // A live conversation sends what has no answer yet, and says how it goes on
        // (`liveOver`).
        if live?.stop() == true { return }
        finalizeRecording(sid)
    }

    /// - Parameter closes: Loore's closing turn follows, as far as is known.
    private func beginStopping(closes: Bool) {
        timing.startTurn()
        stoppedAt = Date()
        isClosing = closes
        state = .stopping
        endInterruption()
        // The cue first, so audio never stops between the mic and the reply.
        cueUsed = 0
        cueOn()
        audio.refreshNowPlaying()
        tickTask?.cancel()
    }

    private func finalizeRecording(_ sid: String) {
        let gen = generation
        // Its live conversation may have been given Stop, and the answer never have
        // come here: the server has ended the recording then, and its status names it.
        let ranAlong = recorder.ranAlong, gaveWay = liveGaveWay
        let parentId = threadParentId, model = model(), entry = entry
        VoiceRecorder.finishing.insert(sid)
        let sending = Task {
            await self.send(sid, gen, parentId: parentId, model: model, entry: entry,
                            ranAlong: ranAlong, gaveWay: gaveWay)
        }
        sends[sid] = sending
        flowTask = Task { [weak self] in
            let sent = await sending.value
            guard let self else { return }
            guard gen == self.generation else {
                // The conversation ended meanwhile: only a failure is still said, without
                // a sound, since another recording may run.
                if case .failed(let message) = sent { self.notices.toast(message, duration: 8) }
                if case .stopped(let words) = sent { self.sayStopped(words) }
                return
            }
            switch sent {
            case .failed(let message): self.endTurnWithError(message, sound: true)
            case .stopped(let words):
                self.sayStopped(words)
                self.endTurnWithError(nil, sound: true)
            case .nothing: self.finishQuietly()
            case .answered: break
            case .sent:
                self.timing.mark("finalize_acked")
                self.state = .transcribing
                self.audio.refreshNowPlaying()
                await self.waitForTranscript(sid, gen, ranAlong: ranAlong)
            }
        }
    }

    /// Recordings finished with Stop and still on their way to the server, by session. Each is
    /// a task of its own that knows its thread: leaving Voice, or a new conversation, ends the
    /// turn and never the sending.
    @ObservationIgnored private var sends: [String: Task<Sent, Never>] = [:]

    private enum Sent {
        case sent
        /// Stop's turn had ended it with everything said, and its reply is on its way.
        case answered
        /// Nothing was recorded, or the person signed out.
        case nothing
        /// The recording is kept; the message says where.
        case failed(String)
        /// The server refused its audio, which is kept on the phone (#755), or it is
        /// not this phone's to finish any more (A.247): the server's words.
        case stopped(String)
    }

    /// The server's words stay until dismissed, with a notification, as at the
    /// recording's limit (#736).
    private func sayStopped(_ words: String) {
        notices.lastingToast(words)
        notices.notify(.recordingStopped, body: words)
    }

    /// Signed out: nothing more is sent.
    func stopSending() { sends.values.forEach { $0.cancel() } }

    /// Returns when nothing finished with Stop is on its way any more (a Logout
    /// waits for it, #768).
    func sendingEnded() async {
        for sending in Array(sends.values) { _ = await sending.value }
    }

    private func send(_ sid: String, _ gen: Int, parentId: Int?, model: String?, entry: String?,
                      ranAlong: Bool, gaveWay: Bool) async -> Sent {
        // Without a turn no cue keeps the app running when the phone is locked.
        let time = BackgroundTime("loore.voice-send")
        var finalized = false
        defer {
            sends[sid] = nil
            VoiceRecorder.finishing.remove(sid)
            // Nobody finishes it now: offered again once all of it is on the server.
            if !finalized { recorder.letGo(sessionId: sid) }
            time.end()
        }
        let outcome = await recorder.stop()
        // A turn torn down meanwhile must not reactivate the session (M11).
        if gen == generation {
            audio.switchToPlayback()
            elapsed = recorder.elapsed
        }
        if Task.isCancelled || outcome.gone { return .nothing }
        if ranAlong, outcome.isEnded {
            if gen == generation {
                state = .transcribing
                audio.refreshNowPlaying()
            }
            if await endedWithStop(sid, gen) {
                finalized = true
                return .answered
            }
            if Task.isCancelled { return .nothing }
        }
        if let words = outcome.over { return .stopped(words) }
        if let fatal = outcome.fatalMessage { return .failed(fatal) }
        if outcome.produced == 0 && !outcome.continued {
            await backend.discard(sessionId: sid)
            recorder.forget(sessionId: sid)
            return .nothing
        }
        // Finalizing now would leave those chunks out of the transcript (B1).
        // They stay queued on the phone; the draft stays on the server.
        guard outcome.failed.isEmpty else {
            return outcome.refusal.map(Sent.stopped) ?? .failed(Self.missingChunksMessage)
        }
        do {
            try await backend.finalize(sessionId: sid, totalChunks: outcome.totalForFinalize,
                                       parentId: parentId, model: model, entry: entry, gaveWay: gaveWay)
        } catch let error as APIError where Self.isAlreadyFinalizing(error) {
            // A retried finalize whose first answer was lost (C §8.1).
        } catch let error as APIError where ranAlong && [400, 404].contains(error.status) {
            // Ended with its live conversation: the status says how.
        } catch let error as APIError where RecordingDevice.wordsWhenOver(error) != nil {
            return .stopped(RecordingDevice.wordsWhenOver(error)!)
        } catch {
            if Task.isCancelled { return .nothing }
            return .failed("Your recording could not be sent. It is kept on the server: open Voice again to continue or discard it.")
        }
        finalized = true
        return .sent
    }

    /// One is on the server that was left before it was open: it is offered.
    func unfinishedRecordingArrived() { interruptedLeft += 1 }

    // MARK: How a live conversation goes on

    private func listenToLive() {
        live?.onNode = { [weak self] in self?.liveNode($0) }
        live?.onOver = { [weak self] in self?.liveOver($0) }
        live?.onLeft = { [weak self] in
            Task {
                await self?.recorder.overIsSent()
                self?.interruptedLeft += 1
            }
        }
        live?.onMicrophoneFailed = { [weak self] in self?.microphoneFailed() }
        live?.onChange = { [weak self] in self?.audio.refreshNowPlaying() }
    }

    /// The thread's newest node during a live conversation: Text Mode opens there, and
    /// the next turn hangs under it.
    private func liveNode(_ node: Int) {
        threadParentId = node
        lastReplyNodeId = node
        replyContent = nil
        toolCallsMeta = nil
        if !liveEntryNoted { entrySaved() }
        liveEntryNoted = true
    }

    private func liveOver(_ outcome: CallOutcome) {
        guard state == .recording || state == .stopping, let sid = sessionId else { return }
        if case .recording(let why) = outcome.how {
            // What was said since the last answer is in the recording, which belongs
            // under that answer.
            threadParentId = outcome.parentId
            recorder.goOn()
            guard why != .finalize else {
                // Also when nobody pressed Stop: three minutes without a word.
                if state == .recording { beginStopping(closes: outcome.hasAnswered) }
                finalizeRecording(sid)
                return
            }
            secondsLive = recorder.elapsed
            liveGaveWay = true
            if live?.isHeld == true {
                holdForInterruption("Recording paused — another app took the microphone (phone call?). Everything up to the interruption is saved. Press Resume to continue.")
            } else if live?.isMuted == true {
                isPaused = true
            }
            audio.refreshNowPlaying()
            return
        }
        tickTask?.cancel()
        recorder.over()
        sessionId = nil
        if let node = outcome.node { threadParentId = node }
        switch outcome.how {
        case .answered(let replyId, let entryId, let closing):
            // As after a recording: the reply is on its way.
            if state == .recording { beginStopping(closes: closing != nil) }
            if closing?.why == .quiet { sayNobodySpoke() }
            audio.switchToPlayback()
            turnUserNodeId = entryId ?? outcome.node
            entrySaved()
            beginReply(replyId, closing: closing != nil, aloud: closing?.aloud == true,
                       under: entryId ?? outcome.parentId, generation)
            return
        case .refused(let message, let code, let entryId):
            if entryId != nil { entrySaved() }
            liveRefused(code: code, message: message)
        case .finished(.refused, let message, let code):
            liveRefused(code: code, message: message)
        case .finished(.quiet, _, _):
            finishQuietly()
            sayNobodySpoke()
        case .ended(let why, _, let code):
            finishQuietly()
            if why == .quiet { sayNobodySpoke() }
            // The closing turn was left out: a change waits in this thread.
            if SpokenRefusal(code: code) == .approvalWaiting {
                Task { [weak self] in await self?.refreshApprovals(openDialog: true) }
            }
        case .finished(_, let message, _):
            finishQuietly()
            if let message { notices.toast(message, duration: 8) }
        case .recording, .leave:
            finishQuietly()
        }
        // No reply is to be waited for: Glean starts under what there is.
        if let node = outcome.node { gleanAnchor = node }
        audio.refreshNowPlaying()
    }

    private func sayNobodySpoke() {
        notices.toast(Self.nobodySpokeMessage, duration: 8)
        if !appIsActive() { notices.notify(.recordingStopped, body: Self.nobodySpokeMessage) }
    }

    /// There is no answer to what was said last: said and shown as after a recording
    /// (`transcriptReady`).
    private func liveRefused(code: String?, message: String?) {
        if ThreadLength.isRefusal(code) {
            threadTooLong(.threadTooLong(message: message))
            return
        }
        if code == VoiceAIBlock.code {
            aiBlock = VoiceAIBlock(scope: .thread)
            refused(.aiUsage)
            return
        }
        if code == "subscription_required" || code == "free_period_not_started" {
            // Those two have a banner of their own.
            if let refusal = SpokenRefusal(keptRecordingMessage: message) { refused(refusal) } else { finishQuietly() }
            return
        }
        let refusal = SpokenRefusal(code: code)
        if refusal == .usageLimit { notices.spendCapped() }
        if let text = message ?? refusal?.text { notices.toast(text, duration: 8) }
        if refusal == .approvalWaiting {
            Task { [weak self] in await self?.refreshApprovals(openDialog: true) }
        }
        if let refusal { refused(refusal) } else { finishQuietly() }
    }

    /// The live conversation ended by itself (the web's words).
    static let nobodySpokeMessage = "Loore stopped listening because nobody had spoken for three minutes."
    /// Its recording is in the thread, and nothing answers it (the web's words).
    static let savedWithoutReplyMessage = "What you said is saved, but Loore didn't answer it."

    /// "Continue recording" could not claim the session (#388) and the server
    /// gave no reason (no connection).
    static let claimFailedMessage = "The recording could not be continued. Please try again."

    /// Stop found chunks the server does not have (no connection): nothing is finalized.
    static let missingChunksMessage = "Part of your recording hasn't reached Loore yet (no connection?). It is kept on this phone and uploads when you're back online: then open Voice to continue or discard it."

    static let transcriptionSlowMessage = "Transcription is taking too long. Your recording is saved; try again in a moment."

    /// After Stop the server says `recording` again: it could not finish it, and
    /// offers it as an unfinished one (A.249).
    static let givenBackMessage = "Loore couldn't finish your recording. What you said is kept: open Voice to continue or discard it."

    static func isAlreadyFinalizing(_ error: APIError) -> Bool {
        error.status == 400 && (error.userMessage(fallback: "").contains("not in recording state"))
    }

    /// The server took no more of this recording (past what one recording may
    /// hold, about four hours; `ChunkUploader.onLimit`): said in its words, then
    /// the turn goes on as after Stop, finalized with the chunks the server
    /// holds. Found at Stop, it is only said. Voice is used hands-free, often
    /// with the screen off (#736, Peter 2026-11-21): the message stays until
    /// dismissed, through the reply and the app's time in the background; the
    /// error sound plays, as in dictation and on the web; and a notification
    /// with the same words is posted, as at 59 minutes.
    private func reachedLimit(_ message: String) {
        guard state == .recording || !sends.isEmpty else { return }
        notices.lastingToast(message)
        audio.playErrorSound()
        notices.notify(.recordingStopped, body: message)
        if state == .recording { stop() }
    }

    private func uploadFailedFatally(_ message: String) {
        guard state == .recording || state == .starting else { return }
        generation += 1
        live?.reset()
        leaveRecording()
        endInterruption()
        endTurnWithError(message, sound: true)
    }

    /// The recording is not this phone's any more (A.247): another device goes on
    /// with it, or it was ended there. It stops as when its screen goes away: the
    /// unfinished piece is cut and sent with the rest, and nothing is finalized.
    /// Said as at the recording's limit, since the phone may be in a pocket.
    /// `words` nil: they were said before.
    private func recordingIsOver(_ words: String?) {
        guard state == .recording || state == .starting else { return }
        generation += 1
        live?.reset()
        leaveRecording()
        endInterruption()
        if let words { sayStopped(words) }
        endTurnWithError(nil, sound: true)
    }

    @discardableResult
    private func leaveRecording() -> Task<RecordingLeft, Never> {
        recorder.leave(release: { [backend] sid in await backend.release(sessionId: sid) },
                       discard: { [backend] sid in await backend.discard(sessionId: sid) })
    }

    /// The server takes no more of a recording that ran along with a live conversation.
    /// Whether Stop's turn ended it, whose answer never came here: the entry has all the
    /// words then, only its sound ends before the last piece, and its reply is spoken as
    /// usual, unless the person has left meanwhile. Such a recording has no text of its
    /// own and names the entry or the reply. One that was ended in any other way lacks
    /// the piece: false.
    private func endedWithStop(_ sid: String, _ gen: Int) async -> Bool {
        let deadline = Date().addingTimeInterval(timings.statusGiveUp)
        while !Task.isCancelled, Date() < deadline {
            do {
                let status = try await backend.sessionStatus(sessionId: sid)
                guard status.streamingStatus == .completed, status.llmNodeId != nil || status.userNodeId != nil,
                      status.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return false }
                recorder.forget(sessionId: sid)
                if gen == generation { await transcriptReady(status, sid, gen, ranAlong: true) }
                return true
            } catch let error as APIError where error.status == 404 {
                let saved = error.body?.extra
                guard saved?["llm_node_id"]?.intValue != nil || saved?["user_node_id"]?.intValue != nil
                    || saved?["closing"]?.boolValue == true else { return false }
                recorder.forget(sessionId: sid)
                if gen == generation { _ = answeredLive(saved) }
                return true
            } catch {
                // Transient: ask again.
            }
            try? await Task.sleep(nanoseconds: UInt64(timings.statusPoll * 1_000_000_000))
        }
        return false
    }

    /// Polls `/status` (~1 s) after finalize; never the draft SSE in voice mode
    /// (it deletes the draft at `all_complete`, C §10.3).
    /// - Parameter ranAlong: a live conversation ran along, and Stop may have been
    ///   answered in it: the ids of its entry and answer count without a transcript.
    private func waitForTranscript(_ sid: String, _ gen: Int, ranAlong: Bool) async {
        let began = Date()
        let deadline = began.addingTimeInterval(timings.statusGiveUp)
        var notFound = 0
        var lateToast: Int?
        defer {
            if let lateToast {
                notices.dismissToast(lateToast)
                notices.withdraw(.textLate)
            }
        }
        while !Task.isCancelled, gen == generation, Date() < deadline {
            do {
                let status = try await backend.sessionStatus(sessionId: sid)
                guard gen == generation else { return }
                switch status.streamingStatus {
                case .completed?:
                    recorder.forget(sessionId: sid)
                    await transcriptReady(status, sid, gen, ranAlong: ranAlong)
                    return
                case .failed?:
                    recorder.forget(sessionId: sid)
                    endTurnWithError("Transcription failed. Please try again.", sound: true)
                    return
                case .recording?:
                    recorder.forget(sessionId: sid)
                    endTurnWithError(Self.givenBackMessage, sound: true)
                    return
                default:
                    break
                }
            } catch let error as APIError where error.status == 404 {
                guard gen == generation else { return }
                if ranAlong, answeredLive(error.body?.extra) {
                    recorder.forget(sessionId: sid)
                    return
                }
                notFound += 1
                if notFound >= 3 {
                    guard gen == generation else { return }
                    endTurnWithError("Transcription failed. Please try again.", sound: true)
                    return
                }
            } catch {
                // Transient: poll again.
            }
            if lateToast == nil, gen == generation, Date().timeIntervalSince(began) >= timings.textLate {
                audio.playLongRecordingWarning()
                notices.notify(.textLate)
                lateToast = notices.toast(RecordingLimits.textLateMessage, duration: 24 * 60 * 60)
            }
            try? await Task.sleep(nanoseconds: UInt64(timings.statusPoll * 1_000_000_000))
        }
        if gen == generation, !Task.isCancelled {
            endTurnWithError(Self.transcriptionSlowMessage, sound: true)
        }
    }

    private func answeredLive(_ saved: [String: JSONValue]?) -> Bool {
        answeredLive(reply: saved?["llm_node_id"]?.intValue, entry: saved?["user_node_id"]?.intValue,
                     closing: saved?["closing"]?.boolValue == true, aloud: saved?["aloud"]?.boolValue == true)
    }

    /// The recording has no transcript of its own, but its entry or its answer is in
    /// the thread: Stop was answered in the live conversation. Whether that is so.
    private func answeredLive(reply: Int?, entry: Int?, closing: Bool = false, aloud: Bool = false) -> Bool {
        guard reply != nil || entry != nil || closing else { return false }
        if entry != nil { turnUserNodeId = entry }
        entrySaved()
        if let reply {
            beginReply(reply, closing: closing, aloud: aloud, under: entry, generation)
        } else {
            if !closing { notices.toast(Self.savedWithoutReplyMessage, duration: 8) }
            if let entry { threadParentId = entry }
            gleanAnchor = entry
            finishQuietly()
        }
        return true
    }

    private func transcriptReady(_ status: StreamingSessionStatus, _ sid: String, _ gen: Int,
                                 ranAlong: Bool) async {
        let hasText = !status.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        // After a live conversation there may be an answer without new words, or an
        // entry that got none.
        if !hasText, !(ranAlong && (status.llmNodeId != nil || status.userNodeId != nil || status.closing)) {
            finishQuietly()
            return
        }
        // Beside the closing turn it is only a note (a sound without a word was kept).
        if status.closing, let warning = status.warning { notices.toast(warning, duration: 8) }
        if let warning = status.warning, !status.closing {
            // Only the reply was skipped: the recording is saved as an entry.
            // A failure note alone is the server's "no text" entry (#513).
            entrySaved(noText: status.content.trimmingCharacters(in: .whitespacesAndNewlines).hasPrefix("*Note:"))
            notices.toast(warning, duration: 8)
            if ThreadLength.isRefusal(status.warningCode) {
                // This recording took the thread past its limit (#648): said
                // aloud, then the screen offers a new thread.
                threadTooLong(.threadTooLong())
            } else if let refusal = SpokenRefusal(code: status.warningCode) {
                // Any other refusal (the usage limit, AI usage, a waiting change)
                // is said too (#651); a waiting change also brings its dialog.
                if refusal == .approvalWaiting {
                    Task { [weak self] in await self?.refreshApprovals(openDialog: true) }
                }
                refused(refusal)
            } else {
                finishQuietly()
            }
            return
        }
        if let nodeId = status.llmNodeId {
            turnUserNodeId = status.userNodeId
            entrySaved()
            beginReply(nodeId, closing: status.closing, aloud: status.aloud, under: status.userNodeId, gen)
            return
        }
        // The closing turn had nothing to say, or was left out.
        if !hasText || status.closing {
            _ = answeredLive(reply: nil, entry: status.userNodeId, closing: status.closing)
            return
        }
        // Legacy path: the server chain created no reply node.
        do {
            let answer = try await backend.legacyVoice(content: status.content, model: model(), aiUsage: aiUsage(),
                                                       parentId: threadParentId, sessionId: sid, entry: entry)
            guard gen == generation else { return }
            turnUserNodeId = answer.userNodeId
            entrySaved()
            beginReply(answer.llmNodeId, closing: false, under: answer.userNodeId, gen)
        } catch {
            guard gen == generation else { return }
            if let block = VoiceAIBlock.from(error, fallback: threadParentId == nil ? .account : .thread) {
                if block.isThreadTooLong {
                    // The thread is too long for another reply (#648): the entry
                    // may be saved (the answer names it), the refusal is said aloud.
                    if (error as? APIError)?.body?.extra["user_node_id"]?.intValue != nil { entrySaved() }
                    threadTooLong(block)
                } else {
                    // A blocked state with its own screen, not a failure: no error
                    // sound, but said aloud (#651).
                    aiBlock = block
                    refused(.aiUsage)
                }
            } else if SpendCap.isSpendCapError(error) {
                // The monthly usage limit (the banner says when it resets): said.
                notices.spendCapped()
                refused(.usageLimit)
            } else if VoiceApproval.isRefusal(error) {
                // A change waits for approval in this thread: its dialog, and said.
                Task { [weak self] in await self?.refreshApprovals(openDialog: true) }
                refused(.approvalWaiting)
            } else if case APIError.subscriptionRequired(let message) = error {
                // Payments on, no AI replies (#438; the banner says why). When the
                // access ended while this turn was recorded, the server kept the
                // turn and its message is the sentence said here. Not a failure.
                if let refusal = SpokenRefusal(keptRecordingMessage: message) {
                    entrySaved()
                    refused(refusal)
                } else {
                    finishQuietly()
                }
            } else if let apiError = error as? APIError, apiError.status == 400 {
                endTurnWithError(apiError.userMessage(fallback: "Could not start the reply."), sound: true)
            } else {
                endTurnWithError(nil, sound: true)
            }
        }
    }

    // MARK: Reply

    /// Deep link `/voice?resume=<llm id>&parent=<id>`: start in the thinking
    /// phase for an existing reply node (its TTS stream replays a completed node).
    func resumeReply(nodeId: Int, parentId: Int?) {
        guard state == .idle || state == .done else { return }
        generation += 1
        replyFollowing = false
        initialResume = true
        threadParentId = parentId
        // A resumed reply belongs to a thread with messages; Glean waits for it.
        hasRecordedMessage = true
        gleanAnchor = nil
        audio.activateForReply()
        cueUsed = 0
        cueOn()
        beginReply(nodeId, generation)
    }

    /// The reply after Stop is known: the usual one, or Loore's closing turn, under `place`.
    private func beginReply(_ nodeId: Int, closing isClosing: Bool, aloud: Bool = false, under place: Int?, _ gen: Int) {
        timing.setTurnNode(nodeId)
        timing.mark("llm_node_known")
        guard isClosing else {
            // This reply is waited for.
            endClosing()
            cueOn()
            beginReply(nodeId, gen)
            return
        }
        self.isClosing = true
        if appIsActive() || !aloud { cueOff() }
        closing = ClosingTurn(replyId: nodeId, placeId: place, aloud: aloud)
        threadParentId = closing?.parent
        beginReply(nodeId, gen)
    }

    /// Nothing more comes of the closing turn. Nothing is said of one that failed, and one
    /// that had nothing to say is gone.
    private func closingEnds(_ event: ClosingTurn.Event) {
        closing?.take(event)
        [llmTask, sseTask, reconcileTask].forEach { $0?.cancel() }
        textModeReplyId = nil
        threadParentId = closing?.parent
        gleanAnchor = threadParentId
        if turnHasAudio || closingText != nil {
            finishGenerating()
        } else {
            finishQuietly()
        }
    }

    private func endClosing() {
        isClosing = false
        closing = nil
    }

    private func beginReply(_ nodeId: Int, _ gen: Int) {
        state = .awaitingAudio
        currentNodeId = nodeId
        textModeReplyId = nodeId
        nodes[nodeId] = NodeTrack()
        audio.refreshNowPlaying()
        pollReply(nodeId, gen)
        startReconcile(gen)
    }

    /// llm-status every 1.5 s (the source of truth), with the TTS attach rule (C §8.1).
    private func pollReply(_ nodeId: Int, _ gen: Int) {
        llmTask?.cancel()
        llmTask = Task { [weak self] in
            guard let self else { return }
            let deadline = Date().addingTimeInterval(self.timings.llmGiveUp)
            var lastAnswer = Date()
            while !Task.isCancelled, gen == self.generation, self.currentNodeId == nodeId, Date() < deadline {
                do {
                    let status = try await self.backend.llmStatus(nodeId: nodeId)
                    guard gen == self.generation, self.currentNodeId == nodeId, !Task.isCancelled else { return }
                    lastAnswer = Date()
                    if await self.handleLLMStatus(status, nodeId, gen) { return }
                } catch {
                    guard gen == self.generation, self.currentNodeId == nodeId, !Task.isCancelled else { return }
                    if self.isClosing, let status = (error as? APIError)?.status, [404, 410].contains(status) {
                        self.closingEnds(.gone)
                        return
                    }
                    if Date().timeIntervalSince(lastAnswer) > self.timings.llmErrorGiveUp {
                        self.giveUpOnReply("Can't reach Loore to get the reply. It will be in the thread once it's ready.",
                                           nodeId, gen)
                        return
                    }
                }
                try? await Task.sleep(nanoseconds: UInt64(self.timings.llmPoll * 1_000_000_000))
            }
            guard !Task.isCancelled, gen == self.generation, self.currentNodeId == nodeId else { return }
            self.giveUpOnReply("The reply is taking too long. It will be in the thread once it's ready.", nodeId, gen)
        }
    }

    /// llm-status kept failing or the reply never finished: end the turn instead
    /// of thinking (and cueing) forever (M12). Audio already queued stays playable.
    private func giveUpOnReply(_ message: String, _ nodeId: Int, _ gen: Int) {
        log.error("giving up on the reply")
        replyFailed(nodeId, gen, message: message)
    }

    /// Returns true when polling for this node can stop.
    private func handleLLMStatus(_ status: LLMStatus, _ nodeId: Int, _ gen: Int) async -> Bool {
        guard var track = nodes[nodeId] else { return true }
        let terminal = [TaskStatus.completed, .failed, .cancelled].contains(status.status ?? .pending)
        // Attach as soon as TTS is pending/processing (the server chain sets
        // pending at node creation) or the reply is spoken while written.
        if !track.attached && !terminal && closing?.plays != false &&
            (status.ttsStreaming || status.ttsTaskStatus == .pending || status.ttsTaskStatus == .processing) {
            attachTTS(nodeId, gen)
            track = nodes[nodeId] ?? track
        }
        switch status.status {
        case .failed? where isClosing, .cancelled? where isClosing:
            closingEnds(.status(.failed, content: nil, aloud: nil))
            return true
        default: closing?.take(.status(status.status, content: status.content, aloud: status.aloud))
        }
        if closing?.plays == false, !turnHasAudio { cueOff() }
        switch status.status {
        case .completed?:
            track.completed = true
            track.content = status.content ?? ""
            track.continuation = status.continuationNodeId
            nodes[nodeId] = track
            toastWarnings(status.warnings)
            if status.continuationNodeId == nil {
                lastReplyNodeId = nodeId
                replyContent = status.content ?? ""
                toolCallsMeta = status.toolCallsMeta
                if initialResume {
                    initialResume = false
                } else {
                    threadParentId = nodeId
                }
                // Glean starts under the last finished reply (web `onLLMComplete`).
                gleanAnchor = threadParentId ?? nodeId
                // On the turn it is reached (#648): the notice, or the limit's block.
                noteThreadLength(status.threadLength, message: status.threadLengthMessage)
                audio.refreshNowPlaying()
                // The reply's calls that change the user's data may wait for their
                // approval: asked once it is written. The dialog opens when its
                // audio, with the spoken announcement last, is over.
                Task { [weak self] in await self?.refreshApprovals(nodeId: nodeId, openDialog: true) }
                if !isClosing { askAnnouncement(nodeId, gen) }
            }
            let content = (status.content ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if content.isEmpty {
                // Nothing to speak (e.g. only a proposal card): end any chain.
                if status.continuationNodeId == nil {
                    closeStream()
                    finishReply(nodeId, gen)
                } else {
                    advanceChain(to: status.continuationNodeId!, gen)
                }
                return true
            }
            if closing?.plays == false {
                finishReply(nodeId, gen)
                return true
            }
            // A reply spoken while written already streams its audio: no POST /tts
            // (web useVoiceSession skips it for streamed nodes, M9).
            if !track.allComplete && !track.restDelivered && !(track.attached && status.ttsStreaming) {
                await triggerTTS(nodeId, gen)
            }
            return true
        case .failed?:
            if !failureToasted.contains(nodeId) {
                failureToasted.insert(nodeId)
                notices.toast(status.error ?? "Response generation failed", duration: 8)
            }
            // No reply is coming: Glean stops waiting. It starts under the failed
            // reply, which the server turns into its parent (web `onLLMFailed`).
            gleanAnchor = nodeId
            if ThreadLength.isRefusal(status.errorCode), !track.failureHandled {
                // Refused before any model call: the thread is too long for
                // another reply (#648). Said aloud instead of the error sound.
                nodes[nodeId]?.failureHandled = true
                closeStream()
                threadTooLong(.threadTooLong(message: status.error))
                return true
            }
            if let refusal = SpokenRefusal(code: status.errorCode), refusal.isAccessEnded,
               !track.failureHandled {
                // Refused before any model call: the account's access ended after
                // this turn's recording was saved (#438). The toast above says so;
                // the sentence is said instead of the error sound.
                nodes[nodeId]?.failureHandled = true
                closeStream()
                refused(refusal)
                return true
            }
            replyFailed(nodeId, gen)
            return true
        case .cancelled?:
            // Terminal (the web ignores it and stays on "Thinking…", C §10.13).
            // No error sound: nobody on this phone is waiting for a cancelled reply.
            closeStream()
            textModeReplyId = nil
            if turnHasAudio {
                finishGenerating()
            } else {
                endTurnWithError(nil, sound: false)
            }
            return true
        default:
            return false
        }
    }

    /// `POST /tts` once when the node completes without `all_complete` (idempotent).
    private func triggerTTS(_ nodeId: Int, _ gen: Int) async {
        nodes[nodeId]?.ttsAttemptAt = Date()
        do {
            let outcome = try await backend.requestTTS(nodeId: nodeId)
            guard gen == generation, currentNodeId == nodeId else { return }
            switch outcome {
            case .ready(let url):
                guard let track = nodes[nodeId], !track.restDelivered, !track.allComplete else { return }
                if track.sseDelivered {
                    // Part of the audio already came as chunks: the whole file would
                    // repeat it. Reconnect; the stream replays the rest and all_complete (M9).
                    nodes[nodeId]?.attached = false
                    attachTTS(nodeId, gen)
                } else {
                    deliverFull(nodeId, url: url, gen)
                }
            case .started:
                if nodes[nodeId]?.attached != true { attachTTS(nodeId, gen) }
            }
        } catch let error as APIError where error.status == nil {
            // Lost without an answer: the reconcile watchdog re-fires it.
            nodes[nodeId]?.ttsAttemptAt = Date()
        } catch {
            guard gen == generation, currentNodeId == nodeId else { return }
            if nodes[nodeId]?.attached == true {
                // The stream is delivering this reply (e.g. a 402 after the cap was
                // crossed mid-turn): keep it; reconcile handles a dead stream (M9).
                log.info("POST /tts failed while the stream is attached; keeping the stream")
                return
            }
            handleTTSFailure(nodeId, gen)
        }
    }

    private func attachTTS(_ nodeId: Int, _ gen: Int) {
        guard nodes[nodeId] != nil else { return }
        nodes[nodeId]?.attached = true
        if nodes[nodeId]?.ttsAttemptAt == nil { nodes[nodeId]?.ttsAttemptAt = Date() }
        timing.mark("tts_attach")
        sseTask?.cancel()
        let lastChunk = nodes[nodeId]?.highestChunk
        let stream = backend.ttsStream(nodeId: nodeId, lastChunk: lastChunk)
        sseTask = Task { [weak self] in
            do {
                for try await message in stream {
                    guard let self, gen == self.generation, self.currentNodeId == nodeId, !Task.isCancelled else { return }
                    switch message {
                    case .response(let status, let body):
                        self.handleStreamJSON(nodeId, status: status, body: body, gen)
                        return
                    case .event(let event):
                        switch TTSStreamEvent(event) {
                        case .chunkReady(let chunk):
                            self.handleChunk(nodeId, chunk, gen)
                        case .allComplete(let complete):
                            self.handleAllComplete(nodeId, complete, gen)
                            return
                        case .error:
                            self.handleTTSFailure(nodeId, gen)
                            return
                        case .close:
                            // 30-minute server limit: attach again after the last chunk.
                            self.nodes[nodeId]?.attached = false
                            self.attachTTS(nodeId, gen)
                            return
                        case .heartbeat, .other:
                            break
                        }
                    case .reconnecting:
                        break
                    }
                }
            } catch {
                guard let self, gen == self.generation, self.currentNodeId == nodeId else { return }
                // HTTP error or too many drops: the reconcile loop takes over.
                self.nodes[nodeId]?.attached = false
            }
        }
    }

    /// The stream answered JSON (C §5.4): 200 with a URL = the whole file; 400 =
    /// TTS status still null (legacy path): attach again later.
    private func handleStreamJSON(_ nodeId: Int, status: Int, body: Data, _ gen: Int) {
        let json = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
        if status == 200, let url = json?["tts_url"] as? String {
            deliverFull(nodeId, url: url, gen)
        } else {
            nodes[nodeId]?.attached = false
        }
    }

    private func handleChunk(_ nodeId: Int, _ chunk: TTSStreamEvent.Chunk, _ gen: Int) {
        guard var track = nodes[nodeId], !track.restDelivered else { return }
        let key = "\(nodeId):\(chunk.chunkIndex)"
        guard !receivedChunks.contains(key) else { return }
        receivedChunks.insert(key)
        track.sseDelivered = true
        track.highestChunk = max(track.highestChunk ?? chunk.chunkIndex, chunk.chunkIndex)
        var chapterTitle: String?
        if !track.hadAudio {
            track.hadAudio = true
            if track.completed, let title = ChapterTitle.from(content: track.content) {
                chapterTitle = title
            } else {
                chapterTitle = ChapterTitle.placeholder
                track.provisionalChunk = audio.queue.entryCount
            }
        }
        nodes[nodeId] = track
        awaitingNextNode = false
        if !turnHasAudio {
            turnHasAudio = true
            timing.mark("chunk_ready", nodeId: nodeId)
            audio.queue.generatingTTS = true
            audio.queue.loadFirst(url: chunk.audioURL, duration: chunk.duration, chapterTitle: chapterTitle) { [weak self] in
                self?.timing.markPlaying()
            }
        } else {
            audio.queue.append(url: chunk.audioURL, duration: chunk.duration, chapterTitle: chapterTitle)
        }
        state = .playing
        audio.refreshNowPlaying()
    }

    private func handleAllComplete(_ nodeId: Int, _ complete: TTSStreamEvent.Complete, _ gen: Int) {
        nodes[nodeId]?.allComplete = true
        if let index = nodes[nodeId]?.provisionalChunk, let title = ChapterTitle.from(content: complete.preview) {
            audio.queue.renameChapter(atChunk: index, to: title)
            nodes[nodeId]?.provisionalChunk = nil
        }
        if let next = complete.continuationNodeId ?? nodes[nodeId]?.continuation {
            advanceChain(to: next, gen)
            return
        }
        finishReply(nodeId, gen)
    }

    /// The turn's final node has all its audio in the queue. While one of the
    /// reply's changes waits for approval, the spoken announcement joins the
    /// end of the same queue as one more chunk (no chapter: chapters and their
    /// starts stay the reply's); then nothing more is coming. The queue keeps
    /// waiting for the answer at most `timings.announcementWait`.
    private func finishReply(_ nodeId: Int, _ gen: Int) {
        sseTask?.cancel()
        reconcileTask?.cancel()
        // After the closing words nothing more is said: a change that waits shows itself.
        if isClosing { return finishGenerating() }
        askAnnouncement(nodeId, gen)
        if announcementAnswered {
            appendAnnouncement(nodeId)
            finishGenerating()
            return
        }
        let deadline = Date().addingTimeInterval(timings.announcementWait)
        announcementWaitTask?.cancel()
        announcementWaitTask = Task { [weak self] in
            while let self, !Task.isCancelled, gen == self.generation, !self.announcementAnswered, Date() < deadline {
                try? await Task.sleep(nanoseconds: 50_000_000)
            }
            guard let self, !Task.isCancelled, gen == self.generation else { return }
            if !self.announcementAnswered { self.log.info("approval announcement not in time; the reply ends without it") }
            self.appendAnnouncement(nodeId)
            self.finishGenerating()
        }
    }

    /// Asks once per reply, as soon as its final node is written, so the answer
    /// is usually in before its audio ends.
    private func askAnnouncement(_ nodeId: Int, _ gen: Int) {
        guard announcementNode != nodeId else { return }
        announcementNode = nodeId
        announcementAnswered = false
        announcementAnswer = nil
        Task { [weak self] in
            guard let self else { return }
            let answer = try? await self.backend.approvalAnnouncement(nodeId: nodeId)
            guard gen == self.generation, self.announcementNode == nodeId else { return }
            self.announcementAnswer = answer
            self.announcementAnswered = true
        }
    }

    private func appendAnnouncement(_ nodeId: Int) {
        guard announcementNode == nodeId, let answer = announcementAnswer, let url = answer.clip else { return }
        if turnHasAudio {
            guard audio.queue.append(url: url, duration: answer.duration, chapterTitle: nil) else { return }
        } else {
            // The reply had nothing to speak (only a proposal card): the
            // announcement alone, so a listener still hears that a change waits.
            turnHasAudio = true
            audio.queue.generatingTTS = true
            audio.queue.loadFirst(url: url, duration: answer.duration, chapterTitle: nil) {}
        }
        awaitingNextNode = false
        state = .playing
        audio.announcementQueued(nodeId: nodeId, url: url)
    }

    /// Nothing more will be appended for this turn.
    private func finishGenerating() {
        sseTask?.cancel()
        reconcileTask?.cancel()
        audio.queue.generatingTTS = false
        if !turnHasAudio || awaitingNextNode || !audio.queue.hasAudio || state == .awaitingAudio {
            // Nothing (more) to play: leave "Thinking…".
            awaitingNextNode = false
            cueOff()
            // A closing reply without a voice: its text stands above Record.
            if state != .playing { state = isClosing && !turnHasAudio ? .idle : .done }
            if !turnHasAudio { audio.deactivate() }
        }
        audio.refreshNowPlaying()
    }

    /// Within-turn chain (#158): the continuation's audio joins the same queue.
    private func advanceChain(to next: Int, _ gen: Int) {
        sseTask?.cancel()
        llmTask?.cancel()
        awaitingNextNode = true
        audio.queue.generatingTTS = true
        currentNodeId = next
        textModeReplyId = next
        nodes[next] = NodeTrack()
        pollReply(next, gen)
        if state == .awaitingAudio || state == .draining {
            cueOn()
        }
        audio.refreshNowPlaying()
    }

    /// The node's whole TTS file (POST /tts 200, a JSON stream answer, or REST recovery).
    private func deliverFull(_ nodeId: Int, url: String, _ gen: Int) {
        nodes[nodeId]?.restDelivered = true
        let title = ChapterTitle.from(content: nodes[nodeId]?.content)
        if turnHasAudio {
            audio.queue.append(url: url, duration: nil, chapterTitle: title)
        } else {
            turnHasAudio = true
            audio.queue.generatingTTS = true
            audio.queue.loadFirst(url: url, duration: nil, chapterTitle: title) { [weak self] in
                self?.timing.markPlaying()
            }
        }
        awaitingNextNode = false
        state = .playing
        if let next = nodes[nodeId]?.continuation {
            advanceChain(to: next, gen)
        } else {
            finishReply(nodeId, gen)
        }
        audio.refreshNowPlaying()
    }

    /// The reply's audio failed: the server marked its TTS failed, or refused to
    /// start it.
    private func handleTTSFailure(_ nodeId: Int, _ gen: Int) {
        log.error("TTS failed for the reply")
        replyFailed(nodeId, gen)
    }

    /// The reply will not come, or not all of it: its audio or its text failed,
    /// or the turn gave up waiting for it. The error sound says so to someone
    /// not looking at the screen (Peter, 2026-10-13); with part of the reply
    /// queued, it plays after that audio, not over it. Once per node: the stream
    /// and the reconcile checks can both see the same failure.
    private func replyFailed(_ nodeId: Int, _ gen: Int, message: String? = nil) {
        guard gen == generation, let track = nodes[nodeId] else { return }
        if isClosing {
            nodes[nodeId]?.failureHandled = true
            // The turn is given up, or only its voice failed: its words can be read.
            if message != nil { closingEnds(.lost) } else { closingVoiceFailed() }
            return
        }
        guard !track.failureHandled else {
            // Already handled (sound, red dot): a further message still shows.
            if let message { notices.toast(message, duration: 8) }
            return
        }
        nodes[nodeId]?.failureHandled = true
        textModeReplyId = nil
        closeStream()
        if turnHasAudio {
            if let message { notices.toast(message, duration: 8) }
            errorSoundAfterQueue = generation
            flagError()
            finishGenerating()
            // The queue had already run out (and `queueFinished` did not take
            // the sound): nothing is left to wait for.
            if errorSoundAfterQueue == generation && state != .playing && state != .draining {
                errorSoundAfterQueue = nil
                playErrorSoundThenDeactivate()
            }
        } else {
            silentReplyId = nodeId
            endTurnWithError(message, sound: true)
        }
    }

    private func closingVoiceFailed() {
        closing?.voiceFailed()
        closeStream()
        reconcileTask?.cancel()
        if turnHasAudio || !isNoting { finishGenerating() }
    }

    private func closeStream() {
        sseTask?.cancel()
        sseTask = nil
    }

    // MARK: Recovery (#242)

    /// Reconciles against REST every 7 s while the turn is undelivered, and on
    /// foreground: lost /tts trigger, dead or lagging stream. No 60 s safety net:
    /// the web's only switches screens for its autoplay block, and ending the
    /// turn there dropped a late first chunk (M13).
    private func startReconcile(_ gen: Int) {
        reconcileTask?.cancel()
        reconcileTask = Task { [weak self] in
            while let self, !Task.isCancelled, gen == self.generation {
                try? await Task.sleep(nanoseconds: UInt64(self.timings.reconcile * 1_000_000_000))
                guard !Task.isCancelled, gen == self.generation else { return }
                await self.reconcile(foreground: false, gen)
            }
        }
    }

    /// Called when the app returns to the foreground.
    func appDidBecomeActive() {
        let gen = generation
        if isClosing { cueOff() }
        gleanResumed()
        // A change may have been decided on another device meanwhile.
        if approvalWaiting {
            Task { [weak self] in await self?.refreshApprovalsIfWaiting() }
        }
        if state == .recording && isInterrupted {
            audio.playInterruptionAlert()
        }
        guard state == .awaitingAudio || state == .draining || (state == .playing && audio.queue.generatingTTS) else { return }
        Task { await reconcile(foreground: true, gen) }
    }

    private func reconcile(foreground: Bool, _ gen: Int) async {
        guard let nodeId = currentNodeId, let track = nodes[nodeId] else { return }
        let undelivered = state == .awaitingAudio || state == .draining || audio.queue.generatingTTS
        guard undelivered else { return }
        // Lost trigger: completed, stream off, last attempt long ago.
        if track.completed && !track.attached && !track.restDelivered && !track.allComplete,
           let at = track.ttsAttemptAt, Date().timeIntervalSince(at) > timings.triggerWatchdog {
            log.info("TTS watchdog: re-firing the trigger")
            await triggerTTS(nodeId, gen)
            return
        }
        if track.completed && !track.attached && !track.restDelivered && !track.allComplete && track.ttsAttemptAt == nil {
            await triggerTTS(nodeId, gen)
            return
        }
        guard track.attached else { return }
        guard let status = try? await backend.ttsStatus(nodeId: nodeId),
              gen == generation, currentNodeId == nodeId else { return }
        if status.status == .completed, let url = status.node?.audioTTSURL {
            if nodes[nodeId]?.ttsCompletedSeenAt == nil { nodes[nodeId]?.ttsCompletedSeenAt = Date() }
            let waited = Date().timeIntervalSince(nodes[nodeId]?.ttsCompletedSeenAt ?? Date())
            if !foreground && waited < timings.catchUpGrace {
                try? await Task.sleep(nanoseconds: UInt64((timings.catchUpGrace - waited) * 1_000_000_000))
                guard gen == generation, currentNodeId == nodeId, nodes[nodeId]?.allComplete == false else { return }
            }
            guard let fresh = nodes[nodeId], !fresh.allComplete, !fresh.restDelivered else { return }
            if fresh.sseDelivered {
                log.info("TTS stream behind a completed node: reconnecting")
                nodes[nodeId]?.attached = false
                attachTTS(nodeId, gen)
            } else {
                log.info("TTS stream silent but complete: delivering the file")
                sseTask?.cancel()
                deliverFull(nodeId, url: url, gen)
            }
        } else if status.status == .failed {
            handleTTSFailure(nodeId, gen)
        }
    }

    // MARK: Queue events (wired by the owner)

    /// The queue ran out while TTS is still generating.
    func queueDrained() {
        guard state == .playing else { return }
        state = .draining
        cueOn()
        audio.refreshNowPlaying()
    }

    /// Audio is playing again (first chunk, or after a drain).
    func queueStartedPlaying() {
        cueOff()
        cueUsed = 0  // the wait is over; the next wait gets the whole cue budget
        if state == .draining { state = .playing }
        audio.refreshNowPlaying()
    }

    /// The last chunk ended and nothing more is coming.
    func queueFinished() {
        guard state == .playing || state == .draining else { return }
        state = .done
        cueOff()
        if errorSoundAfterQueue == generation {
            // The rest of the reply's audio failed: say so now that the part
            // that came has played.
            errorSoundAfterQueue = nil
            playErrorSoundThenDeactivate()
        } else {
            audio.deactivate()
        }
        audio.refreshNowPlaying()
    }

    /// The user paused the reply (screen, lock screen, AirPods out): no cue
    /// while the paused queue waits for chunks (M12).
    func playbackPaused() {
        if state == .draining { cueOff() }
    }

    /// Play again while the queue still waits for chunks: the cue resumes.
    func playbackResumed() {
        if state == .draining && audio.queue.waitingForChunks { cueOn() }
    }

    // MARK: Thinking cue

    /// Starts (or re-asserts, after an interruption) the cue, within the current
    /// wait's cue budget (`timings.cueCap`, M12).
    private func cueOn() {
        // Nobody waits for the closing words. With the phone locked the cue keeps the app
        // running until they come, as for any reply.
        if isClosing, appIsActive() || closing?.plays == false { return }
        if cueSince != nil {
            audio.startCue()
            return
        }
        let left = timings.cueCap - cueUsed
        guard left > 0 else { return }
        cueSince = Date()
        audio.startCue()
        cueCapTask?.cancel()
        cueCapTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(left * 1_000_000_000))
            guard !Task.isCancelled, let self else { return }
            self.log.info("thinking cue reached its cap for this turn")
            self.cueOff()
        }
    }

    private func cueOff() {
        cueCapTask?.cancel()
        cueCapTask = nil
        if let since = cueSince {
            cueUsed += Date().timeIntervalSince(since)
            cueSince = nil
        }
        audio.stopCue()
    }

    // MARK: Glean (#435, #475)

    /// `entry` for the request that starts a fresh thread from the Glean card
    /// (not once Glean is off: the server would not mark it either).
    private var entry: String? { gleanSession && threadParentId == nil && userGleans() ? "glean" : nil }

    /// Glean was turned on or off: the lock screen's Glean button follows now.
    /// The Voice screen follows by itself (`showsGleanButton` reads `userGleans`).
    func gleanSettingChanged() {
        guard gleanSession else { return }
        audio.refreshNowPlaying()
    }

    /// The server saved the recording as an entry (web `onEntrySaved`): the
    /// thread has a message, and Glean waits for this turn's reply.
    private func entrySaved(noText: Bool = false) {
        lastEntryHasNoText = noText
        hasRecordedMessage = true
        gleanAnchor = nil
        audio.refreshNowPlaying()
        onEntrySaved?()
    }

    private func resetGlean(session: Bool) {
        gleanTask?.cancel()
        gleanTask = nil
        gleanPhase = .idle
        gleaningDone = false
        gleanSession = session
        hasRecordedMessage = false
        gleanAnchor = nil
    }

    /// The Glean button (Voice screen or lock screen). The voice reply stops with
    /// its queue, the server starts a glean under `gleanAnchor` (a live call on its
    /// default model: no picker in voice, as on the web), and the wait begins; `onGleaningReady` then opens the
    /// gleaning in text. The gleaning never goes to TTS. Returns once the request
    /// is answered (a lock-screen intent waits that long): false when it failed,
    /// with a toast saying why (none for the spend cap, whose banner says it).
    @discardableResult
    func glean() async -> Bool {
        guard canGlean, let anchor = gleanAnchor else { return false }
        gleanPhase = .starting
        gleaningDone = false
        stopReplyForGlean()
        audio.refreshNowPlaying()
        do {
            let answer = try await backend.startGlean(nodeId: anchor, source: gleanSource())
            guard gleanPhase == .starting else { return true }  // a new conversation meanwhile
            guard let id = answer.llmNodeId else {
                gleanPhase = .idle
                audio.refreshNowPlaying()
                if let prompt = answer.promptNodeId { onGleaningReady?(prompt) }
                return true
            }
            gleanPhase = .waiting(nodeId: id)
            audio.refreshNowPlaying()
            waitForGleaning(id)
            return true
        } catch {
            guard gleanPhase == .starting else { return false }
            gleanPhase = .idle
            audio.refreshNowPlaying()
            if SpendCap.isSpendCapError(error) {
                notices.spendCapped()
            } else {
                notices.toast((error as? APIError)?.userMessage(fallback: "Could not start the glean.")
                              ?? "Could not start the glean.", duration: 6)
            }
            return false
        }
    }

    /// The voice reply and its queue stop (web: `audio.stop()` before the glean);
    /// the server still finishes writing the reply's audio.
    private func stopReplyForGlean() {
        guard state != .idle else { return }
        timing.endTurn()
        resetTurn(keepQueue: false)
        state = .idle
        audio.deactivate()
    }

    /// llm-status every `gleanPoll` until the gleaning finishes or fails, with the
    /// reply's limits: no answer for `llmErrorGiveUp`, or `llmGiveUp` in all, ends
    /// the wait (the thread page keeps watching).
    private func waitForGleaning(_ id: Int) {
        gleanTask?.cancel()
        gleanDeadline = Date().addingTimeInterval(timings.llmGiveUp)
        gleanLastAnswer = Date()
        // A lock-screen Glean starts with the app in the background.
        gleanInactiveSince = appIsActive() ? nil : Date()
        gleanTask = Task { [weak self] in
            guard let self else { return }
            var outcome: TaskStatus?
            var answer: LLMStatus?
            while !Task.isCancelled, self.gleanPhase == .waiting(nodeId: id) {
                do {
                    let status = try await self.backend.llmStatus(nodeId: id)
                    self.gleanLastAnswer = Date()
                    if let s = status.status, s.isTerminal {
                        outcome = s
                        answer = status
                        break
                    }
                } catch {
                    // Transient: asked again below.
                }
                guard !Task.isCancelled, self.gleanPhase == .waiting(nodeId: id) else { return }
                if self.gleanLimitReached() { break }
                try? await Task.sleep(nanoseconds: UInt64(self.timings.gleanPoll * 1_000_000_000))
            }
            guard !Task.isCancelled, self.gleanPhase == .waiting(nodeId: id) else { return }
            if outcome == nil, let last = try? await self.backend.llmStatus(nodeId: id),
               let s = last.status, s.isTerminal {
                // One more question before giving up: the gleaning may be in.
                outcome = s
                answer = last
            }
            guard !Task.isCancelled, self.gleanPhase == .waiting(nodeId: id) else { return }
            if outcome == .failed, let refusal = SpokenRefusal(code: answer?.errorCode),
               refusal == .gleanedThrough {
                self.gleanRefused(refusal, message: answer?.error)
                return
            }
            if outcome == .failed, GleanSources.otherSourceRefusals.contains(answer?.errorCode ?? "") {
                self.gleanFoundNothingNew(message: answer?.error)
                return
            }
            self.gleaningLanded(id, outcome)
        }
    }

    /// A news or World risks glean with nothing (more) to read (NEWS_GLEAN_V1):
    /// refused before any model call. Shown, and the Voice screen stays, as the
    /// web's Voice page does; nothing is said aloud (the web says nothing either).
    /// With the app in the background (a lock-screen Glean) the toast is not
    /// seen, so the same sentence also comes as a notification, as every other
    /// lock-screen Glean that does not come through does.
    private func gleanFoundNothingNew(message: String?) {
        gleanPhase = .idle
        gleanTask = nil
        gleanInactiveSince = nil
        gleaningDone = false
        audio.refreshNowPlaying()
        let trimmed = message?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let text = trimmed.isEmpty ? GleanSources.nothingNewText : trimmed
        notices.toast(text, duration: 8)
        if !appIsActive() { notices.notify(.gleanNothingNew, body: text) }
    }

    /// The thread has gleaned all of today's tweets (#717): the server refused the
    /// Glean before any model call. Said aloud and shown, as the other refusals
    /// are (web: VoicePage); the Voice screen stays, as there is no gleaning to
    /// open, and the conversation stays where it was, Glean under the same message.
    private func gleanRefused(_ refusal: SpokenRefusal, message: String?) {
        gleanPhase = .idle
        gleanTask = nil
        gleanInactiveSince = nil
        gleaningDone = false
        audio.refreshNowPlaying()
        notices.toast(message ?? refusal.text, duration: 8)
        speakThenDeactivate(refusal)
    }

    /// The wait's limits (`llmGiveUp` in all, `llmErrorGiveUp` without an
    /// answer), only while the app is active.
    private func gleanLimitReached() -> Bool {
        guard appIsActive() else { return false }
        let now = Date()
        return now >= gleanDeadline || now.timeIntervalSince(gleanLastAnswer) > timings.llmErrorGiveUp
    }

    /// The app went to the background: the glean wait's limits pause.
    func appDidEnterBackground() {
        if gleanAccepted && gleanInactiveSince == nil { gleanInactiveSince = Date() }
        if isClosing, [.stopping, .transcribing, .awaitingAudio].contains(state)
            || (state == .draining && audio.queue.waitingForChunks) { cueOn() }
    }

    /// Back in the foreground: the time away does not count against the wait,
    /// and the no-answer limit starts again (the first poll after waking may fail).
    private func gleanResumed() {
        guard gleanAccepted else { return }
        if let since = gleanInactiveSince {
            gleanDeadline = gleanDeadline.addingTimeInterval(Date().timeIntervalSince(since))
        }
        gleanInactiveSince = nil
        gleanLastAnswer = Date()
    }

    /// The gleaning finished, failed, or the wait gave up: it opens in text, and
    /// in every case the conversation moves to it, a step in the conversation
    /// (web: Voice from a gleaning records under it, and Glean again starts there).
    private func gleaningLanded(_ id: Int, _ outcome: TaskStatus?) {
        gleanPhase = .idle
        gleanTask = nil
        gleanInactiveSince = nil
        if state == .idle || state == .done { threadParentId = id }
        gleanAnchor = id
        gleaningDone = outcome == .completed
        audio.refreshNowPlaying()
        onGleaningReady?(id)
    }

    // MARK: Changes waiting for approval

    /// Asks the server for the thread's waiting calls (`nodeId`, else the
    /// conversation's node). `openDialog`: the dialog opens by itself once
    /// nothing plays (a reply just written, a thread just opened). A failed
    /// request keeps what was known.
    func refreshApprovals(nodeId: Int? = nil, openDialog: Bool) async {
        guard let node = nodeId ?? approvalsNodeId else { return }
        let epoch = approvalsEpoch
        guard let items = try? await backend.pendingApprovals(nodeId: node), epoch == approvalsEpoch else { return }
        approvalsListedNode = node
        setApprovals(items, listedFor: node)
        if openDialog && !items.isEmpty {
            approvalDialogWanted = true
            openApprovalDialogIfDue()
        }
    }

    /// Asks again only while something waits: the app came back, the Voice
    /// screen returned, or a call was decided on the thread screen. A thread
    /// with nothing waiting costs no request.
    func refreshApprovalsIfWaiting(openDialog: Bool = false) async {
        guard approvalWaiting else { return }
        await refreshApprovals(openDialog: openDialog)
    }

    /// The dialog decided calls: what still waits. With nothing left, Record
    /// (the lock screen's too) is offered again at once.
    func approvalsChanged(_ items: [ToolApproval]) {
        setApprovals(items, listedFor: nil)
    }

    /// The Voice screen showed the dialog.
    func approvalDialogOpened() {
        approvalDialogDue = false
    }

    private func setApprovals(_ items: [ToolApproval], listedFor node: Int?) {
        waitingApprovals = items
        if items.isEmpty {
            approvalDialogWanted = false
            approvalDialogDue = false
        }
        if let node { onApprovalsListed?(node, items) }
        audio.refreshNowPlaying()
    }

    /// Opens the dialog when it is wanted and nothing plays: after the reply's
    /// audio ended (`done`), or between turns. A reply the user paused keeps
    /// the dialog closed (the screen's Review opens it).
    private func openApprovalDialogIfDue() {
        guard approvalDialogWanted, approvalWaiting, !replyFollowing, state == .idle || state == .done else { return }
        approvalDialogWanted = false
        approvalDialogDue = true
    }

    private func clearApprovals() {
        approvalsEpoch += 1
        approvalsListedNode = nil
        waitingApprovals = []
        approvalDialogWanted = false
        approvalDialogDue = false
    }

    // MARK: Cancel and reset

    /// The ✕ under "Thinking…", or lock-screen "next track" while thinking
    /// (web `handleCancelProcessing`). The server keeps generating.
    func cancelProcessing() {
        // Not while Stop is still uploading: that would drop the recording before
        // finalize (a second "next" press, M11). The web cancels only once thinking.
        guard state != .stopping else { return }
        timing.endTurn()
        // No reply is coming for this turn, so Glean stops waiting for it and
        // starts under the user's message (web `onCancelled`, #514).
        if let userNodeId = turnUserNodeId, gleanAnchor == nil, hasRecordedMessage {
            gleanAnchor = userNodeId
        }
        resetTurn(keepQueue: false)
        state = .idle
        audio.deactivate()
        audio.refreshNowPlaying()
    }

    /// Leaving the Voice screen (the web's unmount cleanup).
    /// - Returns: the left recording's task, when one was left (a Logout waits
    ///   for it, #768).
    @discardableResult
    func tearDown() -> Task<RecordingLeft, Never>? {
        timing.endTurn()
        // Left mid-recording (#753): the recorder queues the unfinished
        // segment with the others, so the recovery banner has everything said,
        // and is free at once (`resetTurn`'s cancel finds nothing running).
        // Then a recording with no earlier piece and under
        // `VoiceRecorder.shortestKeptRecording` (a Record tapped by accident)
        // is discarded: kept, it stayed in 'recording' on the server, where
        // Text mode found it as a draft that no Send or Discard removed. One
        // whose chunks are all on the server is released, so the next Voice
        // screen offers it at once instead of after the server's live window.
        // One with chunks still on the phone is left as it is, and so is one
        // this phone continued meanwhile. In `.starting` the recorder runs only
        // for a continued session waiting for its claim, which sends nothing
        // (#388); `sessionId` may still name the last turn's session, and a
        // new session created meanwhile is discarded by the start flow.
        // What was said before that, into a live conversation's microphone, is kept.
        _ = keepEarlySound()
        // A live conversation sends its last words by itself; the request that answers
        // Stop outlives the screen.
        live?.reset()
        var left: Task<RecordingLeft, Never>?
        if recorder.isStoppedAlong {
            recorder.over()
        } else if state == .recording || state == .starting {
            left = leaveRecording()
        }
        resetTurn(keepQueue: false)
        state = .idle
        aiBlock = nil
        lengthNotice = false
        // A refusal's sentence goes with the screen (#648).
        stopSpeech()
        // The next Voice screen is a new conversation, not a reply to this one.
        page = nil
        threadParentId = nil
        lastReplyNodeId = nil
        resetGlean(session: false)
        clearApprovals()
        audio.deactivate()
        audio.voiceConversationEnded()
        audio.refreshNowPlaying()
        return left
    }

    private func resetTurn(keepQueue: Bool) {
        generation += 1
        [flowTask, tickTask, llmTask, sseTask, reconcileTask, announcementWaitTask].forEach { $0?.cancel() }
        flowTask = nil; tickTask = nil; llmTask = nil; sseTask = nil; reconcileTask = nil; announcementWaitTask = nil
        announcementNode = nil
        announcementAnswered = false
        announcementAnswer = nil
        if state == .recording || state == .starting { recorder.cancel() }
        cueOff()
        if !keepQueue {
            // Unloaded, not only stopped: a cancelled turn must not leave the last
            // reply on the lock screen, where play (or the next press) replays it.
            audio.queue.stop()
            audio.queue.close()
            audio.queue.generatingTTS = false
        }
        endInterruption()
        sessionId = nil
        currentNodeId = nil
        textModeReplyId = nil
        nodes = [:]
        receivedChunks = []
        turnHasAudio = false
        awaitingNextNode = false
        isPaused = false
        replyContent = nil
        toolCallsMeta = nil
        endClosing()
    }

    private func finishQuietly() {
        cueOff()
        endClosing()
        state = .idle
        audio.deactivate()
        audio.refreshNowPlaying()
    }

    // MARK: Refusals said aloud (#648, #651)

    /// The thread is too long for another AI reply (a refused start, a recording
    /// whose reply was skipped, a reply the server refused): the turn ends, the
    /// sentence is said aloud, and the screen shows the block with a way to start
    /// a new thread. Not a failure: no error sound and no red dot.
    private func threadTooLong(_ block: VoiceAIBlock) {
        [llmTask, sseTask, reconcileTask, tickTask].forEach { $0?.cancel() }
        textModeReplyId = nil
        cueOff()
        audio.queue.generatingTTS = false
        aiBlock = block
        endClosing()
        state = .idle
        audio.refreshNowPlaying()
        speakThenDeactivate(.threadTooLong)
    }

    /// A turn the server refused after the recording (a recording saved without a
    /// reply, the legacy reply request): the turn ends quietly, as before, and the
    /// refusal's sentence says why (#651). Not a failure: no error sound.
    private func refused(_ refusal: SpokenRefusal) {
        [llmTask, sseTask, reconcileTask, tickTask].forEach { $0?.cancel() }
        textModeReplyId = nil
        cueOff()
        audio.queue.generatingTTS = false
        endClosing()
        state = .idle
        audio.refreshNowPlaying()
        speakThenDeactivate(refusal)
    }

    /// A record press where Voice mode is already known to be closed for a thread
    /// too long (the lock screen's Record, also on Continue while the reply
    /// plays): the reply stops, as Continue stops it, and the sentence says why,
    /// as a refused start does. Returns once it has been said: the lock screen's
    /// intent keeps the app running only until it returns.
    func announceBlock() async {
        guard let block = aiBlock, block.isThreadTooLong, phase == .ready || phase == .playback else { return }
        await announce(.threadTooLong)
    }

    /// A record press refused for the monthly usage limit already known on this
    /// phone (#651): the Voice screen's Record and Continue, the lock screen's
    /// Record. Said aloud as `announceBlock` says the thread's length, the reply
    /// stopped first as Continue stops it; returns once it has been said.
    func announceUsageLimit() async {
        guard phase == .ready || phase == .playback, !isGleaning else { return }
        await announce(.usageLimit)
    }

    /// The lock screen's Record while a change waits for approval (a card not
    /// yet updated, #651): said aloud when nothing plays. A reply that plays goes
    /// on (replaying it stays possible, Peter, 2026-11-12), and its own
    /// announcement says it at its end. Returns once it has been said.
    func announceApprovalWaiting() async {
        guard approvalWaiting, state == .idle || state == .done,
              !(audio.queue.hasAudio && audio.queue.isPlaying) else { return }
        speakThenDeactivate(.approvalWaiting)
        await untilSpoken()
    }

    /// The refusal's sentence for a press refused on the phone. Never over a
    /// reply (review of #675): a turn in progress ends, as Continue ends it, and
    /// a finished reply being replayed (the turn stays `.done` then) stops, still
    /// loaded and replayable.
    private func announce(_ refusal: SpokenRefusal) async {
        if state != .idle && state != .done {
            timing.endTurn()
            resetTurn(keepQueue: false)
            state = .idle
            audio.refreshNowPlaying()
        } else if audio.queue.hasAudio && audio.queue.isPlaying {
            audio.queue.stop()
            audio.refreshNowPlaying()
        }
        speakThenDeactivate(refusal)
        await untilSpoken()
    }

    /// Returns once the sentence being said (if any) has been said, or stopped.
    func untilSpoken() async {
        while let task = speechTask {
            await task.value
            if speechTask == task { speechTask = nil }
        }
    }

    /// The sentence, then the session's end (as the error sound: deactivating
    /// while it is said would cut it off). Only the latest sentence ends the
    /// session: a second refusal's sentence starts while the first is said, and
    /// the first one's end must not cut it off. A new turn meanwhile keeps the
    /// session.
    private func speakThenDeactivate(_ refusal: SpokenRefusal) { speakThenDeactivate { await $0.speak(refusal) } }

    private func speakThenDeactivate(_ speak: @escaping (VoiceAudio) async -> Void) {
        speechToken += 1
        let token = speechToken
        let gen = generation
        speechTask = Task { [weak self] in
            guard let self else { return }
            await speak(self.audio)
            guard token == self.speechToken else { return }
            self.speechTask = nil
            guard gen == self.generation, self.state == .idle || self.state == .done else { return }
            self.audio.deactivate()
        }
    }

    /// A new recording starts (or Voice closes): the sentence stops at once, so
    /// the microphone never hears it, and its end leaves the session alone.
    private func stopSpeech() {
        guard speechTask != nil else { return }
        speechToken += 1
        speechTask = nil
        audio.stopSpeaking()
    }

    /// How close the thread the last reply reached is to its limit (#648; the
    /// reply's llm-status `thread_length`, or the screen's availability): the
    /// notice line under the record button, or at the limit the block, shown
    /// without being said (nothing was refused yet; the next record press says
    /// it). Not while a recording runs.
    func noteThreadLength(_ length: ThreadLength?, message: String? = nil) {
        guard phase != .recording else { return }
        switch length {
        case .limit?:
            aiBlock = .threadTooLong(message: message)
            lengthNotice = false
        case .notice?:
            lengthNotice = true
        case nil:
            lengthNotice = false
        }
    }

    private func endTurnWithError(_ message: String?, sound: Bool) {
        if let message { notices.toast(message, duration: 8) }
        [llmTask, sseTask, reconcileTask, tickTask].forEach { $0?.cancel() }
        textModeReplyId = nil
        cueOff()
        endClosing()
        audio.queue.generatingTTS = false
        state = .idle
        flagError()
        if sound {
            playErrorSoundThenDeactivate()
        } else {
            audio.deactivate()
        }
        audio.refreshNowPlaying()
    }

    /// The error sound, then the session's end. Deactivating the session while
    /// the sound plays would cut it off, and in the background the app cannot
    /// activate the session again to play it. A new turn meanwhile keeps the
    /// session.
    private func playErrorSoundThenDeactivate() {
        audio.playErrorSound()
        let gen = generation
        Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64((self?.timings.errorSound ?? 0) * 1_000_000_000))
            guard let self, gen == self.generation else { return }
            self.audio.deactivate()
        }
    }

    private func flagError() {
        hasError = true
        errorDotTask?.cancel()
        errorDotTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64((self?.timings.errorDot ?? 3) * 1_000_000_000))
            guard !Task.isCancelled else { return }
            self?.hasError = false
        }
    }

    private func toastWarnings(_ warnings: [String]) {
        for warning in warnings where !toastedWarnings.contains(warning) {
            toastedWarnings.insert(warning)
            notices.toast(warning, duration: 8)
        }
    }
}

/// Where a voice turn's wait goes (#371; web `utils/voiceTiming.js`). Marks
/// `rec_stop`, `finalize_acked`, `llm_node_known`, `tts_attach`, `chunk_ready`,
/// `playing` (never `autoplay_blocked`: the app starts the reply itself).
/// Failures are ignored; timing never affects the turn.
@MainActor
final class VoiceTiming {
    private struct Turn {
        var nodeId: Int?
        var marks: [String: Double]
        var sent = false
    }

    private let backend: VoiceBackend
    private var turn: Turn?
    var now: () -> Double = { Date().timeIntervalSince1970 * 1000 }

    init(backend: VoiceBackend) {
        self.backend = backend
    }

    var marks: [String: Double] { turn?.marks ?? [:] }

    func startTurn() {
        turn = Turn(nodeId: nil, marks: ["rec_stop": now()])
    }

    func endTurn() {
        turn = nil
    }

    func setTurnNode(_ nodeId: Int) {
        if turn != nil && turn?.nodeId == nil { turn?.nodeId = nodeId }
    }

    func mark(_ stage: String, nodeId: Int? = nil) {
        guard let current = turn, current.marks[stage] == nil else { return }
        if let nodeId, current.nodeId != nodeId { return }
        turn?.marks[stage] = now()
    }

    /// First audio is playing: send the marks once, with the clock offset.
    func markPlaying() {
        guard var current = turn, !current.sent, current.marks["chunk_ready"] != nil else { return }
        current.marks["playing"] = now()
        current.sent = true
        turn = current
        guard let nodeId = current.nodeId else { return }
        let marks = current.marks
        Task {
            var best: (rtt: Double, offset: Double)?
            for _ in 0..<3 {
                let t0 = now()
                guard let server = try? await backend.timingClock() else { return }
                let t1 = now()
                let rtt = t1 - t0
                if best == nil || rtt < best!.rtt { best = (rtt, server * 1000 - (t0 + t1) / 2) }
            }
            guard let best else { return }
            await backend.postTiming(nodeId: nodeId, marks: marks, offsetMs: best.offset, rttMs: best.rtt)
        }
    }
}
