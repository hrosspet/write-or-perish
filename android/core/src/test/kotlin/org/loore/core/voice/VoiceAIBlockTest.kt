package org.loore.core.voice

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.json.LooreJson
import org.loore.core.model.AIUsage
import org.loore.core.nav.AppRoute
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.AppEnvironment

/**
 * Voice mode where AI usage is `none` (server code `ai_usage_none`): the error
 * and availability answers, the Voice screen's decision and the copy shared
 * with the web (port of `VoiceAIBlockTests`).
 */
class VoiceAIBlockTest {
    private fun refusal(body: String, status: Int = 403): ApiError = ApiError.from(status, "application/json", body)

    private fun availability(json: String) = VoiceAvailability.from(LooreJson.parseObject(json))

    @Test
    fun initRefusalCarriesCodeAndScope() {
        val error = refusal("""{"error":"Voice mode needs AI to listen and reply.","code":"ai_usage_none","scope":"account"}""")
        assertEquals(403, error.status)
        assertEquals("ai_usage_none", error.code)
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.ACCOUNT), VoiceAIBlock.from(error, VoiceAIBlock.Scope.THREAD))
        val thread = refusal("""{"error":"x","code":"ai_usage_none","scope":"thread"}""")
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.THREAD), VoiceAIBlock.from(thread, VoiceAIBlock.Scope.ACCOUNT))
    }

    @Test
    fun refusalWithoutScopeUsesTheFallback() {
        val error = refusal("""{"error":"x","code":"ai_usage_none"}""")
        assertEquals(VoiceAIBlock.Scope.THREAD, VoiceAIBlock.from(error, VoiceAIBlock.Scope.THREAD)?.scope)
        assertEquals(VoiceAIBlock.Scope.ACCOUNT, VoiceAIBlock.from(error, VoiceAIBlock.Scope.ACCOUNT)?.scope)
        val odd = refusal("""{"error":"x","code":"ai_usage_none","scope":"galaxy"}""")
        assertEquals(VoiceAIBlock.Scope.ACCOUNT, VoiceAIBlock.from(odd, VoiceAIBlock.Scope.ACCOUNT)?.scope)
    }

    @Test
    fun otherErrorsAreNoBlock() {
        assertNull(VoiceAIBlock.from(refusal("""{"error":"Unauthorized"}"""), VoiceAIBlock.Scope.ACCOUNT))
        assertNull(VoiceAIBlock.from(refusal("""{"error":"monthly_spend_limit_reached"}""", status = 402), VoiceAIBlock.Scope.ACCOUNT))
        assertNull(VoiceAIBlock.from(refusal("""{"error":"x","code":"init_parse_failed"}""", status = 400), VoiceAIBlock.Scope.ACCOUNT))
        assertNull(VoiceAIBlock.from(ApiError.Transport(ApiError.TransportKind.OFFLINE, "offline"), VoiceAIBlock.Scope.ACCOUNT))
        assertNull(VoiceAIBlock.from(IllegalStateException("x"), VoiceAIBlock.Scope.ACCOUNT))
    }

    @Test
    fun theThreadsLengthIsABlockToo() {
        val error = refusal("""{"error":"This thread is too long for another AI reply.","code":"thread_too_long"}""", status = 409)
        val block = VoiceAIBlock.from(error, VoiceAIBlock.Scope.ACCOUNT)
        assertEquals(VoiceAIBlock.threadTooLong("This thread is too long for another AI reply."), block)
        assertTrue(block!!.isThreadTooLong)
        assertEquals("This thread is too long", block.heading)
        assertEquals(VoiceAIBlock.Scope.THREAD, block.scope)
        // No words from the server: the limit's own text.
        assertEquals(org.loore.core.model.ThreadLength.LIMIT_TEXT, VoiceAIBlock.threadTooLong("  ").body)
    }

    @Test
    fun availabilityDecoding() {
        val open = availability("""{"allowed":true}""")
        assertEquals(VoiceAvailability(allowed = true), open)
        assertNull(open.block)

        val closed = availability("""{"allowed":false,"code":"ai_usage_none","scope":"thread","error":"AI usage in this thread is set to None."}""")
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.THREAD), closed.block)
        assertEquals("AI usage in this thread is set to None.", closed.error)

        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.ACCOUNT), availability("""{"allowed":false,"code":"ai_usage_none","scope":"account"}""").block)
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.THREAD), availability("""{"allowed":false,"code":"ai_usage_none"}""").block)

        // Only ai_usage_none (and the thread's length) closes Voice mode; an unknown reason does not.
        assertNull(availability("""{"allowed":false,"code":"something_else"}""").block)
        // A body without "allowed" is read as open.
        assertNull(availability("{}").block)

        val long = availability("""{"allowed":true,"thread_length":"notice"}""")
        assertTrue(long.showsNotice)
        assertNull(long.block)
        assertEquals(true, availability("""{"allowed":false,"code":"thread_too_long","error":"Too long."}""").block?.isThreadTooLong)
    }

    @Test
    fun availabilityPath() {
        assertEquals("/api/voice/availability", ApiPath.VOICE_AVAILABILITY)
        assertEquals(ApiPath.VOICE_AVAILABILITY, ApiPath.canonical(ApiPath.VOICE_AVAILABILITY))
    }

    @Test
    fun freshConversationFollowsTheAccountDefault() {
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.ACCOUNT), VoiceAIBlock.decide(null, AIUsage.OFF, null))
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.ACCOUNT), VoiceAIBlock.decide(null, AIUsage("odd"), null))
        assertNull(VoiceAIBlock.decide(null, AIUsage.CHAT, null))
        assertNull(VoiceAIBlock.decide(null, AIUsage.TRAIN, null))
        // No user loaded yet: the server's init answer is the backstop.
        assertNull(VoiceAIBlock.decide(null, null, null))
    }

    @Test
    fun aThreadFollowsTheServer() {
        val closed = VoiceAvailability(allowed = false, code = "ai_usage_none", scope = "thread")
        assertEquals(VoiceAIBlock(VoiceAIBlock.Scope.THREAD), VoiceAIBlock.decide(12, AIUsage.CHAT, closed))
        // A chat thread continues by voice even when the account default is None.
        assertNull(VoiceAIBlock.decide(12, AIUsage.OFF, VoiceAvailability(allowed = true)))
        // No answer (older server, offline): not blocked; init refuses if it must.
        assertNull(VoiceAIBlock.decide(12, AIUsage.OFF, null))
    }

    @Test
    fun backToTheThreadPopsOnlyOverAThread() {
        assertTrue(VoiceAIBlock.backPops(AppRoute.Thread(4)))
        assertFalse(VoiceAIBlock.backPops(AppRoute.Home))
        assertFalse(VoiceAIBlock.backPops(null))
    }

    @Test
    fun copyMatchesTheWeb() {
        assertEquals("Voice mode needs AI", VoiceAIBlock.TITLE)
        assertEquals(
            "Voice mode needs AI to listen and reply. Your Default AI usage is set to None, so Loore keeps " +
                "your entries away from AI. You can change it in Account settings.",
            VoiceAIBlock(VoiceAIBlock.Scope.ACCOUNT).body,
        )
        assertEquals(
            "Voice mode needs AI to listen and reply. AI usage in this thread is set to None, so Loore keeps " +
                "it away from AI. You can change it when you edit the thread's entries, and the default for new " +
                "entries in Account settings.",
            VoiceAIBlock(VoiceAIBlock.Scope.THREAD).body,
        )
        assertEquals("ai-usage", VoiceAIBlock.ACCOUNT_ANCHOR)
        assertEquals(AppRoute.Account("ai-usage"), AppRoute.parse("/account#ai-usage", AppEnvironment.PRODUCTION))
    }
}
