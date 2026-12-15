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
    /// Running, with a few days left (the server's ENDING_NOTICE_DAYS, 3):
    /// the notice that the free days end (`FreePeriodNotice`, web's own).
    var endingSoon: Bool
    /// Ended while no payment can be taken (the Beta before the payment
    /// provider is live): the account stays open until subscriptions open,
    /// and the notice says so. False from older servers.
    var keptOpen: Bool
    /// Who offered it: "cohort" (a letter accepted) or "signup" (an account
    /// that signed up uninvited, Peter 2026-12-11). Nil from older servers.
    var source: String?
    /// For an uninvited person: the question Loore asks them first once
    /// their period runs, the server's words (one place for every client).
    /// The app asks it on its own screen once the period runs
    /// (FirstQuestionView), and on the welcome card (WelcomeView).
    var question: FirstQuestion?

    /// Before the start: the person's own letter (`/invitation/<code>`, the
    /// server's `paths.letter`, sent only for the account's own live
    /// invitation); nil otherwise.
    var letterPath: String?

    enum CodingKeys: String, CodingKey {
        case state, days, source, question, paths
        case startedAt = "started_at"
        case endsAt = "ends_at"
        case endingSoon = "ending_soon"
        case keptOpen = "kept_open"
    }

    private struct Paths: Decodable, Sendable {
        var letter: String?
    }

    init(state: String, days: Int = 14, startedAt: Date? = nil, endsAt: Date? = nil,
         endingSoon: Bool = false, source: String? = nil, question: FirstQuestion? = nil,
         letterPath: String? = nil, keptOpen: Bool = false) {
        self.state = state
        self.days = days
        self.startedAt = startedAt
        self.endsAt = endsAt
        self.endingSoon = endingSoon
        self.keptOpen = keptOpen
        self.source = source
        self.question = question
        self.letterPath = letterPath
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = c.tolerant(.state, default: "")
        days = c.flexibleInt(.days) ?? 14
        startedAt = c.tolerant(.startedAt)
        endsAt = c.tolerant(.endsAt)
        endingSoon = c.tolerant(.endingSoon, default: false)
        keptOpen = c.tolerant(.keptOpen, default: false)
        source = c.tolerant(.source)
        question = c.tolerant(.question)
        letterPath = (c.tolerant(.paths) as Paths?)?.letter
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

/// `GET /api/free-period` → `{free_period, reflection}`: of the first
/// reflection, the letter's path and whether its limit before the start is
/// reached (`reflection.usage.limit_reached`, what the web's reply form reads).
/// Ids, states and counts; nothing anyone wrote.
struct FreePeriodInfo: Decodable, Sendable {
    var freePeriod: FreePeriodState?
    var letterPath: String?
    var reflectionComplete: Bool

    enum CodingKeys: String, CodingKey {
        case freePeriod = "free_period"
        case reflection
    }

    private struct Reflection: Decodable, Sendable {
        var letterPath: String?
        var usage: Usage?
        enum CodingKeys: String, CodingKey {
            case letterPath = "letter_path"
            case usage
        }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            letterPath = c.tolerant(.letterPath)
            usage = c.tolerant(.usage)
        }
    }

    private struct Usage: Decodable, Sendable {
        var limitReached: Bool
        enum CodingKeys: String, CodingKey { case limitReached = "limit_reached" }
        init(from decoder: Decoder) throws {
            limitReached = (try? decoder.container(keyedBy: CodingKeys.self))?
                .tolerant(.limitReached, default: false) ?? false
        }
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        freePeriod = c.tolerant(.freePeriod)
        let reflection: Reflection? = c.tolerant(.reflection)
        letterPath = reflection?.letterPath
        reflectionComplete = reflection?.usage?.limitReached ?? false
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

    /// "You can read" (web `DIALOG_INTRO`, 2026-12-14): after the free days end,
    /// the first reflection is open for reading, not for writing.
    static let introLead = "You can read your letter and your first reflection either way. The rest of Loore "
        + "opens when you start your free period: "
    static func introStrong(days: Int) -> String { "\(days) days of everything, with no card." }

    static let afterwards = "Loore is a paid product. Before the days end, it tells you; when they end, "
        + "it offers a subscription. Nothing is charged unless you choose it then."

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

    /// The screen's way to the letter (on the web; the app opens it in Safari).
    static let openLetterLabel = "Open your letter"

    /// Once the server says the first reflection reached its limit: the web's
    /// words for it (`LIMIT_LINE`), the second sentence with the screen's days.
    static let screenMessageComplete = "Your first reflection is complete for now."
    static func screenBodyComplete(days: Int) -> String {
        "The rest of it, and of Loore, opens when you start your free period: \(days) days of everything, "
            + "with no card."
    }
    static let notNowNoteComplete = "\"Not now\" keeps you here. Loore asks again the next time you open the app."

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

    /// "Ends December 24": the person's local today plus the days, month first
    /// as the web writes it (Peter, 2026-12-14).
    static func endText(days: Int, from now: Date = Date(), timeZone: TimeZone = .current) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        let end = calendar.date(byAdding: .day, value: days, to: now) ?? now
        return "Ends \(dayMonth(end, timeZone: timeZone))"
    }

    /// "December 24" (the web's `dayMonth`, `formatMonthDay`), in the person's own time.
    static func dayMonth(_ date: Date, timeZone: TimeZone = .current) -> String {
        LooreDateFormat.monthDay(date, timeZone: timeZone)
    }

    // MARK: Account's Subscription row (web `utils/freePeriod.js`)

    /// The free days run (web `freePeriodRunningText`, which has no price).
    /// The web's sentence names no place to buy either; the app names none
    /// (`NoSubscriptionView`).
    static func accountRunning(endsAt: Date?, timeZone: TimeZone = .current) -> String {
        let day = endsAt.map { dayMonth($0, timeZone: timeZone) } ?? "its last day"
        return "Your free period runs until \(day). When it ends, Loore offers a subscription. "
            + "Nothing is charged unless you choose it then."
    }

    /// Before the start (web `notStartedAccountText`).
    static func accountNotStarted(days: Int) -> String {
        "Your \(days) free days have not started. Your letter and your first reflection are open; the rest of "
            + "Loore opens when you start them."
    }

    // MARK: The end (web `FreePeriodNotice`, `SubscribePage`)

    /// The notice from three days before the end (web `endingNoticeText`).
    static func endingNotice(endsAt: Date?, timeZone: TimeZone = .current) -> String {
        guard let endsAt else { return "Your free period ends soon." }
        return "Your free period ends on \(dayMonth(endsAt, timeZone: timeZone))."
    }

    /// The notice's link to Account's Subscription row (web `NOTICE_LINK`).
    static let noticeLink = "Subscription"

    // MARK: Before the payment provider is live (web `utils/freePeriod.js`)

    /// The notice in the last three days while no payment can be taken (web
    /// `endingNotOpenText`; Peter's wording, 2026-12-14).
    static func endingNoticeNotOpen(endsAt: Date?, timeZone: TimeZone = .current) -> String {
        let when = endsAt.map { "on \(dayMonth($0, timeZone: timeZone))" } ?? "soon"
        return "Your free days end \(when). Subscriptions are not open yet, so Loore stays open for you after "
            + "that until they are."
    }

    /// The notice after the end while no payment can be taken (web `KEPT_OPEN_TEXT`).
    static let keptOpenNotice = "Your free days have ended. Subscriptions are not open yet, so Loore stays open "
        + "for you until they are. We will tell you before anything changes."

    /// Account's Subscription row while no payment can be taken (web
    /// `SUBSCRIPTIONS_NOT_OPEN_TEXT`): no price, no place to buy.
    static let subscriptionsNotOpen = "Subscriptions are not open yet."

    /// The free days run while no payment can be taken (web
    /// `freePeriodRunsUntilText` and `SUBSCRIPTIONS_NOT_OPEN_TEXT`).
    static func accountRunningNotOpen(endsAt: Date?, timeZone: TimeZone = .current) -> String {
        let day = endsAt.map { dayMonth($0, timeZone: timeZone) } ?? "its last day"
        return "Your free period runs until \(day). \(subscriptionsNotOpen)"
    }

    /// The screen of an account not let in after its free days (web
    /// `ENDED_TITLE`, `ENDED_LINE`): neither names a price or a place to buy.
    static let endedTitle = "Your free days have ended"
    static let endedLine = "Loore opens again as soon as a subscription starts. What you wrote is kept, and you "
        + "can download it below."
    /// On that screen, for a person with a letter (2026-12-14): after the end the
    /// letter and the first reflection stay readable on the web, as the start
    /// dialog says ("You can read your letter and your first reflection either
    /// way"). A plain sentence, no link: the web's letter shows Subscribe in this
    /// state, and the app never points to a place to buy.
    static let letterStaysReadable = "Your letter and your first reflection stay readable on the web, at the link "
        + "you were sent."

    /// After the end (web `freePeriodEndedText` up to its comma): the web goes
    /// on ", so the first payment is due at checkout", which names where to buy;
    /// the app says nothing about buying (Peter, 2026-11-12).
    static func accountEnded(days: Int, endsAt: Date?, timeZone: TimeZone = .current) -> String {
        let on = endsAt.map { " on \(dayMonth($0, timeZone: timeZone))" } ?? ""
        return "Your \(days) free days ended\(on)."
    }

    /// Every sentence the dialog and its screen show, for the tests' word check.
    static func all(days: Int) -> [String] {
        [title(days: days), introLead + introStrong(days: days), afterwards, startLabel(days: days),
         notNowLabel, today, notNowNote, screenMessage, screenBody(days: days), startFailed,
         endText(days: days), openLetterLabel, screenMessageComplete, screenBodyComplete(days: days),
         notNowNoteComplete,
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
