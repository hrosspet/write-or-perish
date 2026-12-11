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

    enum CodingKeys: String, CodingKey {
        case state, days
        case startedAt = "started_at"
        case endsAt = "ends_at"
        case endingSoon = "ending_soon"
    }

    init(state: String, days: Int = 14, startedAt: Date? = nil, endsAt: Date? = nil,
         endingSoon: Bool = false) {
        self.state = state
        self.days = days
        self.startedAt = startedAt
        self.endsAt = endsAt
        self.endingSoon = endingSoon
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = c.tolerant(.state, default: "")
        days = c.flexibleInt(.days) ?? 14
        startedAt = c.tolerant(.startedAt)
        endsAt = c.tolerant(.endsAt)
        endingSoon = c.tolerant(.endingSoon, default: false)
    }

    /// Offered and not started: until the person starts it, the server opens
    /// only their letter and their first reflection, which live on the web.
    var notStarted: Bool { state == "not_started" }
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
    /// The web's "offers a subscription here" points at its Account page;
    /// the app offers none and names no place to buy (`NoSubscriptionView`),
    /// so the sentence ends the clause without "here".
    static func accountRunning(endsAt: Date?, timeZone: TimeZone = .current) -> String {
        let day = endsAt.map { dayMonth($0, timeZone: timeZone) } ?? "its last day"
        return "Your free period runs until \(day). Before it ends, Loore tells you and offers a subscription. "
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
         endText(days: days)]
    }
}
