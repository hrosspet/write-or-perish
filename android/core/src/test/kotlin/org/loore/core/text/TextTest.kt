package org.loore.core.text

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.model.LooreDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset

/** Port of `DateFormattingTests` (`frontend/src/utils/date.test.js` plus the Home greeting). */
class LooreDateFormatTest {
    private val prague: ZoneId = ZoneId.of("Europe/Prague")

    private fun local(y: Int, mo: Int, d: Int, h: Int = 12, mi: Int = 0, s: Int = 0) =
        LocalDateTime.of(y, mo, d, h, mi, s).atZone(prague).toInstant()

    @Test
    fun ymdZeroPads() = assertEquals("2026/01/05", LooreDateFormat.ymd(local(2026, 1, 5), prague))

    @Test
    fun dateMonDYYYYForNonRecent() =
        assertEquals("Mar 7, 2024", LooreDateFormat.date(LooreDate.parse("2024-03-07T12:00:00Z"), relative = false, zone = prague))

    @Test
    fun relativeTodayAndYesterday() {
        val now = local(2026, 9, 30, 15)
        assertEquals("today", LooreDateFormat.date(local(2026, 9, 30, 1), now = now, zone = prague))
        assertEquals("yesterday", LooreDateFormat.date(local(2026, 9, 29, 23), now = now, zone = prague))
        assertEquals("Sep 28, 2026", LooreDateFormat.date(local(2026, 9, 28, 23), now = now, zone = prague))
    }

    @Test
    fun dateTimeWithoutSeconds() = assertEquals("2026/09/12 09:05", LooreDateFormat.dateTime(local(2026, 9, 12, 9, 5, 30), zone = prague))

    @Test
    fun dateTimeRendersInLocalZone() =
        assertEquals("2026/09/13 00:30", LooreDateFormat.dateTime(LooreDate.parse("2026-09-12T22:30:00Z"), zone = prague))

    @Test
    fun emptyInputReturnsFallback() {
        assertEquals("default", LooreDateFormat.date(null, fallback = "default"))
        assertEquals("", LooreDateFormat.dateTime(null))
    }

    @Test
    fun greetingByHour() {
        assertEquals("Good morning", LooreDateFormat.greeting(local(2026, 9, 30, 7), prague))
        assertEquals("Good afternoon", LooreDateFormat.greeting(local(2026, 9, 30, 12), prague))
        assertEquals("Good evening", LooreDateFormat.greeting(local(2026, 9, 30, 18), prague))
    }
}

/** Port of `SpendCapTests` (`frontend/src/utils/spendCap.test.js`). */
class SpendCapTest {
    private fun utc(y: Int, mo: Int, d: Int, h: Int = 0, mi: Int = 0) = LocalDateTime.of(y, mo, d, h, mi).toInstant(ZoneOffset.UTC)

    @After
    fun reset() {
        SpendCap.liftsWithPayment = false
    }

    @Test
    fun resetDateIsFirstOfNextUtcMonth() {
        assertEquals("October 1", SpendCap.resetDateText(utc(2026, 9, 30, 23, 30)))
        assertEquals("January 1", SpendCap.resetDateText(utc(2026, 12, 15)))
        assertEquals(utc(2027, 1, 1), SpendCap.resetDate(utc(2026, 12, 15)))
    }

    @Test
    fun toastNamesTheRefusedAction() {
        val now = utc(2026, 9, 23)
        assertTrue(SpendCap.toastMessage(SpendCap.Action.RECORD, now).contains("start a new recording"))
        assertTrue(SpendCap.toastMessage(SpendCap.Action.UPLOAD, now).contains("upload audio"))
        assertEquals(
            "You've reached your monthly usage limit, so you can't start a new recording until it resets on October 1.",
            SpendCap.toastMessage(SpendCap.Action.RECORD, now),
        )
        SpendCap.liftsWithPayment = true
        assertEquals("You've reached your usage limit, so you can't glean until your first payment.", SpendCap.toastMessage(SpendCap.Action.GLEAN, now))
    }
}

/** Port of `BubblePreviewTests` (`components/Bubble.test.js`) and the prompt tags. */
class BubblePreviewTest {
    private val voiceNote = "# 2026-09-05 12:12:01 Voice note\nFirst line of the transcript."

    @Test
    fun splitPreviewStripsTheHeadingMarkerAndSeparatesBody() {
        assertEquals(BubblePreview.Split("Title", "Body line", true), BubblePreview.split("# Title\nBody line"))
        assertEquals(BubblePreview.Split("Just one line", "", false), BubblePreview.split("Just one line"))
        assertEquals(BubblePreview.Split("", "", false), BubblePreview.split(""))
    }

    @Test
    fun withoutAThreadNameTheFirstLineIsTheTitle() {
        val d = BubblePreview.display(voiceNote, null)
        assertEquals("2026-09-05 12:12:01 Voice note", d.heading)
        assertEquals("First line of the transcript.", d.body)
    }

    @Test
    fun aThreadNameReplacesAMarkdownHeading() {
        val d = BubblePreview.display(voiceNote, "Teplárna plan")
        assertEquals("Teplárna plan", d.heading)
        assertEquals("First line of the transcript.", d.body)
    }

    @Test
    fun aThreadNameOnPlainTextKeepsEveryLineAsTheBody() {
        val d = BubblePreview.display("Quick thought about X\nand a second line.", "Thoughts on X")
        assertEquals("Thoughts on X", d.heading)
        assertEquals("Quick thought about X\nand a second line.", d.body)
    }

    @Test
    fun aThreadNameOnAOneLinePlainEntryKeepsThatLineAsTheBody() {
        val d = BubblePreview.display("Quick thought about X", "Thoughts on X")
        assertEquals("Thoughts on X", d.heading)
        assertEquals("Quick thought about X", d.body)
    }

    @Test
    fun aThreadNameOnAHeadingOnlyEntryShowsJustTheName() {
        val d = BubblePreview.display("# 2026-09-05 12:12:01 Voice note", "Named")
        assertEquals("Named", d.heading)
        assertEquals("", d.body)
    }

    @Test
    fun aBlankThreadNameFallsBackToTheTitle() =
        assertEquals("2026-09-05 12:12:01 Voice note", BubblePreview.display(voiceNote, "   ").heading)

    @Test
    fun expandAndPromptLabels() {
        assertFalse(BubblePreview.canExpand(null, "a\nb\nc\nd"))
        assertTrue(BubblePreview.canExpand("a\nb\nc\nd", "a\nb\nc\nd"))
        assertFalse(BubblePreview.canExpand("a\nb", "a\nb"))
        assertEquals("Glean", BubblePreview.promptLabel("read_thread"))
        assertEquals("Textmode", BubblePreview.promptLabel("textmode"))
        assertEquals("My prompt", BubblePreview.promptLabel("my_prompt"))
        assertEquals("Glean", BubblePreview.promptLabel("read"))
        assertEquals("Glean: News", BubblePreview.promptLabel("read_news"))
        assertEquals("Glean: People", BubblePreview.promptLabel("read", severalSources = true))
        assertEquals("Glean: World risks", BubblePreview.promptLabel("read_world_risks"))
        assertEquals("Voice", BubblePreview.promptLabel("voice"))
    }

    @Test
    fun quoteMarkersAreLeftOutOfCards() {
        assertEquals("Here: and there.", BubblePreview.stripQuoteMarkers("Here: {quote:12} and {quote_ext:7}there."))
        assertEquals("a\n\nb", BubblePreview.stripQuoteMarkers("a {quote:1}\n\n\n\nb"))
    }

    @Test
    fun cardTextIsCutAndFolded() {
        val long = "x".repeat(130)
        assertEquals("x".repeat(120) + "...", BubblePreview.cardHeading(long))
        assertEquals("one two three", BubblePreview.cardBody("one\n two\t\tthree"))
        // A cut never leaves half an emoji.
        val emoji = "a".repeat(249) + "😀" + "b".repeat(10)
        assertEquals("a".repeat(249) + "...", BubblePreview.cardBody(emoji))
    }
}
