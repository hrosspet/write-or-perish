import Foundation

/// The server's limits on one recording (`backend/utils/recording_limits.py`,
/// web `utils/recordingLimits.js`).
///
/// Past the length one recording may have transcribed (two hours; Peter,
/// 2026-11-21), the server keeps the rest of a recording as audio without
/// turning it into text. The recording goes on, and its text ends with a note.
/// Said once per recording, when it has that much audio, with the 59-minute
/// warning's chime (A.249); the transcription stream says it too, with a
/// `chunk_error` that carries this code. Not a failure: no error sound.
enum RecordingLimits {
    static let tooLongCode = "recording_too_long"

    /// The most audio of one recording that is turned into text (backend
    /// `MAX_TRANSCRIBED_SECONDS`, Peter 2026-11-21: two hours). The apps count
    /// what the server counts (#736): the recording's audio, never the time
    /// spent paused.
    static let transcribedSeconds: Double = 2 * 60 * 60

    static let tooLongTitle = "This recording is longer than two hours"
    static let tooLongAdvice = "The rest of it is saved as audio, but not turned into text. For more text, continue in a new recording."
    static let tooLongMessage = "\(tooLongTitle). \(tooLongAdvice)"

    /// The 59-minute warning (#127; web `useLongRecordingWarning`). Nothing
    /// ends a recording at an hour: it names the two-hour transcription limit.
    static let longRecordingTitle = "You’ve been recording for 59 minutes"
    static let longRecordingAdvice = "One recording is turned into text up to two hours; for longer, continue in a new recording."
    static let longRecordingWarning = "\(longRecordingTitle). \(longRecordingAdvice)"

    /// After Stop: the text comes within seconds; when it isn't there after a
    /// minute (heuristic, as on the web), that is said once, with the chime
    /// and a notification, and shown until it is there (A.249).
    static let textLateSeconds: Double = 60
    static let textLateTitle = "The text of your recording is taking longer than usual"
    static let textLateAdvice = "What you said is saved, and Loore keeps trying. You don't have to wait here."
    static let textLateMessage = "\(textLateTitle). \(textLateAdvice)"

    /// The message for a `chunk_error` code, or nil for a failure.
    static func untranscribedMessage(_ code: String?) -> String? {
        switch code {
        case tooLongCode?:
            return tooLongMessage
        default:
            return nil
        }
    }
}
