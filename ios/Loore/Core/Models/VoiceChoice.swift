import Foundation

/// `GET /api/voices`: the voices Loore can read in and the one this account
/// hears. The app shows its name; it is chosen on the web page (`/account/voice`).
struct VoiceChoice: Decodable, Equatable, Sendable {
    struct Voice: Decodable, Equatable, Sendable {
        var id: String
        var name: String
    }

    /// Nil for an account that never chose: it follows the default.
    var current: String?
    var defaultId: String?
    var voices: [Voice]

    enum CodingKeys: String, CodingKey {
        case current, voices
        case defaultId = "default"
    }

    init(current: String? = nil, defaultId: String? = nil, voices: [Voice] = []) {
        self.current = current
        self.defaultId = defaultId
        self.voices = voices
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        current = c.tolerant(.current)
        defaultId = c.tolerant(.defaultId)
        voices = c.tolerant(.voices, default: [])
    }

    /// The chosen voice, or the default while there is no choice or the chosen
    /// one is no longer offered.
    var inUse: Voice? {
        voices.first { $0.id == current } ?? voices.first { $0.id == defaultId }
    }

    static let title = "Loore's voice"
    static let helper = "The voice in which Loore reads aloud to you."
}
