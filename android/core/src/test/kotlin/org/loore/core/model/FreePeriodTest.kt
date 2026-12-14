package org.loore.core.model

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.feature.WelcomeText
import org.loore.core.json.LooreJson
import org.loore.core.nav.AppRoute
import java.time.Instant
import java.time.ZoneOffset

/**
 * The free days (#849) as the Beta walk of 2026-12-12 changed them on the
 * iPhone (#899): Account's Subscription row, the notice before the end, the
 * screen after it; and the Welcome sentence with the Beta's wording (#896).
 * Ports of the iPhone's `FreePeriodTests`, `SubscriptionTests` and
 * `BetaReleaseTests` parts the Android app has. No sentence names a price.
 */
class FreePeriodTest {
    private val utc = ZoneOffset.UTC
    private val end: Instant = Instant.parse("2026-12-24T09:00:00Z")

    private fun user(json: String) = CurrentUser.from(LooreJson.parseObject(json))

    @Test
    fun theUserCarriesItsFreePeriodAndNeverItsPrice() {
        val u = user(
            """{"id": 1, "free_period": {"state": "not_started", "days": "10", "started_at": null, "ends_at": null,
               "ending_soon": false, "price": {"cents": 900, "currency": "usd"},
               "paths": {"letter": "/invitation/abc", "reflection": "/node/7"}}}""",
        )
        assertEquals(FreePeriodState(state = "not_started", days = 10, letterPath = "/invitation/abc"), u.freePeriod)
        assertTrue(u.freePeriod!!.notStarted)
        val running = user("""{"id": 1, "free_period": {"state": "running", "days": 14, "ends_at": "2026-12-24T09:00:00Z", "ending_soon": true}}""")
        assertEquals(FreePeriodState(state = "running", days = 14, endsAt = end, endingSoon = true), running.freePeriod)
        assertNull(user("""{"id": 1}""").freePeriod)
        assertNull(user("""{"id": 1, "free_period": null}""").freePeriod)
        assertEquals("days missing: the server's default", 14, user("""{"id": 1, "free_period": {"state": "ended"}}""").freePeriod?.days)
    }

    /** "Included with your plan (Free)." was the walk's reading while the days ran. */
    @Test
    fun accountsSubscriptionRowSaysWhereTheFreeDaysStand() {
        val byHand = SubscriptionState(state = "set_by_hand", planSetByHand = true)
        val running = FreePeriodState(state = "running", days = 14, endsAt = end, endingSoon = false)
        assertEquals(
            "Your free period runs until December 24. When it ends, Loore offers a subscription. " +
                "Nothing is charged unless you choose it then.",
            byHand.statusText("free", running, utc),
        )
        assertEquals(
            "Your free period runs until its last day. When it ends, Loore offers a subscription. " +
                "Nothing is charged unless you choose it then.",
            byHand.statusText("free", running.copy(endsAt = null), utc),
        )
        val none = SubscriptionState(state = "none")
        assertEquals(
            "Your 14 free days have not started. Your letter and your first reflection are open; the rest of Loore opens when you start them.",
            none.statusText("free", FreePeriodState(state = "not_started"), utc),
        )
        assertEquals("Your 14 free days ended on December 24.", none.statusText("free", FreePeriodState(state = "ended", endsAt = end), utc))
        assertEquals("Your 10 free days ended.", none.statusText("free", FreePeriodState(state = "ended", days = 10), utc))
        // A subscription that runs speaks for itself; without a free period nothing changes.
        val active = SubscriptionState(level = "standard", status = "active", state = "active", currentPeriodEnd = Instant.parse("2026-11-05T12:00:00Z"))
        assertEquals("Standard. Renews on November 5, 2026.", active.statusText("pro", FreePeriodState(state = "ended", endsAt = end), utc))
        assertEquals("Included with your plan (Free).", byHand.statusText("free"))
        assertEquals("No subscription.", none.statusText("free"))
        // Ended, but the account is let in otherwise (a plan set by hand): the plan's line.
        assertEquals("Included with your plan (Free).", byHand.statusText("free", FreePeriodState(state = "ended", endsAt = end), utc))
    }

    @Test
    fun theNoticeShowsFromEndingSoonOnPagesThatAreNotAConversation() {
        val ending = FreePeriodState(state = "running", endsAt = end, endingSoon = true)
        assertEquals("Your free period ends on December 24.", FreePeriodNotice.text(ending, null, null, utc))
        assertEquals("Your free period ends on December 24.", FreePeriodNotice.text(ending, "", AppRoute.Account(), utc))
        assertEquals("Your free period ends soon.", FreePeriodNotice.text(ending.copy(endsAt = null), null, AppRoute.Log, utc))
        // Never over a conversation (web `isConversationPage`).
        assertNull(FreePeriodNotice.text(ending, null, AppRoute.Thread(7), utc))
        assertNull(FreePeriodNotice.text(ending, null, AppRoute.Voice(), utc))
        // Only while the days run, from `ending_soon`.
        assertNull(FreePeriodNotice.text(ending.copy(endingSoon = false), null, null, utc))
        assertNull(FreePeriodNotice.text(ending.copy(state = "ended"), null, null, utc))
        assertNull(FreePeriodNotice.text(null, null, null, utc))
        assertEquals("Subscription", FreePeriodText.NOTICE_LINK)
    }

    /** Dismissed, the notice stays away for that end date; a later period's end shows again. */
    @Test
    fun aDismissalHoldsForItsEndDateOnly() {
        val ending = FreePeriodState(state = "running", endsAt = end, endingSoon = true)
        val token = FreePeriodNotice.dismissToken(ending)
        assertEquals(end.epochSecond.toString(), token)
        assertNull(FreePeriodNotice.text(ending, token, null, utc))
        val later = ending.copy(endsAt = end.plusSeconds(30L * 86_400))
        assertEquals("Your free period ends on January 23.", FreePeriodNotice.text(later, token, null, utc))
        assertNull(FreePeriodNotice.dismissToken(ending.copy(endsAt = null)))
    }

    /** After the end: the web's subscribe page words, with no price or way to buy; anyone else the old line. */
    @Test
    fun theScreenAfterTheEndSaysTheFreeDaysHaveEnded() {
        val ended = user("""{"id": 1, "free_period": {"state": "ended", "ends_at": "2026-12-24T09:00:00Z"}}""")
        assertEquals(
            "Your free days have ended" to
                "Loore opens again as soon as a subscription starts. What you wrote is kept, and you can download it below.",
            NoSubscriptionText.texts(ended),
        )
        assertEquals("Your account has no active subscription yet." to "", NoSubscriptionText.texts(user("""{"id": 1}""")))
        assertEquals(NoSubscriptionText.MESSAGE to "", NoSubscriptionText.texts(null))
    }

    /**
     * After the end the dialog's promise holds ("You can read your letter and your first
     * reflection either way", 2026-12-14): the ended screen says where they stay readable,
     * with no link (the web's letter shows Subscribe then), and looks for a letter only then.
     */
    @Test
    fun afterTheEndTheLetterStaysReadableOnTheWeb() {
        assertEquals(
            "Your letter and your first reflection stay readable on the web, at the link you were sent.",
            FreePeriodText.LETTER_STAYS_READABLE,
        )
        listOf("http", "loore.org", "subscribe", "subscription", "buy", "price", "$").forEach { word ->
            assertFalse(word, FreePeriodText.LETTER_STAYS_READABLE.contains(word, ignoreCase = true))
        }
        assertTrue(NoSubscriptionText.showsLetter(user("""{"id": 1, "free_period": {"state": "ended"}}""")))
        assertFalse(NoSubscriptionText.showsLetter(user("""{"id": 1, "free_period": {"state": "running"}}""")))
        assertFalse(NoSubscriptionText.showsLetter(user("""{"id": 1}""")))
        assertFalse(NoSubscriptionText.showsLetter(null))
    }

    @Test
    fun noSentenceNamesAPriceOrAPlaceToBuy() {
        val sentences = listOf(
            FreePeriodText.accountRunning(end, utc), FreePeriodText.accountNotStarted(14), FreePeriodText.accountEnded(14, end, utc),
            FreePeriodText.endingNotice(end, utc), FreePeriodText.ENDED_TITLE, FreePeriodText.ENDED_LINE, FreePeriodText.NOTICE_LINK,
        )
        sentences.forEach { s ->
            listOf("$", "€", "£", "price", "checkout", "here", "per month", "/pricing").forEach { word ->
                assertFalse("\"$s\" says $word", s.contains(word, ignoreCase = true))
            }
        }
    }

    /** The Welcome screen's sentence (BETA_WORDING, the user's `beta_wording`, #896). */
    @Test
    fun theWelcomeSentenceSaysBetaOnlyWithTheSetting() {
        assertEquals(
            "You're one of the first people here. This is an alpha — things are raw, evolving, alive. Your experience and your feedback shape what Loore becomes.",
            WelcomeText.intro(false),
        )
        assertEquals(
            "You're one of the first people here. Loore is in Beta — still changing. Your experience and your feedback shape what Loore becomes.",
            WelcomeText.intro(true),
        )
        assertTrue(user("""{"id": 1, "beta_wording": true}""").betaWording)
        assertFalse(user("""{"id": 1, "beta_wording": false}""").betaWording)
        assertFalse("an older server means off", user("""{"id": 1}""").betaWording)
        assertFalse(user("""{"id": 1, "beta_wording": null}""").betaWording)
    }
}
