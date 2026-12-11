import Foundation

/// `free_period` on the signed-in user (#849, first letters): the free period
/// that starts when the person starts it, in a dialog. Sent while the server
/// has the experiment on; null for everyone it does not apply to (payments
/// off, an account with access of its own, no invitation). The `price` the
/// server also sends is never read here: the app names no price (App Store
/// rule, `NoSubscriptionView`).
struct FreePeriodState: Decodable, Equatable, Sendable {
    /// "not_started", "running", "ended".
    var state: String
    /// The period's length in days (the cohort's; 14 by default).
    var days: Int
    var startedAt: Date?
    var endsAt: Date?
    /// Running, with a few days left (the web's notice; unused here).
    var endingSoon: Bool
    /// Who offered it: "cohort" (a letter accepted) or "signup" (an account
    /// that signed up uninvited, Peter 2026-12-11). Nil from older servers.
    var source: String?
    /// For an uninvited person: the question Loore asks them first once
    /// their period runs, the server's words (one place for every client).
    /// The app asks it on its own screen once the period runs
    /// (FirstQuestionView), and on the welcome card (WelcomeView).
    var question: FirstQuestion?

    enum CodingKeys: String, CodingKey {
        case state, days, source, question
        case startedAt = "started_at"
        case endsAt = "ends_at"
        case endingSoon = "ending_soon"
    }

    init(state: String, days: Int = 14, startedAt: Date? = nil, endsAt: Date? = nil,
         endingSoon: Bool = false, source: String? = nil, question: FirstQuestion? = nil) {
        self.state = state
        self.days = days
        self.startedAt = startedAt
        self.endsAt = endsAt
        self.endingSoon = endingSoon
        self.source = source
        self.question = question
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = c.tolerant(.state, default: "")
        days = c.flexibleInt(.days) ?? 14
        startedAt = c.tolerant(.startedAt)
        endsAt = c.tolerant(.endsAt)
        endingSoon = c.tolerant(.endingSoon, default: false)
        source = c.tolerant(.source)
        question = c.tolerant(.question)
    }

    /// Offered and not started: until the person starts it, the server opens
    /// only their letter and their first reflection, which live on the web.
    var notStarted: Bool { state == "not_started" }

    /// Offered to an account that signed up uninvited: no letter and no first
    /// reflection before the start.
    var uninvited: Bool { source == "signup" }

    /// An uninvited person whose period runs and whose question is still to
    /// be shown (the web's `questionPending`): the question's screen comes
    /// first (FirstQuestionView).
    var questionPending: Bool { uninvited && state == "running" && question?.pending == true }
}

/// `free_period.question`: the question Loore asks an uninvited person first,
/// once their period runs, as the web's `/first-reflection` page asks it.
struct FirstQuestion: Decodable, Equatable, Sendable {
    var text: String
    /// The one audio file made for everyone, or nil while it is not there.
    var audio: String?
    /// The node that holds it once the person answered it (Voice under it
    /// shows it in place of its everyday question).
    var nodeId: Int?
    /// Still to be shown: the period runs, AI is allowed on the account, and
    /// the person has neither answered it nor skipped it (the server's word).
    var pending: Bool

    enum CodingKeys: String, CodingKey {
        case text, audio, pending
        case nodeId = "node_id"
    }

    init(text: String, audio: String? = nil, nodeId: Int? = nil, pending: Bool = false) {
        self.text = text
        self.audio = audio
        self.nodeId = nodeId
        self.pending = pending
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        text = c.tolerant(.text, default: "")
        audio = c.tolerant(.audio)
        nodeId = c.flexibleInt(.nodeId)
        pending = c.tolerant(.pending, default: false)
    }

    var hasAudio: Bool { !(audio ?? "").isEmpty }
}

/// `POST /api/free-period/reflection` → `{created, reflection_node_id,
/// question_node_id, mode, open, free_period}`, and the dismissal's
/// `{free_period}`.
struct FirstQuestionAnswer: Decodable, Sendable {
    var questionNodeId: Int?
    var freePeriod: FreePeriodState?

    enum CodingKeys: String, CodingKey {
        case questionNodeId = "question_node_id"
        case freePeriod = "free_period"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        questionNodeId = c.flexibleInt(.questionNodeId)
        freePeriod = c.tolerant(.freePeriod)
    }
}

/// `POST /api/free-period/start` → `{free_period, started}`.
struct FreePeriodStartResponse: Decodable, Sendable {
    var freePeriod: FreePeriodState?
    var started: Bool

    enum CodingKeys: String, CodingKey {
        case freePeriod = "free_period"
        case started
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        freePeriod = c.tolerant(.freePeriod)
        started = c.tolerant(.started, default: false)
    }
}

/// The free period's words (#849; the design of 2026-12-10, its variant
/// without the price: the app never names one). N is always the server's.
enum FreePeriodText {
    static func title(days: Int) -> String { "Start your \(days) free days" }

    static let introLead = "Your letter and your first reflection are yours either way. The rest of Loore "
        + "opens when you start your free period: "
    static func introStrong(days: Int) -> String { "\(days) days of everything, with no card." }

    static let afterwards = "Loore is a paid product. Before the days end, it tells you the price and offers "
        + "a subscription. Nothing is charged unless you choose it then."

    static func startLabel(days: Int) -> String { "Start the \(days) days" }
    static let notNowLabel = "Not now"
    static let today = "Today"
    static let notNowNote = "\"Not now\" keeps you here. Your first reflection continues at the link in "
        + "your letter; Loore asks again the next time you open the app."

    /// The plain screen behind the dialog.
    static let screenMessage = "Your first reflection continues at the link in your letter."
    static func screenBody(days: Int) -> String {
        "The rest of Loore opens when you start your free period: \(days) days of everything, with no card."
    }

    static let startFailed = "Couldn't start your free period. Please try again."

    // An uninvited person (Peter, 2026-12-11): no letter and no first
    // reflection before the start; the dialog comes right after sign-up.
    static let introLeadUninvited = "Your account is ready. Loore opens when you start your free period: "
    static let notNowNoteUninvited = "\"Not now\" keeps you here. Loore asks again the next time "
        + "you open the app."
    static let screenMessageUninvited = "Your free period has not started."
    static func screenBodyUninvited(days: Int) -> String {
        "Loore opens when you start it: \(days) days of everything, with no card."
    }

    static func introLead(uninvited: Bool) -> String { uninvited ? introLeadUninvited : introLead }
    static func notNowNote(uninvited: Bool) -> String { uninvited ? notNowNoteUninvited : notNowNote }
    static func screenMessage(uninvited: Bool) -> String { uninvited ? screenMessageUninvited : screenMessage }
    static func screenBody(days: Int, uninvited: Bool) -> String {
        uninvited ? screenBodyUninvited(days: days) : screenBody(days: days)
    }

    /// "Ends 24 December": the person's local today plus the days, day and
    /// month as the design writes them.
    static func endText(days: Int, from now: Date = Date(), timeZone: TimeZone = .current) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        let end = calendar.date(byAdding: .day, value: days, to: now) ?? now
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_GB")
        formatter.timeZone = timeZone
        formatter.dateFormat = "d MMMM"
        return "Ends \(formatter.string(from: end))"
    }

    /// Every sentence the dialog and its screen show, for the tests' word check.
    static func all(days: Int) -> [String] {
        [title(days: days), introLead + introStrong(days: days), afterwards, startLabel(days: days),
         notNowLabel, today, notNowNote, screenMessage, screenBody(days: days), startFailed,
         endText(days: days),
         introLeadUninvited + introStrong(days: days), notNowNoteUninvited, screenMessageUninvited,
         screenBodyUninvited(days: days)]
    }
}

/// The question's screen (FirstQuestionView): the web's `FirstReflectionPage`
/// words (`utils/freePeriod.js`), the same on both.
enum FirstQuestionText {
    static let eyebrow = "Your first reflection"
    static let listen = "Listen to the question"
    static let stopListening = "Stop"
    static let answerByVoice = "Answer by voice"
    static let answerInText = "Answer in text"
    static let privateNote = "It is private unless you share it."
    static let notNow = "Not now"
    static let account = "Account"
    static let openFailed = "Couldn't open your first reflection. Please try again."

    static var all: [String] {
        [eyebrow, listen, stopListening, answerByVoice, answerInText, privateNote, notNow, account, openFailed]
    }
}
