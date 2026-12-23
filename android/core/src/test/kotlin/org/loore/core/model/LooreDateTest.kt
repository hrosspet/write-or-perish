package org.loore.core.model

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.time.Duration
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneOffset

/** Port of `LooreDateTests` (ios/LooreTests/DateTests.swift). */
class LooreDateTest {
    private fun utc(y: Int, mo: Int, d: Int, h: Int = 0, mi: Int = 0, s: Int = 0): Instant =
        LocalDateTime.of(y, mo, d, h, mi, s).toInstant(ZoneOffset.UTC)

    private fun micros(a: Instant, b: Instant): Long = Duration.between(b, a).toNanos() / 1000

    @Test
    fun microsecondsWithZ() {
        val date = LooreDate.parse("2026-09-30T12:34:56.123456Z")!!
        assertEquals(123456L, micros(date, utc(2026, 9, 30, 12, 34, 56)))
    }

    @Test
    fun noFractionWithZ() {
        assertEquals(utc(2026, 9, 30, 12, 34, 56), LooreDate.parse("2026-09-30T12:34:56Z"))
    }

    @Test
    fun offsetForms() {
        val expected = utc(2026, 9, 30, 12, 34, 56)
        assertEquals(expected, LooreDate.parse("2026-09-30T12:34:56+00:00"))
        assertEquals(expected, LooreDate.parse("2026-09-30T14:34:56+02:00"))
        assertEquals(expected, LooreDate.parse("2026-09-30T07:34:56-05:00"))
        assertEquals(expected, LooreDate.parse("2026-09-30T18:04:56+0530"))
        val withFraction = LooreDate.parse("2026-09-30T12:34:56.5+00:00")!!
        assertEquals(500_000L, micros(withFraction, expected))
    }

    @Test
    fun noZoneIsUTC() {
        assertEquals(utc(2026, 9, 30, 12, 34, 56), LooreDate.parse("2026-09-30T12:34:56"))
        assertEquals(1L, micros(LooreDate.parse("2026-09-30T12:34:56.000001")!!, utc(2026, 9, 30, 12, 34, 56)))
        assertEquals(utc(2026, 9, 30, 12, 34, 56), LooreDate.parse("2026-09-30 12:34:56"))
        assertEquals(utc(2026, 9, 30, 12, 34), LooreDate.parse("2026-09-30T12:34"))
    }

    @Test
    fun dateOnly() {
        assertEquals(utc(2026, 9, 28), LooreDate.parse("2026-09-28"))
    }

    @Test
    fun rejectsGarbage() {
        for (bad in listOf("", "yesterday", "2026-13-01", "2026-09-30T25:00:00Z", "2026-09-30T12:34:56Q",
            "2026/09/30", "2026-09-30T12:34:56.")) {
            assertNull(bad, LooreDate.parse(bad))
        }
        assertNull(LooreDate.parse(null))
    }

    @Test
    fun isoStringRoundTrip() {
        val date = utc(2026, 1, 2, 3, 4, 5)
        assertEquals("2026-01-02T03:04:05.000000Z", LooreDate.isoString(date))
        assertEquals(date, LooreDate.parse(LooreDate.isoString(date)))
    }
}
