import AVFoundation
import Observation

// EXPERIMENT (branch exp/ios-recording-setup-chooser, a test build for Peter's
// own phone, not for merging). Recordings through Bluetooth headphones come out
// band-limited AND gated (silence between words, parts of words cut); the same
// headphones in the phone's browser (WebRTC, voice processing on) were not
// gated. This chooser lets him read one sentence in each audio-session setup
// and pick by ear.
//
// The chooser is compiled only with the Swift condition
// LOORE_RECORDING_SETUP_EXPERIMENT, which project.yml sets for the Debug
// configuration of the Loore target only. Without it (every Release and
// TestFlight build) `RecordingSetupSetting.stored()` is always "Default mode",
// the app's own setup since PR 911, and the More row does not exist.
// "Today's setup" is the setup of PR 424 (mode `.videoChat`), the app's before
// PR 911.

/// One audio-session setup for a recording.
enum RecordingSetup: String, CaseIterable, Identifiable, Sendable {
    case todays = "todays"
    case defaultMode = "default-mode"
    case voiceChatWithVoiceProcessing = "voice-chat-voice-processing"
    case leastProcessing = "least-processing"
    case highQualityBluetooth = "high-quality-bluetooth"
    case iPhoneMicrophone = "iphone-microphone"

    var id: String { rawValue }

    var label: String {
        switch self {
        case .todays: return "Today's setup"
        case .defaultMode: return "Default mode"
        case .voiceChatWithVoiceProcessing: return "Voice chat with voice processing"
        case .leastProcessing: return "Least processing"
        case .highQualityBluetooth: return "High-quality Bluetooth"
        case .iPhoneMicrophone: return "iPhone microphone"
        }
    }

    /// Which mic the recording asks iOS for.
    enum PreferredInput: String, Equatable, Sendable {
        /// The headset's (PR 424): the current input when it is a headset's,
        /// else the hands-free mic of the Bluetooth device that plays.
        case headset
        /// The phone's own microphone; the output stays where iOS puts it.
        case builtInMic
    }

    struct Configuration: Equatable {
        var category: AVAudioSession.Category
        var mode: AVAudioSession.Mode
        var options: AVAudioSession.CategoryOptions
        var preferredInput: PreferredInput
        /// `AVAudioInputNode.setVoiceProcessingEnabled(true)` on the capture
        /// engine before it starts.
        var voiceProcessing: Bool
        /// A headset mic that goes away pauses the recording (#423). Not when
        /// the phone's own mic is the chosen input.
        var pausesWhenHeadsetMicLost: Bool
    }

    /// What PR 424 sets at a record tap.
    static let todaysOptions: AVAudioSession.CategoryOptions = [.allowBluetoothHFP, .allowBluetoothA2DP, .defaultToSpeaker]

    /// `AVAudioSession.CategoryOptions.bluetoothHighQualityRecording` (iOS 26,
    /// `AVAudioSessionTypes.h`: "full-bandwidth audio in both input & output
    /// directions, if the Bluetooth route supports it (e.g. certain AirPods
    /// models)"); nil before iOS 26.
    static var highQualityRecordingOption: AVAudioSession.CategoryOptions? {
        if #available(iOS 26.0, *) { return .bluetoothHighQualityRecording }
        return nil
    }

    /// The choices this phone can use (High-quality Bluetooth needs iOS 26).
    static var available: [RecordingSetup] {
        allCases.filter(\.isAvailable)
    }

    var isAvailable: Bool {
        self != .highQualityBluetooth || Self.highQualityRecordingOption != nil
    }

    /// The setting → the session's category, mode and options, the preferred
    /// input and voice processing. Pure. Every choice keeps today's category
    /// and options except where its name says otherwise.
    func configuration() -> Configuration {
        var config = Configuration(category: .playAndRecord, mode: .videoChat, options: Self.todaysOptions,
                                   preferredInput: .headset, voiceProcessing: false,
                                   pausesWhenHeadsetMicLost: true)
        switch self {
        case .todays:
            break
        case .defaultMode:
            // PR 911's `AudioSessionController.recording`.
            config.mode = .default
        case .voiceChatWithVoiceProcessing:
            config.mode = .voiceChat
            config.voiceProcessing = true
        case .leastProcessing:
            config.mode = .measurement
        case .highQualityBluetooth:
            // Apple: "currently compatible only with mode Default"; with
            // allowBluetoothHFP, HFP is the fallback when the route cannot.
            config.mode = .default
            if let option = Self.highQualityRecordingOption { config.options.insert(option) }
        case .iPhoneMicrophone:
            // Mode default: the mode in which #423 saw iOS keep the headphones
            // playing (A2DP) while the input was the phone's own mic.
            config.mode = .default
            config.preferredInput = .builtInMic
            config.pausesWhenHeadsetMicLost = false
        }
        return config
    }

    /// One line for the screen: the API each choice uses.
    var apiSummary: String {
        let config = configuration()
        var parts = [".\(Self.shortName(config.mode.rawValue, prefix: "AVAudioSessionMode").lowercasedFirst)"]
        if config.options != Self.todaysOptions {
            let extra = AVAudioSession.CategoryOptions(rawValue: config.options.rawValue & ~Self.todaysOptions.rawValue)
            parts.append("+ " + Self.optionNames(extra).map { ".\($0)" }.joined(separator: " "))
        }
        if config.voiceProcessing { parts.append("voice processing on") }
        if config.preferredInput == .builtInMic { parts.append("preferred input: iPhone mic") }
        return parts.joined(separator: " · ")
    }

    // MARK: Names for the screen and the log (pure)

    /// "AVAudioSessionModeVideoChat" → "VideoChat".
    static func shortName(_ raw: String, prefix: String) -> String {
        raw.hasPrefix(prefix) ? String(raw.dropFirst(prefix.count)) : raw
    }

    /// The names of the option bits as Swift spells them; unknown bits in hex.
    static func optionNames(_ options: AVAudioSession.CategoryOptions) -> [String] {
        let known: [(UInt, String)] = [
            (0x1, "mixWithOthers"), (0x2, "duckOthers"), (0x4, "allowBluetoothHFP"),
            (0x8, "defaultToSpeaker"), (0x10, "interruptSpokenAudioAndMixWithOthers"),
            (0x20, "allowBluetoothA2DP"), (0x40, "allowAirPlay"),
            (0x80, "overrideMutedMicrophoneInterruption"), (1 << 18, "farFieldInput"),
            (1 << 19, "bluetoothHighQualityRecording"),
        ]
        var rest = options.rawValue
        var names: [String] = []
        for (bit, name) in known where rest & bit != 0 {
            names.append(name)
            rest &= ~bit
        }
        if rest != 0 { names.append(String(format: "0x%lx", rest)) }
        return names
    }
}

private extension String {
    var lowercasedFirst: String { prefix(1).lowercased() + dropFirst() }
}

/// The persisted choice (UserDefaults). Applies from the next recording start.
enum RecordingSetupSetting {
    static let defaultsKey = "loore.experiment.recordingSetup"

    /// The app's own setup since PR 911 (mode `.default`,
    /// `AudioSessionController.recording`): every build without the experiment,
    /// the setup used when iOS refuses the chosen one, and the chooser's
    /// selection while nothing is stored (Peter's listening test chose it). A
    /// choice stored on the phone, "Today's setup" included, is kept.
    static let standard: RecordingSetup = .defaultMode

    /// Compiled in only for the experiment build (see the top of this file).
    static var experimentEnabled: Bool {
        #if LOORE_RECORDING_SETUP_EXPERIMENT
        return true
        #else
        return false
        #endif
    }

    /// The choice to use at the next record tap: always the standard setup
    /// unless this is the experiment build.
    static func stored(_ defaults: UserDefaults = .standard) -> RecordingSetup {
        guard experimentEnabled else { return standard }
        return decode(defaults.string(forKey: defaultsKey))
    }

    /// A stored value → a usable setup (unknown, missing or not available on
    /// this iOS → the standard setup, Default mode).
    static func decode(_ raw: String?) -> RecordingSetup {
        guard let raw, let setup = RecordingSetup(rawValue: raw), setup.isAvailable else { return standard }
        return setup
    }

    static func store(_ setup: RecordingSetup, _ defaults: UserDefaults = .standard) {
        defaults.set(setup.rawValue, forKey: defaultsKey)
    }
}

/// Voice processing on a capture engine.
enum VoiceProcessingState: Equatable, Sendable, CustomStringConvertible {
    case off
    case on
    /// Asked for, but AVFAudio refused (the engine records without it).
    case refused(String)

    var description: String {
        switch self {
        case .off: return "off"
        case .on: return "on"
        case .refused(let reason): return "refused (\(reason)), recording without it"
        }
    }
}

/// What the audio session uses, read at a recording start, at a route change
/// while recording, and by "Check microphone".
struct RecordingSessionFacts: Equatable {
    var setup: RecordingSetup
    /// The setup asked for, when iOS refused it and today's was used instead.
    var refusedSetup: String?
    var category: String
    var mode: String
    var options: [String]
    var input: String
    var output: String
    var preferredInput: String
    var hardwareSampleRate: Double
    var inputChannels: Int
    /// The input port's Bluetooth high-quality recording capability (iOS 26).
    var highQualityBluetooth: String?
    /// Control Center's mic mode (preferred / active), `AVCaptureDevice`.
    var micMode: String
    var source: String
    var at: Date

    var rows: [(String, String)] {
        var rows: [(String, String)] = [("Setup", setup.label)]
        if let refusedSetup { rows.append(("Refused", refusedSetup)) }
        rows += [
            ("Input", input),
            ("Hardware sample rate", "\(Int(hardwareSampleRate)) Hz, \(inputChannels) ch in"),
            ("Session mode", mode),
            ("Category", category),
            ("Options", options.isEmpty ? "none" : options.joined(separator: ", ")),
            ("Preferred input", preferredInput),
            ("Output", output),
        ]
        if let highQualityBluetooth { rows.append(("High-quality Bluetooth", highQualityBluetooth)) }
        rows.append(("Mic mode", micMode))
        return rows
    }

    var logLine: String {
        rows.map { "\($0.0.lowercased()): \($0.1)" }.joined(separator: " · ")
    }
}

/// What the capture engine got: its formats and whether voice processing is on.
struct RecordingMicrophoneFacts: Equatable {
    var hardwareSampleRate: Double
    var tapSampleRate: Double
    var channels: Int
    var voiceProcessing: VoiceProcessingState
    /// Buffers in the check's second (nil while recording).
    var buffersInCheck: Int?
    var source: String
    var at: Date

    var rows: [(String, String)] {
        var rows: [(String, String)] = [
            ("Voice processing", voiceProcessing.description),
            ("Microphone format", "\(Int(tapSampleRate)) Hz, \(channels) ch"
                + (hardwareSampleRate != tapSampleRate ? " (input node hardware \(Int(hardwareSampleRate)) Hz)" : "")),
        ]
        if let buffersInCheck { rows.append(("Audio in 1 s", "\(buffersInCheck) buffers")) }
        return rows
    }
}

/// The facts of the running or last recording, and of the last check, for the
/// test screen. Main actor; the audio session controller and the recorder fill it.
@MainActor
@Observable
final class RecordingSetupMonitor {
    static let shared = RecordingSetupMonitor()

    /// The setup the running (or last) recording started with: its microphone
    /// takes voice processing from here.
    private(set) var activeSetup: RecordingSetup = RecordingSetupSetting.standard
    private(set) var isRecording = false
    private(set) var session: RecordingSessionFacts?
    private(set) var microphone: RecordingMicrophoneFacts?
    /// Times PR 911's keeper asked iOS again for the headset's mic and iOS
    /// accepted, in the running (or last) recording; nil before a recording.
    private(set) var headsetMicRePreferred: Int?
    var checking = false
    var checkMessage: String?

    func recordingStarted(_ setup: RecordingSetup) {
        activeSetup = setup
        isRecording = true
        microphone = nil
        headsetMicRePreferred = 0
    }

    func noteHeadsetMicRePreferred() {
        headsetMicRePreferred = (headsetMicRePreferred ?? 0) + 1
    }

    /// The test screen's line; nil before a recording and for a setup that
    /// does not ask for the headset's mic ("iPhone microphone").
    var headsetMicRePreferredLine: String? {
        guard let count = headsetMicRePreferred, activeSetup.configuration().preferredInput == .headset else {
            return nil
        }
        return "Headset microphone re-preferred: \(count) \(count == 1 ? "time" : "times") this recording"
    }

    func recordingEnded() {
        isRecording = false
    }

    func update(session facts: RecordingSessionFacts) {
        session = facts
    }

    func update(microphone facts: RecordingMicrophoneFacts) {
        microphone = facts
    }

    func checkStarted() {
        checking = true
        checkMessage = nil
        microphone = nil
    }
}
