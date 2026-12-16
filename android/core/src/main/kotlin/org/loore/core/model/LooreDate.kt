package org.loore.core.model

import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import kotlin.math.roundToLong

/**
 * Tolerant parser for the timestamp strings the backend sends (port of
 * `Core/Models/LooreDate.swift`).
 *
 * Accepted forms:
 * - `2026-09-30T12:34:56.123456Z` (Python `isoformat()` + "Z")
 * - `2026-09-30T12:34:56Z`
 * - `2026-09-30T12:34:56+00:00` / `-05:00` / `+0530`
 * - `2026-09-30T12:34:56` (no zone marker: UTC, as the web assumes)
 * - `2026-09-30 12:34:56` (space separator)
 * - `2026-09-30` (date only: midnight UTC)
 *
 * Out-of-range days and hours roll over as the iPhone's calendar does
 * (`2026-09-31` is October 1); months outside 1–12 and days outside 1–31 fail.
 */
object LooreDate {
    fun parse(raw: String?): Instant? {
        if (raw == null) return null
        val s = raw.trim()
        val n = s.length
        var i = 0

        fun digits(count: Int): Int? {
            if (i + count > n) return null
            var value = 0
            for (k in 0 until count) {
                val c = s[i + k]
                if (c !in '0'..'9') return null
                value = value * 10 + (c - '0')
            }
            i += count
            return value
        }

        fun expect(c: Char): Boolean {
            if (i < n && s[i] == c) {
                i += 1
                return true
            }
            return false
        }

        val year = digits(4) ?: return null
        if (!expect('-')) return null
        val month = digits(2) ?: return null
        if (!expect('-')) return null
        val day = digits(2) ?: return null
        if (month !in 1..12 || day !in 1..31) return null

        var hour = 0
        var minute = 0
        var second = 0
        var fraction = 0.0
        var offsetSeconds = 0

        if (i < n) {
            val sep = s[i]
            if (sep != 'T' && sep != 't' && sep != ' ') return null
            i += 1
            hour = digits(2) ?: return null
            if (!expect(':')) return null
            minute = digits(2) ?: return null
            if (expect(':')) {
                second = digits(2) ?: return null
                if (i < n && (s[i] == '.' || s[i] == ',')) {
                    i += 1
                    var scale = 0.1
                    var sawDigit = false
                    while (i < n && s[i] in '0'..'9') {
                        fraction += (s[i] - '0') * scale
                        scale /= 10
                        sawDigit = true
                        i += 1
                    }
                    if (!sawDigit) return null
                }
            }
            if (hour > 24 || minute > 59 || second > 60) return null
            if (i < n) {
                val c = s[i]
                if (c == 'Z' || c == 'z') {
                    i += 1
                } else if (c == '+' || c == '-') {
                    val sign = if (c == '-') -1 else 1
                    i += 1
                    val oh = digits(2) ?: return null
                    expect(':')
                    val om = digits(2) ?: 0
                    offsetSeconds = sign * (oh * 3600 + om * 60)
                } else {
                    return null
                }
            }
        }
        if (i != n) return null

        val days = LocalDate.of(year, month, 1).toEpochDay() + (day - 1)
        val seconds = days * 86_400L + hour * 3600L + minute * 60L + second - offsetSeconds
        val nanos = (fraction * 1_000_000_000.0).roundToLong()
        return Instant.ofEpochSecond(seconds, nanos)
    }

    private val isoFormatter: DateTimeFormatter =
        DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss.SSSSSS'Z'").withZone(ZoneOffset.UTC)

    /** The backend's own format (`iso_utc`): UTC with a "Z" and microseconds. */
    fun isoString(instant: Instant): String = isoFormatter.format(instant)
}
