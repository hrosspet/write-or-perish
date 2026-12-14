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
    /** A capped account's day the limit opens again (`spend_cap_lifts_on`, "YYYY-MM-DD", UTC); null when not capped. */
    override val spendCapLiftsOn: Instant? = null,
    /** First letters: the cap is the free period's (`spend_cap_lifts_with_founder`), with the server's sentence. */
    override val spendCapLiftsWithFounder: Boolean = false,
    override val spendCapMessage: String? = null,
    val shareV1Enabled: Boolean = false,
    val shareV1Available: Boolean = false,
    val publicSharingEnabled: Boolean = false,
    val externalContentAvailable: Boolean = false,
    val externalContentEnabled: Boolean = false,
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
    val startingPoint: StartingPoint? = null,
    val paymentsEnabled: Boolean = false,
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

    companion object {
        fun from(o: JsonObject): CurrentUser = CurrentUser(
            id = o.requireInt("id"),
            username = o.string("username", ""),
            acceptedTermsAt = o.instant("accepted_terms_at"),
            termsUpToDate = o.bool("terms_up_to_date", false),
            approved = o.bool("approved", false),
            email = o.string("email"),
            isAdmin = o.bool("is_admin", false),
            plan = o.string("plan")?.let(::Plan) ?: Plan.FREE,
            voiceModeEnabled = o.bool("voice_mode_enabled", false),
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
            accountDeletion = o.obj("account_deletion"),
            dataDeletion = o.obj("data_deletion"),
            profileBothProviders = o.bool("profile_both_providers"),
            profileProvider = o.string("profile_provider"),
            gleanAvailable = o.bool("glean_available", false),
            gleanEnabled = o.bool("glean_enabled", false),
            gleanSources = o.array("glean_sources")?.let { _ -> o.objects("glean_sources").map(GleanSourceRow::from) },
            gleanSource = o.string("glean_source"),
            startingPoint = o.obj("starting_point")?.let(StartingPoint::from),
            paymentsEnabled = o.bool("payments_enabled", false),
            subscription = o.obj("subscription")?.let(SubscriptionState::from),
            accountBlocked = o.bool("account_blocked", false),
            freePeriod = o.obj("free_period")?.let(FreePeriodState::from),
            betaWording = o.bool("beta_wording", false),
        )
    }
}

/**
 * A payload that says when its spend cap opens again and whether it is the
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

/** `starting_point` (#698): the load of the material Loore prepared for the person's X account. */
data class StartingPoint(val status: String, val done: Int? = null, val total: Int? = null) {
    val isUnderWay: Boolean get() = status == "checking" || status == "preparing"

    companion object {
        fun from(o: JsonObject): StartingPoint? {
            val status = o.string("status") ?: return null
            return StartingPoint(status, o.int("done"), o.int("total"))
        }
    }
}

/** Generic `{ "message": … }` answer. */
data class MessageResponse(val message: String?) {
    companion object {
        fun from(o: JsonObject) = MessageResponse(o.string("message"))
    }
}
