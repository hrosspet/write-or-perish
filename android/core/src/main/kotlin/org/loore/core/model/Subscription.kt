package org.loore.core.model

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.string
import org.loore.core.text.LooreDateFormat
import java.time.Instant
import java.time.ZoneId
import java.time.ZoneOffset

/**
 * `subscription` on the signed-in user (#438), sent only while payments are
 * on. The app shows it and nothing else: no way to buy, no link, no mention
 * of where to buy (port of `Subscription.swift`).
 */
data class SubscriptionState(
    /** "standard", "supporter", "discounted"; null without a subscription. */
    val level: String? = null,
    /** "none", "trialing", "active", "past_due", "ended". */
    val status: String = "none",
    /** "set_by_hand", "active", "lapsed", "none"; null from an older server. */
    val state: String? = null,
    val currentPeriodEnd: Instant? = null,
    val trialEnd: Instant? = null,
    val cancelAtPeriodEnd: Boolean = false,
    val planSetByHand: Boolean = false,
    val aiReplies: Boolean = true,
    val alphaTester: Boolean = false,
    val freeMonthUpcoming: Boolean = false,
    val freeMonthActive: Boolean = false,
    val freeMonthStart: Instant? = null,
    val freeMonthUntil: Instant? = null,
    /** The free month ended before the payment provider is live (A.225): kept open until subscriptions open. */
    val freeMonthKeptOpen: Boolean = false,
    /** An alpha account on the Beta's waiting list (A.225): the row is the server's [waitingListMessage]. */
    val waitingList: Boolean = false,
    val waitingListMessage: String? = null,
) {
    val levelName: String?
        get() = when (level) {
            "standard" -> "Standard"
            "supporter" -> "Supporter"
            "discounted" -> "Reduced"
            else -> null
        }

    /**
     * The Settings row: level, state and date, with nothing about buying.
     * [freePeriod] is the user's (#849): its days, before, during and after
     * them, in the web's Account sentences without a price (the iPhone's).
     * [paymentsOpen] false (the server's `payments_open`: the Beta before the
     * payment provider is live): the free days' rows say that subscriptions
     * are not open yet, as the web's Account does.
     */
    fun statusText(
        plan: String,
        freePeriod: FreePeriodState? = null,
        zone: ZoneId = ZoneId.systemDefault(),
        paymentsOpen: Boolean = true,
    ): String {
        val live = status in setOf("trialing", "active", "past_due")
        // On the Beta's waiting list (A.225): the server's sentence.
        if (waitingList && !live && !waitingListMessage.isNullOrEmpty()) return waitingListMessage
        // An alpha tester's month ended before subscriptions open: kept open.
        if (alphaTester && freeMonthKeptOpen && !live) return FREE_MONTH_KEPT_OPEN_TEXT
        if (!paymentsOpen && !live) {
            if (freePeriod != null && freePeriod.state == "running" && planSetByHand) {
                return FreePeriodText.accountRunningNotOpen(freePeriod.endsAt, zone)
            }
            if (freePeriod != null && freePeriod.state == "ended" && freePeriod.keptOpen) return FreePeriodText.SUBSCRIPTIONS_NOT_OPEN
            if (state == "none" && freePeriod?.notStarted != true) return FreePeriodText.SUBSCRIPTIONS_NOT_OPEN
        }
        if (alphaTester && freeMonthUpcoming && !live) {
            val from = freeMonthStart?.let(::day) ?: "—"
            return "Free month from $from to ${freeMonthUntil?.let(::day) ?: "—"}."
        }
        // First letters (#849): the free days let the account in as a plan set by hand while
        // they run (the Beta walk of 2026-12-12 read "Included with your plan (Free).").
        if (freePeriod != null && !live) {
            when {
                freePeriod.state == "running" && planSetByHand -> return FreePeriodText.accountRunning(freePeriod.endsAt, zone)
                freePeriod.state == "not_started" -> return FreePeriodText.accountNotStarted(freePeriod.days)
                freePeriod.state == "ended" && state == "none" ->
                    return FreePeriodText.accountEnded(freePeriod.days, freePeriod.endsAt, zone)
            }
        }
        if (planSetByHand && !live) {
            return "Included with your plan (${capitalized(plan)})."
        }
        if (alphaTester && !live) {
            if (freeMonthActive) return "Free month until ${freeMonthUntil?.let(::day) ?: "—"}."
            return "Free month ended. Your writing, reading and export stay; AI replies, Voice mode and profile updates are paused."
        }
        val name = levelName ?: "Subscription"
        val end = currentPeriodEnd?.let(::day)
        val trial = (trialEnd ?: currentPeriodEnd)?.let(::day)
        return when (status) {
            "trialing" -> when {
                alphaTester && cancelAtPeriodEnd -> "$name, cancelled. Free month until ${trial ?: "—"}."
                alphaTester -> "$name. Free month until ${trial ?: "—"}."
                cancelAtPeriodEnd -> "$name trial, cancelled. It ends on ${trial ?: "—"}."
                else -> "$name trial until ${trial ?: "—"}."
            }
            "active" ->
                if (cancelAtPeriodEnd) "$name, cancelled. It ends on ${end ?: "—"}." else "$name. Renews on ${end ?: "—"}."
            "past_due" ->
                "$name. The last payment didn't go through, so AI replies, Voice mode and profile updates are paused."
            "ended" -> "Ended. Your writing, reading and export stay; AI replies, Voice mode and profile updates are paused."
            else -> "No subscription."
        }
    }

    companion object {
        /** The web's `FREE_MONTH_KEPT_OPEN_TEXT` (utils/subscription.js). */
        const val FREE_MONTH_KEPT_OPEN_TEXT = "Your free month as an alpha tester has ended. Subscriptions are not " +
            "open yet, so Loore stays open for you until they are."

        /** "November 5, 2026" in UTC: month first, the web's `formatDay` in an en-US browser. */
        fun day(instant: Instant): String = LooreDateFormat.longDay(instant, ZoneOffset.UTC)

        /** Swift's `String.capitalized`: each word's first letter upper case, the rest lower. */
        private fun capitalized(s: String): String =
            s.split(" ").joinToString(" ") { w -> w.lowercase().replaceFirstChar { it.uppercaseChar() } }

        fun from(o: JsonObject) = SubscriptionState(
            level = o.string("level"),
            status = o.string("status", "none"),
            state = o.string("state"),
            currentPeriodEnd = o.instant("current_period_end"),
            trialEnd = o.instant("trial_end"),
            cancelAtPeriodEnd = o.bool("cancel_at_period_end", false),
            planSetByHand = o.bool("plan_set_by_hand", false),
            aiReplies = o.bool("ai_replies", true),
            alphaTester = o.bool("alpha_tester", false),
            freeMonthUpcoming = o.bool("free_month_upcoming", false),
            freeMonthActive = o.bool("free_month_active", false),
            freeMonthStart = o.instant("free_month_start"),
            freeMonthUntil = o.instant("free_month_until"),
            freeMonthKeptOpen = o.bool("free_month_kept_open", false),
            waitingList = o.bool("waiting_list", false),
            waitingListMessage = o.string("waiting_list_message"),
        )
    }
}
