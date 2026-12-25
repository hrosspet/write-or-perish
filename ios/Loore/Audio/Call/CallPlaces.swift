import AVFoundation

/// Where a call's sound goes: the loudspeaker, the phone at the ear, or a
/// headset. One of them is chosen with its microphone (`docs/LIVE-CALL.md`,
/// "iPhone").
struct CallPlace: Hashable, Identifiable, Sendable {
    enum Kind: String, Sendable { case speaker, phone, headset }

    var kind: Kind
    var name: String
    /// The headset's port, to choose it.
    var uid: String?

    var id: String { uid ?? kind.rawValue }

    static let speaker = CallPlace(kind: .speaker, name: "Speaker")
    static let phone = CallPlace(kind: .phone, name: "Phone")

    var symbol: String {
        switch kind {
        case .speaker: return "speaker.wave.2.fill"
        case .phone: return "iphone"
        case .headset: return "headphones"
        }
    }

    private static let headsetOutputs: Set<AVAudioSession.Port> = [
        .headphones, .bluetoothHFP, .bluetoothA2DP, .bluetoothLE, .carAudio, .usbAudio, .lineOut, .airPlay, .HDMI,
    ]

    /// iOS calls the two ports of one cable "Headphones" and "Headset Microphone".
    private static let wiredName = "Headphones"

    /// Where the sound goes now.
    static func current(_ route: AudioRoute) -> CallPlace {
        guard let output = route.outputs.first else { return .speaker }
        if headsetOutputs.contains(output.type) {
            // A headset's microphone and its sound are two ports; the microphone
            // is the one that can be chosen.
            let input = route.input.flatMap { AudioRoute.headsetInputTypes.contains($0.type) ? $0 : nil }
            return CallPlace(kind: .headset, name: input?.type == .headsetMic ? wiredName : output.name,
                             uid: input?.uid ?? output.uid)
        }
        return output.type == .builtInReceiver ? .phone : .speaker
    }

    /// What there is to choose from. A plugged-in headset takes the phone's own
    /// earpiece away: iOS can't use both.
    static func all(_ route: AudioRoute, available: [AudioRoute.Port]) -> [CallPlace] {
        var headsets = available.filter { AudioRoute.headsetInputTypes.contains($0.type) }
            .map { CallPlace(kind: .headset, name: $0.type == .headsetMic ? wiredName : $0.name, uid: $0.uid) }
        let now = current(route)
        // The one in use stands there as it is called now, so that the menu ticks it.
        if now.kind == .headset {
            if let i = headsets.firstIndex(where: { $0.uid == now.uid }) { headsets[i] = now } else { headsets.append(now) }
        }
        let isWired = route.outputs.contains { $0.type == .headphones || $0.type == .usbAudio }
            || available.contains { $0.type == .headsetMic }
        return headsets + (isWired ? [] : [.phone]) + [.speaker]
    }
}
