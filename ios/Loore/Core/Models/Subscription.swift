import Foundation

/// `subscription` on the signed-in user (#438), sent only while the server
/// has payments on (`payments_enabled`). The app shows it in Settings and
/// nothing else: there is no way to buy here, and no link or mention of
/// where to buy (Peter, 2026-11-12). A subscription bought on the web works
/// in the app.
struct SubscriptionState: Decodable, Equatable, Sendable {
    /// "standard", "supporter", "discounted"; nil without a subscription.
    var level: String?
    /// "none", "trialing", "active", "past_due", "ended".
    var status: String
    /// What the account may do: "set_by_hand" or "active" (everything),
    /// "lapsed" (its writing, reading, export and Settings; no AI replies),
    /// "none" (never had a subscription: not let in). Nil from an older server.
    var state: String?
    var currentPeriodEnd: Date?
    var trialEnd: Date?
    var cancelAtPeriodEnd: Bool
    /// Alpha or pro, set by hand: the paid features without a subscription.
    var planSetByHand: Bool
    /// Whether Loore replies on this account now.
    var aiReplies: Bool
    /// An alpha tester with the free month from the Beta release date
    /// (#438), the same dates for everyone: still to come
    /// (`freeMonthUpcoming`: nothing has changed for them yet), or running
    /// (`freeMonthActive`) from `freeMonthStart` until `freeMonthUntil`.
    var alphaTester: Bool
    var freeMonthUpcoming: Bool
    var freeMonthActive: Bool
    var freeMonthStart: Date?
    var freeMonthUntil: Date?
    /// The free month ended before the payment provider is live (A.225): the
    /// account stays open until subscriptions open (`freeMonthActive` is true
    /// then too).
    var freeMonthKeptOpen: Bool
    /// An alpha account on the Beta's waiting list (A.225): the row is the
    /// server's `waitingListMessage`, which names no price and no place to buy.
    var waitingList: Bool
    var waitingListMessage: String?

    enum CodingKeys: String, CodingKey {
        case level, status, state
        case currentPeriodEnd = "current_period_end"
        case trialEnd = "trial_end"
        case cancelAtPeriodEnd = "cancel_at_period_end"
        case planSetByHand = "plan_set_by_hand"
        case aiReplies = "ai_replies"
        case alphaTester = "alpha_tester"
        case freeMonthUpcoming = "free_month_upcoming"
        case freeMonthActive = "free_month_active"
        case freeMonthStart = "free_month_start"
        case freeMonthUntil = "free_month_until"
        case freeMonthKeptOpen = "free_month_kept_open"
        case waitingList = "waiting_list"
        case waitingListMessage = "waiting_list_message"
    }

    init(level: String? = nil, status: String = "none", state: String? = nil, currentPeriodEnd: Date? = nil,
         trialEnd: Date? = nil, cancelAtPeriodEnd: Bool = false, planSetByHand: Bool = false,
         aiReplies: Bool = true, alphaTester: Bool = false, freeMonthUpcoming: Bool = false,
         freeMonthActive: Bool = false, freeMonthStart: Date? = nil, freeMonthUntil: Date? = nil,
         freeMonthKeptOpen: Bool = false, waitingList: Bool = false, waitingListMessage: String? = nil) {
        self.level = level
        self.status = status
        self.state = state
        self.currentPeriodEnd = currentPeriodEnd
        self.trialEnd = trialEnd
        self.cancelAtPeriodEnd = cancelAtPeriodEnd
        self.planSetByHand = planSetByHand
        self.aiReplies = aiReplies
        self.alphaTester = alphaTester
        self.freeMonthUpcoming = freeMonthUpcoming
        self.freeMonthActive = freeMonthActive
        self.freeMonthStart = freeMonthStart
        self.freeMonthUntil = freeMonthUntil
        self.freeMonthKeptOpen = freeMonthKeptOpen
        self.waitingList = waitingList
        self.waitingListMessage = waitingListMessage
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        level = c.tolerant(.level)
        status = c.tolerant(.status, default: "none")
        state = c.tolerant(.state)
        currentPeriodEnd = c.tolerant(.currentPeriodEnd)
        trialEnd = c.tolerant(.trialEnd)
        cancelAtPeriodEnd = c.tolerant(.cancelAtPeriodEnd, default: false)
        planSetByHand = c.tolerant(.planSetByHand, default: false)
        aiReplies = c.tolerant(.aiReplies, default: true)
        alphaTester = c.tolerant(.alphaTester, default: false)
        freeMonthUpcoming = c.tolerant(.freeMonthUpcoming, default: false)
        freeMonthActive = c.tolerant(.freeMonthActive, default: false)
        freeMonthStart = c.tolerant(.freeMonthStart)
        freeMonthUntil = c.tolerant(.freeMonthUntil)
        freeMonthKeptOpen = c.tolerant(.freeMonthKeptOpen, default: false)
        waitingList = c.tolerant(.waitingList, default: false)
        waitingListMessage = c.tolerant(.waitingListMessage)
    }

    /// The web's `FREE_MONTH_KEPT_OPEN_TEXT` (utils/subscription.js).
    static let freeMonthKeptOpenText = "Your free month as an alpha tester has ended. Subscriptions are not open "
        + "yet, so Loore stays open for you until they are."

    var levelName: String? {
        switch level {
        case "standard": return "Standard"
        case "supporter": return "Supporter"
        case "discounted": return "Reduced"
        default: return nil
        }
    }

    /// The Settings row: level, state and date, as the web says them, with
    /// nothing about buying (no price, no "subscribe", no "manage").
    /// `freePeriod` is the user's (#849): its days, before, during and after
    /// them, in the web's Account sentences (`SubscriptionSection`,
    /// `FreePeriodAccount`) without a price.
    /// `paymentsOpen` false (the server's `payments_open`: the Beta before the
    /// payment provider is live): the free days' rows say that subscriptions
    /// are not open yet, as the web's Account does.
    func statusText(plan: String, freePeriod: FreePeriodState? = nil, paymentsOpen: Bool = true,
                    timeZone: TimeZone = .current) -> String {
        // A live subscription is shown also on a plan set by hand: it still
        // renews until it is cancelled on the web.
        let live = ["trialing", "active", "past_due"].contains(status)
        // On the Beta's waiting list (A.225): the server's sentence.
        if waitingList, !live, let waitingListMessage, !waitingListMessage.isEmpty {
            return waitingListMessage
        }
        // An alpha tester's month ended before subscriptions open: kept open.
        if alphaTester, freeMonthKeptOpen, !live {
            return Self.freeMonthKeptOpenText
        }
        if !paymentsOpen, !live {
            if let freePeriod, freePeriod.state == "running", planSetByHand {
                return FreePeriodText.accountRunningNotOpen(endsAt: freePeriod.endsAt, timeZone: timeZone)
            }
            if let freePeriod, freePeriod.state == "ended", freePeriod.keptOpen {
                return FreePeriodText.subscriptionsNotOpen
            }
            if state == "none" && freePeriod?.notStarted != true {
                return FreePeriodText.subscriptionsNotOpen
            }
        }
        // An alpha tester before the free month: its dates (they keep the
        // alpha access until it starts).
        if alphaTester && freeMonthUpcoming && !live {
            let from = freeMonthStart.map(Self.day) ?? "—"
            return "Free month from \(from) to \(freeMonthUntil.map(Self.day) ?? "—")."
        }
        // First letters (#849): the free days let the account in as a plan set
        // by hand while they run (the Beta walk of 2026-12-12 read "Included
        // with your plan (Free)."); the web's sentences for each state.
        if let freePeriod, !live {
            switch freePeriod.state {
            case "running" where planSetByHand:
                return FreePeriodText.accountRunning(endsAt: freePeriod.endsAt, timeZone: timeZone)
            case "not_started":
                return FreePeriodText.accountNotStarted(days: freePeriod.days)
            case "ended" where state == "none":
                return FreePeriodText.accountEnded(days: freePeriod.days, endsAt: freePeriod.endsAt,
                                                   timeZone: timeZone)
            default:
                break
            }
        }
        if planSetByHand && !live {
            return "Included with your plan (\(plan.capitalized))."
        }
        // An alpha tester without a live subscription: the free month, and
        // what stays after it.
        if alphaTester && !live {
            if freeMonthActive { return "Free month until \(freeMonthUntil.map(Self.day) ?? "—")." }
            return "Free month ended. Your writing, reading and export stay; AI replies, Voice mode and profile updates are paused."
        }
        let name = levelName ?? "Subscription"
        let end = currentPeriodEnd.map(Self.day)
        let trial = (trialEnd ?? currentPeriodEnd).map(Self.day)
        switch status {
        case "trialing":
            // Subscribed during the free month: the trial is its rest.
            if alphaTester {
                if cancelAtPeriodEnd { return "\(name), cancelled. Free month until \(trial ?? "—")." }
                return "\(name). Free month until \(trial ?? "—")."
            }
            if cancelAtPeriodEnd { return "\(name) trial, cancelled. It ends on \(trial ?? "—")." }
            return "\(name) trial until \(trial ?? "—")."
        case "active":
            if cancelAtPeriodEnd { return "\(name), cancelled. It ends on \(end ?? "—")." }
            return "\(name). Renews on \(end ?? "—")."
        case "past_due":
            return "\(name). The last payment didn't go through, so AI replies, Voice mode and profile updates are paused."
        case "ended":
            return "Ended. Your writing, reading and export stay; AI replies, Voice mode and profile updates are paused."
        default:
            return "No subscription."
        }
    }

    /// "January 5, 2027", the server's UTC day (web `subscription.formatDay`, `formatLongDate`).
    static func day(_ date: Date) -> String {
        LooreDateFormat.longDate(date, timeZone: TimeZone(identifier: "UTC")!)
    }
}
