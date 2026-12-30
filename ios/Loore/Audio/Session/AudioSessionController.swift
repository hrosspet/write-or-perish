import AVFoundation
import os

/// Owns `AVAudioSession` configuration and its notifications (design doc §9.1).
///
/// - Voice turn: `.playAndRecord`, mode `.default`, Bluetooth HFP + A2DP, speaker
///   by default (`recording`). The headset's mic is set as the preferred input, so
///   iOS returns to it after a glitch, and set again on every route change while
///   the recording runs or is held and at each resume (`HeadsetInputKeeper`, PR
///   911 review); a recording whose headset mic goes away pauses (#423). Mode `.videoChat` (Safari's, from #424) was replaced on
///   2026-12-14: in a listening test through a Bluetooth headset it turned parts of
///   the voice down within words, and `.default` did not. Activated at the record
///   tap and kept active until the turn's audio is finished (a non-mixable session
///   cannot be re-activated from the background).
/// - At Stop: the still-active session switches to `.playback` / `.spokenAudio`
///   so the reply plays over A2DP rather than narrowband HFP.
/// - Listening outside voice mode: `.playback` / `.spokenAudio`.
/// - A live conversation: `.playAndRecord` / `.voiceChat` with voice processing
///   (`call`), from the record tap to Stop, also when the recording goes on without
///   it; nothing else gets the session meanwhile. Then `.playback`, as after any
///   recording.
/// - Deactivated with `.notifyOthersOnDeactivation` when audio ends.
@MainActor
final class AudioSessionController {
    enum Mode: Equatable { case inactive, recording, playback, call }

    enum Event {
        case interruptionBegan
        case interruptionEnded(shouldResume: Bool)
        /// Any route change. `.oldDeviceUnavailable` pauses playback (HIG); a
        /// recording whose headset mic went away is paused (#423).
        case routeChanged(reason: AVAudioSession.RouteChangeReason, from: AudioRoute, to: AudioRoute)
        case mediaServicesReset
    }

    /// The session a recording from the microphone uses.
    struct Configuration: Equatable {
        var category: AVAudioSession.Category
        var mode: AVAudioSession.Mode
        var options: AVAudioSession.CategoryOptions
    }

    /// Mode `.default`: with `.videoChat` and `.measurement`, recordings through a
    /// Bluetooth headset lost parts of the voice within words (listening test,
    /// 2026-12-14); `.default` and `.voiceChat` with voice processing did not, and
    /// sounded the same. `.defaultToSpeaker` keeps sound on the speaker rather than
    /// the earpiece when no headset is connected.
    static let recording = Configuration(category: .playAndRecord, mode: .default,
                                         options: [.allowBluetoothHFP, .allowBluetoothA2DP, .defaultToSpeaker])

    /// A live call: voice processing (echo cancellation, noise suppression,
    /// gain control) needs mode `.voiceChat`; only a headset's own microphone
    /// (HFP), not A2DP, carries a duplex voice call. The loudspeaker is an option of
    /// the category: forced with `overrideOutputAudioPort`, iOS sets it once more at
    /// every start of the voice processing, which stops the engine again (iPhone 11,
    /// iOS 27.2, 29 December 2026).
    static let call = Configuration(category: .playAndRecord, mode: .voiceChat,
                                    options: [.allowBluetoothHFP, .defaultToSpeaker])
    /// The same at the ear or on a headset: one that goes away doesn't leave the
    /// loudspeaker.
    static let callAtTheEar = Configuration(category: .playAndRecord, mode: .voiceChat, options: [.allowBluetoothHFP])

    private(set) var mode: Mode = .inactive
    /// Counts who asked for the session, to record or to play (`deactivate(ifStill:)`).
    private(set) var use = 0
    var onEvent: ((Event) -> Void)?

    /// A microphone recording runs or is held: route changes and resumes ask
    /// again for the headset's mic. Off at Stop, at deactivation and for the
    /// Debug audio-file source.
    private var keepsHeadsetInput = false
    private var headsetKeeper = HeadsetInputKeeper()

    private let session = AVAudioSession.sharedInstance()
    private var observers: [NSObjectProtocol] = []
    private let log = Logger(subsystem: "org.loore.app", category: "audio-session")
    private let recordingLog: RecordingLog

    init(recordingLog: RecordingLog = .shared) {
        self.recordingLog = recordingLog
        let center = NotificationCenter.default
        observers.append(center.addObserver(forName: AVAudioSession.interruptionNotification,
                                            object: session, queue: .main) { [weak self] note in
            let info = note.userInfo ?? [:]
            let rawType = info[AVAudioSessionInterruptionTypeKey] as? UInt
            let rawOptions = info[AVAudioSessionInterruptionOptionKey] as? UInt ?? 0
            MainActor.assumeIsolated {
                guard let self, let rawType, let type = AVAudioSession.InterruptionType(rawValue: rawType) else { return }
                switch type {
                case .began:
                    self.log.info("interruption began")
                    let reason = (info[AVAudioSessionInterruptionReasonKey] as? UInt).map { " (reason \($0))" } ?? ""
                    self.recordingLog.note("interruption began\(reason)")
                    self.onEvent?(.interruptionBegan)
                case .ended:
                    let resume = AVAudioSession.InterruptionOptions(rawValue: rawOptions).contains(.shouldResume)
                    self.log.info("interruption ended (shouldResume \(resume))")
                    self.recordingLog.note("interruption ended (shouldResume \(resume))")
                    self.onEvent?(.interruptionEnded(shouldResume: resume))
                @unknown default:
                    break
                }
            }
        })
        observers.append(center.addObserver(forName: AVAudioSession.routeChangeNotification,
                                            object: session, queue: .main) { [weak self] note in
            let raw = note.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt
            let previous = note.userInfo?[AVAudioSessionRouteChangePreviousRouteKey] as? AVAudioSessionRouteDescription
            MainActor.assumeIsolated {
                guard let self else { return }
                let reason = raw.flatMap(AVAudioSession.RouteChangeReason.init(rawValue:)) ?? .unknown
                let from = previous.map(AudioRoute.init) ?? AudioRoute(inputs: [], outputs: [])
                let to = AudioRoute(self.session.currentRoute)
                self.recordingLog.note("route change (\(reason.name)): \(from.summary)  →  \(to.summary)")
                self.onEvent?(.routeChanged(reason: reason, from: from, to: to))
                self.keepHeadsetInput(reason: reason, previous: from)
            }
        })
        observers.append(center.addObserver(forName: AVAudioSession.mediaServicesWereResetNotification,
                                            object: session, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated {
                self?.log.error("media services were reset")
                self?.recordingLog.note("media services were reset")
                self?.mode = .inactive
                self?.keepsHeadsetInput = false
                self?.onEvent?(.mediaServicesReset)
            }
        })
    }

    // MARK: A live conversation (docs/LIVE-CALL.md, "iPhone")

    /// Something else asks for the session while a call has it.
    struct InCall: Error {}

    /// The call's session, on a headset that is there, else on the loudspeaker.
    func activateForCall() throws {
        use += 1
        recordingLog.begin("call")
        keepsHeadsetInput = false
        do {
            try startCallSession(Self.call)
        } catch {
            recordingLog.note("call activation failed: \(Self.describe(error))")
            // Its category is set already: the next sound has to set its own again.
            closeCallSession()
            throw error
        }
        // A headset's hands-free link comes up only when it is asked for.
        let place = currentCallPlace()
        apply(place.kind == .headset ? place : callPlaces().first { $0.kind == .headset } ?? .speaker)
        recordingLog.note("call session: \(AudioRoute(session.currentRoute).summary)")
    }

    private func startCallSession(_ config: Configuration) throws {
        try session.setCategory(config.category, mode: config.mode, options: config.options)
        try? session.setPrefersNoInterruptionsFromSystemAlerts(true)
        try session.setActive(true)
        mode = .call
    }

    /// After an interruption, or when iOS has started its sound services anew:
    /// the whole session again, on the `place` the call had. A headset that has
    /// gone meanwhile leaves the earpiece, not the loudspeaker.
    func reactivateForCall(on place: CallPlace) throws {
        try startCallSession(place.kind == .speaker ? Self.call : Self.callAtTheEar)
        let isThere = place.kind != .headset || callPlaces().contains { $0.uid == place.uid }
        apply(isThere ? place : .phone)
        recordingLog.note("call session again: \(AudioRoute(session.currentRoute).summary)")
    }

    /// The loudspeaker, the phone at the ear, or a headset (with its microphone).
    func apply(_ place: CallPlace) {
        let inputs = session.availableInputs ?? []
        // Nothing is set that is so already: every setting can change the route.
        let config = place.kind == .speaker ? Self.call : Self.callAtTheEar
        if session.categoryOptions != config.options {
            try? session.setCategory(config.category, mode: config.mode, options: config.options)
        }
        switch place.kind {
        case .speaker:
            clearPreferredInput()
            // A headset that is connected keeps the sound unless the loudspeaker is forced.
            force(callPlaces().contains { $0.kind == .headset })
        case .phone:
            force(false)
            // By name: a headset that is connected would take over otherwise.
            try? session.setPreferredInput(inputs.first { $0.portType == .builtInMic })
        case .headset:
            force(false)
            if let uid = place.uid, let input = inputs.first(where: { $0.uid == uid }) {
                try? session.setPreferredInput(input)
            }
        }
    }

    private var isForced = false
    private func force(_ on: Bool) {
        // iOS takes it back by itself at some changes of the route.
        guard on != isForced || (on && currentCallPlace().kind != .speaker) else { return }
        isForced = on
        try? session.overrideOutputAudioPort(on ? .speaker : .none)
    }

    /// The conversation's sound brings nothing although the phone has a microphone: the
    /// ordinary recording's session, for the same press (and in the same log).
    func callToRecording() throws {
        guard mode == .call else { return }
        takeBackCallSettings()
        mode = .recording
        let config = Self.recording
        try session.setCategory(config.category, mode: config.mode, options: config.options)
        try? session.setPrefersNoInterruptionsFromSystemAlerts(true)
        try session.setActive(true)
        recordingLog.note("session \(session.mode.rawValue), \(Int(session.sampleRate)) Hz: "
                          + AudioRoute(session.currentRoute).summary)
        keepsHeadsetInput = true
        headsetKeeper.reset()
        preferHeadsetInput()
    }

    func currentCallPlace() -> CallPlace { CallPlace.current(AudioRoute(session.currentRoute)) }

    func callPlaces() -> [CallPlace] {
        CallPlace.all(AudioRoute(session.currentRoute),
                      available: (session.availableInputs ?? []).map(AudioRoute.Port.init))
    }

    /// After the last sound of a live conversation: nothing of its settings stays. The
    /// session stays active, for the reply, or for the sentence that says why there is
    /// none (on a locked phone it could not be activated again).
    func callToPlayback() {
        takeBackCallSettings()
        // Not after iOS has started its sound services anew: nothing is active then.
        guard mode == .call else { return }
        mode = .recording
        switchToPlaybackAfterRecording()
    }

    private func takeBackCallSettings() {
        try? session.setPrefersNoInterruptionsFromSystemAlerts(false)
        try? session.setPreferredInput(nil)
        isForced = false
        try? session.overrideOutputAudioPort(.none)
    }

    private func closeCallSession() {
        takeBackCallSettings()
        recordingLog.end("call ended")
        do {
            try session.setActive(false, options: .notifyOthersOnDeactivation)
        } catch {
            log.info("deactivate: session busy")
        }
        mode = .inactive
    }

    /// At the record tap (foreground).
    /// - Parameter microphone: false for the Debug audio-file source, which needs
    ///   no input: in the simulator a `.playAndRecord` session opens the Mac's
    ///   microphone and waits on macOS's consent prompt.
    func activateForRecording(microphone: Bool = true) throws {
        guard mode != .call else { throw InCall() }
        use += 1
        recordingLog.begin(microphone ? "recording" : "recording (debug audio file)")
        do {
            if microphone {
                let config = Self.recording
                try session.setCategory(config.category, mode: config.mode, options: config.options)
            } else {
                try session.setCategory(.playback, mode: .spokenAudio, options: [])
            }
            try? session.setPrefersNoInterruptionsFromSystemAlerts(true)
            try session.setActive(true)
        } catch {
            recordingLog.end("activation failed: \(Self.describe(error))")
            throw error
        }
        mode = .recording
        recordingLog.note("session \(session.category.rawValue) / \(session.mode.rawValue), "
                          + "\(Int(session.sampleRate)) Hz: \(AudioRoute(session.currentRoute).summary)")
        keepsHeadsetInput = microphone
        headsetKeeper.reset()
        if microphone { preferHeadsetInput() }
    }

    /// After a route change while a recording runs or is held, and at a resume:
    /// the headset's mic again when the input is not a headset's and a Bluetooth
    /// device plays (`HeadsetInputKeeper`). When the phone's mic stays the input
    /// although a headset's is on offer, the recording log says so.
    private func keepHeadsetInput(reason: AVAudioSession.RouteChangeReason?, previous: AudioRoute?) {
        let available = (session.availableInputs ?? []).map(AudioRoute.Port.init)
        let decision = headsetKeeper.decide(recording: keepsHeadsetInput, reason: reason, previous: previous,
                                            current: AudioRoute(session.currentRoute), available: available)
        let when = reason.map { "after \($0.name)" } ?? "at resume"
        switch decision {
        case .none:
            return
        case .prefer(let port):
            guard let description = session.availableInputs?.first(where: { $0.uid == port.uid }) else { return }
            do {
                try session.setPreferredInput(description)
                recordingLog.note("preferred input again (\(when)): \(port.type.rawValue) “\(port.name)”")
            } catch {
                recordingLog.note("preferred input refused (\(when)): \(Self.describe(error))")
            }
            notePhoneMicDespiteHeadset(when)
        case .gaveUp:
            notePhoneMicDespiteHeadset(when)
        }
    }

    /// The silent case made visible: no change for the person, a line in the log.
    private func notePhoneMicDespiteHeadset(_ when: String) {
        let current = AudioRoute(session.currentRoute)
        let available = (session.availableInputs ?? []).map(AudioRoute.Port.init)
        guard AudioRoute.phoneMicDespiteHeadset(current: current, available: available) else { return }
        recordingLog.note("phone mic is the input although a headset mic is available (\(when)): \(current.summary)")
    }

    /// Keeps the headset's mic as the input for this recording (#423), as Safari
    /// does for the web app: after a Bluetooth glitch iOS returns to a preferred
    /// input rather than staying on the phone's own mic. In mode `.default` iOS may
    /// first play over A2DP with the phone's mic as the input; preferring the
    /// headphones' hands-free mic moves the input to them.
    private func preferHeadsetInput() {
        let available = (session.availableInputs ?? []).map(AudioRoute.Port.init)
        guard let port = AudioRoute.preferredHeadsetInput(current: AudioRoute(session.currentRoute), available: available),
              let description = session.availableInputs?.first(where: { $0.uid == port.uid }) else {
            recordingLog.note("no headset mic to prefer")
            return
        }
        do {
            try session.setPreferredInput(description)
            recordingLog.note("preferred input: \(port.type.rawValue) “\(port.name)”")
        } catch {
            recordingLog.note("preferred input refused: \(Self.describe(error))")
        }
    }

    private func clearPreferredInput() {
        guard session.preferredInput != nil else { return }
        try? session.setPreferredInput(nil)
    }

    /// For the recording log: the error's domain and code, or the reason of a
    /// caught AVFAudio exception (a format condition, no user content).
    nonisolated static func describe(_ error: Error) -> String {
        if let exception = error as? ObjCExceptionError { return "exception \(exception)" }
        if let sourceError = error as? MicrophoneSource.SourceError { return sourceError.description }
        let ns = error as NSError
        return "\(ns.domain) \(ns.code)"
    }

    /// At Stop, on the still-active session: the reply over A2DP (design §9.1).
    /// Falls back to staying in `.playAndRecord` if the switch is refused.
    func switchToPlaybackAfterRecording() {
        guard mode != .call else { return }
        keepsHeadsetInput = false
        try? session.setPrefersNoInterruptionsFromSystemAlerts(false)
        clearPreferredInput()
        recordingLog.note("switching to playback for the reply")
        do {
            try session.setCategory(.playback, mode: .spokenAudio, options: [])
            try session.setActive(true)
            mode = .playback
        } catch {
            log.error("switch to playback refused; staying in playAndRecord")
        }
    }

    /// Listening outside voice mode, or a replay after the turn ended.
    func activateForPlayback() {
        use += 1
        guard mode != .playback, mode != .call else { return }
        do {
            if mode != .recording {
                clearPreferredInput()
                try session.setCategory(.playback, mode: .spokenAudio, options: [])
            }
            try session.setActive(true)
            if mode == .inactive { mode = .playback }
        } catch {
            log.error("playback activation failed")
        }
    }

    /// Re-activates after an interruption (resume recording or playback). A
    /// recording resumed after a hold or a call asks again for the headset's mic
    /// (whether iOS keeps the preference after the port went away and came
    /// back, or after a call, is not known; PR 911 review).
    func reactivate() throws {
        try session.setActive(true)
        guard keepsHeadsetInput else { return }
        headsetKeeper.reset()
        keepHeadsetInput(reason: nil, previous: nil)
    }

    /// For a recording that gives the session back only when its last pieces are
    /// sent: not when something else has asked for it since (`use`), which would
    /// go silent.
    func deactivate(ifStill use: Int) {
        guard use == self.use else {
            recordingLog.note("session kept: something else has it by now")
            return
        }
        deactivate()
    }

    func deactivate() {
        keepsHeadsetInput = false
        guard mode != .inactive, mode != .call else { return }
        try? session.setPrefersNoInterruptionsFromSystemAlerts(false)
        clearPreferredInput()
        recordingLog.end("session deactivated")
        do {
            try session.setActive(false, options: .notifyOthersOnDeactivation)
        } catch {
            log.info("deactivate: session busy")
        }
        mode = .inactive
    }

    static var recordPermission: AVAudioApplication.recordPermission {
        AVAudioApplication.shared.recordPermission
    }

    static func requestRecordPermission() async -> Bool {
        await AVAudioApplication.requestRecordPermission()
    }
}
