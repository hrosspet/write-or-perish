package org.loore.core.feature

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.Seen
import org.loore.core.StubbedAppTest
import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel
import org.loore.core.state.PrefKey

/**
 * The Log's plus (Peter, 2026-12-11): Write New Entry for everyone. Without
 * craft mode the form leaves out privacy, AI usage, Agentic Reply and
 * Auto-generate, and sends what they would have been prefilled with; with
 * craft mode it is the form More opened before.
 */
class WriteNewEntryTest : StubbedAppTest() {
    private fun form(craftMode: Boolean): NodeFormModel = NodeFormModel(WriteNewEntry.config(craftMode), app, scope)

    /** The entry's requests (drafts left out: they carry only the typed text). */
    private fun sent(): List<Pair<String, JsonObject?>> =
        backend.seen.filterNot { it.path.startsWith("/api/drafts") }.map { it.call to it.json }

    private fun stubWriting() = backend.stub { r: Seen ->
        when (r.path) {
            "/api/textmode/start" -> json(202, """{"conversation_id":1,"user_node_id":2,"llm_node_id":3}""")
            "/api/nodes/" -> json(201, """{"id":20}""")
            "/api/nodes/20/llm" -> json(202, """{"node_id":21,"status":"pending"}""")
            else -> json(404, """{"error":"No draft"}""")
        }
    }

    /** Sends "hello" from a fresh form and returns what reached the server. */
    private suspend fun send(craftMode: Boolean): List<Pair<String, JsonObject?>> {
        backend.seen.clear()
        val model = form(craftMode)
        model.start()
        model.content = "hello"
        model.submit()
        return sent()
    }

    @Test
    fun withoutCraftModeTheFourControlsAreLeftOut() {
        val simple = WriteNewEntry.config(craftMode = false)
        assertTrue(simple.hidePowerFeatures)
        assertTrue(simple.allowAgenticPrompt)
        assertFalse(form(craftMode = false).showsAgenticToggles)

        val full = WriteNewEntry.config(craftMode = true)
        assertFalse(full.hidePowerFeatures)
        assertTrue(full.allowAgenticPrompt)
        assertTrue(form(craftMode = true).showsAgenticToggles)
        assertNotEquals(WriteNewEntry.formKey(true), WriteNewEntry.formKey(false))
    }

    /** Both forms start from the same prefill: the remembered choices, else the account's defaults and "on". */
    @Test
    fun bothFormsArePrefilledAlike() {
        for (setup in listOf<() -> Unit>(
            {},
            {
                prefs.setString(PrefKey.LAST_PRIVACY_LEVEL, "public")
                prefs.setString(PrefKey.LAST_AI_USAGE, "train")
                prefs.setBool(PrefKey.AGENTIC_REPLY, false)
                prefs.setBool(PrefKey.AUTO_GENERATE, false)
            },
        )) {
            setup()
            val simple = form(craftMode = false).state.value
            val full = form(craftMode = true).state.value
            assertEquals(full.privacy, simple.privacy)
            assertEquals(full.aiUsage, simple.aiUsage)
            assertEquals(full.useAgenticPrompt, simple.useAgenticPrompt)
            assertEquals(full.useAutoGenerate, simple.useAutoGenerate)
        }
        // The last setup: the stored values, not the defaults.
        val s = form(craftMode = false).state.value
        assertEquals(PrivacyLevel.PUBLIC, s.privacy)
        assertEquals(AIUsage.TRAIN, s.aiUsage)
        assertFalse(s.useAgenticPrompt)
        assertFalse(s.useAutoGenerate)
    }

    /** Nothing stored yet: the account's defaults (Private, Chat) with Agentic Reply and Auto-generate on. */
    @Test
    fun withNothingStoredTheEntryStartsAnAgenticThreadWithTheAccountsDefaults() = test {
        stubWriting()
        val simple = send(craftMode = false)
        assertEquals(listOf("POST /api/textmode/start"), simple.map { it.first })
        val body = simple.single().second!!
        assertEquals("hello", body["content"]?.jsonPrimitive?.content)
        assertEquals("private", body["privacy_level"]?.jsonPrimitive?.content)
        assertEquals("chat", body["ai_usage"]?.jsonPrimitive?.content)
        assertEquals(true, body["auto_generate"]?.jsonPrimitive?.boolean)
        assertEquals(simple, send(craftMode = true))
    }

    /** Every stored combination goes out from the simplified form exactly as from the full one. */
    @Test
    fun theSimplifiedFormSendsWhatTheFullFormSendsUntouched() = test {
        stubWriting()
        data class Stored(val privacy: String?, val ai: String?, val agentic: Boolean?, val auto: Boolean?)
        val cases = listOf(
            Stored(null, null, null, null),
            Stored("private", "chat", true, false),
            Stored("private", "chat", false, true),
            Stored("private", "train", false, false),
            Stored("private", "none", true, true),
            Stored("public", "chat", true, true),
            Stored("public", "chat", false, true),
            Stored("circles", "train", false, true),
        )
        val expectedCalls = listOf(
            listOf("POST /api/textmode/start"),
            listOf("POST /api/textmode/start"),
            listOf("POST /api/nodes/", "POST /api/nodes/20/llm"),
            listOf("POST /api/nodes/"),
            listOf("POST /api/nodes/"),
            listOf("POST /api/textmode/start"),
            listOf("POST /api/nodes/"),
            listOf("POST /api/nodes/"),
        )
        cases.forEachIndexed { i, c ->
            listOf(PrefKey.LAST_PRIVACY_LEVEL, PrefKey.LAST_AI_USAGE, PrefKey.AGENTIC_REPLY, PrefKey.AUTO_GENERATE).forEach(prefs::remove)
            c.privacy?.let { prefs.setString(PrefKey.LAST_PRIVACY_LEVEL, it) }
            c.ai?.let { prefs.setString(PrefKey.LAST_AI_USAGE, it) }
            c.agentic?.let { prefs.setBool(PrefKey.AGENTIC_REPLY, it) }
            c.auto?.let { prefs.setBool(PrefKey.AUTO_GENERATE, it) }
            val full = send(craftMode = true)
            val simple = send(craftMode = false)
            assertEquals("case $i ($c)", expectedCalls[i], simple.map { it.first })
            assertEquals("case $i ($c)", full, simple)
            val entry = simple.first().second!!
            assertEquals("case $i", c.privacy ?: "private", entry["privacy_level"]?.jsonPrimitive?.content)
            assertEquals("case $i", c.ai ?: "chat", entry["ai_usage"]?.jsonPrimitive?.content)
        }
    }

    /** The simplified form changes no stored choice: nothing in it can. */
    @Test
    fun theSimplifiedFormLeavesTheStoredChoicesAlone() = test {
        stubWriting()
        prefs.setString(PrefKey.LAST_PRIVACY_LEVEL, "private")
        prefs.setString(PrefKey.LAST_AI_USAGE, "train")
        prefs.setBool(PrefKey.AGENTIC_REPLY, false)
        prefs.setBool(PrefKey.AUTO_GENERATE, true)
        send(craftMode = false)
        assertEquals("private", prefs.string(PrefKey.LAST_PRIVACY_LEVEL))
        assertEquals("train", prefs.string(PrefKey.LAST_AI_USAGE))
        assertEquals(false, prefs.bool(PrefKey.AGENTIC_REPLY))
        assertEquals(true, prefs.bool(PrefKey.AUTO_GENERATE))
    }
}
