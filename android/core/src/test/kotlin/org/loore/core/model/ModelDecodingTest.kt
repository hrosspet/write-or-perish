package org.loore.core.model

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.fixture
import org.loore.core.json.LooreJson

/** Port of `ModelDecodingTests` against the shared fixtures (dashboard, log). */
class ModelDecodingTest {
    private fun user(json: String) = CurrentUser.from(LooreJson.parseObject(json))

    @Test
    fun dashboard() {
        val dashboard = DashboardResponse.parse(fixture("dashboard.json"))
        val user = dashboard.user
        assertEquals(5, user.id)
        assertEquals("seowriter", user.username)
        assertTrue(user.approved)
        assertTrue(user.termsUpToDate)
        assertEquals(Plan.ALPHA, user.plan)
        assertEquals(PrivacyLevel.PRIVATE, user.defaultPrivacyLevel)
        assertEquals(AIUsage.CHAT, user.defaultAIUsage)
        assertNotNull(user.acceptedTermsAt)
        assertEquals("Europe/Prague", user.timezone)
        assertEquals(false, user.craftMode)
        val caps = UserCapabilities.of(user)
        assertTrue(caps.approved)
        assertTrue(caps.voiceModeEnabled)
        assertFalse(caps.isAdmin)
        assertTrue(caps.showsCommons)
    }

    /** `docs/LIVE-CALL.md`: off unless the server says so, and never without voice mode. */
    @Test
    fun aLiveCallOnlyWhereTheServerSaysSo() {
        fun offers(json: String) = UserCapabilities.of(user(json)).liveCall
        assertFalse(offers("""{"id": 9, "voice_mode_enabled": true}"""))
        assertTrue(offers("""{"id": 9, "voice_mode_enabled": true, "live_call": true}"""))
        assertFalse(offers("""{"id": 9, "voice_mode_enabled": false, "live_call": true}"""))
    }

    /** `docs/CIRCLES.md`: no key while Circles is off for everybody. */
    @Test
    fun circlesOnlyWhereTheServerSaysSo() {
        fun on(json: String) = UserCapabilities.of(user(json)).circlesEnabled
        assertFalse(on("""{"id": 9}"""))
        assertFalse(on("""{"id": 9, "circles_enabled": false}"""))
        assertTrue(on("""{"id": 9, "circles_enabled": true}"""))
    }

    @Test
    fun currentUserIsTolerant() {
        val u = user("""{"id": 9, "plan": "enterprise", "default_ai_usage": "none", "craft_mode": null, "prefill_consent": "maybe", "timezone": "Europe/Prague"}""")
        assertEquals("", u.username)
        assertFalse("absent approval must read as not approved", u.approved)
        assertFalse(u.termsUpToDate)
        assertEquals(Plan("enterprise"), u.plan)
        assertEquals(AIUsage.OFF, u.defaultAIUsage)
        assertFalse(AIUsage.OFF.allowsAI)
        assertNull(u.craftMode)
        assertEquals(PrefillConsent("maybe"), u.prefillConsent)
        assertEquals(true, UserCapabilities.of(u, craftModeFallback = true).craftMode)
        assertEquals(false, UserCapabilities.of(u, craftModeFallback = false).craftMode)
    }

    @Test
    fun mistypedFieldsBecomeTheirDefaults() {
        val u = user("""{"id": 3, "username": 42, "approved": "yes", "terms_up_to_date": 1, "timezone": null, "subscription": "x", "glean_sources": {"a": 1}}""")
        assertEquals(3, u.id)
        assertEquals("", u.username)
        assertFalse(u.approved)
        assertFalse(u.termsUpToDate)
        assertEquals("UTC", u.timezone)
        assertNull(u.subscription)
        assertNull(u.gleanSources)
    }

    @Test(expected = IllegalArgumentException::class)
    fun anIdIsRequired() {
        user("""{"username": "seowriter"}""")
    }

    @Test
    fun currentUserIgnoresAnOlderServersDescription() {
        for (value in listOf("\"Field notes\"", "null", "42", """{"x": 1}""")) {
            val u = user("""{"id": 3, "username": "seowriter", "approved": true, "description": $value}""")
            assertEquals(value, 3, u.id)
            assertEquals(value, "seowriter", u.username)
            assertTrue(value, u.approved)
        }
    }

    @Test
    fun capabilitiesPreferServerCraftMode() {
        val caps = UserCapabilities.of(user("""{"id": 1, "craft_mode": false, "approved": true, "share_v1_enabled": true}"""), craftModeFallback = true)
        assertFalse(caps.craftMode)
        assertTrue(caps.showsCommons)
    }

    @Test
    fun paymentsStates() {
        val notLetIn = user("""{"id": 1, "approved": true, "payments_enabled": true, "subscription": {"status": "none", "state": "none", "ai_replies": false}}""")
        assertTrue(notLetIn.notLetIn)
        assertTrue(notLetIn.aiRepliesPaused)
        val failed = user("""{"id": 1, "approved": true, "payments_enabled": true, "subscription": {"status": "past_due", "state": "lapsed", "ai_replies": false}}""")
        assertTrue(failed.paymentFailed)
        assertFalse(failed.notLetIn)
        val off = user("""{"id": 1, "approved": true, "subscription": {"status": "none", "state": "none"}}""")
        assertFalse("payments off: let in", off.notLetIn)
        val blocked = user("""{"id": 1, "approved": false, "account_blocked": true}""")
        assertTrue(blocked.accountBlocked)
    }

    /**
     * The first-visit stories (2026-12-14): a saved entry whose reply the cap skipped says
     * the day the cap resets and, for the free period's, the server's sentence.
     */
    @Test
    fun savedEntriesCarryTheCapsDayAndTheFreePeriodsSentence() {
        val sentence = "You've reached the usage limit of your free period. Write to the person who invited you about it."
        val saved = SaveAsNodeResponse.from(
            LooreJson.parseObject("""{"id": 3, "spend_capped": true, "spend_cap_lifts_on": "2099-03-01"}"""),
        )
        assertEquals(LooreDate.parse("2099-03-01"), saved.spendCapLiftsOn)
        assertNull(saved.freePeriodCapMessage)
        val started = TextmodeStartResponse.from(
            LooreJson.parseObject(
                """{"user_node_id": 7, "spend_capped": true, "spend_cap_lifts_on": null,
                   "spend_cap_lifts_with_founder": true, "spend_cap_message": "$sentence"}""",
            ),
        )
        assertNull(started.spendCapLiftsOn)
        assertEquals(sentence, started.freePeriodCapMessage)
        val savedFree = SaveAsNodeResponse.from(
            LooreJson.parseObject("""{"id": 3, "spend_capped": true, "spend_cap_lifts_with_founder": true, "spend_cap_message": "$sentence"}"""),
        )
        assertEquals(sentence, savedFree.freePeriodCapMessage)
        // Another cap's message, or an empty one, is never taken for the free period's.
        assertNull(user("""{"id": 1, "spend_blocked": true, "spend_cap_message": "m"}""").freePeriodCapMessage)
        assertNull(user("""{"id": 1, "spend_cap_lifts_with_founder": true, "spend_cap_message": ""}""").freePeriodCapMessage)
    }

    @Test
    fun subscriptionTextNamesTheStateNeverHowToPay() {
        val day = LooreDate.parse("2026-11-05T12:00:00Z")
        // Month first (Peter, 2026-12-14), as every date in words the app writes.
        assertEquals("Standard. Renews on November 5, 2026.", SubscriptionState(level = "standard", status = "active", currentPeriodEnd = day).statusText("pro"))
        assertEquals("Supporter trial until November 5, 2026.", SubscriptionState(level = "supporter", status = "trialing", trialEnd = day).statusText("pro"))
        assertEquals("Included with your plan (Alpha).", SubscriptionState(planSetByHand = true).statusText("alpha"))
        assertEquals("No subscription.", SubscriptionState().statusText("free"))
        for (text in listOf(
            SubscriptionState(status = "past_due").statusText("free"),
            SubscriptionState(status = "ended").statusText("free"),
        )) {
            for (word in listOf("$", "subscribe", "Subscribe", "web", "buy", "price")) assertFalse(text, text.contains(word))
        }
    }

    @Test
    fun log() {
        val page = LogPage.parse(fixture("log.json"))
        assertEquals(5, page.nodes.size)
        assertTrue(page.hasMore)
        val cursor = page.nextCursor!!
        assertTrue("the cursor is opaque: <iso>|<id>", cursor.contains("|"))
        val first = page.nodes.first()
        assertEquals(201103, first.id)
        assertEquals(201102, first.threadRootId)
        assertEquals(201125, first.newestNodeId)
        assertEquals("voice", first.promptKey)
        assertTrue(first.hasOriginalAudio)
        assertEquals(NodeType.USER, first.nodeType)
        assertNotNull(first.createdAt)
        assertEquals(1, page.page)
    }

    @Test
    fun aLogCardWithoutItsIdLeavesThePageEmptyAsOnTheIPhone() {
        val page = LogPage.parse("""{"nodes": [{"preview": "no id"}, {"id": 7}], "has_more": "no"}""")
        assertEquals(emptyList<Int>(), page.nodes.map { it.id })
        assertFalse(page.hasMore)
        val ok = LogPage.parse("""{"nodes": [{"id": 7}]}""")
        assertEquals(7, ok.nodes[0].threadRootId)
        assertTrue(ok.nodes[0].canRename)
    }

    @Test
    fun deletedAccountFromItsBody() {
        assertTrue(AccountDeletion.isRestoreLanding("/account-restore"))
        assertTrue(AccountDeletion.isRestoreLanding("https://loore.org/account-restore?next=%2Fprofile"))
        assertFalse(AccountDeletion.isRestoreLanding("/welcome"))
        assertFalse(AccountDeletion.isRestoreLanding(null))
    }
}
