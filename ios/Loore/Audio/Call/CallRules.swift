import Foundation

/// The numbers of a live call's rules, as in the web's `call/engine.js`, where
/// each is explained. The tests compare them (`CallConformanceTests`).
/// Milliseconds, unless said otherwise.
enum CallRules {
    // From the specification.
    static let pause = 600.0
    static let longPause = 2500.0
    static let maxDropped = 3
    static let silent = 8000.0
    static let nobodySpoke = 180_000.0
    // INTRODUCED HEURISTICS (the web's).
    static let sentencePause = 350.0
    static let commit = 300.0
    static let lastWord = 500.0
    static let sentenceEnd = 100.0
    static let again = 4000.0
    static let around = 700.0
    static let againForNothing = 3
    /// The page says "Thinking" when a sentence was closed and nothing followed for
    /// this long: more than most people pause between two sentences.
    static let turnOver = 1000.0
    static let lastWords = 2500.0
    static let offline = 8000.0
    static let noWord = 1500.0
    static let noise = 3000.0
    static let hesitation = 2000.0
    static let sameMoment = 400.0
    /// "Yes" said when no more than this was left of what Loore says is an answer.
    static let answer = 1500.0
    static let keep = 2500.0
    static let unheardSpeech = 1200.0
    /// The voice went on this long: Loore waits until it knows more. A cough or music
    /// (`noise`) lets it go on where it was, only a word ends its answer.
    static let hold = 700.0
    static let wrongStops = 3
    static let noEcho = 2000.0
    static let ending = 2000.0
    static let wordless = 2
    static let sensitiveAgain = 60000.0
    static let unheardSound = 400.0
    static let echoBegins = 100.0
    static let echoLasts = 400.0
    static let back = 4000.0
    static let reconnectingAfter = 1500.0
    /// Characters of the reply around the place its voice has reached.
    static let saidBefore = 90
    static let saidAfter = 60

    static let silentReplyText = "Loore's voice is missing for now. "
        + "You can read the answer here, and go on speaking."
}

/// What happens in a call (engine.js, "Events"). Times are in ms.
enum CallEvent: Equatable {
    /// The person's voice began / ended, `since` ms ago. Over Loore's voice it may not
    /// be sure that it is one (a key, a whisper): then only its words count. Comes once
    /// more when it becomes sure.
    case sound(since: Double, sure: Bool = true)
    case silence(since: Double)
    /// A segment's words so far; lost: the transcription gave up on it.
    case words(segment: Int, text: String, final: Bool = false, lost: Bool = false)
    /// The transcription's connection.
    case offline
    case online
    /// The microphone was lost / is back; blocked: what the person can do.
    case microphone(ok: Bool, blocked: String? = nil)
    case mute
    case unmute
    /// The server made the entry; text: its words from the recording.
    case answered(key: String, entryId: Int, replyId: Int?, text: String? = nil)
    /// A try to send the turn failed; it is tried again.
    case trouble(key: String)
    /// The server has the entry; its words are still to come.
    case taken(key: String)
    /// There is no reply; entryId: what was said is in the thread.
    case refused(key: String, message: String?, ends: Bool, entryId: Int? = nil)
    // The reply's stream.
    case text(replyId: Int, text: String)
    case part(replyId: Int, index: Int, url: String, seconds: Double?, text: String)
    case listening(replyId: Int)
    case done(replyId: Int, text: String? = nil, speech: Bool = true)
    case failed(replyId: Int, error: String?)
    /// Its first sound left the player / that part was played to its end.
    case sounding(replyId: Int)
    case heard(replyId: Int, index: Int)
    case end(reason: CallEndReason = .person, message: String? = nil)
    /// The app closes.
    case leave
    /// Time passed (about ten a second); dip: for how long the voice has been
    /// quiet though it doesn't count as ended yet.
    case tick(dip: Double = 0)
}

enum CallEndReason: String {
    case person, quiet, refused, leave
}

/// What has to be done (engine.js, "Commands").
enum CallCommand: Equatable {
    /// Before this segment's own sound: once more the sound of these, or the
    /// last `seconds` of it.
    case again(segment: Int, segments: [Int], seconds: Double?)
    case commit(segment: Int)
    case turn(CallTurn)
    case follow(replyId: Int)
    case unfollow(replyId: Int)
    case load(replyId: Int, index: Int, url: String, seconds: Double?)
    case begin(replyId: Int)
    case quieter
    /// Its voice waits where it is, and `louder` lets it go on.
    case hold
    case louder
    case silence
    /// Tell the server; heard in characters.
    case stop(replyId: Int, heard: Int)
    /// The entry is complete.
    case recording(entryId: Int, segments: [Int])
    case lessSensitive
    case asSensitive
    case finish(CallFinish)
}

struct CallTurn: Equatable {
    var key: String
    var text: String
    var parentId: Int?
    var replaces: Int?
    var silent: Bool
    var segments: [Int]
    var missing: Bool
    var pausedAt: Double
}

struct CallFinish: Equatable {
    var reason: CallEndReason
    var message: String?
    var text: String?
    var parentId: Int?
    var segments: [Int]
    var missing: Bool
    /// The turn still on its way, under which the text belongs.
    var after: String?
    /// The text with that turn's words.
    var unsaved: String?
}

/// What the screen shows.
struct CallPicture: Equatable {
    enum State: String {
        case listening, thinking, speaking, muted, reconnecting, ending, ended
        case noMicrophone = "no-microphone"
    }

    struct Over: Equatable {
        var reason: CallEndReason
        var message: String?
    }

    var state: State
    var muted: Bool
    var blocked: String?
    var words: String?
    var loore: String?
    var note: String?
    var over: Over?
    /// Where the thread opens: the newest node this call made.
    var node: Int?
}
