package org.loore.core.model

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.feature.AccountModel
import org.loore.core.json.LooreJson
import org.loore.core.nav.AppRoute
import java.time.Instant
import java.time.ZoneOffset

/**
 * The Beta's free period before payments are possible (PR 916; Peter,
 * 2026-12-14): ports of the iPhone's `FreePeriodTests.testWithoutPaymentsTheNoticeSaysLooreStaysOpen`
 * and `SubscriptionTests.testTheSubscriptionRowBeforePaymentsOpen`. No
 * sentence names a price or a place to buy.
 */
class FreePeriodWithoutPaymentsTest : org.loore.core.StubbedAppTest() {
    private val utc = ZoneOffset.UTC
    private val end: Instant = Instant.parse("2026-12-24T10:00:00Z")

    private fun user(json: String) = CurrentUser.from(LooreJson.parseObject(json))

    private val endedLine = "Your free days have ended. Subscriptions are not open yet, so Loore stays open for you " +
        "until they are. We will tell you before anything changes."
    private val endingLine = "Your free days end on December 24. Subscriptions are not open yet, so Loore stays open " +
        "for you after that until they are."

    @Test
    fun theUserCarriesPaymentsOpenAndKeptOpen() {
        val u = user(
            """{"id": 5, "username": "mara", "plan": "free", "approved": true, "terms_up_to_date": true,
               "payments_enabled": true, "payments_open": false,
               "subscription": {"state": "set_by_hand", "status": "none", "plan_set_by_hand": true, "ai_replies": true},
               "free_period": {"state": "ended", "days": 14, "started_at": "2026-12-10T10:00:00Z",
                               "ends_at": "2026-12-24T10:00:00Z", "ending_soon": false, "kept_open": true, "price": null}}""",
        )
        assertTrue(u.paymentsEnabled)
        assertFalse(u.paymentsOpen)
        assertFalse("kept open: let in", u.notLetIn)
        assertTrue(u.freePeriod!!.keptOpen)
        // An older server sends no `payments_open`: as `payments_enabled`.
        assertTrue(user("""{"id": 5, "payments_enabled": true}""").paymentsOpen)
        assertFalse(user("""{"id": 5}""").paymentsOpen)
        assertFalse("no `kept_open`: false", user("""{"id": 5, "free_period": {"state": "ended"}}""").freePeriod!!.keptOpen)
    }

    @Test
    fun withoutPaymentsTheNoticeSaysLooreStaysOpen() {
        val ended = FreePeriodState(state = "ended", days = 14, endsAt = end, keptOpen = true)
        assertEquals(endedLine, FreePeriodNotice.text(ended, null, null, utc, paymentsOpen = false))
        assertNull("with payments on an ended period is the closed screen", FreePeriodNotice.text(ended, null, null, utc, paymentsOpen = true))
        val lastDays = ended.copy(state = "running", endingSoon = true, keptOpen = false)
        assertEquals(endingLine, FreePeriodNotice.text(lastDays, null, null, utc, paymentsOpen = false))
        assertEquals("payments on: the ordinary line", "Your free period ends on December 24.", FreePeriodNotice.text(lastDays, null, null, utc))
        assertEquals(
            "Your free days end soon. Subscriptions are not open yet, so Loore stays open for you after that until they are.",
            FreePeriodNotice.text(lastDays.copy(endsAt = null), null, null, utc, paymentsOpen = false),
        )
        // Dismissing the last days' line does not hide the one after the end.
        val token = FreePeriodNotice.dismissToken(lastDays)
        assertNotNull(FreePeriodNotice.text(ended, token, null, utc, paymentsOpen = false))
        assertNull(FreePeriodNotice.text(ended, FreePeriodNotice.dismissToken(ended), null, utc, paymentsOpen = false))
        assertEquals("${end.epochSecond}:ended", FreePeriodNotice.dismissToken(ended))
        assertNull("never over a thread", FreePeriodNotice.text(ended, null, AppRoute.Thread(4), utc, paymentsOpen = false))
        assertNull("nor over Voice", FreePeriodNotice.text(ended, null, AppRoute.Voice(), utc, paymentsOpen = false))
        // Ended and not kept open (closed): no line, the not-let-in screen says it.
        assertNull(FreePeriodNotice.text(ended.copy(keptOpen = false), null, null, utc, paymentsOpen = false))
    }

    @Test
    fun theSubscriptionRowBeforePaymentsOpen() {
        val byHand = SubscriptionState(status = "none", state = "set_by_hand", planSetByHand = true, aiReplies = true)
        val running = FreePeriodState(state = "running", days = 14, endsAt = end)
        assertEquals(
            "Your free period runs until December 24. Subscriptions are not open yet.",
            byHand.statusText("free", running, utc, paymentsOpen = false),
        )
        val kept = FreePeriodState(state = "ended", days = 14, endsAt = end, keptOpen = true)
        assertEquals("Subscriptions are not open yet.", byHand.statusText("free", kept, utc, paymentsOpen = false))
        val none = SubscriptionState(status = "none", state = "none", aiReplies = false)
        assertEquals("Subscriptions are not open yet.", none.statusText("free", paymentsOpen = false))
        // Before the start: the days, as with payments on.
        assertTrue(
            none.statusText("free", FreePeriodState(state = "not_started", days = 14), paymentsOpen = false)
                .startsWith("Your 14 free days have not started."),
        )
        // A plan set by hand: as before.
        assertEquals("Included with your plan (Alpha).", byHand.statusText("alpha", paymentsOpen = false))
        // Payments on (the switch day): the ordinary texts.
        assertTrue(byHand.statusText("free", running, utc).startsWith("Your free period runs until December 24. When it ends"))
    }

    /** Account's Subscription row reads `payments_open` from the user. */
    @Test
    fun accountsRowSaysSubscriptionsAreNotOpenYet() {
        app.useForTesting(
            CurrentUser(
                id = 5, username = "mara", approved = true, termsUpToDate = true, paymentsEnabled = true, paymentsOpen = false,
                subscription = SubscriptionState(status = "none", state = "set_by_hand", planSetByHand = true),
                freePeriod = FreePeriodState(state = "ended", endsAt = end, keptOpen = true),
            ),
        )
        val model = AccountModel(app)
        assertEquals("Subscription", model.planLabel)
        assertEquals("Subscriptions are not open yet.", model.planText)
    }

    @Test
    fun noSentenceNamesAPriceOrAPlaceToBuy() {
        val texts = listOf(
            endedLine, endingLine, FreePeriodText.SUBSCRIPTIONS_NOT_OPEN, FreePeriodText.KEPT_OPEN_NOTICE,
            FreePeriodText.endingNoticeNotOpen(end, utc), FreePeriodText.accountRunningNotOpen(end, utc),
        )
        for (text in texts) {
            val lower = text.lowercase()
            for (word in listOf("$", "30", "usd", "price", "http", "loore.org", "stripe", "checkout", "buy", "web")) {
                assertFalse("$text mentions $word", lower.contains(word))
            }
        }
    }
}
