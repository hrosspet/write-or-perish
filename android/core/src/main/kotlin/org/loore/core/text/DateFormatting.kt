package org.loore.core.text

import org.loore.core.net.ApiError
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * Ports of `frontend/src/utils/date.js` (`DateFormatting.swift`), day first
 * since the first-visit stories (2026-12-14): date-only surfaces say
 * "today" / "yesterday" / "14 Dec 2026"; date+time surfaces (node footers,
 * Log cards) say "14 Dec 2026, 09:05", local, 24-hour.
 *
 * Every date written to a person is day first with fixed English month names,
 * whatever the phone's language, region or 12/24-hour setting says (the
 * names are spelled out here, not taken from a locale). These are for display
 * only: nothing parsed, sorted, sent to the server or written into an entry,
 * a title or a file name uses them ([ymd] is the file names' form).
 */
object LooreDateFormat {
    private val ymdFormat = DateTimeFormatter.ofPattern("yyyy/MM/dd", Locale.US)

    private val SHORT_MONTHS = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    private val LONG_MONTHS = listOf(
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    )

    /** "yyyy/mm/dd" in [zone]. Only for file names (an export's day, which sorts); a person reads [shortDay]. */
    fun ymd(instant: Instant, zone: ZoneId = ZoneId.systemDefault()): String =
        ymdFormat.format(instant.atZone(zone))

    /** "today", "yesterday", else "D Mon YYYY" ("14 Dec 2026"). */
    fun date(
        instant: Instant?,
        relative: Boolean = true,
        fallback: String = "",
        now: Instant = Instant.now(),
        zone: ZoneId = ZoneId.systemDefault(),
    ): String {
        if (instant == null) return fallback
        if (relative) {
            val day = instant.atZone(zone).toLocalDate()
            val today = now.atZone(zone).toLocalDate()
            if (day == today) return "today"
            if (day == today.minusDays(1)) return "yesterday"
        }
        return shortDay(instant, zone)
    }

    /** "5 January 2027" in [zone] (local by default). */
    fun longDay(instant: Instant, zone: ZoneId = ZoneId.systemDefault()): String {
        val d = instant.atZone(zone)
        return "${d.dayOfMonth} ${LONG_MONTHS[d.monthValue - 1]} ${d.year}"
    }

    /** "5 January", where the sentence leaves the year out. */
    fun dayMonth(instant: Instant, zone: ZoneId = ZoneId.systemDefault()): String {
        val d = instant.atZone(zone)
        return "${d.dayOfMonth} ${LONG_MONTHS[d.monthValue - 1]}"
    }

    /** "5 Jan 2027", the short form of lists and version chips. */
    fun shortDay(instant: Instant, zone: ZoneId = ZoneId.systemDefault()): String = shortDay(instant.atZone(zone))

    private fun shortDay(d: ZonedDateTime): String = "${d.dayOfMonth} ${SHORT_MONTHS[d.monthValue - 1]} ${d.year}"

    /** "14 Dec 2026, 09:05": day first, local time, 24-hour, no seconds (the web's `formatDateTime`). */
    fun dateTime(instant: Instant?, fallback: String = "", zone: ZoneId = ZoneId.systemDefault()): String {
        if (instant == null) return fallback
        val d = instant.atZone(zone)
        return "${shortDay(d)}, ${d.hour.toString().padStart(2, '0')}:${d.minute.toString().padStart(2, '0')}"
    }

    /** Home greeting by local hour: <12 morning, <18 afternoon, else evening. */
    fun greeting(at: Instant = Instant.now(), zone: ZoneId = ZoneId.systemDefault()): String {
        val hour = at.atZone(zone).hour
        return when {
            hour < 12 -> "Good morning"
            hour < 18 -> "Good afternoon"
            else -> "Good evening"
        }
    }
}

/** Ports of `frontend/src/utils/spendCap.js` (per-user monthly spend cap, #85). */
object SpendCap {
    /**
     * Payments on (#438): the cap is the trial's or an alpha tester's free
     * month's, which only the first payment lifts. Set from the user and from
     * each spend-cap 402; false while payments are off.
     */
    @Volatile
    var liftsWithPayment: Boolean = false

    /**
     * The day the cap opens again for this account, as the server sent it
     * (UTC midnight): the user's `spend_cap_lifts_on`, a 402's `lifts_on`, a
     * saved entry's `spend_cap_lifts_on`. The first of next month, a later
     * first after a carry over a whole month's limit (#594), or for a
     * subscriber the day the next paid period starts. Null when none was sent.
     */
    @Volatile
    var liftsOn: Instant? = null

    /**
     * First letters (COHORT_V1): a free period's ceiling, which no payment
     * lifts and no month resets. The server's own sentence (it names the
     * person to write to), or null for every other cap (web
     * `_freePeriodMessage`). Set from the user, each spend-cap 402 and a saved
     * entry's answer; the banner then shows it and the toasts name the free
     * period, never a reset or a day.
     */
    @Volatile
    var freePeriodMessage: String? = null

    /** The banner's text for such a cap when the server sent none. */
    const val UNTIL_PAYMENT_MESSAGE = "You've reached your usage limit. It lifts with your first payment."

    /** Web `freePeriodMessageOf`: the server's sentence when the cap is the free period's, else null. */
    fun freePeriodMessage(withFounder: Boolean, message: String?): String? =
        message?.takeIf { withFounder && it.isNotEmpty() }

    /** [liftsOn] while it is still ahead (one from an earlier month of a long session is past), else null. */
    fun knownLiftDate(now: Instant = Instant.now()): Instant? = liftsOn?.takeIf { it.isAfter(now) }

    /**
     * The cap opens again on the server's day when it sent one, else on the
     * first day of the next month in UTC (the server's month).
     */
    fun resetDate(now: Instant = Instant.now()): Instant {
        knownLiftDate(now)?.let { return it }
        val today = now.atZone(ZoneOffset.UTC).toLocalDate()
        return LocalDate.of(today.year, today.month, 1).plusMonths(1).atStartOfDay(ZoneOffset.UTC).toInstant()
    }

    /** "1 October" (day first, month long, UTC), the web's `formatLiftDate` with the day first. */
    fun resetDateText(now: Instant = Instant.now()): String = LooreDateFormat.dayMonth(resetDate(now), ZoneOffset.UTC)

    /**
     * The banner's text while payments are on, when the server sent no message
     * (a press refused in the app, an entry saved with its reply skipped): the
     * server's own sentence, "It opens again on 20 February 2027." with the day
     * it sent (the first-visit stories, 2026-12-14); without a day, the start
     * of next month as before.
     */
    fun paidCapMessage(now: Instant = Instant.now()): String {
        val day = knownLiftDate(now) ?: return ApiError.PAID_SPEND_CAP_MESSAGE
        return "You've reached your monthly usage limit. It opens again on ${LooreDateFormat.longDay(day, ZoneOffset.UTC)}."
    }

    enum class Action { RECORD, UPLOAD, GLEAN }

    /** The toast that answers a refused record, upload or glean press. */
    fun toastMessage(action: Action, now: Instant = Instant.now()): String {
        val what = when (action) {
            Action.UPLOAD -> "upload audio"
            Action.GLEAN -> "glean"
            Action.RECORD -> "start a new recording"
        }
        if (freePeriodMessage != null) return "You've reached the usage limit of your free period, so you can't $what."
        if (liftsWithPayment) return "You've reached your usage limit, so you can't $what until your first payment."
        return "You've reached your monthly usage limit, so you can't $what until it resets on ${resetDateText(now)}."
    }
}
