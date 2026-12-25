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
    /**
     * Ended while no payment can be taken (the Beta before the payment provider
     * is live): the account stays open until subscriptions open, and the notice
     * says so. False from older servers.
     */
    val keptOpen: Boolean = false,
    /**
     * Who offered it: "cohort" (an invitation accepted) or "signup" (an account
     * that signed up without one, Peter 2026-12-11). Null from older servers.
     */
    val source: String? = null,
    /**
     * For a person without an invitation: the question Loore asks them first
     * once their period runs, the server's words (one place for every client).
     * Home asks it ([CurrentUser.homeQuestion]), and the welcome card.
     */
    val question: FirstQuestion? = null,
) {
    /** Offered and not started: until the person starts it, the server opens only their letter and their first reflection, on the web. */
    val notStarted: Boolean get() = state == "not_started"

    /** Offered to an account that signed up without an invitation: no letter and no first reflection before the start. */
    val uninvited: Boolean get() = source == "signup"

    /**
     * A person without an invitation whose period runs and whose question is
     * still to be asked (the web's `questionPending`): no thread was made for it yet.
     */
    val questionPending: Boolean get() = uninvited && state == "running" && question?.pending == true

    /**
     * An uninvited person's question as a heading (the web's
     * `uninvitedQuestion`): its first sentence. The whole of it is Loore's
     * first message in the thread (Peter, 2026-12-22).
     */
    val questionHeading: String?
        get() = question?.takeIf { uninvited }?.let { q ->
            listOf(q.lead ?: "", q.text).map { it.trim() }.firstOrNull { it.isNotEmpty() }
        }

    companion object {
        fun from(o: JsonObject) = FreePeriodState(
            state = o.string("state", ""),
            days = o.flexibleInt("days") ?: 14,
            startedAt = o.instant("started_at"),
            endsAt = o.instant("ends_at"),
            endingSoon = o.bool("ending_soon", false),
            letterPath = o.obj("paths")?.string("letter"),
            keptOpen = o.bool("kept_open", false),
            source = o.string("source"),
            question = o.obj("question")?.let(FirstQuestion::from),
        )
    }
}

/**
 * `free_period.question` (port of the iPhone's `FirstQuestion`): the question
 * Loore asks a person without an invitation first, once their period runs.
 */
data class FirstQuestion(
    val text: String = "",
    /** Its first sentence, Home's heading; null from older servers. */
    val lead: String? = null,
    /** The one audio file made for everyone, or null while it is not there. */
    val audio: String? = null,
    /** The node that holds it once its thread was made. */
    val nodeId: Int? = null,
    /** Still to be asked: the period runs, AI is allowed on the account, and no thread was made for it (the server's word). */
    val pending: Boolean = false,
) {
    val hasAudio: Boolean get() = !audio.isNullOrEmpty()

    companion object {
        fun from(o: JsonObject) = FirstQuestion(
            text = o.string("text", ""),
            lead = o.string("lead"),
            audio = o.string("audio"),
            nodeId = o.flexibleInt("node_id"),
            pending = o.bool("pending", false),
        )
    }
}

/**
 * `POST /api/free-period/reflection` → `{created, reflection_node_id,
 * question_node_id, mode, open: {text, voice}, free_period}` (the iPhone's
 * `FirstQuestionThread`).
 */
data class FirstQuestionThread(
    val questionNodeId: Int? = null,
    /** Where the thread opens, as web paths, per mode. */
    val textPath: String? = null,
    val voicePath: String? = null,
    val freePeriod: FreePeriodState? = null,
) {
    companion object {
        fun from(o: JsonObject) = FirstQuestionThread(
            questionNodeId = o.flexibleInt("question_node_id"),
            textPath = o.obj("open")?.string("text"),
            voicePath = o.obj("open")?.string("voice"),
            freePeriod = o.obj("free_period")?.let(FreePeriodState::from),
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

    /** The button, while a press is answered too. */
    fun startButton(days: Int, starting: Boolean) = if (starting) "Starting…" else startLabel(days)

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

    // A person without an invitation (Peter, 2026-12-11): no letter and no first
    // reflection before the start; the dialog comes right after sign-up.
    const val INTRO_LEAD_UNINVITED = "Your account is ready. Loore opens when you start your free period: "
    const val NOT_NOW_NOTE_UNINVITED = "\"Not now\" keeps you here. Loore asks again the next time " +
        "you open the app."
    const val SCREEN_MESSAGE_UNINVITED = "Your free period has not started."

    fun screenBodyUninvited(days: Int) = "Loore opens when you start it: $days days of everything, with no card."

    fun introLead(uninvited: Boolean) = if (uninvited) INTRO_LEAD_UNINVITED else INTRO_LEAD

    /** "Ends December 24": the person's local today plus the days. */
    fun endText(days: Int, now: Instant = Instant.now(), zone: ZoneId = ZoneId.systemDefault()): String =
        "Ends ${endDay(days, now, zone)}"

    /** Under the screen's Start button: what the dialog says about the end and the money (web `accountStartNote`). */
    fun startNote(days: Int, now: Instant = Instant.now(), zone: ZoneId = ZoneId.systemDefault()): String =
        "Started today, they end on ${endDay(days, now, zone)}. Nothing is charged unless you choose it then."

    private fun endDay(days: Int, now: Instant, zone: ZoneId): String =
        dayMonth(now.atZone(zone).plusDays(days.toLong()).toInstant(), zone)

    /** Every sentence the dialog and its screen show, for the tests' word check. */
    fun all(days: Int): List<String> = listOf(
        title(days), INTRO_LEAD + introStrong(days), AFTERWARDS, startLabel(days), NOT_NOW_LABEL, TODAY, NOT_NOW_NOTE,
        SCREEN_MESSAGE, screenBody(days), START_FAILED, endText(days), startNote(days), OPEN_LETTER_LABEL, SCREEN_MESSAGE_COMPLETE,
        screenBodyComplete(days), NOT_NOW_NOTE_COMPLETE,
        INTRO_LEAD_UNINVITED + introStrong(days), NOT_NOW_NOTE_UNINVITED, SCREEN_MESSAGE_UNINVITED, screenBodyUninvited(days),
    )

    /**
     * "December 24", in the person's own time: month first, as every date in
     * words (Peter, 2026-12-14), the web's `dayMonth` (`formatMonthDay`).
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

    // Before the payment provider is live (web `utils/freePeriod.js`, PR 916)

    /** The notice in the last three days while no payment can be taken (web `endingNotOpenText`; Peter's wording, 2026-12-14). */
    fun endingNoticeNotOpen(endsAt: Instant?, zone: ZoneId = ZoneId.systemDefault()): String {
        val whenText = endsAt?.let { "on ${dayMonth(it, zone)}" } ?: "soon"
        return "Your free days end $whenText. Subscriptions are not open yet, so Loore stays open for you after " +
            "that until they are."
    }

    /** The notice after the end while no payment can be taken (web `KEPT_OPEN_TEXT`). */
    const val KEPT_OPEN_NOTICE = "Your free days have ended. Subscriptions are not open yet, so Loore stays open " +
        "for you until they are. We will tell you before anything changes."

    /** Account's Subscription row while no payment can be taken (web `SUBSCRIPTIONS_NOT_OPEN_TEXT`): no price, no place to buy. */
    const val SUBSCRIPTIONS_NOT_OPEN = "Subscriptions are not open yet."

    /** The free days run while no payment can be taken (web `freePeriodRunsUntilText` and `SUBSCRIPTIONS_NOT_OPEN_TEXT`). */
    fun accountRunningNotOpen(endsAt: Instant?, zone: ZoneId = ZoneId.systemDefault()): String {
        val day = endsAt?.let { dayMonth(it, zone) } ?: "its last day"
        return "Your free period runs until $day. $SUBSCRIPTIONS_NOT_OPEN"
    }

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
 *
 * Before the payment provider is live (the server's `payments_open` false):
 * the line says that subscriptions are not open yet and that Loore stays
 * open, in the last three days and after the end (`kept_open`), without the
 * link, as on the web and the iPhone.
 */
object FreePeriodNotice {
    /**
     * The line, or null when nothing shows: the period runs with a few days
     * left (or, while no payment can be taken, ended and kept open), this end
     * date's notice was not dismissed, and the page ([route]; null for a tab's
     * first page) is not a conversation.
     */
    fun text(
        freePeriod: FreePeriodState?,
        dismissedFor: String?,
        route: AppRoute?,
        zone: ZoneId = ZoneId.systemDefault(),
        paymentsOpen: Boolean = true,
    ): String? {
        if (freePeriod == null) return null
        val line = when {
            freePeriod.state == "running" && freePeriod.endingSoon ->
                if (paymentsOpen) {
                    FreePeriodText.endingNotice(freePeriod.endsAt, zone)
                } else {
                    FreePeriodText.endingNoticeNotOpen(freePeriod.endsAt, zone)
                }
            freePeriod.state == "ended" && freePeriod.keptOpen && !paymentsOpen -> FreePeriodText.KEPT_OPEN_NOTICE
            else -> return null
        }
        val token = dismissToken(freePeriod)
        if (token != null && token == dismissedFor) return null
        if (isConversation(route)) return null
        return line
    }

    /**
     * What a dismissal stores: the end it was for (a later period's end shows
     * again), and for the line after the end its own token, so dismissing the
     * last days' line does not hide it.
     */
    fun dismissToken(freePeriod: FreePeriodState?): String? {
        val token = freePeriod?.endsAt?.epochSecond?.toString() ?: return null
        return if (freePeriod.state == "ended") "$token:ended" else token
    }

    /** The web's `isConversationPage`: Voice and a thread; and a call. */
    fun isConversation(route: AppRoute?): Boolean = route is AppRoute.Voice || route is AppRoute.Call || route is AppRoute.Thread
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

/** The words of opening the first question's thread from Home (port of the iPhone's; the web's `utils/freePeriod.js`). */
object FirstQuestionText {
    const val OPEN_FAILED = "Couldn't open your first reflection. Please try again."
}
