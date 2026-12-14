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

    /// Before the start: the person's own letter (`/invitation/<code>`, the
    /// server's `paths.letter`, sent only for the account's own live
    /// invitation); nil otherwise.
    var letterPath: String?

    enum CodingKeys: String, CodingKey {
        case state, days, paths
        case startedAt = "started_at"
        case endsAt = "ends_at"
        case endingSoon = "ending_soon"
    }

    private struct Paths: Decodable, Sendable {
        var letter: String?
    }

    init(state: String, days: Int = 14, startedAt: Date? = nil, endsAt: Date? = nil,
         endingSoon: Bool = false, letterPath: String? = nil) {
        self.state = state
        self.days = days
        self.startedAt = startedAt
        self.endsAt = endsAt
        self.endingSoon = endingSoon
        self.letterPath = letterPath
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = c.tolerant(.state, default: "")
        days = c.flexibleInt(.days) ?? 14
        startedAt = c.tolerant(.startedAt)
        endsAt = c.tolerant(.endsAt)
        endingSoon = c.tolerant(.endingSoon, default: false)
        letterPath = (c.tolerant(.paths) as Paths?)?.letter
    }

    /// Offered and not started: until the person starts it, the server opens
    /// only their letter and their first reflection, which live on the web.
    var notStarted: Bool { state == "not_started" }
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

    /// "Ends 24 December": the person's local today plus the days, day and
    /// month as the design writes them.
    static func endText(days: Int, from now: Date = Date(), timeZone: TimeZone = .current) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        let end = calendar.date(byAdding: .day, value: days, to: now) ?? now
        return "Ends \(dayMonth(end, timeZone: timeZone))"
    }

    /// "24 December" (the web's `dayMonth`, en-GB), in the person's own time.
    static func dayMonth(_ date: Date, timeZone: TimeZone = .current) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_GB")
        formatter.timeZone = timeZone
        formatter.dateFormat = "d MMMM"
        return formatter.string(from: date)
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
         notNowNoteComplete]
    }
}
