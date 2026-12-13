import Foundation

// Account deletion and restore (#269): the server's answers, the pasted
// confirmation link, and the wording the web shares between its pages
// (`utils/dataDeletion.js`).

/// `user.account_deletion` in `GET /api/dashboard/`: what the Account page
/// states about deleting the account. Absent on a server without account
/// deletion, and then the app offers none.
struct AccountDeletionInfo: Decodable, Equatable, Sendable {
    struct Refusal: Decodable, Equatable, Sendable {
        var code: String
        var message: String
    }

    var graceDays: Int
    var usernameReserveDays: Int
    /// An account with an email address confirms from a mailed link.
    var confirmByEmail: Bool
    /// Seconds the mailed link works.
    var linkExpiresIn: Int
    /// Why this account cannot be deleted (the last admin), if it can't.
    var refusal: Refusal?
    /// The account signs in with X.
    var xSignIn: Bool
    /// This session holds that sign-in's token, which the deletion request
    /// revokes at X (#464; Peter, 2026-10-09).
    var xSignInRevocable: Bool

    enum CodingKeys: String, CodingKey {
        case refusal
        case graceDays = "grace_days"
        case usernameReserveDays = "username_reserve_days"
        case confirmByEmail = "confirm_by_email"
        case linkExpiresIn = "link_expires_in"
        case xSignIn = "x_sign_in"
        case xSignInRevocable = "x_sign_in_revocable"
    }

    init(graceDays: Int = 30, usernameReserveDays: Int = 365, confirmByEmail: Bool = false,
         linkExpiresIn: Int = 3600, refusal: Refusal? = nil, xSignIn: Bool = false,
         xSignInRevocable: Bool = false) {
        self.graceDays = graceDays
        self.usernameReserveDays = usernameReserveDays
        self.confirmByEmail = confirmByEmail
        self.linkExpiresIn = linkExpiresIn
        self.refusal = refusal
        self.xSignIn = xSignIn
        self.xSignInRevocable = xSignInRevocable
    }

    // The web's fallbacks (`info?.grace_days || 30`, …).
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        graceDays = c.tolerant(.graceDays, default: 30)
        usernameReserveDays = c.tolerant(.usernameReserveDays, default: 365)
        confirmByEmail = c.tolerant(.confirmByEmail, default: false)
        linkExpiresIn = c.tolerant(.linkExpiresIn, default: 3600)
        refusal = c.tolerant(.refusal)
        xSignIn = c.tolerant(.xSignIn, default: false)
        xSignInRevocable = c.tolerant(.xSignInRevocable, default: false)
    }
}

/// `user.data_deletion` and the answers of `/api/account/data` (backend
/// `deletion_status`): the user's "Delete all my content" request (#268),
/// which the account deletion replaces, and whether X is connected. The
/// request hides the content at once; until `purge_at` it can be restored
/// (`restorable`, sent since the 2026-10-09 rework). `status` is nil (never
/// asked), "scheduled", "running", "done" or "failed".
struct DataDeletionStatus: Decodable, Equatable, Sendable {
    var status: String?
    var purgeAt: Date?
    var xConnected: Bool
    var restorable: Bool?
    var source: String?
    /// The grace period in days (nil from servers before it was sent).
    var graceDays: Int?
    /// When a finished deletion ended (status "done").
    var finishedAt: Date?
    /// Written or saved since a waiting deletion: "Delete all my content"
    /// is offered again, and adds it to that deletion.
    var newWriting: Bool
    /// The finished deletion removed the X bookmarks connection.
    var xConnectionRemoved: Bool

    enum CodingKeys: String, CodingKey {
        case status, restorable, source
        case purgeAt = "purge_at"
        case xConnected = "x_connected"
        case graceDays = "grace_days"
        case finishedAt = "finished_at"
        case newWriting = "new_writing"
        case xConnectionRemoved = "x_connection_removed"
    }

    init(status: String? = nil, purgeAt: Date? = nil, xConnected: Bool = false,
         restorable: Bool? = nil, source: String? = nil, graceDays: Int? = nil,
         finishedAt: Date? = nil, newWriting: Bool = false, xConnectionRemoved: Bool = false) {
        self.status = status
        self.purgeAt = purgeAt
        self.xConnected = xConnected
        self.restorable = restorable
        self.source = source
        self.graceDays = graceDays
        self.finishedAt = finishedAt
        self.newWriting = newWriting
        self.xConnectionRemoved = xConnectionRemoved
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = c.tolerant(.status)
        purgeAt = c.tolerant(.purgeAt)
        xConnected = c.tolerant(.xConnected, default: false)
        restorable = c.tolerant(.restorable)
        source = c.tolerant(.source)
        graceDays = c.tolerant(.graceDays)
        finishedAt = c.tolerant(.finishedAt)
        newWriting = c.tolerant(.newWriting, default: false)
        xConnectionRemoved = c.tolerant(.xConnectionRemoved, default: false)
    }

    /// A writing deletion waiting out its grace period: its date.
    var scheduledWritingDeletion: Date? { status == "scheduled" ? purgeAt : nil }

    /// The writing is hidden and can still be restored (the web's
    /// `writingRestorable`): the user's own request, until it starts.
    var writingRestorable: Bool {
        guard status == "scheduled" else { return false }
        return restorable ?? (source != "admin")
    }

    /// A deletion waiting out its grace period or running now (the web's
    /// `deletionPending`): every page but Account says so.
    var isPending: Bool { status == "scheduled" || status == "running" }

    /// A waiting deletion whose date (the server's `purge_at`) has come: it is
    /// due, and the server starts it. The app may have read the state before
    /// the date and stayed in memory since (review of PR 904).
    func isDue(at now: Date) -> Bool {
        guard status == "scheduled", let purgeAt else { return false }
        return purgeAt <= now
    }

    /// "Restore my content" is offered: the web's `writingRestorable`, and never
    /// once the deletion's date has come.
    func restorable(at now: Date) -> Bool {
        writingRestorable && !isDue(at: now)
    }

    /// The web's `grace_days || 30`.
    var days: Int { graceDays.flatMap { $0 > 0 ? $0 : nil } ?? 30 }
}

/// `POST /api/account/delete` and `POST /api/account/delete/confirm` (202):
/// `scheduled` (signed out on the server, `delete_on` set) or `confirm_email`
/// (a link went to the account's address).
struct AccountDeletionAnswer: Decodable, Equatable, Sendable {
    var status: String
    var deleteOn: Date?
    var expiresIn: Int?

    enum CodingKeys: String, CodingKey {
        case status
        case deleteOn = "delete_on"
        case expiresIn = "expires_in"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = c.tolerant(.status, default: "")
        deleteOn = c.tolerant(.deleteOn)
        expiresIn = c.tolerant(.expiresIn)
    }

    var isScheduled: Bool { status == "scheduled" }
}

/// `GET /api/account/restore`: the deleted account a sign-in just reached.
struct RestoreOffer: Decodable, Equatable, Sendable {
    var username: String
    var deleteOn: Date?
    var restorable: Bool
    /// The deletion replaced a "Delete all my content" whose content is
    /// still hidden: a restore brings it back too (#268).
    var writingComesBack: Bool
    /// The account's id (#777; nil from servers before it): what this
    /// phone keeps the account's unsent audio under.
    var userId: Int?

    enum CodingKeys: String, CodingKey {
        case username, restorable
        case deleteOn = "delete_on"
        case writingComesBack = "writing_comes_back"
        case userId = "user_id"
    }

    init(username: String, deleteOn: Date?, restorable: Bool,
         writingComesBack: Bool = false, userId: Int? = nil) {
        self.username = username
        self.deleteOn = deleteOn
        self.restorable = restorable
        self.writingComesBack = writingComesBack
        self.userId = userId
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        username = c.tolerant(.username, default: "")
        deleteOn = c.tolerant(.deleteOn)
        restorable = c.tolerant(.restorable, default: false)
        writingComesBack = c.tolerant(.writingComesBack, default: false)
        userId = c.tolerant(.userId)
    }

    /// What the offer says about the account, for its unsent audio (#777).
    var deletedAccount: DeletedAccount? {
        userId.map { DeletedAccount(account: $0, deleteOn: deleteOn, restorable: restorable) }
    }
}

/// An account whose deletion this phone learned of (#777): deleted here
/// (`AppState.accountDeletionScheduled`), refused by the server with a 401
/// that says so (`init(body:)`), or reached by a sign-in that asks the
/// restore question (`RestoreOffer.deletedAccount`). Its recorded audio
/// that has not reached Loore stays on the phone while the account can
/// still be restored, and goes when it no longer can
/// (`ChunkUploader.accountDeleted`).
struct DeletedAccount: Equatable, Sendable {
    var account: Int
    /// When the deletion happens, at the end of the 30 days (nil: not known).
    var deleteOn: Date?
    /// False once the deletion has started or the account is gone: nothing
    /// brings it back.
    var restorable: Bool

    /// When the account's unsent audio leaves this phone: at once when
    /// nothing can bring the account back, else on `deleteOn`. nil when the
    /// date is not known: kept as after any sign-out.
    var audioRemovedAt: Date? { restorable ? deleteOn : .distantPast }

    /// The 401's `code` for a sign-in whose account is deleted
    /// (backend `refused_sign_in`).
    static let code = "account_deleted"

    init(account: Int, deleteOn: Date?, restorable: Bool) {
        self.account = account
        self.deleteOn = deleteOn
        self.restorable = restorable
    }

    /// From a 401's body: nil for any other 401 (no sign-in, an expired
    /// one, servers before #777).
    init?(body: ServerErrorBody?) {
        guard let body, body.code == Self.code, let account = body.extra["user_id"]?.intValue else { return nil }
        self.account = account
        deleteOn = body.extra["delete_on"]?.stringValue.flatMap(LooreDate.parse)
        // Not said: the audio stays (until `deleteOn`, if that was said).
        restorable = body.extra["restorable"]?.boolValue ?? true
    }
}

enum AccountDeletion {
    /// Where a sign-in into a deleted account lands (`offer_restore`): the
    /// browser holds the restore question, not a sign-in.
    static let restorePath = "/account-restore"

    /// True when a sign-in's landing (a path, or a frontend URL) is the restore page.
    static func isRestoreLanding(_ landing: String?) -> Bool {
        guard let landing, let components = URLComponents(string: landing) else { return false }
        return components.path == restorePath
    }

    /// `utils/dataDeletion.js` `X_REMOVE_ACCESS_STEPS`.
    static let xRemoveAccessSteps =
        "on X, open Settings and privacy, then Security and account access, " +
        "Apps and sessions, Connected apps, choose Loore and revoke its permissions."

    /// The day a deletion happens, "5 November 2026": the web's
    /// `formatDeletionDate` ("e.g. 5 November 2026"), day before month as the
    /// free period's dates are written (`FreePeriodText.dayMonth`, the web's
    /// en-GB `dayMonth`). It said "November 5, 2026" until the Beta walk of
    /// 2026-12-12.
    static func formatDate(_ date: Date?, locale: Locale = Locale(identifier: "en_GB"),
                           timeZone: TimeZone = .current) -> String {
        guard let date else { return "" }
        let formatter = DateFormatter()
        formatter.locale = locale
        formatter.timeZone = timeZone
        formatter.setLocalizedDateFormatFromTemplate("MMMMdyyyy")
        return formatter.string(from: date)
    }

    /// The grace period's end if the deletion started now (the web's
    /// `Date.now() + days * DAY_MS`).
    static func dateAfter(days: Int, from now: Date = Date()) -> Date {
        now.addingTimeInterval(TimeInterval(days) * 24 * 3600)
    }

    static let confirmPath = "/confirm-account-deletion"

    /// The token of a pasted `/confirm-account-deletion?token=…` link (full
    /// URL, a path, the link inside copied text, or the bare token). Links to
    /// other pages (a sign-in link, the email confirmation) give nil.
    static func token(fromPasted text: String) -> String? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let pattern = #"https?://[^\s"'<>]+|/confirm-account-deletion[^\s"'<>]*"#
        if let range = trimmed.range(of: pattern, options: .regularExpression) {
            var candidate = String(trimmed[range])
            if candidate.hasPrefix("/") { candidate = "https://loore.org" + candidate }
            // A link copied out of prose can carry a trailing full stop or bracket.
            while let last = candidate.last, ".,;)]".contains(last) { candidate.removeLast() }
            candidate = candidate.replacingOccurrences(of: "&amp;", with: "&")
            guard let components = URLComponents(string: candidate), components.path == confirmPath else { return nil }
            let value = components.queryItems?.first { $0.name == "token" }?.value
            return value?.isEmpty == false ? value : nil
        }
        // A bare token: itsdangerous's URL-safe characters, no spaces.
        let allowed = CharacterSet(charactersIn:
            "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.")
        guard trimmed.count >= 16, trimmed.unicodeScalars.allSatisfy(allowed.contains) else { return nil }
        return trimmed
    }
}
