package org.loore.core.model

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.feature.AccountModel
import org.loore.core.json.LooreJson

/**
 * Alpha accounts into the Beta (A.225): a tester's free month that ended
 * before the payment provider is live is kept open; an alpha account on the
 * Beta's waiting list shows the server's sentence. Port of the iPhone's
 * `SubscriptionTests.testAlphaAccountsIntoTheBeta`. Nothing to buy in either.
 */
class AlphaIntoBetaTest : org.loore.core.StubbedAppTest() {
    private fun user(json: String) = CurrentUser.from(LooreJson.parseObject(json))

    private val keptLine = "Your free month as an alpha tester has ended. Subscriptions are not open yet, so Loore " +
        "stays open for you until they are."
    private val waitingLine = "Loore is now in its Beta, and your account is on the waiting list. Your writing is " +
        "saved: you can read it, export it or delete it. AI replies are paused until you are invited."

    @Test
    fun aMonthEndedBeforePaymentsIsKeptOpen() {
        val u = user(
            """{"id": 5, "username": "tess", "plan": "free", "approved": true, "terms_up_to_date": true,
               "payments_enabled": true, "payments_open": false,
               "subscription": {"state": "active", "status": "none", "ai_replies": true, "alpha_tester": true,
                                "free_month_active": true, "free_month_kept_open": true,
                                "free_month_until": "2026-12-01T00:00:00Z"}}""",
        )
        val sub = u.subscription!!
        assertTrue(sub.freeMonthKeptOpen)
        assertFalse(u.notLetIn)
        assertEquals(keptLine, sub.statusText("free", paymentsOpen = false))
        assertEquals(keptLine, SubscriptionState.FREE_MONTH_KEPT_OPEN_TEXT)
    }

    @Test
    fun anAccountOnTheWaitingListShowsTheServersSentence() {
        val u = user(
            """{"id": 6, "username": "bo", "plan": "free", "approved": true, "terms_up_to_date": true,
               "payments_enabled": true, "payments_open": true,
               "subscription": {"state": "lapsed", "status": "none", "ai_replies": false,
                                "waiting_list": true, "waiting_list_message": "$waitingLine"}}""",
        )
        val sub = u.subscription!!
        assertTrue(sub.waitingList)
        assertFalse("lapsed: let in", u.notLetIn)
        assertEquals(waitingLine, sub.statusText("free"))
        assertEquals(waitingLine, sub.statusText("free", paymentsOpen = false))
        app.useForTesting(u)
        assertEquals(waitingLine, AccountModel(app).planText)
    }

    @Test
    fun anOlderServerWithoutTheFieldsIsAsBefore() {
        val older = SubscriptionState.from(LooreJson.parseObject("""{"status": "none", "state": "lapsed", "ai_replies": false}"""))
        assertFalse(older.waitingList || older.freeMonthKeptOpen)
        assertEquals("No subscription.", older.statusText("free"))
    }

    @Test
    fun noSentenceNamesAPriceOrAPlaceToBuy() {
        for (text in listOf(keptLine, waitingLine)) {
            val lower = text.lowercase()
            for (word in listOf("$", "usd", "price", "http", "loore.org", "stripe", "checkout", "buy", "subscribe")) {
                assertFalse("$text mentions $word", lower.contains(word))
            }
        }
    }
}
