package org.loore.core.text

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.model.LooreDate
import org.loore.core.net.ApiError
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.util.Locale

/** Port of `DateFormattingTests` (`frontend/src/utils/date.test.js` plus the Home greeting). */
class LooreDateFormatTest {
    private val prague: ZoneId = ZoneId.of("Europe/Prague")

    private fun local(y: Int, mo: Int, d: Int, h: Int = 12, mi: Int = 0, s: Int = 0) =
        LocalDateTime.of(y, mo, d, h, mi, s).atZone(prague).toInstant()

    @Test
    fun ymdZeroPads() = assertEquals("2026/01/05", LooreDateFormat.ymd(local(2026, 1, 5), prague))

    // Month first in words (Peter, 2026-12-14, after the web's PR 910 had made them day first): "Dec 14, 2026".
    @Test
    fun dateIsMonthFirstForNonRecent() =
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

    /** The web's `formatDateTime`, "2026/12/14 09:05": zero-padded month, day, hours and minutes, 24-hour. */
    @Test
    fun dateTimeIsYearMonthDayAndTheTime() {
        assertEquals("2026/12/14 09:05", LooreDateFormat.dateTime(local(2026, 12, 14, 9, 5), zone = prague))
        assertEquals("2027/01/05 23:59", LooreDateFormat.dateTime(local(2027, 1, 5, 23, 59), zone = prague))
        assertEquals("2027/01/01 00:00", LooreDateFormat.dateTime(local(2027, 1, 1, 0, 0), zone = prague))
    }

    @Test
    fun longShortAndMonthDayForms() {
        val day = local(2027, 1, 5)
        assertEquals("January 5, 2027", LooreDateFormat.longDay(day, prague))
        assertEquals("January 5", LooreDateFormat.monthDay(day, prague))
        assertEquals("Jan 5, 2027", LooreDateFormat.shortDay(day, prague))
        assertEquals("September 30, 2026", LooreDateFormat.longDay(local(2026, 9, 30), prague))
        assertEquals("Sep 30, 2026", LooreDateFormat.shortDay(local(2026, 9, 30), prague))
    }

    /** Fixed English month names and a 24-hour clock, whatever the phone's language says. */
    @Test
    fun theFormsIgnoreTheDefaultLocale() {
        val before = Locale.getDefault()
        try {
            for (locale in listOf(Locale.GERMANY, Locale.forLanguageTag("ar-EG"), Locale.forLanguageTag("th-TH-u-ca-buddhist"), Locale.US)) {
                Locale.setDefault(locale)
                assertEquals("2026/12/14 21:05", LooreDateFormat.dateTime(local(2026, 12, 14, 21, 5), zone = prague))
                assertEquals("December 14, 2026", LooreDateFormat.longDay(local(2026, 12, 14), prague))
                assertEquals("Dec 14, 2026", LooreDateFormat.date(local(2026, 12, 14), relative = false, zone = prague))
                assertEquals("2026/12/14", LooreDateFormat.ymd(local(2026, 12, 14), prague))
            }
        } finally {
            Locale.setDefault(before)
        }
    }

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
        SpendCap.liftsOn = null
        SpendCap.freePeriodMessage = null
        ApiError.paymentsEnabled = false
    }

    @Test
    fun resetDateIsFirstOfNextUtcMonth() {
        assertEquals("October 1, 2026", SpendCap.resetDateText(utc(2026, 9, 30, 23, 30)))
        assertEquals("January 1, 2027", SpendCap.resetDateText(utc(2026, 12, 15)))
        assertEquals(utc(2027, 1, 1), SpendCap.resetDate(utc(2026, 12, 15)))
    }

    @Test
    fun toastNamesTheRefusedAction() {
        val now = utc(2026, 9, 23)
        assertTrue(SpendCap.toastMessage(SpendCap.Action.RECORD, now).contains("start a new recording"))
        assertTrue(SpendCap.toastMessage(SpendCap.Action.UPLOAD, now).contains("upload audio"))
        assertEquals(
            "You've reached your monthly limit on AI use, so you can't start a new recording. " +
                "New AI requests are paused until October 1, 2026.",
            SpendCap.toastMessage(SpendCap.Action.RECORD, now),
        )
        // Payments off: the same words (the web's toast has no free-alpha variant).
        assertEquals(
            "You've reached your monthly limit on AI use, so you can't glean. New AI requests are paused until October 1, 2026.",
            SpendCap.toastMessage(SpendCap.Action.GLEAN, now),
        )
        SpendCap.liftsWithPayment = true
        assertEquals("You've reached your usage limit, so you can't glean until your first payment.", SpendCap.toastMessage(SpendCap.Action.GLEAN, now))
    }

    // The first-visit stories (2026-12-14, the web's PR 910 and the iPhone's PR 912): while payments
    // are on, the limit's message names the day new AI requests are paused until for this account, as the
    // server sent it, month first (Peter, 2026-12-14: only new AI requests pause, not Loore).

    @Test
    fun theMessageNamesTheServersDay() {
        SpendCap.liftsOn = utc(2027, 2, 20)
        assertEquals(
            "You've reached your monthly limit on AI use. New AI requests are paused until February 20, 2027.",
            SpendCap.paidCapMessage(utc(2027, 1, 14)),
        )
        // The toast the app writes for a refused press says the banner's words and date (web `spendCapToastMessage`).
        assertEquals(
            "You've reached your monthly limit on AI use, so you can't start a new recording. " +
                "New AI requests are paused until February 20, 2027.",
            SpendCap.toastMessage(SpendCap.Action.RECORD, utc(2027, 1, 14)),
        )
    }

    @Test
    fun withoutADayOrWithAPastOneTheMonthAsBefore() {
        assertEquals(ApiError.PAID_SPEND_CAP_MESSAGE, SpendCap.paidCapMessage(utc(2027, 1, 14)))
        SpendCap.liftsOn = utc(2027, 1, 1)
        assertEquals(ApiError.PAID_SPEND_CAP_MESSAGE, SpendCap.paidCapMessage(utc(2027, 1, 14)))
        assertEquals("February 1, 2027", SpendCap.resetDateText(utc(2027, 1, 14)))
    }

    @Test
    fun the402CarriesTheDay() {
        ApiError.from(402, "application/json", """{"error":"monthly_spend_limit_reached","message":"m","lifts_on":"2099-02-20"}""")
        assertEquals(utc(2099, 2, 20), SpendCap.liftsOn)
        ApiError.paymentsEnabled = true
        assertEquals("You've reached your monthly limit on AI use. New AI requests are paused until February 20, 2099.", ApiError.spendCapFallbackMessage)
        // A 402 without a day keeps the one known.
        ApiError.from(402, "application/json", """{"error":"monthly_spend_limit_reached","message":"m","lifts_on":null}""")
        assertEquals(utc(2099, 2, 20), SpendCap.liftsOn)
    }

    /** The free alpha's words do not change. */
    @Test
    fun paymentsOffKeepsTheFreeAlphasWords() {
        SpendCap.liftsOn = utc(2099, 2, 20)
        assertEquals(ApiError.DEFAULT_SPEND_CAP_MESSAGE, ApiError.spendCapFallbackMessage)
    }

    // First letters (web `freePeriodMessageOf`): a free period's ceiling is lifted by no payment and
    // reset by no month. The app shows the server's sentence and names the free period in its toasts.

    private val sentence = "You've reached the usage limit of your free period. Write to the person who invited you about it."

    private fun assertNoMonthOrDay(text: String) {
        for (word in listOf("monthly", "resets", "opens again", "paused until", "payment", "January", "February")) {
            assertFalse("$text says $word", text.contains(word))
        }
    }

    @Test
    fun theFreePeriods402IsTheBannerAndTheToastsNameTheFreePeriod() {
        ApiError.paymentsEnabled = true
        SpendCap.liftsOn = utc(2099, 2, 20)
        val error = ApiError.from(
            402, "application/json",
            """{"error":"monthly_spend_limit_reached","message":"$sentence","lifts_on":null,"lifts_with_founder":true}""",
        )
        assertEquals(ApiError.SpendCapReached(sentence), error)
        assertEquals(sentence, SpendCap.freePeriodMessage)
        assertEquals(sentence, ApiError.spendCapFallbackMessage)
        assertEquals(
            "You've reached the usage limit of your free period, so you can't start a new recording.",
            SpendCap.toastMessage(SpendCap.Action.RECORD),
        )
        assertEquals("You've reached the usage limit of your free period, so you can't upload audio.", SpendCap.toastMessage(SpendCap.Action.UPLOAD))
        assertEquals("You've reached the usage limit of your free period, so you can't glean.", SpendCap.toastMessage(SpendCap.Action.GLEAN))
        for (action in SpendCap.Action.entries) assertNoMonthOrDay(SpendCap.toastMessage(action))
        ApiError.paymentsEnabled = false
        assertEquals(sentence, ApiError.spendCapFallbackMessage)
    }

    /** A later 402 for another cap clears it, as the web's interceptor does. */
    @Test
    fun anotherCapsLater402ClearsIt() {
        ApiError.from(402, "application/json", """{"error":"monthly_spend_limit_reached","message":"$sentence","lifts_with_founder":true}""")
        ApiError.from(402, "application/json", """{"error":"monthly_spend_limit_reached","message":"m","lifts_on":"2099-02-20"}""")
        assertEquals(null, SpendCap.freePeriodMessage)
        assertTrue(SpendCap.toastMessage(SpendCap.Action.RECORD).startsWith("You've reached your monthly limit on AI use"))
    }

    @Test
    fun onlyTheFreePeriodsCapCarriesItsSentence() {
        assertEquals(sentence, SpendCap.freePeriodMessage(true, sentence))
        assertEquals(null, SpendCap.freePeriodMessage(false, "m"))
        assertEquals(null, SpendCap.freePeriodMessage(true, ""))
        assertEquals(null, SpendCap.freePeriodMessage(true, null))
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
