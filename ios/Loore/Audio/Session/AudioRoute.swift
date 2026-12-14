import AVFoundation

/// The ports of an audio route, as far as recording cares (#423): which mic is in
/// use, and whether it is one the user wears or plugs in.
struct AudioRoute: Equatable, Sendable {
    struct Port: Equatable, Sendable {
        var type: AVAudioSession.Port
        var name: String
        var uid: String
        /// iOS 26 describes the port as a Bluetooth microphone
        /// (`bluetoothMicrophoneExtension`). EXPERIMENT: the high-quality
        /// Bluetooth route may not be typed `.bluetoothHFP`; it is still a
        /// headset's mic.
        var isBluetoothMicrophone: Bool

        init(type: AVAudioSession.Port, name: String, uid: String, isBluetoothMicrophone: Bool = false) {
            self.type = type
            self.name = name
            self.uid = uid
            self.isBluetoothMicrophone = isBluetoothMicrophone
        }

        init(_ description: AVAudioSessionPortDescription) {
            var bluetoothMicrophone = false
            if #available(iOS 26.0, *) { bluetoothMicrophone = description.bluetoothMicrophoneExtension != nil }
            self.init(type: description.portType, name: description.portName, uid: description.uid,
                      isBluetoothMicrophone: bluetoothMicrophone)
        }

        /// A mic the user wears or plugs in.
        var isHeadsetInput: Bool {
            AudioRoute.headsetInputTypes.contains(type) || isBluetoothMicrophone
        }

        /// Bluetooth ports of one device share the address before the profile suffix
        /// (`…-tsco` for hands-free, `…-tacl` for A2DP).
        var deviceAddress: String {
            uid.split(separator: "-").first.map(String.init) ?? uid
        }
    }

    var inputs: [Port]
    var outputs: [Port]

    init(inputs: [Port], outputs: [Port]) {
        self.inputs = inputs
        self.outputs = outputs
    }

    init(_ description: AVAudioSessionRouteDescription) {
        self.init(inputs: description.inputs.map(Port.init), outputs: description.outputs.map(Port.init))
    }

    /// Mics the user wears or plugs in. When one goes away mid-recording, iOS
    /// carries on with the phone's own mic, which in a pocket records almost
    /// nothing of the voice (#423).
    static let headsetInputTypes: Set<AVAudioSession.Port> = [.bluetoothHFP, .headsetMic, .usbAudio, .carAudio]
    static let bluetoothOutputTypes: Set<AVAudioSession.Port> = [.bluetoothA2DP, .bluetoothHFP, .bluetoothLE]

    var input: Port? { inputs.first }

    var hasHeadsetInput: Bool {
        input?.isHeadsetInput ?? false
    }

    /// The recording's mic was a headset's and no longer is.
    static func headsetMicLost(from old: AudioRoute, to new: AudioRoute) -> Bool {
        old.hasHeadsetInput && !new.hasHeadsetInput
    }

    /// The mic a recording should keep (set as the preferred input, so iOS returns
    /// to it after a glitch, as Safari does for the web app): the current input when
    /// it is a headset's, else the hands-free mic of the Bluetooth device that plays
    /// the audio (right after activation iOS may not have moved the input yet).
    static func preferredHeadsetInput(current: AudioRoute, available: [Port]) -> Port? {
        if let input = current.input, input.isHeadsetInput {
            return available.first { $0.uid == input.uid } ?? input
        }
        guard let output = current.outputs.first(where: { bluetoothOutputTypes.contains($0.type) }) else { return nil }
        return available.first {
            $0.type == .bluetoothHFP && ($0.deviceAddress == output.deviceAddress || $0.name == output.name)
        }
    }

    /// The phone's own mic is the input while a headset's mic is on offer: the
    /// case a recording should never be in unnoticed (PR 911 review).
    static func phoneMicDespiteHeadset(current: AudioRoute, available: [Port]) -> Bool {
        current.input?.type == .builtInMic && available.contains(where: \.isHeadsetInput)
    }

    /// One line for the recording log: port types and names, no addresses.
    var summary: String {
        func describe(_ ports: [Port]) -> String {
            ports.isEmpty ? "none" : ports.map { "\($0.type.rawValue) “\($0.name)”" }.joined(separator: ", ")
        }
        return "in \(describe(inputs)) · out \(describe(outputs))"
    }
}

extension AVAudioSession.RouteChangeReason {
    /// For the recording log.
    var name: String {
        switch self {
        case .unknown: return "unknown"
        case .newDeviceAvailable: return "newDeviceAvailable"
        case .oldDeviceUnavailable: return "oldDeviceUnavailable"
        case .categoryChange: return "categoryChange"
        case .override: return "override"
        case .wakeFromSleep: return "wakeFromSleep"
        case .noSuitableRouteForCategory: return "noSuitableRouteForCategory"
        case .routeConfigurationChange: return "routeConfigurationChange"
        @unknown default: return "reason \(rawValue)"
        }
    }
}

/// Keeps a recording on the headset's mic after the record tap (PR 911 review).
/// In mode `.default` the preferred input is what keeps the input there, and
/// one `setPreferredInput` at activation does not cover headphones connected
/// later, a resume after a hold or a call, or an activation before the route
/// settled. So the session asks again on every route change while a recording
/// runs or is held, and at each resume. Pure: the session feeds it the routes
/// and acts on its answer.
///
/// - It asks only when the input is not a headset's and a Bluetooth device
///   plays (`AudioRoute.preferredHeadsetInput`): a person who moved the output
///   to the phone, or has no headset, is left as they chose.
/// - It cannot loop. A re-prefer that works ends on a headset input, which
///   asks nothing. One that does not is not repeated for the same input and
///   port until the situation changes (a success, a new device, a resume), and
///   never more than `maxAttempts` times between resumes.
struct HeadsetInputKeeper: Equatable {
    enum Decision: Equatable {
        /// Nothing to do: no recording, the input is a headset's, or no headset plays.
        case none
        /// Ask iOS again for this port.
        case prefer(AudioRoute.Port)
        /// This port was already asked for in this situation and the phone's
        /// mic is still the input: say so in the recording log, ask nothing.
        case gaveUp(AudioRoute.Port)
    }

    /// INTRODUCED HEURISTIC: re-prefers between two resumes, a backstop against
    /// a route that keeps changing back and forth. A walk's route changes
    /// (headphones off and on, a call) are a few per recording.
    static let maxAttempts = 8

    /// "input uid → port uid" pairs already asked for since the last success,
    /// new device or resume.
    private(set) var tried: Set<String> = []
    private(set) var attempts = 0

    /// A resume or a new activation: every situation may be tried again.
    mutating func reset() {
        tried.removeAll()
        attempts = 0
    }

    /// - Parameters:
    ///   - recording: a microphone recording runs or is held.
    ///   - reason: the route change's reason; nil at a resume.
    ///   - previous: the route before the change (nil at a resume).
    mutating func decide(recording: Bool, reason: AVAudioSession.RouteChangeReason?, previous: AudioRoute?,
                         current: AudioRoute, available: [AudioRoute.Port]) -> Decision {
        guard recording else { return .none }
        if current.hasHeadsetInput {
            tried.removeAll()
            return .none
        }
        guard let port = AudioRoute.preferredHeadsetInput(current: current, available: available) else { return .none }
        if Self.deviceArrived(reason: reason, previous: previous, current: current) { tried.removeAll() }
        let key = "\(current.input?.uid ?? "none") → \(port.uid)"
        guard !tried.contains(key), attempts < Self.maxAttempts else { return .gaveUp(port) }
        tried.insert(key)
        attempts += 1
        return .prefer(port)
    }

    /// Headphones that connected (or came back) since the previous route.
    static func deviceArrived(reason: AVAudioSession.RouteChangeReason?, previous: AudioRoute?,
                              current: AudioRoute) -> Bool {
        if reason == .newDeviceAvailable { return true }
        guard let previous else { return false }
        let before = Set(previous.outputs.filter { AudioRoute.bluetoothOutputTypes.contains($0.type) }.map(\.deviceAddress))
        return current.outputs.contains {
            AudioRoute.bluetoothOutputTypes.contains($0.type) && !before.contains($0.deviceAddress)
        }
    }
}
