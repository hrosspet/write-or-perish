import Foundation

/// Ports of `frontend/src/utils/date.js`: the web's two date styles.
/// - Date-only surfaces: "today" / "yesterday" / "Sep 12, 2026".
/// - Date+time surfaces (node footers, Log cards): "yyyy/mm/dd HH:MM", local, 24-hour.
enum LooreDateFormat {
    /// "yyyy/mm/dd" in `timeZone` (local by default).
    static func ymd(_ date: Date, timeZone: TimeZone = .current) -> String {
        let c = calendar(timeZone).dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d/%02d/%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0)
    }

    /// `formatDate(iso, {relative})`: "today", "yesterday", else "Mon D, YYYY" (en-US).
    static func date(_ date: Date?, relative: Bool = true, fallback: String = "",
                     now: Date = Date(), timeZone: TimeZone = .current) -> String {
        guard let date else { return fallback }
        if relative {
            let cal = calendar(timeZone)
            if cal.isDate(date, inSameDayAs: now) { return "today" }
            if let yesterday = cal.date(byAdding: .day, value: -1, to: now), cal.isDate(date, inSameDayAs: yesterday) {
                return "yesterday"
            }
        }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US")
        formatter.timeZone = timeZone
        formatter.dateFormat = "MMM d, yyyy"
        return formatter.string(from: date)
    }

    /// `formatDateTime(iso)`: "yyyy/mm/dd HH:MM" local time, no seconds.
    static func dateTime(_ date: Date?, fallback: String = "", timeZone: TimeZone = .current) -> String {
        guard let date else { return fallback }
        let c = calendar(timeZone).dateComponents([.hour, .minute], from: date)
        return "\(ymd(date, timeZone: timeZone)) " + String(format: "%02d:%02d", c.hour ?? 0, c.minute ?? 0)
    }

    // Dates inside a sentence (web `formatLongDate` / `formatMonthDay`; Peter,
    // 2026-12-14: dates in words are month first everywhere): the month spelled
    // out, English whatever the phone's language or region, the Gregorian
    // calendar, an explicit pattern. `timeZone`: the person's own day by
    // default; UTC for a day the server counts in UTC (the monthly limit, a
    // subscription's period).

    /// "November 5, 2026".
    static func longDate(_ date: Date, timeZone: TimeZone = .current) -> String {
        inWords(date, "MMMM d, yyyy", timeZone)
    }

    /// "November 5", where the sentence leaves the year out.
    static func monthDay(_ date: Date, timeZone: TimeZone = .current) -> String {
        inWords(date, "MMMM d", timeZone)
    }

    private static func inWords(_ date: Date, _ pattern: String, _ timeZone: TimeZone) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = calendar(timeZone)
        formatter.timeZone = timeZone
        formatter.dateFormat = pattern
        return formatter.string(from: date)
    }

    /// Home greeting by local hour (`HomePage.js`): <12 morning, <18 afternoon, else evening.
    static func greeting(at date: Date = Date(), timeZone: TimeZone = .current) -> String {
        let hour = calendar(timeZone).component(.hour, from: date)
        if hour < 12 { return "Good morning" }
        if hour < 18 { return "Good afternoon" }
        return "Good evening"
    }

    private static func calendar(_ timeZone: TimeZone) -> Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = timeZone
        return cal
    }
}

/// Ports of `frontend/src/utils/spendCap.js` (per-user monthly spend cap, #85).
enum SpendCap {
    /// The day the cap resets for this account, as the server sent it
    /// (UTC midnight): the user's `spend_cap_lifts_on`, a 402's `lifts_on`, a
    /// saved entry's `spend_cap_lifts_on`. The first of next month, a later
    /// first after a carry over a whole month's limit (#594), or for a
    /// subscriber the day the next paid period starts. Nil when none was sent.
    static var liftsOn: Date?

    /// `liftsOn` while it is still ahead (one from an earlier month of a long
    /// session is past), else nil.
    static func knownLiftDate(now: Date = Date()) -> Date? {
        guard let liftsOn, liftsOn > now else { return nil }
        return liftsOn
    }

    /// The cap resets on the server's day when it sent one, else on the
    /// first day of the next month in UTC (the server's month).
    static func resetDate(now: Date = Date()) -> Date {
        if let known = knownLiftDate(now: now) { return known }
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "UTC")!
        let c = cal.dateComponents([.year, .month], from: now)
        var next = DateComponents()
        next.year = c.year
        next.month = (c.month ?? 1) + 1
        next.day = 1
        return cal.date(from: next) ?? now
    }

    /// The banner's text while payments are on, when the server sent no message
    /// (a press refused in the app, an entry saved with its reply skipped): the
    /// server's own sentence with the day it sent, "You've reached your monthly
    /// limit on AI use. New AI requests are paused until February 20, 2027."
    /// (web `spendCapBannerMessage`; Peter, 2026-12-14: only new AI requests
    /// pause, not Loore). Without a day, the start of next month as before.
    static func paidCapMessage(now: Date = Date()) -> String {
        guard let day = knownLiftDate(now: now) else { return APIError.paidSpendCapMessage }
        return "You've reached your monthly limit on AI use. New AI requests are paused until \(liftDayText(day))."
    }

    /// "February 20, 2027" (UTC, the server's day), as the server's sentence and
    /// the web's `formatLongDate(…, {timeZone: 'UTC'})` write it.
    static func liftDayText(_ date: Date) -> String {
        LooreDateFormat.longDate(date, timeZone: TimeZone(identifier: "UTC")!)
    }

    enum Action { case record, upload, glean }

    /// Payments on (#438): the cap is the trial's or an alpha tester's free
    /// month's, which only the first payment lifts, not the month. Set from the
    /// user (`spend_cap_lifts_with_payment`) and from each spend-cap 402
    /// (`lifts_with_payment`); false while payments are off.
    static var liftsWithPayment = false

    /// The banner's text for such a cap when the server sent none. It names
    /// the state, never where or how to pay.
    static let untilPaymentMessage = "You've reached your usage limit. It lifts with your first payment."

    /// First letters (COHORT_V1): a free period's ceiling, which no payment lifts
    /// and no month resets. The server's own sentence (it names the founder to
    /// write to), or nil for every other cap (web `_freePeriodMessage`). Set from
    /// the user, each spend-cap 402 and a saved entry's answer; the banner then
    /// shows it and the toasts name the free period, never a reset or a day.
    static var freePeriodMessage: String?

    /// Web `freePeriodMessageOf`: the server's sentence when the cap is the free
    /// period's (`spend_cap_lifts_with_founder`, a 402's `lifts_with_founder`).
    static func freePeriodMessage(withFounder: Bool, message: String?) -> String? {
        guard withFounder, let message, !message.isEmpty else { return nil }
        return message
    }

    /// The toast that answers a refused record, upload or glean press (#341, #435;
    /// web `spendCapToastMessage`): for the monthly limit the banner's words and
    /// day, the server's day or else the first of next month (UTC).
    static func toastMessage(_ action: Action, now: Date = Date()) -> String {
        let what: String
        switch action {
        case .upload: what = "upload audio"
        case .glean: what = "glean"
        case .record: what = "start a new recording"
        }
        if freePeriodMessage != nil {
            return "You've reached the usage limit of your free period, so you can't \(what)."
        }
        if liftsWithPayment {
            return "You've reached your usage limit, so you can't \(what) until your first payment."
        }
        return "You've reached your monthly limit on AI use, so you can't \(what). "
            + "New AI requests are paused until \(liftDayText(resetDate(now: now)))."
    }

    /// True only for the 402 every capped endpoint returns.
    static func isSpendCapError(_ error: Error) -> Bool {
        if case .spendCap = error as? APIError { return true }
        return false
    }
}

/// A payload that says whether its spend cap is the free period's: the user,
/// and a saved entry's answer whose reply the cap skipped.
protocol FreePeriodCapCarrying {
    var spendCapLiftsWithFounder: Bool { get }
    var spendCapMessage: String? { get }
}

extension FreePeriodCapCarrying {
    /// Web `freePeriodMessageOf`: the server's sentence, or nil for any other cap.
    var freePeriodCapMessage: String? {
        SpendCap.freePeriodMessage(withFounder: spendCapLiftsWithFounder, message: spendCapMessage)
    }
}

extension CurrentUser: FreePeriodCapCarrying {}
extension SaveAsNodeResponse: FreePeriodCapCarrying {}
extension TextmodeStartResponse: FreePeriodCapCarrying {}
