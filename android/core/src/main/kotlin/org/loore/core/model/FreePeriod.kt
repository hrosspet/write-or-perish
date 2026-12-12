package org.loore.core.model

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.bool
import org.loore.core.json.flexibleInt
import org.loore.core.json.instant
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.nav.AppRoute
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * `free_period` on the signed-in user (#849, first letters; port of
 * `FreePeriodState`): the free period that starts when the person starts it.
 * Null for everyone it does not apply to. The `price` the server also sends
 * is never read: the app names no price.
 *
 * The dialog that starts the period and its screen before the start (the
 * iPhone's `FreePeriodView`) are not built on Android yet; what is read here
 * serves the Account row, the notice before the end and the screen after it.
 */
data class FreePeriodState(
    /** "not_started", "running", "ended". */
    val state: String = "",
    /** The period's length in days (the cohort's; 14 by default). */
    val days: Int = 14,
    val startedAt: Instant? = null,
    val endsAt: Instant? = null,
    /** Running, with a few days left (the server's ENDING_NOTICE_DAYS, 3): the notice that the free days end. */
    val endingSoon: Boolean = false,
    /** Before the start: the person's own letter (`paths.letter`, `/invitation/<code>`); null otherwise. */
    val letterPath: String? = null,
) {
    val notStarted: Boolean get() = state == "not_started"

    companion object {
        fun from(o: JsonObject) = FreePeriodState(
            state = o.string("state", ""),
            days = o.flexibleInt("days") ?: 14,
            startedAt = o.instant("started_at"),
            endsAt = o.instant("ends_at"),
            endingSoon = o.bool("ending_soon", false),
            letterPath = o.obj("paths")?.string("letter"),
        )
    }
}

/**
 * The free period's sentences the Android app shows (port of the parts of
 * `FreePeriodText` it uses; the web's `utils/freePeriod.js`). No price, no
 * place to buy.
 */
object FreePeriodText {
    /** "24 December" (the web's `dayMonth`, en-GB), in the person's own time. */
    fun dayMonth(instant: Instant, zone: ZoneId = ZoneId.systemDefault()): String =
        DateTimeFormatter.ofPattern("d MMMM", Locale.UK).withZone(zone).format(instant)

    // Account's Subscription row (web `utils/freePeriod.js`)

    /**
     * The free days run (web `freePeriodRunningText`, which has no price).
     * The subscription is offered when the days end, not before (#901: the
     * server refuses a checkout while they run). The web's sentence names no
     * place to buy either; the app names none (the iPhone's words).
     */
    fun accountRunning(endsAt: Instant?, zone: ZoneId = ZoneId.systemDefault()): String {
        val day = endsAt?.let { dayMonth(it, zone) } ?: "its last day"
        return "Your free period runs until $day. When it ends, Loore offers a subscription. " +
            "Nothing is charged unless you choose it then."
    }

    /** Before the start (web `notStartedAccountText`). */
    fun accountNotStarted(days: Int): String =
        "Your $days free days have not started. Your letter and your first reflection are open; the rest of " +
            "Loore opens when you start them."

    /**
     * After the end (web `freePeriodEndedText` up to its comma): the web goes
     * on ", so the first payment is due at checkout", which names where to buy.
     */
    fun accountEnded(days: Int, endsAt: Instant?, zone: ZoneId = ZoneId.systemDefault()): String {
        val on = endsAt?.let { " on ${dayMonth(it, zone)}" } ?: ""
        return "Your $days free days ended$on."
    }

    // The end (web `FreePeriodNotice`, `SubscribePage`)

    /** The notice from three days before the end (web `endingNoticeText`). */
    fun endingNotice(endsAt: Instant?, zone: ZoneId = ZoneId.systemDefault()): String =
        endsAt?.let { "Your free period ends on ${dayMonth(it, zone)}." } ?: "Your free period ends soon."

    /** The notice's link to Account's Subscription row (web `NOTICE_LINK`). */
    const val NOTICE_LINK = "Subscription"

    /** The screen of an account not let in after its free days (web `ENDED_TITLE`, `ENDED_LINE`). */
    const val ENDED_TITLE = "Your free days have ended"
    const val ENDED_LINE = "Loore opens again as soon as a subscription starts. What you wrote is kept, and you " +
        "can download it below."
}

/**
 * The free days end soon (web `FreePeriodNotice`, the iPhone's): from three
 * days before the end (`ending_soon`) one line at the top of each page, with
 * the end date and a link to Account. Dismissed, it stays away for that end
 * date on this phone. Never over a conversation (Voice, a thread).
 */
object FreePeriodNotice {
    /**
     * The line, or null when nothing shows: the period runs with a few days
     * left, this end date's notice was not dismissed, and the page ([route];
     * null for a tab's first page) is not a conversation.
     */
    fun text(freePeriod: FreePeriodState?, dismissedFor: String?, route: AppRoute?, zone: ZoneId = ZoneId.systemDefault()): String? {
        if (freePeriod == null || freePeriod.state != "running" || !freePeriod.endingSoon) return null
        val token = dismissToken(freePeriod)
        if (token != null && token == dismissedFor) return null
        if (isConversation(route)) return null
        return FreePeriodText.endingNotice(freePeriod.endsAt, zone)
    }

    /** What a dismissal stores: the end it was for (a later period's end shows again). */
    fun dismissToken(freePeriod: FreePeriodState?): String? = freePeriod?.endsAt?.epochSecond?.toString()

    /** The web's `isConversationPage`: Voice and a thread. */
    fun isConversation(route: AppRoute?): Boolean = route is AppRoute.Voice || route is AppRoute.Thread
}

/**
 * The not-let-in screen's words (port of `NoSubscriptionView.texts`): after
 * the free days of a letter (#849) the web's subscribe page says they have
 * ended, with its line (no price, no way to buy); any other account reads
 * [MESSAGE].
 */
object NoSubscriptionText {
    const val MESSAGE = "Your account has no active subscription yet."

    /** The heading and the line under it ("" for none). */
    fun texts(user: CurrentUser?): Pair<String, String> =
        if (user?.freePeriod?.state == "ended") FreePeriodText.ENDED_TITLE to FreePeriodText.ENDED_LINE else MESSAGE to ""
}
