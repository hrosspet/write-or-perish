import Foundation

/// What the server says about a recording: its answer to a piece of audio and
/// to a sign of life (`alive`), and the body of a refusal (A.247;
/// backend/routes/drafts.py, backend/utils/recording_pieces.py). The app reads
/// the state and the code; a sentence is only ever for the person.
struct RecordingAnswer: Equatable {
    /// What the recording is for this phone.
    enum State: String, Codable {
        case open
        /// It takes no more: stop, and finalize it.
        case full
        /// Another device records it now: stop, nothing is to be finalized.
        case continuedElsewhere = "continued_elsewhere"
        /// It has ended: stop, nothing is to be finalized.
        case ended

        /// Whether this phone has nothing to finalize any more.
        var isOver: Bool { self == .continuedElsewhere || self == .ended }
    }

    var state: State?
    /// One sentence for the person.
    var message: String?
    /// The digest of the audio the server holds. A server from before A.247
    /// names none.
    var sha256: String?
    /// The recording that holds the piece now: another one than it was sent
    /// for when it had no place there any more.
    var sessionId: String?
    /// Seconds until the next sign of life; nil: none is wanted.
    var againIn: Double?
    var code: String?
    /// The words of a refusal.
    var error: String?
    var detail: String?

    init(state: State? = nil, message: String? = nil, sha256: String? = nil, sessionId: String? = nil,
         againIn: Double? = nil) {
        self.state = state
        self.message = message
        self.sha256 = sha256
        self.sessionId = sessionId
        self.againIn = againIn
    }

    /// Whether an answer's body is a JSON object, as each of the server's is. A page that stands
    /// between (a network's own sign-in page, for one) confirms nothing.
    static func isObject(_ body: Data) -> Bool {
        (try? JSONSerialization.jsonObject(with: body)) is [String: Any]
    }

    /// A body that is not a JSON object says nothing.
    init(body: Data) {
        let json = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
        state = (json?["recording"] as? String).flatMap(State.init(rawValue:))
        message = Self.words(json?["message"])
        sha256 = json?["sha256"] as? String
        sessionId = json?["session_id"] as? String
        againIn = (json?["again_in"] as? NSNumber)?.doubleValue
        code = json?["code"] as? String
        error = Self.words(json?["error"])
        detail = json?["detail"] as? String
    }

    /// A sentence, not a code.
    private static func words(_ value: Any?) -> String? {
        (value as? String).flatMap { $0.contains(" ") ? $0 : nil }
    }
}

/// This phone's recording key (#388), one per install. It goes with every
/// recording request: `device_key` in init and claim (which make it the
/// session's writer), in each chunk's form and in finalize, release, alive and
/// discard. The server tells a device whose recording another one continued,
/// so two devices never record into one at the same time. Per install, not per
/// launch: chunks a killed app left behind upload after the relaunch with the
/// same key.
enum RecordingDevice {
    static let takenOverCode = "session_taken_over"
    /// The server's words when another device continued the recording (backend
    /// `CONTINUED_TEXT`): the audio this phone still holds is sent and belongs
    /// to it (A.247).
    static let takenOverMessage = "This recording was continued in another tab or on another device, so recording stopped here. What you said here is part of it."
    /// 409 at Stop: it ended elsewhere, and what was said is on Loore.
    static let endedCode = "session_ended"
    static let endedMessage = "This recording was ended in another tab or on another device. What you said is kept on Loore."

    /// What to say when a Stop is refused because the recording is not this
    /// phone's any more. nil: refused for something else, or no answer.
    static func wordsWhenOver(_ error: APIError) -> String? {
        switch error.code {
        case takenOverCode: return takenOverMessage
        case endedCode: return error.serverMessage ?? endedMessage
        default: return nil
        }
    }

    private static let defaultsKey = "loore_recording_device_key"

    static let key: String = {
        let defaults = UserDefaults.standard
        if let saved = defaults.string(forKey: RecordingDevice.defaultsKey), !saved.isEmpty {
            return saved
        }
        let made = UUID().uuidString
        defaults.set(made, forKey: RecordingDevice.defaultsKey)
        return made
    }()
}
