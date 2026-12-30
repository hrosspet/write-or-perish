import AVFoundation
import Observation
import UIKit
import UserNotifications
import os

/// The app's audio, owned by `AppState` (design doc §3 "the shared audio player"):
/// one audio session, one queue player (voice mode and the mini-player share it,
/// C §8.4 option A), the thinking cue and chimes, the lock screen (Now Playing
/// and the voice Live Activity), and the voice conversation.
@MainActor
@Observable
final class AudioCenter {
    let player = ChunkQueuePlayer()
    @ObservationIgnored let sounds = SoundPlayer()
    @ObservationIgnored let session = AudioSessionController()
    @ObservationIgnored let nowPlaying = NowPlayingController()
    /// Decides between the entry's heading and a fixed title in Now Playing.
    @ObservationIgnored var lockState: DeviceLockState = SystemLockState() {
        didSet { lockState.onChange = { [weak self] in self?.refreshNowPlaying() } }
    }
    @ObservationIgnored let liveActivity = VoiceLiveActivity()
    @ObservationIgnored lazy var call: CallController = {
        #if DEBUG
        let debugFolder = app?.launch.debugCallSoundFolder.map { URL(fileURLWithPath: $0) }
        #else
        let debugFolder: URL? = nil
        #endif
        let controller = CallController(audio: session, api: { [weak self] in self!.app!.api }, debugFolder: debugFolder)
        controller.isOffered = { [weak self] in self?.recordingsAreLive ?? false }
        controller.willStart = { [weak self] in self?.makeRoomForCall() }
        #if DEBUG
        if debugFolder != nil {
            debugInterruptions = DebugInterruptions { [weak self] in self?.handleSessionEvent($0) }
        }
        #endif
        return controller
    }()
    #if DEBUG
    @ObservationIgnored private var debugInterruptions: DebugInterruptions?
    #endif

    /// Every recording on the Voice screen is a live conversation (LIVE_CALL_V1,
    /// docs/LIVE-CALL.md). Not with the Debug audio file, which has no microphone to
    /// share, and not offline: Record from the lock screen needs no wait to find out.
    private var recordingsAreLive: Bool {
        guard let app, app.capabilities.liveCall, NetworkStatus.shared.isOnline else { return false }
        return !usesDebugAudioFile
    }

    /// A live conversation begins: other sound stops.
    private func makeRoomForCall() {
        // An entry whose sound is still loading would begin in the middle of it.
        listenTask?.cancel()
        setLoading(nil)
        if player.source != .voice && player.isLoaded { player.close() }
        sounds.stopCue()
        sounds.prepareCue()
    }

    /// A refused Voice turn's sentence (#651): its clip, else the device's speech.
    @ObservationIgnored let refusalVoice = RefusalVoice()
    @ObservationIgnored private let refusalClips = ClipSpeaker()

    /// The Voice screen is on screen (the mini-player hides there).
    var voiceScreenVisible = false
    /// Chunked audio uploads between their accepted init and their finalize
    /// (`NodeFormModel.uploadInChunks`).
    private(set) var uploadsInProgress = 0
    /// Listen-aloud: the node/profile/item whose audio is loading (spinner).
    private(set) var loadingSource: ChunkQueuePlayer.Source?

    @ObservationIgnored private weak var app: AppState?
    /// Listen-aloud results per target and content (web SpeakerIcon's cached URLs).
    @ObservationIgnored var listenCache: [ListenCacheKey: ListenCacheEntry] = [:]
    var appState: AppState? { app }
    /// The writing form's recorder while it runs (interruptions go to it).
    @ObservationIgnored weak var activeDictation: DictationController?
    /// The system's permission prompts at a record press (tests set their own).
    @ObservationIgnored var permissions = RecordingPermissions()
    /// The recordings' upload queue (tests set their own).
    @ObservationIgnored var uploader: ChunkUploader = .shared
    @ObservationIgnored var voiceController: VoiceTurnController?
    @ObservationIgnored private var observers: [NSObjectProtocol] = []
    @ObservationIgnored var listenTask: Task<Void, Never>?
    /// A read-aloud failed after part of its audio arrived: announce it when that audio ends.
    @ObservationIgnored var pendingListenFailure: ChunkQueuePlayer.Source?
    @ObservationIgnored let log = Logger(subsystem: "org.loore.app", category: "audio")

    init() {
        player.willPlay = { [weak self] in self?.prepareSessionForPlayback() }
        player.mayPlay = { [weak self] in self?.call.isOn != true }
        player.onStateChange = { [weak self] in self?.refreshNowPlaying() }
        player.onDrained = { [weak self] in
            guard let self, self.player.source == .voice else { return }
            self.voiceController?.queueDrained()
        }
        player.onFinished = { [weak self] in
            guard let self else { return }
            if self.player.source == .voice {
                self.voiceController?.queueFinished()
            } else if self.finishedQueue() {
                // Deactivating now would cut the error sound off.
                Task { [weak self] in
                    try? await Task.sleep(nanoseconds: UInt64(ToneSynth.errorSoundLength * 1_000_000_000))
                    self?.deactivate()
                }
            } else {
                self.session.deactivate()
            }
        }
        player.onTransport = { [weak self] playing in
            guard let self, self.player.source == .voice else { return }
            if playing { self.voiceController?.playbackResumed() } else { self.voiceController?.playbackPaused() }
        }
        player.onPlaybackError = { [weak self] message in
            _ = self?.app?.toasts.show(message, duration: 6)
        }
        player.onStartedPlaying = { [weak self] in
            guard let self, self.player.source == .voice else { return }
            self.voiceController?.queueStartedPlaying()
        }
        session.onEvent = { [weak self] event in self?.handleSessionEvent(event) }
        liveActivity.onEnded = { [weak self] in self?.refreshNowPlaying() }
        lockState.onChange = { [weak self] in self?.refreshNowPlaying() }
        refusalVoice.fetch = { [weak self] refusal in await self?.refusalClip(refusal) }
        refusalVoice.playClip = { [refusalClips] data in await refusalClips.play(data) }
        refusalVoice.stopClip = { [refusalClips] in refusalClips.stop() }
        refusalVoice.sayOnDevice = { [sounds] text in await sounds.speak(text) }
        refusalVoice.stopDevice = { [sounds] in sounds.stopSpeaking() }
        VoiceActivityCommands.handler = { [weak self] command in await self?.runLockScreenCommand(command) }
        observers.append(NotificationCenter.default.addObserver(forName: UIApplication.didBecomeActiveNotification,
                                                                object: nil, queue: .main) { [weak self] _ in
            RecordingLog.shared.note("app active")
            MainActor.assumeIsolated { self?.appDidBecomeActive() }
        })
        observers.append(NotificationCenter.default.addObserver(forName: UIApplication.didEnterBackgroundNotification,
                                                                object: nil, queue: .main) { [weak self] _ in
            RecordingLog.shared.note("app in background")
            MainActor.assumeIsolated { self?.voiceController?.appDidEnterBackground() }
        })
        observers.append(NotificationCenter.default.addObserver(forName: NetworkStatus.cameBack,
                                                                object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.uploader.sendWaiting() }
        })
    }

    /// The app came to the foreground (also at launch).
    func appDidBecomeActive() {
        call.appBecameActive()
        voiceController?.appDidBecomeActive()
        // A change may have been decided on another device meanwhile.
        recheckQueuedAnnouncement()
        // A deleted account's 30 days may have ended while the app was in
        // the background (#777).
        uploader.removeEnded()
        // Audio that could not be sent before.
        uploader.sendWaiting()
    }

    /// Connects to the app (API client, cookies, toasts). Called once by `AppState`.
    func attach(_ app: AppState) {
        self.app = app
        // What a killed app left in tmp/ (exports, downloads, imports, dictation).
        PrivateFiles.sweepTemporary()
        // …and on the lock screen: a conversation does not survive a relaunch.
        liveActivity.endLeftovers()
        player.cookiesProvider = { [weak app] in app?.api.backendCookies() ?? [] }
        player.urlResolver = { [weak app] raw in
            if raw.hasPrefix("http://") || raw.hasPrefix("https://") || raw.hasPrefix("file://") { return URL(string: raw) }
            return app?.environment.url(path: raw)
        }
        connect(uploader)
    }

    /// The recordings' queue asks the server, and tells the person, through the app.
    func connect(_ uploader: ChunkUploader) {
        uploader.chunkURL = { [weak self] sessionId in
            self?.app?.environment.url(path: APIPath.streamingChunk(sessionId))
        }
        uploader.release = { [weak self] sessionId in
            guard let api = self?.app?.api else { return false }
            do {
                _ = try await api.data(for: .streamingRelease(sessionId))
                return true
            } catch {
                // Another device has it, or it is gone: nothing to do either.
                return (error as? APIError)?.status.map { $0 != 401 && $0 < 500 } ?? false
            }
        }
        uploader.signs.ask = { [weak self] sessionId, sign in
            guard let api = self?.app?.api else { return nil }
            do {
                let body = try await api.data(for: .streamingAlive(sessionId, sign)).0
                return RecordingAnswer.isObject(body) ? RecordingAnswer(body: body) : nil
            } catch {
                // 404: a server from before A.247, or a recording it does not
                // know. It wants no sign of life.
                return (error as? APIError)?.status == 404 ? RecordingAnswer() : nil
            }
        }
        // Where a late piece of a recording went, or what became of it: it stays
        // until dismissed, as it says where to find what was said (A.247).
        uploader.onMessage = { [weak self] sessionId, words in
            _ = self?.app?.toasts.showLasting(words)
            // Stopped just now, and maybe in a pocket.
            if VoiceRecorder.finishing.contains(sessionId) { LocalNotifier.post(.recordingStopped, body: words) }
        }
        // Any request finds out whether the sign-in has ended, and signs out then
        // (`APIEvent.unauthorized`).
        uploader.onUnauthorized = { [weak self] in
            guard let api = self?.app?.api else { return }
            api.fireAndForget(APIRequest(.get, APIPath.dashboard, query: [URLQueryItem(name: "profile", value: "0")]))
        }
    }

    // MARK: A recording in progress (#438)

    /// A Voice turn from its recording to its transcript, a dictation from its
    /// recording to its transcript, or a chunked upload until its finalize. While
    /// one is, the app does not switch to the not-let-in screen (`RootView`): the
    /// server still takes that recording's chunks and finalize when the account
    /// stops being let in, and the screen's going away would stop it.
    var recordingInProgress: Bool {
        isRecordingSound || uploadsInProgress > 0
    }

    /// A Voice turn or a dictation is being recorded or sent.
    private var isRecordingSound: Bool {
        if let voice = voiceController,
           [.recording, .stopping, .transcribing].contains(voice.state) { return true }
        // Read through the controllers (observed), and a form closed meanwhile
        // (its controller gone) holds nothing.
        return dictations.values.contains { [.recording, .finalizing].contains($0.ref?.state ?? .idle) }
    }

    private final class WeakDictation {
        weak var ref: DictationController?
        init(_ ref: DictationController) { self.ref = ref }
    }
    /// Dictations between their first chunk and their transcript.
    @ObservationIgnored private var dictations: [ObjectIdentifier: WeakDictation] = [:]

    func dictation(_ controller: DictationController, inProgress: Bool) {
        let id = ObjectIdentifier(controller)
        dictations[id] = inProgress ? WeakDictation(controller) : nil
    }

    func beginUpload() { uploadsInProgress += 1 }
    func endUpload() { uploadsInProgress = max(0, uploadsInProgress - 1) }

    // MARK: Voice conversation

    /// What was said into a recording that was left before the server had opened it.
    @ObservationIgnored private(set) lazy var unopened: UnopenedRecordings = {
        let store = UnopenedRecordings(uploader: uploader, backend: LiveVoiceBackend(
            api: { [weak self] in self!.app!.api }, sse: { [weak self] in self!.app!.sse }))
        store.onOffered = { [weak self] in self?.voiceController?.unfinishedRecordingArrived() }
        store.onRefused = { [weak self] in self?.app?.toasts.show($0, duration: 8) }
        return store
    }()

    /// The voice conversation (created on first use; one per app, like the web page's hook).
    var voice: VoiceTurnController {
        if let voiceController { return voiceController }
        let backend = LiveVoiceBackend(api: { [weak self] in self!.app!.api },
                                       sse: { [weak self] in self!.app!.sse })
        let debugFile: URL? = {
            #if DEBUG
            return app?.launch.debugAudioFile.map { URL(fileURLWithPath: $0) }
            #else
            return nil
            #endif
        }()
        let controller = VoiceTurnController(backend: backend,
                                             recorder: VoiceRecorder(uploader: uploader, debugFile: debugFile),
                                             audio: self, notices: self)
        controller.model = { [weak self] in self?.app?.user?.preferredModel }
        controller.aiUsage = { [weak self] in self?.app?.user?.defaultAIUsage.rawString ?? "none" }
        // The user's chosen Glean source (NEWS_GLEAN_V1), as the web's Voice page.
        controller.gleanSource = { [weak self] in self?.app?.capabilities.gleanSource }
        // Account's Glean switch, read live: Glean off takes the button away.
        controller.userGleans = { [weak self] in self?.app?.capabilities.gleanEnabled ?? false }
        controller.onGleaningReady = { [weak self] id in self?.openGleaning(id) }
        controller.onEntrySaved = { [weak self] in self?.app?.markHasOwnEntries() }
        controller.appIsActive = { UIApplication.shared.applicationState == .active }
        controller.onApprovalsListed = { [weak self] node, items in
            guard let model = self?.makeVoiceApprovals() else { return }
            model.nodeId = node
            model.update(items, autoOpen: false)
        }
        controller.live = call
        controller.unopened = unopened
        voiceController = controller
        return controller
    }

    // MARK: Changes waiting for approval in the voice conversation (2026-11-12)

    /// The Voice screen's approval dialog: the thread screen's model and dialog,
    /// fed by the conversation's list (`VoiceTurnController.waitingApprovals`).
    /// Kept here, with the conversation, so a decision reaches the lock screen
    /// whichever screen is showing.
    private(set) var voiceApprovals: ToolApprovalsModel?

    @discardableResult
    func makeVoiceApprovals() -> ToolApprovalsModel? {
        if let voiceApprovals { return voiceApprovals }
        guard let app else { return nil }
        let model = ToolApprovalsModel(api: app.api, nodeId: voiceController?.approvalsNodeId ?? 0)
        model.onApproved = { [weak app] item in ToolApprovalsModel.signalApproved(item, signals: app?.signals) }
        model.onPendingChanged = { [weak self] items in
            self?.voiceController?.approvalsChanged(items)
            self?.recheckQueuedAnnouncement()
        }
        model.onGroupDone = { [weak model] in
            // The next reply's calls, if any, follow at once: the Voice screen's
            // dialog has no "Later", and it closes when nothing waits.
            if model?.pending.isEmpty == false { model?.review() }
        }
        voiceApprovals = model
        return model
    }

    /// A call was decided on a thread screen: a voice conversation waiting for
    /// it asks the server again (only while something waits there), and so does
    /// an announcement at the end of the loaded queue.
    func toolApprovalsDecidedElsewhere() {
        recheckQueuedAnnouncement()
        guard let voice = voiceController, voice.approvalWaiting else { return }
        Task { await voice.refreshApprovalsIfWaiting() }
    }

    // MARK: The spoken approval announcement in the queue (2026-11-12)

    struct QueuedAnnouncement: Equatable {
        var nodeId: Int
        var url: String
    }

    /// Peter, 2026-11-12: "the announcement should be TTSed as a separate chunk
    /// and appended to the queue. So that when it's not pending, it's not voiced
    /// out anymore". The announcement at the end of the loaded queue (voice turn
    /// or a reply's speaker), and its reply.
    var queuedAnnouncement: QueuedAnnouncement? { queuedAnnouncementValue }
    @ObservationIgnored private var queuedAnnouncementValue: QueuedAnnouncement?

    func noteQueuedAnnouncement(nodeId: Int, url: String) {
        queuedAnnouncementValue = QueuedAnnouncement(nodeId: nodeId, url: url)
    }

    /// After a decision (any screen) or a return to the app: asks whether the
    /// reply of the announcement at the end of the queue still has changes
    /// waiting; when none do, the announcement leaves the queue (if it is
    /// playing, after it ends), so a replay no longer says it. Costs a request
    /// only while such an announcement is loaded.
    func recheckQueuedAnnouncement() {
        guard let queued = queuedAnnouncementValue, let api = app?.api else { return }
        guard let url = player.urlResolver(queued.url), player.entries.last?.url == url else {
            queuedAnnouncementValue = nil  // the queue moved on
            return
        }
        Task { [weak self] in
            guard let answer: ApprovalAnnouncement = try? await api.get(APIPath.voiceApprovalAnnouncement, query: [
                URLQueryItem(name: "node", value: String(queued.nodeId)),
            ]), let self, self.queuedAnnouncementValue == queued, answer.count == 0 else { return }
            self.player.dropTrailing(url: queued.url)
            self.queuedAnnouncementValue = nil
        }
    }

    /// A reply's spoken audio was loaded from its speaker: its announcement
    /// joins the end while one of its changes waits. Waits at most
    /// `VoiceApproval.announcementWait` for the answer.
    func appendApprovalAnnouncement(nodeId: Int) async {
        guard let api = app?.api else { return }
        var request = APIRequest(.get, APIPath.voiceApprovalAnnouncement,
                                 query: [URLQueryItem(name: "node", value: String(nodeId))])
        request.timeout = VoiceApproval.announcementWait
        guard let (data, http) = try? await api.data(for: request), http.statusCode == 200,
              let answer = try? api.decode(ApprovalAnnouncement.self, from: data), let clip = answer.clip,
              player.source == .node(nodeId) else { return }
        if player.append(url: clip, duration: answer.duration) {
            noteQueuedAnnouncement(nodeId: nodeId, url: clip)
        }
    }

    /// A glean from the Voice screen (or its lock screen) landed (#475): the view
    /// switches to text mode, the gleaning's thread page pushed over the Voice
    /// screen, in the tab where it is. Back returns to the conversation, which
    /// continues under the gleaning. Nothing moves when the Voice screen is not on
    /// top (the user went on elsewhere): the gleaning is in the thread.
    private func openGleaning(_ id: Int) {
        guard let app else { return }
        let router = app.router
        let isVoice: (AppRoute?) -> Bool = { route in
            if case .voice? = route { return true }
            return false
        }
        guard let tab = AppTab.allCases.first(where: { isVoice(router.path(for: $0).last) }) else { return }
        if router.selectedTab == tab {
            NodePrefetch.shared.openThread(id, app: app)
        } else {
            router.setPath(router.path(for: tab) + [.thread(id: id, awaitLLM: nil)], for: tab)
        }
    }

    var hasVoiceController: Bool { voiceController != nil }

    /// Glean was turned on or off (Account, or a user loaded again): a Glean
    /// conversation's lock-screen button follows at once.
    func gleanSettingChanged() {
        voiceController?.gleanSettingChanged()
    }

    /// A Debug build with files in place of the microphone: nothing asks for it.
    var usesDebugSound: Bool { usesDebugAudioFile || app?.launch.debugCallSoundFolder != nil }

    /// Debug builds with `-LooreDebugAudioFile`: the recorder reads a file, not the mic.
    var usesDebugAudioFile: Bool {
        #if DEBUG
        return app?.launch.debugAudioFile != nil
        #else
        return false
        #endif
    }

    /// What a sign-out does with recorded audio that has not reached the server (#763).
    enum UnsentAudio: Equatable {
        /// A sign-out the person did not ask for (the server refused the
        /// sign-in): kept on the phone, and sent when the same account signs
        /// in again.
        case keep
        /// The account is deleted (#777: deleted here, or the server refused
        /// its sign-in and said so): kept like `keep` while the account can
        /// still be restored, so a restore and sign-in sends it, and removed
        /// when it no longer can (`ChunkUploader.accountDeleted`).
        case keepUntilDeleted(DeletedAccount)
        /// The person logged out: the account's audio is deleted (every
        /// account's when nil: it could not be loaded).
        case delete(account: Int?)
    }

    /// A Voice recording or a dictation is running, paused included: what was
    /// said since its last cut piece (up to 15 s) is on no disk and no server
    /// yet, so a Logout asks first (#768).
    var isRecording: Bool {
        voiceController?.state == .recording || activeDictation?.state == .recording
    }

    /// INTRODUCED HEURISTIC (#768): the seconds a Logout waits for a running
    /// recording's last pieces, and for what earlier recordings left on this
    /// phone, to reach the server. A 15 s piece is about
    /// 120 KB. The app shows nothing while it waits, so it is short.
    var signOutWait: Double = 5

    /// What a sign-in that ends by itself says while a recording runs, or
    /// while audio of the account waits on this phone (A.249).
    static let keptAfterSignOut = "What you recorded is kept on this phone; sign in again to send it to Loore."
    static let stoppedBySignOut = "You’ve been signed out, so recording stopped here. " + keptAfterSignOut

    /// The server ended the sign-in (A.249). A recording that ran has stopped,
    /// and what had not reached the server stays for the next sign-in of this
    /// account (#763): said on the sign-in screen until dismissed or signed in,
    /// and, for a recording that ran or was being sent, with the sound and a
    /// notification, since the person may be speaking with the screen off.
    func sayRecordingKept(stopped: Bool, alert: Bool) {
        guard let app else { return }
        keptToast = app.toasts.showLasting(stopped ? Self.stoppedBySignOut
                                                   : "You’ve been signed out. " + Self.keptAfterSignOut)
        guard alert else { return }
        sounds.playError()
        notify(.signedOut)
    }

    /// Whether that was said since the last sign-in.
    var saysRecordingKept: Bool { keptToast != nil }

    /// Somebody signed in: what `sayRecordingKept` said is over.
    func signInBegan() {
        if let keptToast { app?.toasts.dismiss(keptToast) }
        keptToast = nil
        withdraw(.signedOut)
    }

    /// The person logs out while a recording runs (#768): it stops as when its
    /// screen goes away (#753), and its last piece goes to the server while the
    /// sign-in still works. What waits on this phone is tried at once too
    /// (`ChunkUploader.sendNow`), and a recording finished with Stop just before
    /// is still told to be complete (#1002). What is not there after
    /// `signOutWait` is deleted with the queue, as the question said.
    func leaveRecordingBeforeSignOut() async {
        let left = [voiceController?.state == .recording ? voiceController?.tearDown() : nil,
                    activeDictation?.leave()].compactMap { $0 }
        guard !left.isEmpty else { return }
        let waiting = uploader.sendNow()
        let voice = voiceController
        let (done, end) = AsyncStream<Void>.makeStream()
        let wait = signOutWait
        Task {
            for task in left { _ = await task.value }
            for task in waiting { await task.value }
            await voice?.sendingEnded()
            end.finish()
        }
        Task {
            try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
            end.finish()
        }
        for await _ in done {}
    }

    /// Sign-out: stop everything, forget the conversation, and delete this user's
    /// temporary files (dictation, exports, downloads; M2). Recorded audio not
    /// yet on the server is kept or deleted as `unsentAudio` says (#763).
    /// - Returns: whether something that was said before its recording was open waits for the
    ///   account.
    @discardableResult
    func signedOut(unsentAudio: UnsentAudio) -> Bool {
        // First: its last words can't be sent any more. The recording has them.
        call.signedOut()
        voiceController?.stopSending()
        voiceController?.tearDown()
        voiceController = nil
        voiceApprovals = nil
        queuedAnnouncementValue = nil
        // As Voice's: the piece not yet cut joins the queue, so after a
        // sign-out the person did not ask for it is sent at the next sign-in.
        activeDictation?.leave()
        activeDictation?.cancel()
        // Voice, closed just now, may have kept something.
        let holdsUnopened = uploader.holdsUnopened
        switch unsentAudio {
        case .keep: uploader.hold()
        case .keepUntilDeleted(let deleted):
            uploader.hold()
            uploader.accountDeleted(deleted)
        case .delete(let account): uploader.reset(account: account)
        }
        unopened.look()
        PrivateFiles.sweepTemporary()
        RecordingLog.shared.deleteAll()
        listenTask?.cancel()
        listenCache = [:]
        loadingSource = nil
        player.close()
        sounds.stopCue()
        session.deactivate()
        nowPlaying.update(.none)
        return holdsUnopened
    }

    // MARK: Listening outside voice mode

    /// The mini-player's height with its padding, measured by `MiniPlayerView`, so
    /// toasts and the spend-cap banner sit above it (web `--floating-player-offset`).
    var miniPlayerHeight: CGFloat = 0

    /// Mini-player visibility: a queue is loaded and the Voice screen is not showing.
    var showsMiniPlayer: Bool {
        player.isLoaded && !voiceScreenVisible && player.source != .voice && !call.isOn
    }

    func setLoading(_ source: ChunkQueuePlayer.Source?) {
        loadingSource = source
    }

    private func prepareSessionForPlayback() {
        if player.source == .voice, session.mode != .inactive { return }
        session.activateForPlayback()
    }

    // MARK: Session events

    private func handleSessionEvent(_ event: AudioSessionController.Event) {
        if call.hasSound {
            // A live conversation waits for the sound and goes on by itself. A recording
            // that goes on without it follows today's rules, below.
            switch event {
            case .interruptionBegan where call.isOn: call.interruptionBegan()
            case .interruptionEnded(let shouldResume) where call.isOn:
                return call.interruptionEnded(shouldResume: shouldResume)
            case .routeChanged(let reason, let from, let to):
                call.routeChanged(reason, from: from, to: to)
                if call.isOn { return }
            case .mediaServicesReset where call.isOn: call.mediaServicesReset()
            default: break
            }
        }
        let voiceActive = voiceController?.isActive == true
        switch event {
        case .interruptionBegan:
            if voiceActive { voiceController?.systemInterruptionBegan() }
            activeDictation?.systemInterruptionBegan()
            if player.isPlaying { player.pause(); resumeAfterInterruption = true }
        case .interruptionEnded(let shouldResume):
            if voiceActive { voiceController?.systemInterruptionEnded() }
            activeDictation?.systemInterruptionEnded()
            if resumeAfterInterruption && shouldResume {
                try? session.reactivate()
                player.play()
            }
            resumeAfterInterruption = false
        case .routeChanged(let reason, let from, let to):
            if reason == .oldDeviceUnavailable && player.isPlaying { player.pause() }
            // Nor when the person has chosen the phone or its loudspeaker for the sound.
            if AudioRoute.headsetMicLost(from: from, to: to), !call.isAwayFromHeadset {
                // Also at every Stop (the switch to playback drops the input): only
                // a recording that was paused gets a line.
                let voiceHeld = voiceActive && voiceController?.headsetMicLost() == true
                let dictationHeld = activeDictation?.headsetMicLost() == true
                if voiceHeld || dictationHeld { RecordingLog.shared.note("headset mic lost: recording paused") }
            }
        case .mediaServicesReset:
            sounds.stopCue()
            if voiceActive { voiceController?.systemInterruptionBegan() }
            activeDictation?.systemInterruptionBegan()
            if player.isPlaying { player.pause() }
        }
    }

    @ObservationIgnored private var resumeAfterInterruption = false
    /// What a killed app left of its recordings is sent and released
    /// (`didSignIn`); the Voice screen waits for it before it asks for
    /// unfinished recordings.
    @ObservationIgnored var releasingAbandoned: Task<Void, Never>?
    /// The message `sayRecordingKept` shows until somebody signs in.
    @ObservationIgnored private var keptToast: Int?
    /// The voice conversation's last toast (a lock-screen Record that failed repeats it).
    @ObservationIgnored private var lastVoiceToast: (text: String, at: Date)?

    // MARK: Lock screen

    /// The live conversation as the voice activity shows it; nil: there is none.
    private var liveOnLockScreen: VoiceLiveActivity.Live? {
        guard call.isOn else { return nil }
        return .init(state: call.picture?.state ?? .listening, muted: call.isMuted, held: call.isHeld,
                     last: call.picture?.last == true)
    }

    func refreshNowPlaying() {
        lockState.playbackChanged(playing: player.isLoaded && player.isPlaying)
        if let voice = voiceController {
            liveActivity.sync(VoiceLiveActivity.state(turn: voice.state, isPaused: voice.isPaused,
                                                      isInterrupted: voice.isInterrupted,
                                                      awaitingNextNode: voice.awaitingNextNode,
                                                      elapsed: voice.elapsed,
                                                      glean: voice.lockScreenGlean,
                                                      gleaning: voice.isGleaning,
                                                      gleanAccepted: voice.gleanAccepted,
                                                      gleaned: voice.gleaningDone,
                                                      approvalWaiting: voice.approvalWaiting,
                                                      live: liveOnLockScreen),
                              start: voice.state == .starting)
        }
        if let voice = voiceController, voice.isActive || (player.source == .voice && player.isLoaded) {
            switch voice.state {
            case .starting, .recording:
                if liveActivity.isShowing {
                    // The Live Activity carries the recording controls (#397): Now
                    // Playing's previous/next slots would only confuse them.
                    nowPlaying.update(.none)
                    return
                }
                nowPlaying.handlers = .init(play: { [weak voice] in voice?.resumeRecording() },
                                            pause: { [weak voice] in voice?.pauseRecording() },
                                            next: { [weak voice] in voice?.stop() })
                nowPlaying.update(.recording(elapsed: voice.elapsed, paused: voice.isPaused || voice.isMuted))
                return
            case .stopping, .transcribing, .awaitingAudio, .draining where voice.awaitingNextNode:
                // Nothing to control until the reply plays. No lock-screen cancel
                // (the web's next = cancel, #397): it looked like "next track", and the
                // server finishes the reply anyway. The Voice screen's ✕ remains.
                nowPlaying.handlers = .init()
                nowPlaying.update(.thinking(title: "Voice…"))
                return
            default:
                break
            }
        }
        guard player.isLoaded else {
            nowPlaying.update(.none)
            return
        }
        nowPlaying.handlers = .init(play: { [weak self] in self?.player.play() },
                                    pause: { [weak self] in self?.player.pause() },
                                    skip: { [weak self] in self?.player.skip(by: $0) },
                                    seek: { [weak self] in self?.player.seek(to: $0) },
                                    rate: { [weak self] in self?.player.setRate($0) })
        // Unlocked: the entry's title and the heading being read. Locked: one of
        // two fixed titles; the entry's own words stay inside the app.
        let title: String
        if lockState.isLocked {
            title = NowPlayingController.playbackTitle(voice: player.source == .voice)
        } else {
            let chapter = player.chapters.count > 1 ? player.currentChapterIndex.map { player.chapters[$0].title } : nil
            title = NowPlayingController.playbackTitle(entry: player.title, chapter: chapter)
        }
        nowPlaying.update(.playback(title: title, elapsed: player.cumulativeTime, duration: player.totalDuration,
                                    rate: player.rate, playing: player.isPlaying))
    }
}

// MARK: The Voice screen's record presses

/// What the system asks at a record press.
@MainActor
struct RecordingPermissions {
    var microphone: () -> AVAudioApplication.recordPermission = { AudioSessionController.recordPermission }
    var requestMicrophone: () async -> Bool = { await AudioSessionController.requestRecordPermission() }
    /// Asked once, before recording starts (`LocalNotifier`).
    var requestNotifications: () async -> Void = { await LocalNotifier.requestAuthorizationIfNeeded() }
}

extension AudioCenter {
    /// Record, and Continue over a reply: the microphone first, then the turn.
    /// Continue asks too, since Loore may have spoken before the person ever
    /// recorded (the first question, `/voice?resume=`). Refused, nothing starts
    /// and a reply plays on.
    func startTurnFromScreen(_ voice: VoiceTurnController) async {
        if !usesDebugSound {
            guard await ensureMicrophone() else { return }
            await permissions.requestNotifications()
        }
        if voice.phase == .playback { voice.continueConversation() } else { voice.start() }
    }

    /// Asks for the microphone when it was not asked yet; refused, says where to
    /// turn it on.
    func ensureMicrophone() async -> Bool {
        switch permissions.microphone() {
        case .granted: return true
        case .undetermined:
            if await permissions.requestMicrophone() { return true }
        default: break
        }
        app?.toasts.show("Microphone access is off for Loore. Turn it on in Settings → Loore → Microphone, then try again.",
                         duration: 8)
        return false
    }
}

// MARK: Live Activity buttons

extension AudioCenter {
    /// A Live Activity button (its intent runs here, in the app). The phone may
    /// be locked and the app was possibly suspended until now.
    func runLockScreenCommand(_ command: VoiceActivityCommand) async {
        guard let voice = voiceController, liveActivity.isShowing else {
            // Left over from an earlier launch (iOS ended the app between turns):
            // no conversation to control.
            await VoiceLiveActivity.staleTap()
            return
        }
        log.info("lock screen: \(command.rawValue, privacy: .public)")
        switch command {
        case .pause: voice.pauseRecording()
        case .resume: voice.resumeRecording()
        case .stop: voice.stop()
        case .record: await recordFromLockScreen(voice)
        case .glean: await gleanFromLockScreen(voice)
        }
    }

    /// Glean from the lock screen (#475): the same as the Voice screen's button.
    /// The intent waits for the request (the app may be suspended after it); the
    /// gleaning opens in text when the app runs again. A refusal or a failure
    /// also notifies, since a toast is not seen on a locked phone (a News or
    /// World risks glean with nothing new is refused later, through the wait's
    /// poll: `VoiceTurnController.gleanFoundNothingNew` notifies then).
    private func gleanFromLockScreen(_ voice: VoiceTurnController) async {
        guard voice.canGlean else { return }
        if app?.spendCapped == true {
            app?.notifySpendBlocked()
            _ = app?.toasts.show(SpendCap.toastMessage(.glean), duration: 8)
            LocalNotifier.post(.gleanFailed, body: SpendCap.toastMessage(.glean))
            return
        }
        guard NetworkStatus.shared.isOnline else {
            LocalNotifier.post(.gleanFailed, body: "You're offline. Glean again when you're back online.")
            return
        }
        let tapped = Date()
        if await !voice.glean() {
            let reason = lastVoiceToast.flatMap { $0.at >= tapped ? $0.text : nil }
            LocalNotifier.post(.gleanFailed, body: reason ?? LocalNotice.gleanFailed.body)
        }
    }

    /// Most time a lock-screen Record waits for the session and the microphone
    /// before its intent returns (heuristic: the intent keeps the app running
    /// only until then, and the microphone may start only inside it).
    static let lockScreenStartWait: Double = 15

    /// Record from the lock screen: the next turn, also while the reply plays
    /// (the Voice screen's Continue), or a new one between turns. On a locked
    /// phone a toast is not seen, so a refusal or a failed start also notifies.
    /// Returns what that notification said (nil: none was posted).
    @discardableResult
    func recordFromLockScreen(_ voice: VoiceTurnController) async -> String? {
        // A glean runs: its card shows no Record button (a stale tap does nothing).
        guard !voice.isGleaning else { return nil }
        if app?.spendCapped == true {
            app?.notifySpendBlocked()
            _ = app?.toasts.show(SpendCap.toastMessage(.record), duration: 8)
            let body = refuseLockScreenRecord(SpendCap.toastMessage(.record))
            // ...and said aloud (#651); the intent waits until it has been said,
            // as the app may be suspended once it returns.
            await voice.announceUsageLimit()
            return body
        }
        // Checked before Continue stops the reply (the Voice screen disables it offline).
        guard NetworkStatus.shared.isOnline else {
            return refuseLockScreenRecord("You're offline. Record again when you're back online.")
        }
        // The one gate for a new turn (`newTurnRefusal`), the waiting change first:
        // - A change in the thread waits for approval (Peter, 2026-11-12): no new
        //   turn, and the reply keeps playing. The card has no Record button then;
        //   a tap on a card not yet updated asks the server once more, since the
        //   change may have been decided on another device.
        // - A thread too long for another reply (#648), known before the press (the
        //   last reply reached the limit): it is said aloud, and the intent waits
        //   until it has been said, as the app may be suspended once it returns.
        if voice.approvalWaiting { await voice.refreshApprovalsIfWaiting() }
        switch voice.newTurnRefusalReason {
        case .approvalWaiting?:
            let body = refuseLockScreenRecord(voice.newTurnRefusal ?? LocalNotice.recordFailed.body)
            // Said aloud too when nothing plays (#651); a reply that plays goes on,
            // and its own announcement says it at its end.
            await voice.announceApprovalWaiting()
            return body
        case .threadTooLong(let block)? where voice.phase == .ready || voice.phase == .playback:
            LocalNotifier.post(.recordFailed, body: block.body)
            await voice.announceBlock()
            return block.body
        default:
            break
        }
        switch voice.phase {
        case .playback:
            voice.continueConversation()
        case .ready:
            if let block = voice.aiBlock {
                return refuseLockScreenRecord(block.body)
            }
            voice.start()
        default:
            return nil
        }
        let tapped = Date()
        let deadline = tapped.addingTimeInterval(Self.lockScreenStartWait)
        while voice.state == .starting && Date() < deadline {
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
        if voice.state == .idle {
            // The start failed; its toast says why. Two refusals have no toast: a
            // change waiting for approval that the server named (the dialog waits
            // in the app) and the thread's length (the block says it, aloud).
            let reason = voice.newTurnRefusal ?? lastVoiceToast.flatMap { $0.at >= tapped ? $0.text : nil }
            let body = refuseLockScreenRecord(reason ?? LocalNotice.recordFailed.body)
            // A refused start is being said (#648, #651): keep the app running
            // until it has been.
            await voice.untilSpoken()
            return body
        }
        return nil
    }

    private func refuseLockScreenRecord(_ body: String) -> String {
        LocalNotifier.post(.recordFailed, body: body)
        return body
    }
}

// MARK: VoiceAudio

extension AudioCenter: VoiceAudio {
    var queue: VoiceQueue { player }

    func activateForRecording() throws {
        // A listen-aloud queue stops when a recording starts (web: audio.stop()).
        if player.source != .voice && player.isLoaded { player.close() }
        try session.activateForRecording(microphone: !usesDebugAudioFile)
        sounds.prepareCue()
    }

    func activateForReply() {
        call.giveSound(for: "the reply")
        session.activateForPlayback()
    }

    func reactivate() throws {
        // The live conversation's sound asks for the session itself (`CallMicrophone`).
        guard !call.hasSound else { return }
        try session.reactivate()
    }

    func switchToPlayback() {
        call.giveSound(for: "the recording is over")
        session.switchToPlaybackAfterRecording()
    }

    func deactivate() {
        guard !player.isPlaying else { return }
        call.giveSound(for: "nothing is recorded or played")
        session.deactivate()
    }

    func voiceConversationEnded() {
        call.conversationEnded()
        liveActivity.end()
    }

    func announcementQueued(nodeId: Int, url: String) {
        noteQueuedAnnouncement(nodeId: nodeId, url: url)
    }

    func startCue() { sounds.startCue() }
    func stopCue() { sounds.stopCue() }
    func playErrorSound() { sounds.playError() }

    func speak(_ refusal: SpokenRefusal) async { await saying { await $0.say(refusal) } }
    func say(_ sentence: String) async { await saying { await $0.say(sentence) } }

    private func saying(_ say: (RefusalVoice) async -> Void) async {
        // Recording's session stays as it is (it plays too); otherwise playback.
        call.giveSound(for: "a spoken sentence")
        session.activateForPlayback()
        // The clip may have to be fetched before anything plays: a locked phone
        // keeps the app running for that (as for a draft's save, #651).
        let application = UIApplication.shared
        final class Token { var id = UIBackgroundTaskIdentifier.invalid }
        let token = Token()
        token.id = application.beginBackgroundTask(withName: "loore.refusal") {
            application.endBackgroundTask(token.id)
            token.id = .invalid
        }
        await say(refusalVoice)
        if token.id != .invalid {
            application.endBackgroundTask(token.id)
            token.id = .invalid
        }
    }

    func stopSpeaking() { refusalVoice.stop() }

    /// The refusal's clip (`GET /api/voice/refusal/<code>.mp3`), or nil: offline,
    /// refused (an account without Voice mode), not made (503), or slower than
    /// `SpokenRefusal.clipWait`.
    func refusalClip(_ refusal: SpokenRefusal) async -> Data? {
        guard let api = app?.api else { return nil }
        var request = APIRequest(.get, refusal.clipPath)
        request.timeout = SpokenRefusal.clipWait
        guard let (data, http) = try? await api.data(for: request), http.statusCode == 200,
              !data.isEmpty else { return nil }
        return data
    }

    func playInterruptionAlert() { sounds.playInterruptionAlert() }
    func playLongRecordingWarning() { sounds.playLongRecordingWarning() }
}

// MARK: VoiceNotices

extension AudioCenter: VoiceNotices {
    @discardableResult
    func toast(_ text: String, duration: TimeInterval) -> Int {
        lastVoiceToast = (text, Date())
        return app?.toasts.show(text, duration: duration) ?? 0
    }

    func lastingToast(_ text: String) {
        app?.toasts.showLasting(text)
    }

    func dismissToast(_ id: Int) {
        app?.toasts.dismiss(id)
    }

    func notify(_ notice: LocalNotice, body: String?) {
        LocalNotifier.post(notice, body: body)
    }

    func withdraw(_ notice: LocalNotice) {
        LocalNotifier.withdraw(notice)
    }

    func spendCapped() {
        app?.notifySpendBlocked()
    }
}

// MARK: ChunkQueuePlayer as the turn's queue

extension ChunkQueuePlayer: VoiceQueue {
    var entryCount: Int { entries.count }

    func loadFirst(url: String, duration: Double?, chapterTitle: String?, onPlaying: @escaping () -> Void) {
        load(urls: [url], durations: [duration], title: "Voice", source: .voice,
             chapters: chapterTitle.map { [QueueChapter(title: $0, chunkIndex: 0, startTime: 0)] } ?? [],
             autoplay: true, onPlaying: onPlaying)
    }
}

/// Local notifications (no backend needed): "Recording paused — tap to resume"
/// and the 59-minute warning (design doc §9.5).
enum LocalNotifier {
    /// Asked once, at the first record tap and before recording starts, so the
    /// system alert never covers a recording in progress.
    static func requestAuthorizationIfNeeded() async {
        let center = UNUserNotificationCenter.current()
        let settings = await center.notificationSettings()
        guard settings.authorizationStatus == .notDetermined else { return }
        _ = try? await center.requestAuthorization(options: [.alert, .sound])
    }

    static func post(_ notice: LocalNotice, body: String? = nil) {
        let content = UNMutableNotificationContent()
        content.title = notice.title
        content.body = body ?? notice.body
        content.sound = .default
        let request = UNNotificationRequest(identifier: notice.rawValue, content: content, trigger: nil)
        UNUserNotificationCenter.current().add(request)
    }

    static func withdraw(_ notice: LocalNotice) {
        UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [notice.rawValue])
        UNUserNotificationCenter.current().removePendingNotificationRequests(withIdentifiers: [notice.rawValue])
    }
}

extension AudioCenter {
    /// Signed in with cookies restored: finish the uploads of this account that
    /// a killed app, or a sign-out the person did not ask for, left behind (#763).
    func didSignIn(account: Int) {
        // Recordings this app was making when it was killed or crashed. The server
        // counts a recording as live for 45 s after its last chunk, or for as long
        // as this phone said it holds it (`SignsOfLife`), and keeps it out of the
        // Voice screen's recovery banner until then; after the crash on the
        // 2026-10-07 walk (#423) the Voice screen opened inside that window and
        // offered nothing. Nothing records into these any more, so they are
        // released once all of them is sent (the web's pagehide beacon does the same).
        let sent = uploader.resumePending(account: account)
        releasingAbandoned = Task {
            let (done, end) = AsyncStream<Void>.makeStream()
            Task {
                await sent.value
                end.finish()
            }
            Task {
                try? await Task.sleep(nanoseconds: UInt64(AudioCenter.releaseTimeout * 1_000_000_000))
                end.finish()
            }
            for await _ in done {}
        }
        unopened.send()
        #if DEBUG
        // `-LooreDebugListenNode <id>`: play a node's audio in the global player
        // at launch (the speaker icon's path) until the thread view lands (M2).
        let id = UserDefaults.standard.integer(forKey: "LooreDebugListenNode")
        if id > 0 { listen(to: .node(id), content: nil) }
        #endif
    }
}

extension AudioCenter {
    /// INTRODUCED HEURISTIC: the longest a release may take, and the longest the
    /// Voice screen waits, before it asks for unfinished recordings, for what a
    /// killed app left to be sent and released: offline it stays blank for at
    /// most this long.
    static let releaseTimeout: TimeInterval = 5
}

/// App delegate for the background upload session (design doc §9.2): a relaunch
/// for its events hands the system's completion handler to the uploader.
final class LooreAppDelegate: NSObject, UIApplicationDelegate {
    func application(_ application: UIApplication, handleEventsForBackgroundURLSession identifier: String,
                     completionHandler: @escaping () -> Void) {
        guard identifier == ChunkUploader.backgroundIdentifier else {
            completionHandler()
            return
        }
        MainActor.assumeIsolated {
            ChunkUploader.shared.backgroundCompletionHandler = completionHandler
            ChunkUploader.shared.reconnectBackgroundSession()
        }
    }
}
