package org.loore.core.model

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.LooreJson
import org.loore.core.json.array
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.objects
import org.loore.core.json.requireInt
import org.loore.core.json.string
import org.loore.core.text.SpendCap
import java.time.Instant

/**
 * The signed-in user: `user` in `GET /api/dashboard/` and
 * `PUT /api/dashboard/user` (port of `User.swift`). Every field is read
 * tolerantly; absent booleans default to the safe side (not approved, terms
 * not current, no flags).
 */
data class CurrentUser(
    val id: Int,
    val username: String = "",
    val acceptedTermsAt: Instant? = null,
    val termsUpToDate: Boolean = false,
    val approved: Boolean = false,
    val email: String? = null,
    val isAdmin: Boolean = false,
    val plan: Plan = Plan.FREE,
    val voiceModeEnabled: Boolean = false,
    val liveCall: Boolean = false,
    /** Circles is on for this account (`docs/CIRCLES.md`). No key while it is off for everybody. */
    val circlesEnabled: Boolean = false,
    val craftMode: Boolean? = null,
    val preferredModel: String? = null,
    val profileGenerationTaskId: String? = null,
    val profileBatchPending: Boolean = false,
    val profileMergePending: Boolean = false,
    val defaultPrivacyLevel: PrivacyLevel = PrivacyLevel.PRIVATE,
    val defaultAIUsage: AIUsage = AIUsage.CHAT,
    val searchKeptToProvider: String? = null,
    val twitterLogin: Boolean = false,
    val twitterHandle: String? = null,
    /**
     * The X account Loore knows is the person's (an X sign-in, Connect X or the
     * X bookmarks connection; A.184): Import shows "Your tweets from the
     * Community Archive" for it, and the Community Archive card asks before
     * saving its tweets as references. Null: neither. Sent by the server from
     * `feat/own-tweets-from-community-archive` on.
     */
    val ownTweetsHandle: String? = null,
    val pendingEmail: String? = null,
    val pendingEmailExpired: Boolean = false,
    val prefillConsent: PrefillConsent? = null,
    val prefilledHandle: String? = null,
    val timezone: String = "UTC",
    val spendBlocked: Boolean = false,
    /** Payments on: the cap is the trial's or the free month's, which only the first payment lifts. */
    val spendCapLiftsWithPayment: Boolean = false,
    /** A capped account's day the limit resets (`spend_cap_lifts_on`, "YYYY-MM-DD", UTC); null when not capped. */
    override val spendCapLiftsOn: Instant? = null,
    /** First letters: the cap is the free period's (`spend_cap_lifts_with_founder`), with the server's sentence. */
    override val spendCapLiftsWithFounder: Boolean = false,
    override val spendCapMessage: String? = null,
    val shareV1Enabled: Boolean = false,
    val shareV1Available: Boolean = false,
    val publicSharingEnabled: Boolean = false,
    val externalContentAvailable: Boolean = false,
    val externalContentEnabled: Boolean = false,
    /** The clipper's Chrome Web Store page (`clipper_web_store_url`); "" while it is not in the store. */
    val clipperWebStoreUrl: String = "",
    /** Deleting the account (#269); kept as the server sent it until Account is built (M8). */
    val accountDeletion: JsonObject? = null,
    val dataDeletion: JsonObject? = null,
    /**
     * The answer to the both-providers question (#599): true (Anthropic and
     * OpenAI), false (the default model's provider only), null (never
     * answered: "we don't know", not "no"). Account's "Background tasks".
     */
    val profileBothProviders: Boolean? = null,
    /** The provider of the default model, "anthropic" or "openai": the one a no keeps the writing with. */
    val profileProvider: String? = null,
    val gleanAvailable: Boolean = false,
    val gleanEnabled: Boolean = false,
    val gleanSources: List<GleanSourceRow>? = null,
    val gleanSource: String? = null,
    /** Account's "What Glean reads" switches; null where the server sends none (no choice of sources). */
    val gleanSourceChoices: List<GleanSourceChoice>? = null,
    /**
     * A load of the material Loore prepared for the person's X account (#698),
     * or the fetch of their tweets from the Community Archive (A.202), after
     * their Yes; null when none.
     */
    val startingPoint: StartingPoint? = null,
    /**
     * Whether to ask "Your public tweets are in the Community Archive", and
     * with which words (A.202): null, "checking" for a few seconds, or "ask".
     */
    val prefillOffer: PrefillOffer? = null,
    /** A Yes that brought nothing in, and why: "own_writing", "nothing_found". */
    val prefillRefused: String? = null,
    /** Home tells an account with no entries at all, once, that it is new and empty and where to import (A.202). */
    val emptyAccountNotice: Boolean = false,
    /**
     * Whether the person has written anything themselves (Voice or Text). Home
     * asks a person without an invitation their first question until they
     * have; null from a server that does not say.
     */
    val hasOwnEntries: Boolean? = null,
    /**
     * Home tells an account Loore prepared ahead of its owner, whose owner got
     * no letter, once, that Loore started it from their public tweets (Peter,
     * 2026-12-15): null, or what Loore drafted from them, which picks the words.
     */
    val preparedAccountNotice: PreparedNotice? = null,
    /**
     * Payments (#438): true while the server has the Beta's rules on (payments
     * on, or the Beta before the payment provider is live: the server keeps
     * the key's name); `subscription` is sent with it.
     */
    val paymentsEnabled: Boolean = false,
    /**
     * A payment can be taken now (`payments_open`). False before the payment
     * provider is live: Account and the notice say that subscriptions are not
     * open yet. A server without the key: as [paymentsEnabled].
     */
    val paymentsOpen: Boolean = paymentsEnabled,
    val subscription: SubscriptionState? = null,
    /** Payments on (#697): the admin blocked this account; it gets Account not active, not the waitlist. */
    val accountBlocked: Boolean = false,
    /**
     * First letters (#849): the free period the person starts; null when it
     * does not apply (or from a server without it).
     */
    val freePeriod: FreePeriodState? = null,
    /**
     * The Beta's wording (`beta_wording`, the server's BETA_WORDING): the
     * Welcome screen says Beta instead of alpha. False from a server without it.
     */
    val betaWording: Boolean = false,
) : SpendCapCarrying {
    /** Payments on and no AI replies on this account (#438). */
    val aiRepliesPaused: Boolean get() = paymentsEnabled && subscription?.aiReplies == false

    /** Payments on and the account never had a subscription: not let in, No subscription only. */
    val notLetIn: Boolean get() = approved && paymentsEnabled && subscription?.state == "none"

    /** First letters (#849): the free period is offered and not started; the app shows the screen that starts it. */
    val freePeriodNotStarted: Boolean get() = freePeriod?.notStarted == true

    /** Payments on, a payment failed on an account that paid before. */
    val paymentFailed: Boolean
        get() = paymentsEnabled && subscription?.status == "past_due" && subscription.state == "lapsed"

    /**
     * Home's heading: the question of a person without an invitation until they
     * have written something, else the everyday one.
     */
    val homeQuestion: String
        get() = freePeriod?.questionHeading?.takeIf { hasOwnEntries == false } ?: EVERYDAY_QUESTION

    /**
     * Home's Voice and Text open the thread that asks a person without an
     * invitation their first question (the web's `firstQuestionWaits`): their
     * free period runs, they have written nothing yet, the account allows AI,
     * and the question waits, or its thread was made and left unanswered (the
     * server opens that one again).
     */
    val firstQuestionWaits: Boolean
        get() {
            val period = freePeriod ?: return false
            val question = period.question ?: return false
            return hasOwnEntries == false && !AccountAI.off(defaultAIUsage) && period.uninvited && period.state == "running" &&
                question.text.isNotEmpty() && (question.pending || question.nodeId != null)
        }

    /** Loore asks whether to fill the account from the person's public tweets, or brings them in after a Yes (A.202). */
    val asksOrFillsFromTweets: Boolean get() = startingPoint?.keepsWaiting == true || prefillOffer?.asks == true

    /**
     * Something comes between the start and Home (the web's `stepBeforeHome`):
     * Loore looks for the person's tweets, asks about them, or brings them in.
     * Not once they have written something: a later Yes on Account holds
     * nobody up.
     */
    val stepBeforeHome: Boolean
        get() = freePeriod?.questionPending == true && hasOwnEntries != true &&
            (asksOrFillsFromTweets || prefillOffer?.checking == true)

    companion object {
        /** Home's heading, and the line over Voice's record button. */
        const val EVERYDAY_QUESTION = "What's on your mind?"

        fun from(o: JsonObject): CurrentUser = o.bool("payments_enabled", false).let { paymentsEnabled -> CurrentUser(
            id = o.requireInt("id"),
            username = o.string("username", ""),
            acceptedTermsAt = o.instant("accepted_terms_at"),
            termsUpToDate = o.bool("terms_up_to_date", false),
            approved = o.bool("approved", false),
            email = o.string("email"),
            isAdmin = o.bool("is_admin", false),
            plan = o.string("plan")?.let(::Plan) ?: Plan.FREE,
            voiceModeEnabled = o.bool("voice_mode_enabled", false),
            liveCall = o.bool("live_call", false),
            circlesEnabled = o.bool("circles_enabled", false),
            craftMode = o.bool("craft_mode"),
            preferredModel = o.string("preferred_model"),
            profileGenerationTaskId = o.string("profile_generation_task_id"),
            profileBatchPending = o.bool("profile_batch_pending", false),
            profileMergePending = o.bool("profile_merge_pending", false),
            defaultPrivacyLevel = o.string("default_privacy_level")?.let(::PrivacyLevel) ?: PrivacyLevel.PRIVATE,
            defaultAIUsage = o.string("default_ai_usage")?.let(::AIUsage) ?: AIUsage.CHAT,
            searchKeptToProvider = o.string("search_kept_to_provider"),
            twitterLogin = o.bool("twitter_login", false),
            twitterHandle = o.string("twitter_handle"),
            ownTweetsHandle = o.string("own_tweets_handle")?.takeIf { it.isNotEmpty() },
            pendingEmail = o.string("pending_email"),
            pendingEmailExpired = o.bool("pending_email_expired", false),
            prefillConsent = o.string("prefill_consent")?.let(::PrefillConsent),
            prefilledHandle = o.string("prefilled_handle"),
            timezone = o.string("timezone", "UTC"),
            spendBlocked = o.bool("spend_blocked", false),
            spendCapLiftsWithPayment = o.bool("spend_cap_lifts_with_payment", false),
            spendCapLiftsOn = o.instant("spend_cap_lifts_on"),
            spendCapLiftsWithFounder = o.bool("spend_cap_lifts_with_founder", false),
            spendCapMessage = o.string("spend_cap_message"),
            shareV1Enabled = o.bool("share_v1_enabled", false),
            shareV1Available = o.bool("share_v1_available", false),
            publicSharingEnabled = o.bool("public_sharing_enabled", false),
            externalContentAvailable = o.bool("external_content_available", false),
            externalContentEnabled = o.bool("external_content_enabled", false),
            clipperWebStoreUrl = o.string("clipper_web_store_url") ?: "",
            accountDeletion = o.obj("account_deletion"),
            dataDeletion = o.obj("data_deletion"),
            profileBothProviders = o.bool("profile_both_providers"),
            profileProvider = o.string("profile_provider"),
            gleanAvailable = o.bool("glean_available", false),
            gleanEnabled = o.bool("glean_enabled", false),
            gleanSources = o.array("glean_sources")?.let { _ -> o.objects("glean_sources").map(GleanSourceRow::from) },
            gleanSource = o.string("glean_source"),
            gleanSourceChoices = o.array("glean_source_choices")?.let { _ ->
                o.objects("glean_source_choices").map(GleanSourceChoice::from)
            },
            startingPoint = o.obj("starting_point")?.let(StartingPoint::from),
            prefillOffer = o.obj("prefill_offer")?.let(PrefillOffer::from),
            prefillRefused = o.string("prefill_refused"),
            emptyAccountNotice = o.bool("empty_account_notice", false),
            hasOwnEntries = o.bool("has_own_entries"),
            preparedAccountNotice = o.obj("prepared_account_notice")?.let(PreparedNotice::from),
            paymentsEnabled = paymentsEnabled,
            paymentsOpen = o.bool("payments_open", paymentsEnabled),
            subscription = o.obj("subscription")?.let(SubscriptionState::from),
            accountBlocked = o.bool("account_blocked", false),
            freePeriod = o.obj("free_period")?.let(FreePeriodState::from),
            betaWording = o.bool("beta_wording", false),
        ) }
    }
}

/**
 * A payload that says when its spend cap resets and whether it is the
 * free period's: the user, and a saved entry's answer whose reply the cap
 * skipped (the iPhone's `FreePeriodCapCarrying`).
 */
interface SpendCapCarrying {
    val spendCapLiftsOn: Instant?
    val spendCapLiftsWithFounder: Boolean
    val spendCapMessage: String?

    /** Web `freePeriodMessageOf`: the server's sentence for a free period's cap, else null. */
    val freePeriodCapMessage: String?
        get() = SpendCap.freePeriodMessage(spendCapLiftsWithFounder, spendCapMessage)
}

/**
 * The fields that decide what a user sees (`UserCapabilities`); screens read
 * these, never the raw user.
 */
data class UserCapabilities(
    val approved: Boolean = false,
    val termsUpToDate: Boolean = false,
    val isAdmin: Boolean = false,
    val plan: Plan = Plan.FREE,
    val voiceModeEnabled: Boolean = false,
    /** A live call beside the recording turns (`docs/LIVE-CALL.md`). */
    val liveCall: Boolean = false,
    /** Entries shared with chosen people, read and answered here; choosing them needs the web or an iPhone. */
    val circlesEnabled: Boolean = false,
    val craftMode: Boolean = false,
    /** Share, Commons, "My public page" (env flag and user opt-in). */
    val shareEnabled: Boolean = false,
    val shareAvailable: Boolean = false,
    val externalContentEnabled: Boolean = false,
    val externalContentAvailable: Boolean = false,
    val twitterLogin: Boolean = false,
    val spendBlocked: Boolean = false,
    val gleanEnabled: Boolean = false,
    val gleanSources: List<GleanSourceRow> = emptyList(),
    val gleanSource: String? = null,
) {
    /** Commons tab and Share card: approved and `share_v1_enabled`. */
    val showsCommons: Boolean get() = approved && shareEnabled

    /** More than one Glean source. */
    val choosesGleanSource: Boolean get() = gleanSources.size > 1

    companion object {
        /** `craftModeFallback` is the per-device mirror, used only when the user lacks the field. */
        fun of(user: CurrentUser, craftModeFallback: Boolean = false): UserCapabilities {
            val sources = GleanSources.sources(user.gleanSources, user.gleanEnabled)
            return UserCapabilities(
                approved = user.approved,
                termsUpToDate = user.termsUpToDate,
                isAdmin = user.isAdmin,
                plan = user.plan,
                voiceModeEnabled = user.voiceModeEnabled,
                liveCall = user.voiceModeEnabled && user.liveCall,
                circlesEnabled = user.circlesEnabled,
                craftMode = user.craftMode ?: craftModeFallback,
                shareEnabled = user.shareV1Enabled,
                shareAvailable = user.shareV1Available,
                externalContentEnabled = user.externalContentEnabled,
                externalContentAvailable = user.externalContentAvailable,
                twitterLogin = user.twitterLogin,
                spendBlocked = user.spendBlocked,
                gleanEnabled = sources.isNotEmpty(),
                gleanSources = sources,
                gleanSource = GleanSources.chosen(user.gleanSource, sources),
            )
        }
    }
}

/** `GET /api/dashboard/` envelope (the profile is left out with `profile=0`). */
data class DashboardResponse(val user: CurrentUser) {
    companion object {
        fun from(o: JsonObject): DashboardResponse =
            DashboardResponse(CurrentUser.from(o.obj("user") ?: throw IllegalArgumentException("missing user")))

        fun parse(text: String): DashboardResponse = from(LooreJson.parseObject(text))
    }
}

/**
 * `starting_point` in the user and `GET /api/dashboard/starting-point` (#698,
 * A.202): the load of the material Loore prepared for the person's X account
 * (their public tweets and the profile drafted from them; kind "bundle"), or
 * the fetch of their tweets alone from the Community Archive (kind "tweets").
 */
data class StartingPoint(
    /** "checking" (is there material?), "preparing" (loading it), "ready", "failed"; any other value reads as nothing to show. */
    val status: String,
    val done: Int? = null,
    val total: Int? = null,
    /** "bundle", "tweets", or null (still looking). */
    val kind: String? = null,
    /** The person has waited the server's limit: they go on, and it continues. */
    val waitedOut: Boolean = false,
    /** The tweets are in and the profile is being drafted from them. */
    val profileLater: Boolean = false,
) {
    val isUnderWay: Boolean get() = status == "checking" || status == "preparing"

    /** Under way and still to be waited for. */
    val keepsWaiting: Boolean get() = isUnderWay && !waitedOut

    companion object {
        fun from(o: JsonObject): StartingPoint? {
            val status = o.string("status") ?: return null
            return StartingPoint(
                status, o.int("done"), o.int("total"), kind = o.string("kind"),
                waitedOut = o.bool("waited_out", false), profileLater = o.bool("profile_later", false),
            )
        }
    }
}

/** `prepared_account_notice` (Peter, 2026-12-15): what Loore drafted from the tweets of an account it prepared. */
data class PreparedNotice(
    val profile: Boolean = false,
    val intentions: Boolean = false,
) {
    companion object {
        fun from(o: JsonObject): PreparedNotice = PreparedNotice(o.bool("profile", false), o.bool("intentions", false))
    }
}

/**
 * `prefill_offer` in the user (A.202): asked only when Loore found the
 * person's tweets. `state` "checking" (still looking, a few seconds) or
 * "ask", with what a Yes brings in: kind "bundle" (with a profile, perhaps
 * intentions) or "tweets" ([hasProfile]: the account has a profile already,
 * which takes the tweets in when it is next updated).
 */
data class PrefillOffer(
    val state: String,
    val kind: String? = null,
    val profile: Boolean = false,
    val intentions: Boolean = false,
    val hasProfile: Boolean = false,
) {
    val asks: Boolean get() = state == "ask"
    val checking: Boolean get() = state == "checking"

    companion object {
        fun from(o: JsonObject): PrefillOffer? {
            val state = o.string("state") ?: return null
            return PrefillOffer(
                state, o.string("kind"), o.bool("profile", false), o.bool("intentions", false),
                o.bool("has_profile", false),
            )
        }
    }
}

/** Generic `{ "message": … }` answer. */
data class MessageResponse(val message: String?) {
    companion object {
        fun from(o: JsonObject) = MessageResponse(o.string("message"))
    }
}
