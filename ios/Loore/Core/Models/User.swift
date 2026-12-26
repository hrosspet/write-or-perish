import Foundation

/// The signed-in user: `user` in `GET /api/dashboard/` and `PUT /api/dashboard/user`
/// (map B §2.4.1 "CurrentUser"). Every field is decoded tolerantly; absent
/// booleans default to the safe side (not approved, terms not current, no flags).
/// Keys it does not list are ignored, such as the `description` an older server
/// still sends (the short profile description, removed in #538).
struct CurrentUser: Decodable, Equatable, Sendable {
    var id: Int
    var username: String
    var acceptedTermsAt: Date?
    var termsUpToDate: Bool
    var approved: Bool
    var email: String?
    var isAdmin: Bool
    var plan: Plan
    var voiceModeEnabled: Bool
    /// A live call (`docs/LIVE-CALL.md`), behind its own setting, off by
    /// default (`LIVE_CALL_V1`).
    var liveCall: Bool
    var craftMode: Bool?
    var preferredModel: String?
    var profileGenerationTaskId: String?
    var profileBatchPending: Bool
    /// A pre-fill load's final merge still running after the person was let in
    /// (#731): the profile watcher follows it as it follows a build.
    var profileMergePending: Bool
    var defaultPrivacyLevel: PrivacyLevel
    var defaultAIUsage: AIUsage
    /// Search by meaning is off because the account keeps its writing with this
    /// provider and the search model is another one's (web `search_kept_to_provider`).
    var searchKeptToProvider: String?
    /// The answer to the both-providers question (#599): true (Anthropic and
    /// OpenAI), false (the provider of the default model only), nil (never
    /// answered: "we don't know", not "no"). Account's "Background tasks".
    var profileBothProviders: Bool?
    /// The provider of the user's default model, "anthropic" or "openai": the
    /// one a no keeps their writing with (web `ownProviderName`).
    var profileProvider: String?
    var twitterLogin: Bool
    var twitterHandle: String?
    /// The X account Loore knows is the person's (an X sign-in, Connect X or
    /// the X bookmarks connection; A.184): Import shows "Your tweets from the
    /// Community Archive" for it, and References asks before saving its tweets
    /// as references. Nil: neither.
    var ownTweetsHandle: String?
    var pendingEmail: String?
    var pendingEmailExpired: Bool
    var prefillConsent: PrefillConsent?
    var prefilledHandle: String?
    var timezone: String
    var spendBlocked: Bool
    /// Payments on (#438): the cap is the trial's or the free month's, which
    /// only the first payment lifts, not the month (`spend_cap_lifts_with_payment`,
    /// sent only then).
    var spendCapLiftsWithPayment: Bool
    /// A capped account's day the limit resets (`spend_cap_lifts_on`,
    /// "YYYY-MM-DD", UTC); nil when not capped or the first payment lifts it.
    var spendCapLiftsOn: Date?
    /// First letters: the cap is the free period's (`spend_cap_lifts_with_founder`),
    /// and `spend_cap_message` is the server's sentence for it.
    var spendCapLiftsWithFounder: Bool
    var spendCapMessage: String?
    var shareV1Enabled: Bool
    var shareV1Available: Bool
    var publicSharingEnabled: Bool
    var externalContentAvailable: Bool
    var externalContentEnabled: Bool
    /// The clipper's Chrome Web Store page (`clipper_web_store_url`); "" while it is not in the store.
    var clipperWebStoreUrl: String
    /// Deleting the account (#269); nil when the server has no account deletion.
    var accountDeletion: AccountDeletionInfo?
    /// "Delete all my content" (#268), which an account deletion replaces.
    var dataDeletion: DataDeletionStatus?
    /// Inside Glean's rollout gate (#435): the web's Account shows the switch.
    var gleanAvailable: Bool
    /// The gate and the user's own switch: every Glean card, button and menu
    /// entry shows only when this is true (#475).
    var gleanEnabled: Bool
    /// Circles: every Circles screen and the Circles choice in the pickers
    /// show only when this is true. Absent (an older server): off.
    var circlesEnabled: Bool
    /// Glean's sources (NEWS_GLEAN_V1, experimental): sent only inside the
    /// experiment; nil means the one source is People, as before. The enabled
    /// sources in order, the one the Glean button gleans, and Account's switches.
    var gleanSources: [GleanSourceRow]?
    var gleanSource: String?
    var gleanSourceChoices: [GleanSourceChoice]?
    /// A load of the material Loore prepared for the person's X account
    /// (#698), or the fetch of their tweets from the Community Archive
    /// (A.202), after their Yes; nil when none.
    var startingPoint: StartingPoint?
    /// Whether to ask "Your public tweets are in the Community Archive", and
    /// with which words (A.202): nil, "checking" for a few seconds, or "ask".
    var prefillOffer: PrefillOffer?
    /// A Yes that brought nothing in, and why: "own_writing", "nothing_found".
    var prefillRefused: String?
    /// Home tells an account with no entries at all, once, that it is new and
    /// empty and where to import what the person already wrote (A.202).
    var emptyAccountNotice: Bool
    /// The person has written something in Loore (imports do not count); nil
    /// from a server without it. Home asks an uninvited person their first
    /// question while it is false (`firstQuestionWaits`).
    var hasOwnEntries: Bool?
    /// Home tells an account Loore prepared ahead of its owner, whose owner got
    /// no letter, once, that Loore started it from their public tweets (Peter,
    /// 2026-12-15): nil, or what Loore drafted from them, which picks the words.
    var preparedAccountNotice: PreparedNotice?
    /// Payments (#438): true only while the server has the Beta's rules on
    /// (payments on, or the Beta before the payment provider is live: the
    /// server keeps the key's name); `subscription` is sent with it. Settings
    /// shows the state; the app sells nothing.
    var paymentsEnabled: Bool
    /// A payment can be taken now (`payments_open`). False before the payment
    /// provider is live: Account and the notice say that subscriptions are not
    /// open yet. A server without the key: as `paymentsEnabled`.
    var paymentsOpen: Bool
    var subscription: SubscriptionState?
    /// Payments on (#697): the admin blocked this account. Nobody else waits for
    /// approval then, so it gets `AccountNotActiveView`, not the waitlist.
    var accountBlocked: Bool
    /// First letters (#849): the free period the person starts in a dialog;
    /// nil when it does not apply (or from a server without it).
    var freePeriod: FreePeriodState?
    /// The Beta's wording (`beta_wording`, the server's BETA_WORDING): the
    /// Welcome screen says Beta instead of alpha. False from a server without it.
    var betaWording: Bool

    enum CodingKeys: String, CodingKey {
        case id, username, email, plan, timezone
        case acceptedTermsAt = "accepted_terms_at"
        case termsUpToDate = "terms_up_to_date"
        case approved
        case isAdmin = "is_admin"
        case voiceModeEnabled = "voice_mode_enabled"
        case liveCall = "live_call"
        case craftMode = "craft_mode"
        case preferredModel = "preferred_model"
        case profileGenerationTaskId = "profile_generation_task_id"
        case profileBatchPending = "profile_batch_pending"
        case profileMergePending = "profile_merge_pending"
        case defaultPrivacyLevel = "default_privacy_level"
        case defaultAIUsage = "default_ai_usage"
        case searchKeptToProvider = "search_kept_to_provider"
        case profileBothProviders = "profile_both_providers"
        case profileProvider = "profile_provider"
        case twitterLogin = "twitter_login"
        case twitterHandle = "twitter_handle"
        case ownTweetsHandle = "own_tweets_handle"
        case pendingEmail = "pending_email"
        case pendingEmailExpired = "pending_email_expired"
        case prefillConsent = "prefill_consent"
        case prefilledHandle = "prefilled_handle"
        case spendBlocked = "spend_blocked"
        case spendCapLiftsWithPayment = "spend_cap_lifts_with_payment"
        case spendCapLiftsOn = "spend_cap_lifts_on"
        case spendCapLiftsWithFounder = "spend_cap_lifts_with_founder"
        case spendCapMessage = "spend_cap_message"
        case shareV1Enabled = "share_v1_enabled"
        case shareV1Available = "share_v1_available"
        case publicSharingEnabled = "public_sharing_enabled"
        case externalContentAvailable = "external_content_available"
        case externalContentEnabled = "external_content_enabled"
        case clipperWebStoreUrl = "clipper_web_store_url"
        case accountDeletion = "account_deletion"
        case dataDeletion = "data_deletion"
        case gleanAvailable = "glean_available"
        case gleanEnabled = "glean_enabled"
        case circlesEnabled = "circles_enabled"
        case gleanSources = "glean_sources"
        case gleanSource = "glean_source"
        case gleanSourceChoices = "glean_source_choices"
        case startingPoint = "starting_point"
        case prefillOffer = "prefill_offer"
        case prefillRefused = "prefill_refused"
        case emptyAccountNotice = "empty_account_notice"
        case hasOwnEntries = "has_own_entries"
        case preparedAccountNotice = "prepared_account_notice"
        case paymentsEnabled = "payments_enabled"
        case paymentsOpen = "payments_open"
        case subscription
        case accountBlocked = "account_blocked"
        case freePeriod = "free_period"
        case betaWording = "beta_wording"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        username = c.tolerant(.username, default: "")
        acceptedTermsAt = c.tolerant(.acceptedTermsAt)
        termsUpToDate = c.tolerant(.termsUpToDate, default: false)
        approved = c.tolerant(.approved, default: false)
        email = c.tolerant(.email)
        isAdmin = c.tolerant(.isAdmin, default: false)
        plan = c.tolerant(.plan, default: .free)
        voiceModeEnabled = c.tolerant(.voiceModeEnabled, default: false)
        liveCall = c.tolerant(.liveCall, default: false)
        craftMode = c.tolerant(.craftMode)
        preferredModel = c.tolerant(.preferredModel)
        profileGenerationTaskId = c.tolerant(.profileGenerationTaskId)
        profileBatchPending = c.tolerant(.profileBatchPending, default: false)
        profileMergePending = c.tolerant(.profileMergePending, default: false)
        defaultPrivacyLevel = c.tolerant(.defaultPrivacyLevel, default: .private)
        defaultAIUsage = c.tolerant(.defaultAIUsage, default: .chat)
        searchKeptToProvider = c.tolerant(.searchKeptToProvider)
        profileBothProviders = c.tolerant(.profileBothProviders)
        profileProvider = c.tolerant(.profileProvider)
        twitterLogin = c.tolerant(.twitterLogin, default: false)
        twitterHandle = c.tolerant(.twitterHandle)
        ownTweetsHandle = c.tolerant(.ownTweetsHandle)
        pendingEmail = c.tolerant(.pendingEmail)
        pendingEmailExpired = c.tolerant(.pendingEmailExpired, default: false)
        prefillConsent = c.tolerant(.prefillConsent)
        prefilledHandle = c.tolerant(.prefilledHandle)
        timezone = c.tolerant(.timezone, default: "UTC")
        spendBlocked = c.tolerant(.spendBlocked, default: false)
        spendCapLiftsWithPayment = c.tolerant(.spendCapLiftsWithPayment, default: false)
        spendCapLiftsOn = c.tolerant(.spendCapLiftsOn)
        spendCapLiftsWithFounder = c.tolerant(.spendCapLiftsWithFounder, default: false)
        spendCapMessage = c.tolerant(.spendCapMessage)
        shareV1Enabled = c.tolerant(.shareV1Enabled, default: false)
        shareV1Available = c.tolerant(.shareV1Available, default: false)
        publicSharingEnabled = c.tolerant(.publicSharingEnabled, default: false)
        externalContentAvailable = c.tolerant(.externalContentAvailable, default: false)
        externalContentEnabled = c.tolerant(.externalContentEnabled, default: false)
        clipperWebStoreUrl = c.tolerant(.clipperWebStoreUrl, default: "")
        accountDeletion = c.tolerant(.accountDeletion)
        dataDeletion = c.tolerant(.dataDeletion)
        gleanAvailable = c.tolerant(.gleanAvailable, default: false)
        gleanEnabled = c.tolerant(.gleanEnabled, default: false)
        circlesEnabled = c.tolerant(.circlesEnabled, default: false)
        gleanSources = c.tolerant(.gleanSources)
        gleanSource = c.tolerant(.gleanSource)
        gleanSourceChoices = c.tolerant(.gleanSourceChoices)
        startingPoint = c.tolerant(.startingPoint)
        prefillOffer = c.tolerant(.prefillOffer)
        prefillRefused = c.tolerant(.prefillRefused)
        emptyAccountNotice = c.tolerant(.emptyAccountNotice, default: false)
        hasOwnEntries = c.tolerant(.hasOwnEntries)
        preparedAccountNotice = c.tolerant(.preparedAccountNotice)
        paymentsEnabled = c.tolerant(.paymentsEnabled, default: false)
        paymentsOpen = c.tolerant(.paymentsOpen, default: paymentsEnabled)
        subscription = c.tolerant(.subscription)
        accountBlocked = c.tolerant(.accountBlocked, default: false)
        freePeriod = c.tolerant(.freePeriod)
        betaWording = c.tolerant(.betaWording, default: false)
    }

    /// Payments on and no AI replies on this account (#438): Voice refuses a
    /// recording before it starts, as it does for the spend cap.
    var aiRepliesPaused: Bool { paymentsEnabled && subscription?.aiReplies == false }

    /// Payments on and the account never had a subscription (or its first
    /// payment failed): it is not let in, and gets `NoSubscriptionView` only.
    var notLetIn: Bool { approved && paymentsEnabled && subscription?.state == "none" }

    /// First letters (#849): offered a free period and not started it. The
    /// server opens only the letter and the first reflection (both on the
    /// web) until the person starts it; the app shows `FreePeriodView`.
    var freePeriodNotStarted: Bool { freePeriod?.notStarted == true }

    /// Payments on, a payment failed on an account that paid before: it keeps
    /// its writing, and the app says so on load (no way to pay here).
    var paymentFailed: Bool {
        paymentsEnabled && subscription?.status == "past_due" && subscription?.state == "lapsed"
    }

    /// Applies an email-state answer from any `/api/dashboard/email*` call
    /// (web `utils/emailState.js`).
    mutating func apply(_ state: EmailState) {
        email = state.email
        pendingEmail = state.pendingEmail
        pendingEmailExpired = state.pendingEmailExpired
    }
}

/// The ~10 user fields that decide what a user sees (design doc §3
/// "Capabilities"; map A §4.3). Views read these, never the raw user.
struct UserCapabilities: Equatable, Sendable {
    var approved = false
    var termsUpToDate = false
    var isAdmin = false
    var plan: Plan = .free
    /// Server-computed: admin or plan alpha/pro. Gates TTS generation and the voice UI.
    var voiceModeEnabled = false
    /// A live call instead of recording turns (`docs/LIVE-CALL.md`).
    var liveCall = false
    var craftMode = false
    /// Share, Commons, "My public page", public-reply UI (env flag AND user opt-in).
    var shareEnabled = false
    /// Env flag only: whether Account shows the public-sharing opt-in.
    var shareAvailable = false
    var externalContentEnabled = false
    var externalContentAvailable = false
    var twitterLogin = false
    var spendBlocked = false
    /// Glean (#475): the Reflect / Glean home cards, the Glean buttons and
    /// "Glean for this reflection". Off: today's app. With Glean's sources
    /// (NEWS_GLEAN_V1) the user gleans while one is enabled; without them this
    /// is `glean_enabled`, as before (web `gleanSourcesOf(user).length > 0`).
    var gleanEnabled = false
    /// Circles: sharing with chosen people, "Your circles", "Shared with you".
    var circlesEnabled = false
    /// The sources the Glean menus offer (People alone outside the experiment).
    var gleanSources: [GleanSourceRow] = []
    /// The source the Glean button gleans; nil without Glean.
    var gleanSource: String?

    /// More than one source: the home card's row of sources and the thread's
    /// list next to Glean. With one, Glean looks as it always did.
    var choosesGleanSource: Bool { gleanSources.count > 1 }

    init() {}

    /// `craftModeFallback` is the per-device mirror the web keeps in
    /// `localStorage.loore_craft_mode`, used only when the user object lacks the field.
    init(user: CurrentUser, craftModeFallback: Bool = false) {
        approved = user.approved
        termsUpToDate = user.termsUpToDate
        isAdmin = user.isAdmin
        plan = user.plan
        voiceModeEnabled = user.voiceModeEnabled
        liveCall = user.voiceModeEnabled && user.liveCall
        craftMode = user.craftMode ?? craftModeFallback
        shareEnabled = user.shareV1Enabled
        shareAvailable = user.shareV1Available
        externalContentEnabled = user.externalContentEnabled
        externalContentAvailable = user.externalContentAvailable
        twitterLogin = user.twitterLogin
        spendBlocked = user.spendBlocked
        circlesEnabled = user.circlesEnabled
        gleanSources = GleanSources.sources(sent: user.gleanSources, gleanEnabled: user.gleanEnabled)
        gleanEnabled = !gleanSources.isEmpty
        gleanSource = GleanSources.chosen(user.gleanSource, among: gleanSources)
    }

    /// Commons tab and Share card (map A §2.1: approved and `share_v1_enabled`).
    var showsCommons: Bool { approved && shareEnabled }
}

/// `GET /api/dashboard/` envelope: the signed-in user and the newest profile version
/// (absent when the call sends `profile=0`, as `AppState.loadUser` does). The server
/// sends no thread cards here (#481); the Log lists the threads.
struct DashboardResponse: Decodable, Sendable {
    var user: CurrentUser
    var latestProfile: LatestProfile?

    enum CodingKeys: String, CodingKey {
        case user
        case latestProfile = "latest_profile"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        user = try c.decode(CurrentUser.self, forKey: .user)
        latestProfile = c.tolerant(.latestProfile)
    }
}

/// `latest_profile` on the dashboard (the newest profile version).
struct LatestProfile: Decodable, Identifiable, Sendable {
    var id: Int
    var content: String
    var generatedBy: String?
    var tokensUsed: Int?
    var createdAt: Date?
    var sourceTokensUsed: Int?
    var sourceOriginStats: JSONValue?
    var sourceDataCutoff: Date?
    var generationType: String?
    var hasTTS: Bool
    /// The version's AI usage when the server sends it (nil otherwise): a
    /// version that is not AI-readable gets no new speech.
    var aiUsage: AIUsage?
    /// An edit of the person's is not in this text yet and waits to be merged
    /// into it (#619); an older server doesn't say.
    var editsWaiting: Bool

    enum CodingKeys: String, CodingKey {
        case id, content
        case aiUsage = "ai_usage"
        case editsWaiting = "edits_waiting"
        case generatedBy = "generated_by"
        case tokensUsed = "tokens_used"
        case createdAt = "created_at"
        case sourceTokensUsed = "source_tokens_used"
        case sourceOriginStats = "source_origin_stats"
        case sourceDataCutoff = "source_data_cutoff"
        case generationType = "generation_type"
        case hasTTS = "has_tts"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        content = c.tolerant(.content, default: "")
        generatedBy = c.tolerant(.generatedBy)
        tokensUsed = c.tolerant(.tokensUsed)
        createdAt = c.tolerant(.createdAt)
        sourceTokensUsed = c.tolerant(.sourceTokensUsed)
        sourceOriginStats = c.tolerant(.sourceOriginStats)
        sourceDataCutoff = c.tolerant(.sourceDataCutoff)
        generationType = c.tolerant(.generationType)
        hasTTS = c.tolerant(.hasTTS, default: false)
        aiUsage = c.tolerant(.aiUsage)
        editsWaiting = c.tolerant(.editsWaiting, default: false)
    }
}

/// `PUT /api/dashboard/user` answer.
struct UpdateUserResponse: Decodable, Sendable {
    var message: String?
    var user: CurrentUser
}

/// Every `/api/dashboard/email*` endpoint answers with this state (#260).
struct EmailState: Decodable, Equatable, Sendable {
    var message: String?
    var email: String?
    var pendingEmail: String?
    var pendingEmailExpired: Bool

    enum CodingKeys: String, CodingKey {
        case message, email
        case pendingEmail = "pending_email"
        case pendingEmailExpired = "pending_email_expired"
    }

    init(message: String? = nil, email: String?, pendingEmail: String?, pendingEmailExpired: Bool) {
        self.message = message
        self.email = email
        self.pendingEmail = pendingEmail
        self.pendingEmailExpired = pendingEmailExpired
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        message = c.tolerant(.message)
        email = c.tolerant(.email)
        pendingEmail = c.tolerant(.pendingEmail)
        pendingEmailExpired = c.tolerant(.pendingEmailExpired, default: false)
    }
}

/// `DELETE /api/dashboard/x` answer (#494): whether X confirmed that Loore
/// has no access left, and what became of the X bookmarks connection
/// (nil: the account had none). Servers before #494 send neither.
struct DisconnectXAnswer: Decodable, Equatable, Sendable {
    enum BookmarkSync: String, Decodable, Sendable {
        /// Its tokens were revoked at X and the connection deleted.
        case ended
        /// It stays, so X still lists Loore.
        case kept
    }

    var xAccessRemoved: Bool
    var bookmarkSync: BookmarkSync?

    enum CodingKeys: String, CodingKey {
        case xAccessRemoved = "x_access_removed"
        case bookmarkSync = "bookmark_sync"
    }

    init(xAccessRemoved: Bool = false, bookmarkSync: BookmarkSync? = nil) {
        self.xAccessRemoved = xAccessRemoved
        self.bookmarkSync = bookmarkSync
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        xAccessRemoved = c.tolerant(.xAccessRemoved, default: false)
        bookmarkSync = c.tolerant(.bookmarkSync)
    }
}

/// `POST /api/terms/accept` answer.
struct TermsAcceptResponse: Decodable, Sendable {
    var message: String?
    var acceptedTermsAt: Date?
    var acceptedTermsVersion: String?

    enum CodingKeys: String, CodingKey {
        case message
        case acceptedTermsAt = "accepted_terms_at"
        case acceptedTermsVersion = "accepted_terms_version"
    }
}

/// `PATCH /api/dashboard/timezone` answer.
struct TimezoneResponse: Decodable, Sendable {
    var timezone: String
}

/// Generic `{ "message": … }` answer.
struct MessageResponse: Decodable, Sendable {
    var message: String?
}


/// `starting_point` in the user and `GET /api/dashboard/starting-point` (#698,
/// A.202): the state of the load of the material Loore prepared for the
/// person's X account (their public tweets and the profile drafted from them;
/// kind "bundle"), or of the fetch of their tweets alone from the Community
/// Archive (kind "tweets").
struct StartingPoint: Equatable, Sendable {
    /// "checking" (is there material?), "preparing" (loading it), "ready",
    /// "failed"; any other value reads as nothing to show.
    var status: String
    var done: Int?
    var total: Int?
    /// "bundle", "tweets", or nil (still looking).
    var kind: String? = nil
    /// The person has waited the server's limit: they go on, and it continues.
    var waitedOut: Bool = false
    /// The tweets are in and the profile is being drafted from them.
    var profileLater: Bool = false

    var isUnderWay: Bool { status == "checking" || status == "preparing" }
    /// Under way and still to be waited for.
    var keepsWaiting: Bool { isUnderWay && !waitedOut }
}

extension StartingPoint: Decodable {
    enum CodingKeys: String, CodingKey {
        case status, done, total, kind
        case waitedOut = "waited_out"
        case profileLater = "profile_later"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = try c.decode(String.self, forKey: .status)
        done = c.flexibleInt(.done)
        total = c.flexibleInt(.total)
        kind = c.tolerant(.kind)
        waitedOut = c.tolerant(.waitedOut, default: false)
        profileLater = c.tolerant(.profileLater, default: false)
    }
}

/// `prepared_account_notice` (Peter, 2026-12-15): what Loore drafted from the
/// tweets of an account it prepared ahead of its owner.
struct PreparedNotice: Decodable, Equatable, Sendable {
    var profile: Bool = false
    var intentions: Bool = false

    enum CodingKeys: String, CodingKey { case profile, intentions }

    init(profile: Bool = false, intentions: Bool = false) {
        self.profile = profile
        self.intentions = intentions
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        profile = c.tolerant(.profile, default: false)
        intentions = c.tolerant(.intentions, default: false)
    }
}

/// `prefill_offer` in the user (A.202): asked only when Loore found the
/// person's tweets. `state` "checking" (still looking, a few seconds) or
/// "ask", with what a Yes brings in: kind "bundle" (with a profile, perhaps
/// intentions) or "tweets" (`hasProfile`: the account has a profile already,
/// which takes the tweets in when it is next updated).
struct PrefillOffer: Decodable, Equatable, Sendable {
    var state: String
    var kind: String? = nil
    var profile: Bool = false
    var intentions: Bool = false
    var hasProfile: Bool = false

    var asks: Bool { state == "ask" }
    var checking: Bool { state == "checking" }

    enum CodingKeys: String, CodingKey {
        case state, kind, profile, intentions
        case hasProfile = "has_profile"
    }

    init(state: String, kind: String? = nil, profile: Bool = false, intentions: Bool = false,
         hasProfile: Bool = false) {
        self.state = state
        self.kind = kind
        self.profile = profile
        self.intentions = intentions
        self.hasProfile = hasProfile
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = try c.decode(String.self, forKey: .state)
        kind = c.tolerant(.kind)
        profile = c.tolerant(.profile, default: false)
        intentions = c.tolerant(.intentions, default: false)
        hasProfile = c.tolerant(.hasProfile, default: false)
    }
}

/// `GET /api/dashboard/starting-point` (#698).
struct StartingPointResponse: Decodable, Sendable {
    var startingPoint: StartingPoint?
    var approved: Bool
    /// A Yes that brought nothing in (A.202): "own_writing", "nothing_found".
    var prefillRefused: String?

    enum CodingKeys: String, CodingKey {
        case startingPoint = "starting_point"
        case approved
        case prefillRefused = "prefill_refused"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        startingPoint = c.tolerant(.startingPoint)
        approved = c.tolerant(.approved, default: false)
        prefillRefused = c.tolerant(.prefillRefused)
    }
}
