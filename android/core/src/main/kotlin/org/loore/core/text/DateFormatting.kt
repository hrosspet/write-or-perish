package org.loore.core.text

import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * Ports of `frontend/src/utils/date.js` (`DateFormatting.swift`):
 * date-only surfaces say "today" / "yesterday" / "Sep 12, 2026"; date+time
 * surfaces (node footers, Log cards) say "yyyy/mm/dd HH:MM", local, 24-hour.
 */
object LooreDateFormat {
    private val ymdFormat = DateTimeFormatter.ofPattern("yyyy/MM/dd", Locale.US)
    private val hmFormat = DateTimeFormatter.ofPattern("HH:mm", Locale.US)
    private val mediumFormat = DateTimeFormatter.ofPattern("MMM d, yyyy", Locale.US)

    fun ymd(instant: Instant, zone: ZoneId = ZoneId.systemDefault()): String =
        ymdFormat.format(instant.atZone(zone))

    /** "today", "yesterday", else "Mon D, YYYY" (en-US). */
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
        return mediumFormat.format(instant.atZone(zone))
    }

    /** "yyyy/mm/dd HH:MM" local time, no seconds. */
    fun dateTime(instant: Instant?, fallback: String = "", zone: ZoneId = ZoneId.systemDefault()): String {
        if (instant == null) return fallback
        return "${ymd(instant, zone)} ${hmFormat.format(instant.atZone(zone))}"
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

    /** The banner's text for such a cap when the server sent none. */
    const val UNTIL_PAYMENT_MESSAGE = "You've reached your usage limit. It lifts with your first payment."

    /** The cap resets on the first day of the next month in UTC (the server's month). */
    fun resetDate(now: Instant = Instant.now()): Instant {
        val today = now.atZone(ZoneOffset.UTC).toLocalDate()
        return LocalDate.of(today.year, today.month, 1).plusMonths(1).atStartOfDay(ZoneOffset.UTC).toInstant()
    }

    /** "October 1" (month long, day numeric, UTC). */
    fun resetDateText(now: Instant = Instant.now()): String =
        DateTimeFormatter.ofPattern("MMMM d", Locale.US).withZone(ZoneOffset.UTC).format(resetDate(now))

    enum class Action { RECORD, UPLOAD, GLEAN }

    /** The toast that answers a refused record, upload or glean press. */
    fun toastMessage(action: Action, now: Instant = Instant.now()): String {
        val what = when (action) {
            Action.UPLOAD -> "upload audio"
            Action.GLEAN -> "glean"
            Action.RECORD -> "start a new recording"
        }
        if (liftsWithPayment) return "You've reached your usage limit, so you can't $what until your first payment."
        return "You've reached your monthly usage limit, so you can't $what until it resets on ${resetDateText(now)}."
    }
}
