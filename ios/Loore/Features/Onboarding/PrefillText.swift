import Foundation

/// The words of filling the account from the person's public tweets (A.202;
/// Peter, 14 December 2026), the web's `utils/tweetSeed.js`: change both
/// together. Asked only when Loore knows it has the tweets (the server's
/// `prefill_offer`), never when it found nothing.
enum PrefillText {
    static let heading = "Your public tweets are in the Community Archive"
    static let yes = "Yes, fill my account"
    static let notNow = "Not now"
    static let later = "You can change your answer later on your Account page."
    /// The Account page's row.
    static let accountLabel = "Fill your account from your tweets"
    /// The small progress state while Loore looks (a few seconds at most).
    static let looking = "Looking for your public tweets…"
    /// After the wait, on Home until the first entry: the tweets are in and the
    /// existing Batch seed drafts the profile ("yes, this"), or the wait ended
    /// before the load did, or it failed.
    static let profileLater = "Your profile is being drafted from your tweets. It will be ready later today."
    static let stillPreparing = "Your starting point is still being prepared. It will appear when it is ready."
    static let failedLine = "Your starting point isn't ready yet. Something went wrong while bringing it in. "
        + "We've been alerted and will set it up for you."
    /// Home, once, for an account with no entries at all: a dialog (Peter, 17
    /// December 2026: "the card's text is good, but it should be a modal"), the
    /// card's first sentence its title and the rest its text; together, the
    /// card's words (web `EMPTY_NOTICE_TITLE`, `EMPTY_NOTICE_BODY`).
    static let emptyNoticeTitle = "Your Loore is new and empty."
    static let emptyNoticeBody = "You can bring what you have already written: an export of your ChatGPT or "
        + "Claude conversations, your X archive, or notes as Markdown, Word or PDF."
    static let emptyNotice = emptyNoticeTitle + " " + emptyNoticeBody
    static let emptyNoticeLink = "Import"
    static let emptyNoticeNotNow = "Not now"

    /// A prepared account whose owner got no letter (Peter, 15 December 2026:
    /// "yes pls" to "one sentence shown once to such a person, saying that Loore
    /// started their account from their public tweets and that they can remove
    /// them on the Account page"), on Home, once (web `PreparedAccountNotice`,
    /// `utils/tweetSeed.js`).
    private static let preparedStart = "Loore started your account from your public tweets"
    private static let preparedRest = "so that you begin with your own words. No other user can read them. If you do "
        + "not want them, \"Delete all my content\" on the Account page removes them."
    static let preparedLink = "Account"
    static let preparedDismiss = "Got it"

    /// The sentence for what Loore drafted (web `preparedNoticeText`).
    static func preparedNotice(_ notice: PreparedNotice?) -> String {
        if let notice, notice.profile, notice.intentions {
            return "\(preparedStart) and drafted a profile and a list of intentions from them, \(preparedRest)"
        }
        if let notice, notice.profile {
            return "\(preparedStart) and drafted a profile from them, \(preparedRest)"
        }
        return "\(preparedStart), \(preparedRest)"
    }

    private static let start = "Loore can start from them. Your tweets come into your account as private "
        + "entries that no other user can read"
    private static let ask = "Should Loore fill your account with them?"

    /// The body for what a Yes brings in (web `prefillQuestionBody`).
    static func body(_ offer: PrefillOffer?) -> String {
        if let offer, offer.kind == "bundle", offer.profile, offer.intentions {
            return "\(start), together with a profile and a list of intentions Loore has drafted from them. \(ask)"
        }
        if let offer, offer.kind == "bundle", offer.profile {
            return "\(start), together with a profile Loore has drafted from them. \(ask)"
        }
        // The tweets alone into an account that has a profile already (it holds writing of its own;
        // Peter, 2026-12-15): the import's hand-off rebuilds the profile, reading them with the rest.
        if let offer, offer.hasProfile {
            return "\(start). Loore takes them into account when it next updates your profile. \(ask)"
        }
        return "\(start), and Loore drafts your profile from them. \(ask)"
    }

    /// A Yes that brought nothing in (web `prefillRefusedText`).
    static func refused(_ code: String?) -> String? {
        switch code {
        case "own_writing":
            return "Your account already holds your own writing, so Loore did not fill it from the Community "
                + "Archive. To bring in your tweets, upload your X archive on the Import page."
        case "nothing_found":
            return "Loore did not find your tweets in the Community Archive. To bring them in, upload your X "
                + "archive on the Import page."
        default:
            return nil
        }
    }

    /// What the wait left to say on Home, until the person has written something
    /// (web `afterWaitLine`); with no starting point, why a Yes brought nothing
    /// in (`prefill_refused`).
    static func afterWait(_ user: CurrentUser?) -> String? {
        guard let point = user?.startingPoint else {
            return user?.prefillConsent == .yes ? refused(user?.prefillRefused) : nil
        }
        if point.isUnderWay && point.waitedOut { return stillPreparing }
        if point.status == "ready" && point.kind == "tweets" && point.profileLater { return profileLater }
        if point.status == "failed" { return failedLine }
        return nil
    }
}
