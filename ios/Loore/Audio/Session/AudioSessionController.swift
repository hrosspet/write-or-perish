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
/// - Deactivated with `.notifyOthersOnDeactivation` when audio ends.
@MainActor
final class AudioSessionController {
    enum Mode: Equatable { case inactive, recording, playback }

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

    private(set) var mode: Mode = .inactive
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
                if self.mode == .recording && RecordingSetupMonitor.shared.isRecording {
                    RecordingSetupMonitor.shared.update(session: self.recordingFacts(
                        setup: RecordingSetupMonitor.shared.activeSetup,
                        refused: RecordingSetupMonitor.shared.session?.refusedSetup,
                        source: "route change (\(reason.name))"))
                }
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

    /// The recording setup of the running (or last) recording (EXPERIMENT,
    /// `RecordingSetup`); Default mode (PR 911) outside the experiment build.
    private(set) var recordingConfiguration = RecordingSetupSetting.standard.configuration()
    /// A headset mic that goes away pauses the recording (#423), unless the
    /// chosen setup records from the phone's own mic.
    var pausesWhenHeadsetMicLost: Bool { recordingConfiguration.pausesWhenHeadsetMicLost }
    /// Set while "Check microphone" holds the session (EXPERIMENT).
    private var checkToken: UUID?

    /// At the record tap (foreground).
    /// - Parameter microphone: false for the Debug audio-file source, which needs
    ///   no input: in the simulator a `.playAndRecord` session opens the Mac's
    ///   microphone and waits on macOS's consent prompt.
    func activateForRecording(microphone: Bool = true) throws {
        recordingLog.begin(microphone ? "recording" : "recording (debug audio file)")
        // A recording takes the session from a microphone check.
        checkToken = nil
        var setup = RecordingSetupSetting.standard
        var refused: String?
        do {
            if microphone {
                // Outside the experiment build `stored()` is Default mode,
                // whose configuration is `Self.recording` (PR 911).
                (setup, refused) = try applyRecordingSetup(RecordingSetupSetting.stored())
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
        headsetKeeper.reset()
        keepsHeadsetInput = false
        guard microphone else { return }
        recordingConfiguration = setup.configuration()
        // PR 911's re-prefer on route changes and at resume runs for every setup
        // that asks for the headset's mic; not for "iPhone microphone".
        keepsHeadsetInput = recordingConfiguration.preferredInput == .headset
        RecordingSetupMonitor.shared.recordingStarted(setup)
        preferInput(recordingConfiguration.preferredInput)
        let facts = recordingFacts(setup: setup, refused: refused, source: "recording start")
        recordingLog.note("recording setup: \(facts.logLine)")
        RecordingSetupMonitor.shared.update(session: facts)
    }

    /// Sets the setup's category, mode and options. When iOS refuses them, the
    /// standard setup (Default mode) is used instead (and said in the log and on
    /// the test screen).
    /// - Returns: the setup in use, and the refused one's description.
    private func applyRecordingSetup(_ wanted: RecordingSetup) throws -> (RecordingSetup, String?) {
        let config = wanted.configuration()
        do {
            try session.setCategory(config.category, mode: config.mode, options: config.options)
            return (wanted, nil)
        } catch {
            let standard = RecordingSetupSetting.standard
            guard wanted != standard else { throw error }
            let refused = "\(wanted.label): \(Self.describe(error))"
            recordingLog.note("recording setup refused (\(refused)); using \(standard.label)")
            let config = standard.configuration()
            try session.setCategory(config.category, mode: config.mode, options: config.options)
            return (standard, refused)
        }
    }

    private func preferInput(_ input: RecordingSetup.PreferredInput) {
        switch input {
        case .headset: preferHeadsetInput()
        case .builtInMic: preferBuiltInInput()
        }
    }

    /// "iPhone microphone" (EXPERIMENT): the phone's own mic, for comparison.
    private func preferBuiltInInput() {
        guard let builtIn = session.availableInputs?.first(where: { $0.portType == .builtInMic }) else {
            recordingLog.note("no built-in mic to prefer")
            return
        }
        do {
            try session.setPreferredInput(builtIn)
            recordingLog.note("preferred input: \(builtIn.portType.rawValue) “\(builtIn.portName)”")
        } catch {
            recordingLog.note("preferred input refused: \(Self.describe(error))")
        }
    }

    /// What the session uses now (EXPERIMENT: the test screen and the log).
    func recordingFacts(setup: RecordingSetup, refused: String? = nil, source: String) -> RecordingSessionFacts {
        let route = AudioRoute(session.currentRoute)
        func describe(_ ports: [AudioRoute.Port]) -> String {
            ports.isEmpty ? "none" : ports.map { "\($0.name) (\($0.type.rawValue))" }.joined(separator: ", ")
        }
        let preferred = session.preferredInput.map { "\($0.portName) (\($0.portType.rawValue))" } ?? "none"
        return RecordingSessionFacts(
            setup: setup, refusedSetup: refused,
            category: RecordingSetup.shortName(session.category.rawValue, prefix: "AVAudioSessionCategory"),
            mode: RecordingSetup.shortName(session.mode.rawValue, prefix: "AVAudioSessionMode"),
            options: RecordingSetup.optionNames(session.categoryOptions),
            input: describe(route.inputs), output: describe(route.outputs), preferredInput: preferred,
            hardwareSampleRate: session.sampleRate, inputChannels: session.inputNumberOfChannels,
            highQualityBluetooth: highQualityBluetoothFact(), micMode: Self.micModeFact(),
            source: source, at: Date())
    }

    /// The input's Bluetooth high-quality recording capability (iOS 26:
    /// `AVAudioSessionPortDescription.bluetoothMicrophoneExtension`), else that
    /// of an available Bluetooth mic; nil when no port reports one.
    private func highQualityBluetoothFact() -> String? {
        guard #available(iOS 26.0, *) else { return "needs iOS 26" }
        func fact(_ port: AVAudioSessionPortDescription) -> String? {
            guard let ext = port.bluetoothMicrophoneExtension else { return nil }
            let hq = ext.highQualityRecording
            return "supported \(hq.isSupported ? "yes" : "no"), on \(hq.isEnabled ? "yes" : "no")"
        }
        if let input = session.currentRoute.inputs.first, let line = fact(input) { return line }
        for port in session.availableInputs ?? [] {
            if let line = fact(port) { return "\(line) (\(port.portName), not the input)" }
        }
        return nil
    }

    private static func micModeFact() -> String {
        func name(_ mode: AVCaptureDevice.MicrophoneMode) -> String {
            switch mode {
            case .standard: return "Standard"
            case .wideSpectrum: return "Wide Spectrum"
            case .voiceIsolation: return "Voice Isolation"
            @unknown default: return "mode \(mode.rawValue)"
            }
        }
        return "chosen \(name(AVCaptureDevice.preferredMicrophoneMode)), active \(name(AVCaptureDevice.activeMicrophoneMode))"
    }

    // MARK: Microphone check (EXPERIMENT)

    enum CheckError: Error, CustomStringConvertible {
        case busy
        var description: String { "Audio is in use (a recording or a reply). Check after it ends." }
    }

    /// "Check microphone": the session as the chosen setup would be at a record
    /// tap, held until `endMicrophoneCheck`. Only when no audio is active.
    func beginMicrophoneCheck() throws -> (setup: RecordingSetup, token: UUID) {
        guard mode == .inactive, checkToken == nil else { throw CheckError.busy }
        let (setup, refused) = try applyRecordingSetup(RecordingSetupSetting.stored())
        try session.setActive(true)
        let token = UUID()
        checkToken = token
        let config = setup.configuration()
        preferInput(config.preferredInput)
        RecordingSetupMonitor.shared.update(session: recordingFacts(setup: setup, refused: refused,
                                                                   source: "microphone check"))
        return (setup, token)
    }

    /// Ends a check; a recording that started meanwhile keeps the session.
    func endMicrophoneCheck(_ token: UUID) {
        guard checkToken == token else { return }
        checkToken = nil
        guard mode == .inactive else { return }
        clearPreferredInput()
        try? session.setActive(false, options: .notifyOthersOnDeactivation)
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
                RecordingSetupMonitor.shared.noteHeadsetMicRePreferred()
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
        keepsHeadsetInput = false
        try? session.setPrefersNoInterruptionsFromSystemAlerts(false)
        clearPreferredInput()
        RecordingSetupMonitor.shared.recordingEnded()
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
        guard mode != .playback else { return }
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

    func deactivate() {
        keepsHeadsetInput = false
        guard mode != .inactive else { return }
        try? session.setPrefersNoInterruptionsFromSystemAlerts(false)
        clearPreferredInput()
        RecordingSetupMonitor.shared.recordingEnded()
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
