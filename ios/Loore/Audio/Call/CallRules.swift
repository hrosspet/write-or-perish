import Foundation

/// The numbers of a live call's rules, as in the web's `call/engine.js`, where
/// each is explained. The tests compare them (`CallConformanceTests`).
/// Milliseconds, unless said otherwise.
enum CallRules {
    // The start (`CallServer.start`). INTRODUCED HEURISTICS (the web's): so long an answer to
    // it is waited for, from the press on; and so long after a request that got no answer it
    // is asked for once more. On a full connection a packet can take 3 s, and a request
    // several.
    static let startWithin = 20000.0
    static let startAgain = 1000.0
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
    /// Stop means "answer now". Pressed when less than this of an answer was heard, the
    /// person did not mean that answer but was still waiting for it: it is said to its end,
    /// and no other is made. From here on, or pressed once more after this long, it means
    /// silence.
    static let stopHeard = 1000.0
    /// Stop waits this long for the last words.
    static let ending = 2000.0
    /// A final turn that does not get through for this long: Stop is that of the
    /// recording, which has its own ways without a network.
    static let stopTrouble = 8000.0
    /// Without the transcription for this long the recording goes on alone.
    static let plainAfter = 20000.0
    static let wordless = 2
    static let sensitiveAgain = 60000.0
    static let unheardSound = 400.0
    /// As much sound of a voice without a word since the last answer is not a cough:
    /// live could not write it down, and the recording has it.
    static let unwritten = 1500.0
    static let echoBegins = 100.0
    static let echoLasts = 400.0
    static let back = 4000.0
    static let reconnectingAfter = 1500.0
    /// Characters of the reply around the place its voice has reached.
    static let saidBefore = 90
    static let saidAfter = 60

    /// On the screen when the start got no answer and the recording goes on alone.
    /// (Peter, 30 December 2026: word for word.)
    static let slowStartText = "The connection is slow. Loore answers after Stop."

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
    /// The transcription's connection. starting: the server has not answered the start yet;
    /// offline without it once it has.
    case offline(starting: Bool = false)
    case online
    /// The microphone was lost / is back; blocked: what the person can do.
    case microphone(ok: Bool, blocked: String? = nil)
    case mute
    case unmute
    /// The server made the entry; text: its words from the recording; then: after
    /// this answer live is over. To Stop: closing, aloud: the reply is Loore's closing turn;
    /// without a reply all is done (code: why Loore's was left out).
    case answered(key: String, entryId: Int?, replyId: Int?, text: String? = nil, then: CallThen? = nil,
                  closing: Bool = false, aloud: Bool = false, code: String? = nil)
    /// A try to send the turn failed; it is tried again.
    case trouble(key: String)
    /// The server has the entry; its words are still to come.
    case taken(key: String)
    /// There is no reply; entryId: what was said is in the thread.
    case refused(key: String, message: String?, code: String? = nil, ends: Bool, entryId: Int? = nil)
    // The reply's stream. atStop: Loore says that it prepares a change at Stop.
    // untilStop: they asked it to only listen.
    case text(replyId: Int, text: String, atStop: Bool = false)
    case part(replyId: Int, index: Int, url: String, seconds: Double?, text: String)
    case listening(replyId: Int, untilStop: Bool = false)
    case done(replyId: Int, text: String? = nil, speech: Bool = true, atStop: Bool = false)
    case failed(replyId: Int, error: String?)
    /// Its first sound left the player / that part was played to its end.
    case sounding(replyId: Int)
    case heard(replyId: Int, index: Int)
    /// The person presses Stop.
    /// `atOnce`: another app has the sound (a phone call), so an answer that has just begun
    /// would not be heard. Not on the web, where the page gives way to the recording then.
    case stop(atOnce: Bool = false)
    /// Live cannot go on: the recording does, when Loore has said what it is saying.
    case plain(why: CallPlainReason, atOnce: Bool = false)
    /// The screen, or the app, closes.
    case leave
    /// Time passed (about ten a second); dip: for how long the voice has been
    /// quiet though it doesn't count as ended yet.
    case tick(dip: Double = 0)
}

/// Why a call ended without an answer to Stop; close: its time was used up.
enum CallEndReason: String {
    case stopped, quiet, refused, close, leave
}

/// Why the recording goes on without the call; finalize: Stop, and its words are
/// needed; hidden: the web's, for a page in the background.
enum CallPlainReason: String {
    /// slow: the start got no answer.
    case finalize, limit, lost, refused, slow, hidden
    case untilStop = "until-stop"
}

/// What follows the answer that used up the live time.
enum CallThen: String {
    case record, close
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
    /// Tell the server; heard in characters; ended: not the person's voice stopped
    /// it (Stop, the screen left, live gave way).
    case stop(replyId: Int, heard: Int, ended: Bool = false)
    /// Stop, as Loore began to speak: nothing more is heard, the microphone goes off, and
    /// the answer goes on.
    case deaf
    /// The entry is complete.
    case recording(entryId: Int, segments: [Int])
    /// And answered: what is recorded now belongs to the next one, under `parentId`.
    /// All since the last turn, or (clean) from now on.
    case passed(entryId: Int?, parentId: Int?, clean: Bool)
    case lessSensitive
    case asSensitive
    /// The call ends without an answer.
    case finish(CallFinish)
    /// Or with one, or the recording goes on.
    case over(CallOver)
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
    /// At Stop. The server decides what it brings; the text is empty when nothing is
    /// unanswered.
    var final: Final?

    struct Final: Equatable {
        /// Loore said that it prepares a change now.
        var promised: Bool
        /// The turn that is still on its way, whose entry this one goes on with.
        var after: String?
    }
}

struct CallFinish: Equatable {
    var reason: CallEndReason
    var message: String?
    var code: String?
    /// What the thread doesn't have.
    var text: String?
    var parentId: Int?
    /// Words of it are only in the recording.
    var missing: Bool
    /// Something may have been said that only the recording has.
    var unheard: Bool
}

/// Loore's closing turn: whether its words may be said, and why the conversation is over
/// (Stop, or nobody spoke for three minutes).
struct CallClosing: Equatable {
    var aloud: Bool
    var why: CallEndReason
}

enum CallOver: Equatable {
    /// The answer to Stop: the usual reply, or Loore's closing turn.
    case answered(replyId: Int, entryId: Int?, closing: CallClosing? = nil)
    /// It is over, and there is nothing more; code: why the closing turn was left out.
    case ended(CallEndReason, entryId: Int?, code: String?)
    /// Or why there is no reply.
    case refused(message: String?, code: String?, entryId: Int?)
    /// The recording goes on, under `parentId`.
    case recording(why: CallPlainReason, parentId: Int?)
    case leave
}

/// What the screen shows.
struct CallPicture: Equatable {
    enum State: String {
        case listening, thinking, speaking, muted, reconnecting, ending, ended
        case noMicrophone = "no-microphone"
    }

    enum Over: Equatable {
        case finished(CallEndReason, message: String?, code: String?)
        case answered(replyId: Int, entryId: Int?, closing: CallClosing? = nil)
        case ended(CallEndReason, entryId: Int?, code: String?)
        case refused(message: String?, code: String?, entryId: Int?)
        case recording(CallPlainReason)
        case leave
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
    /// Stop was pressed: the microphone is off, and this is the last answer.
    var last = false
}
