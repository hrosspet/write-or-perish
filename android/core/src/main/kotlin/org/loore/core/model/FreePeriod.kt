package org.loore.core.model

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.bool
import org.loore.core.json.flexibleInt
import org.loore.core.json.instant
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.nav.AppRoute
import org.loore.core.text.LooreDateFormat
import java.time.Instant
import java.time.ZoneId

/**
 * `free_period` on the signed-in user (#849, first letters; port of
 * `FreePeriodState`): the free period that starts when the person starts it.
 * Null for everyone it does not apply to. The `price` the server also sends
 * is never read: the app names no price.
 *
 * Before the start the app shows the dialog that starts the period and its
 * screen (the iPhone's `FreePeriodView`; `Gates.rootScreen`).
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
    /** Offered and not started: until the person starts it, the server opens only their letter and their first reflection, on the web. */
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
 * `GET /api/free-period` → `{free_period, reflection}` (the iPhone's
 * `FreePeriodInfo`): of the first reflection, the letter's path and whether
 * its limit before the start is reached (`reflection.usage.limit_reached`).
 * Ids, states and counts; nothing anyone wrote.
 */
data class FreePeriodInfo(
    val freePeriod: FreePeriodState? = null,
    val letterPath: String? = null,
    val reflectionComplete: Boolean = false,
) {
    companion object {
        fun from(o: JsonObject): FreePeriodInfo {
            val reflection = o.obj("reflection")
            return FreePeriodInfo(
                freePeriod = o.obj("free_period")?.let(FreePeriodState::from),
                letterPath = reflection?.string("letter_path"),
                reflectionComplete = reflection?.obj("usage")?.bool("limit_reached", false) ?: false,
            )
        }
    }
}

/**
 * The free period's sentences (port of the iPhone's `FreePeriodText` on #901;
 * the web's `utils/freePeriod.js`). No price, no place to buy. N is always the
 * server's.
 */
object FreePeriodText {
    // The dialog that starts the period and its screen (#849; the design of 2026-12-10, its variant without the price)

    fun title(days: Int) = "Start your $days free days"

    /**
     * "You can read" (web `DIALOG_INTRO`, the first-visit stories, 2026-12-14):
     * after the free days end, the first reflection is open for reading, not
     * for writing.
     */
    const val INTRO_LEAD = "You can read your letter and your first reflection either way. The rest of Loore " +
        "opens when you start your free period: "

    fun introStrong(days: Int) = "$days days of everything, with no card."

    const val AFTERWARDS = "Loore is a paid product. Before the days end, it tells you; when they end, " +
        "it offers a subscription. Nothing is charged unless you choose it then."

    fun startLabel(days: Int) = "Start the $days days"

    const val NOT_NOW_LABEL = "Not now"
    const val TODAY = "Today"
    const val NOT_NOW_NOTE = "\"Not now\" keeps you here. Your first reflection continues at the link in " +
        "your letter; Loore asks again the next time you open the app."

    /** The plain screen behind the dialog. */
    const val SCREEN_MESSAGE = "Your first reflection continues at the link in your letter."

    fun screenBody(days: Int) =
        "The rest of Loore opens when you start your free period: $days days of everything, with no card."

    /** The screen's way to the letter (on the web; the app opens it in the browser). */
    const val OPEN_LETTER_LABEL = "Open your letter"

    /** Once the server says the first reflection reached its limit (the web's `LIMIT_LINE`). */
    const val SCREEN_MESSAGE_COMPLETE = "Your first reflection is complete for now."

    fun screenBodyComplete(days: Int) =
        "The rest of it, and of Loore, opens when you start your free period: $days days of everything, " +
            "with no card."

    const val NOT_NOW_NOTE_COMPLETE = "\"Not now\" keeps you here. Loore asks again the next time you open the app."

    const val START_FAILED = "Couldn't start your free period. Please try again."

    /** "Ends December 24": the person's local today plus the days. */
    fun endText(days: Int, now: Instant = Instant.now(), zone: ZoneId = ZoneId.systemDefault()): String =
        "Ends ${dayMonth(now.atZone(zone).plusDays(days.toLong()).toInstant(), zone)}"

    /** Every sentence the dialog and its screen show, for the tests' word check. */
    fun all(days: Int): List<String> = listOf(
        title(days), INTRO_LEAD + introStrong(days), AFTERWARDS, startLabel(days), NOT_NOW_LABEL, TODAY, NOT_NOW_NOTE,
        SCREEN_MESSAGE, screenBody(days), START_FAILED, endText(days), OPEN_LETTER_LABEL, SCREEN_MESSAGE_COMPLETE,
        screenBodyComplete(days), NOT_NOW_NOTE_COMPLETE,
    )

    /**
     * "December 24", in the person's own time: month first, as every date in
     * words (Peter, 2026-12-14). The web's `dayMonth` still writes it en-GB,
     * "24 December".
     */
    fun dayMonth(instant: Instant, zone: ZoneId = ZoneId.systemDefault()): String =
        LooreDateFormat.monthDay(instant, zone)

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

    /**
     * On that screen, for a person with a letter (2026-12-14, as the iPhone's
     * PR 912): after the end the letter and the first reflection stay readable
     * on the web, as the start dialog says ("You can read your letter and your
     * first reflection either way"). A plain sentence, no link: the web's
     * letter shows Subscribe in this state, and the app never points to a
     * place to buy.
     */
    const val LETTER_STAYS_READABLE = "Your letter and your first reflection stay readable on the web, at the link " +
        "you were sent."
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

    /**
     * Whether to look for the person's letter: only after the free days. The
     * sentence ([FreePeriodText.LETTER_STAYS_READABLE]) then shows only when a
     * letter is known, as on the start screen (the user's letter path, else
     * the one `GET /api/free-period` answers).
     */
    fun showsLetter(user: CurrentUser?): Boolean = user?.freePeriod?.state == "ended"
}
