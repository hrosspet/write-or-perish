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
    /// For an uninvited person: the question their first reflection opens
    /// with, the server's words (one place for every client).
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

    /// Offered to an account that signed up uninvited: no letter.
    var uninvited: Bool { source == "signup" }
}

/// `free_period.question`: the question an uninvited person's first
/// reflection opens with, and whether its one audio file (made once for
/// everyone) is there.
struct FirstQuestion: Decodable, Equatable, Sendable {
    var text: String
    /// The audio's address, or nil while the file is not there (text only).
    var audio: String?

    enum CodingKeys: String, CodingKey { case text, audio }

    init(text: String, audio: String? = nil) {
        self.text = text
        self.audio = audio
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        text = c.tolerant(.text, default: "")
        audio = c.tolerant(.audio)
    }

    var hasAudio: Bool { !(audio ?? "").isEmpty }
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

    // An uninvited person (Peter, 2026-12-11): no letter. The screen's
    // heading is the server's question; these are its other words.
    static let introLeadUninvited = "Your first reflection is yours either way. The rest of Loore "
        + "opens when you start your free period: "
    static let notNowNoteUninvited = "\"Not now\" keeps you here. Loore asks again the next time "
        + "you open the app."
    /// The heading when an older server sends no question.
    static let screenMessageUninvited = "Your first reflection opens with a question."
    static let questionEyebrow = "Your first reflection"
    static func screenBodyUninvited(days: Int) -> String {
        "You answer it in Loore in a browser, signed in to this account. The rest of Loore opens "
            + "when you start your free period: \(days) days of everything, with no card."
    }
    static let listenLabel = "Listen to the question"

    static func introLead(uninvited: Bool) -> String { uninvited ? introLeadUninvited : introLead }
    static func notNowNote(uninvited: Bool) -> String { uninvited ? notNowNoteUninvited : notNowNote }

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
         questionEyebrow, screenBodyUninvited(days: days), listenLabel]
    }
}
