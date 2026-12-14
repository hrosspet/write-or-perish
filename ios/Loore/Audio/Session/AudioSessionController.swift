import AVFoundation
import os

/// Owns `AVAudioSession` configuration and its notifications (design doc §9.1).
///
/// - Voice turn: `.playAndRecord`, mode `.videoChat`, Bluetooth HFP + A2DP, speaker
///   by default — what Safari sets when the web app opens the mic. The call-style
///   mode keeps a headset's mic as the input; mode `.default` let iOS move the
///   input to the phone's own mic mid-recording while the headphones kept playing
///   (#423). The headset mic is also set as the preferred input. Activated at the
///   record tap and kept active until the turn's audio is finished (a non-mixable
///   session cannot be re-activated from the background).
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

    private(set) var mode: Mode = .inactive
    var onEvent: ((Event) -> Void)?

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
            }
        })
        observers.append(center.addObserver(forName: AVAudioSession.mediaServicesWereResetNotification,
                                            object: session, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated {
                self?.log.error("media services were reset")
                self?.recordingLog.note("media services were reset")
                self?.mode = .inactive
                self?.onEvent?(.mediaServicesReset)
            }
        })
    }

    /// The recording setup of the running (or last) recording (EXPERIMENT,
    /// `RecordingSetup`); today's outside the experiment build.
    private(set) var recordingConfiguration = RecordingSetup.todays.configuration()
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
        var setup = RecordingSetup.todays
        var refused: String?
        do {
            if microphone {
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
        guard microphone else { return }
        recordingConfiguration = setup.configuration()
        RecordingSetupMonitor.shared.recordingStarted(setup)
        preferInput(recordingConfiguration.preferredInput)
        let facts = recordingFacts(setup: setup, refused: refused, source: "recording start")
        recordingLog.note("recording setup: \(facts.logLine)")
        RecordingSetupMonitor.shared.update(session: facts)
    }

    /// Sets the setup's category, mode and options. When iOS refuses them, today's
    /// setup is used instead (and said in the log and on the test screen).
    /// - Returns: the setup in use, and the refused one's description.
    private func applyRecordingSetup(_ wanted: RecordingSetup) throws -> (RecordingSetup, String?) {
        let config = wanted.configuration()
        do {
            try session.setCategory(config.category, mode: config.mode, options: config.options)
            return (wanted, nil)
        } catch {
            guard wanted != .todays else { throw error }
            let refused = "\(wanted.label): \(Self.describe(error))"
            recordingLog.note("recording setup refused (\(refused)); using today's setup")
            let todays = RecordingSetup.todays.configuration()
            try session.setCategory(todays.category, mode: todays.mode, options: todays.options)
            return (.todays, refused)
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

    /// Keeps the headset's mic as the input for this recording (#423), as Safari
    /// does for the web app: after a Bluetooth glitch iOS returns to a preferred
    /// input rather than staying on the phone's own mic.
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

    /// Re-activates after an interruption (resume recording or playback).
    func reactivate() throws {
        try session.setActive(true)
    }

    func deactivate() {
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
