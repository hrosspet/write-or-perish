package org.loore.core.feature

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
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

    /**
     * The routes as the server answers them, refusals included: `/api/textmode/start` takes
     * private, anonymous and public (textmode.py), `POST /api/nodes/` private, circles and public.
     */
    private fun stubWriting() = backend.stub { r: Seen ->
        val level = r.json?.get("privacy_level")?.jsonPrimitive?.content
        fun refused(allowed: Set<String>) = level != null && level !in allowed
        when (r.path) {
            "/api/textmode/start" -> if (refused(setOf("private", "anonymous", "public"))) {
                json(400, """{"error":"Invalid privacy_level: $level"}""")
            } else {
                json(202, """{"conversation_id":1,"user_node_id":2,"llm_node_id":3}""")
            }
            "/api/nodes/" -> if (refused(setOf("private", "circles", "public"))) {
                json(400, """{"error":"Invalid privacy_level"}""")
            } else {
                json(201, """{"id":20}""")
            }
            "/api/nodes/20/llm" -> json(202, """{"node_id":21,"status":"pending"}""")
            else -> json(404, """{"error":"No draft"}""")
        }
    }

    private fun clearStored() =
        listOf(PrefKey.LAST_PRIVACY_LEVEL, PrefKey.LAST_AI_USAGE, PrefKey.AGENTIC_REPLY, PrefKey.AUTO_GENERATE).forEach(prefs::remove)

    private fun stored(): List<Any?> =
        listOf(PrefKey.LAST_PRIVACY_LEVEL, PrefKey.LAST_AI_USAGE, PrefKey.AGENTIC_REPLY, PrefKey.AUTO_GENERATE).map { prefs.values[it] }

    private fun defaults(privacy: PrivacyLevel, ai: AIUsage) =
        app.useForTesting(USER.copy(defaultPrivacyLevel = privacy, defaultAIUsage = ai))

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
            Stored("circles", "chat", true, true),
        )
        val expectedCalls = listOf(
            listOf("POST /api/textmode/start"),
            listOf("POST /api/textmode/start"),
            listOf("POST /api/nodes/", "POST /api/nodes/20/llm"),
            listOf("POST /api/nodes/"),
            listOf("POST /api/nodes/"),
            listOf("POST /api/textmode/start"),
            listOf("POST /api/nodes/"),
            // A remembered Circles goes out as the account default, Private: the reply follows.
            listOf("POST /api/nodes/", "POST /api/nodes/20/llm"),
            listOf("POST /api/textmode/start"),
        )
        cases.forEachIndexed { i, c ->
            clearStored()
            c.privacy?.let { prefs.setString(PrefKey.LAST_PRIVACY_LEVEL, it) }
            c.ai?.let { prefs.setString(PrefKey.LAST_AI_USAGE, it) }
            c.agentic?.let { prefs.setBool(PrefKey.AGENTIC_REPLY, it) }
            c.auto?.let { prefs.setBool(PrefKey.AUTO_GENERATE, it) }
            val full = send(craftMode = true)
            val simple = send(craftMode = false)
            assertEquals("case $i ($c)", expectedCalls[i], simple.map { it.first })
            assertEquals("case $i ($c)", full, simple)
            val entry = simple.first().second!!
            // A remembered Circles is no choice: the account default (Private) goes out.
            assertEquals("case $i", c.privacy?.takeUnless { it == "circles" } ?: "private", entry["privacy_level"]?.jsonPrimitive?.content)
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

    /**
     * Review finding 1 (web, 2026-12-11): a form without the controls stores no choice, so a
     * later change of the account's defaults reaches the next entry. Defaults Chat / Public,
     * the simplified form opened and sent; then defaults None / Private: the next entry goes
     * out Private with None. The same for Text mode without craft mode.
     */
    @Test
    fun theSimplifiedFormsStoreNothingSoTheAccountsNewDefaultsReachTheNextEntry() = test {
        stubWriting()
        for (makeConfig in listOf({ WriteNewEntry.config(craftMode = false) }, { TextMode.config(false, false, app) })) {
            clearStored()
            defaults(PrivacyLevel.PUBLIC, AIUsage.CHAT)
            backend.seen.clear()
            val first = NodeFormModel(makeConfig(), app, scope)
            first.start()
            assertEquals(listOf(null, null, null, null), stored())
            first.content = "first"
            first.submit()
            assertEquals("public", sent().first().second!!["privacy_level"]?.jsonPrimitive?.content)
            assertEquals(listOf(null, null, null, null), stored())

            defaults(PrivacyLevel.PRIVATE, AIUsage.OFF)
            backend.seen.clear()
            val next = NodeFormModel(makeConfig(), app, scope)
            next.start()
            next.content = "next"
            next.submit()
            val entry = sent().single { it.first == "POST /api/nodes/" }.second!!
            assertEquals("private", entry["privacy_level"]?.jsonPrimitive?.content)
            assertEquals("none", entry["ai_usage"]?.jsonPrimitive?.content)
            assertEquals(listOf(null, null, null, null), stored())
        }
    }

    /** A choice made in the full form is still read by the simplified one. */
    @Test
    fun aChoiceMadeWithCraftModeOnIsReadWithItOff() = test {
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        val full = form(craftMode = true)
        full.choosePrivacy(PrivacyLevel.PUBLIC)
        full.chooseAIUsage(AIUsage.TRAIN)
        full.useAgenticPrompt = false
        val simple = form(craftMode = false).state.value
        assertEquals(PrivacyLevel.PUBLIC, simple.privacy)
        assertEquals(AIUsage.TRAIN, simple.aiUsage)
        assertFalse(simple.useAgenticPrompt)
    }

    /**
     * Review finding 2: `/api/textmode/start` refuses "circles". A remembered Circles falls
     * back to the account default, or Private when that is Circles too, in every new-entry
     * form, so Send from the simplified form (agentic, Text mode) goes through.
     */
    @Test
    fun aRememberedCirclesFallsBackAndSendGoesThrough() = test {
        stubWriting()
        prefs.setString(PrefKey.LAST_PRIVACY_LEVEL, "circles")
        prefs.setBool(PrefKey.AGENTIC_REPLY, true)
        defaults(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        assertEquals(PrivacyLevel.PUBLIC, form(craftMode = true).privacy)
        assertEquals(listOf("POST /api/textmode/start"), send(craftMode = false).map { it.first })
        assertEquals("public", sent().single().second!!["privacy_level"]?.jsonPrimitive?.content)

        defaults(PrivacyLevel.CIRCLES, AIUsage.CHAT)
        assertEquals(PrivacyLevel.PRIVATE, form(craftMode = false).privacy)
        assertEquals("private", send(craftMode = false).single().second!!["privacy_level"]?.jsonPrimitive?.content)

        // Text mode without craft mode, the same rule.
        val textMode = NodeFormModel(TextMode.config(false, false, app), app, scope)
        assertEquals(PrivacyLevel.PRIVATE, textMode.privacy)
        // A reply still takes its parent's level; an edit keeps the entry's.
        assertEquals(PrivacyLevel.CIRCLES, NodeFormModel(NodeFormConfig(edit = NodeFormConfig.Edit(9, "x", PrivacyLevel.CIRCLES)), app, scope).privacy)
    }

    /** Peter, 2026-12-11: without the privacy control, a public entry says so near Send; a private one says nothing. */
    @Test
    fun theSimplifiedFormSaysWhenTheEntryWillBePublic() {
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        assertNull(form(craftMode = false).hiddenPrivacyNotice)
        defaults(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        assertEquals("This entry will be public.", form(craftMode = false).hiddenPrivacyNotice)
        assertEquals("This entry will be public.", NodeFormModel(TextMode.config(false, false, app), app, scope).hiddenPrivacyNotice)
        // The full form shows the selector instead; a reply and an edit have no such line.
        assertNull(form(craftMode = true).hiddenPrivacyNotice)
        assertNull(NodeFormModel(NodeFormConfig(parentId = 7, hidePowerFeatures = true), app, scope).hiddenPrivacyNotice)
        assertNull(NodeFormModel(NodeFormConfig(edit = NodeFormConfig.Edit(9, "x", PrivacyLevel.PUBLIC), hidePowerFeatures = true), app, scope).hiddenPrivacyNotice)
        // A remembered Public from the full form, the account default private: still said.
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        prefs.setString(PrefKey.LAST_PRIVACY_LEVEL, "public")
        assertEquals("This entry will be public.", form(craftMode = false).hiddenPrivacyNotice)
    }

    /**
     * The first-visit stories (2026-12-14, the web's PR 910): with Auto-generate hidden,
     * "Loore will reply to this entry." above Send exactly when craft mode's toggle would say
     * "AI will reply automatically after you submit.", and when Send does start a reply.
     */
    @Test
    fun aHiddenAutomaticReplyIsSaidInOneLine() = test {
        stubWriting()
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        assertEquals("Loore will reply to this entry.", form(craftMode = false).hiddenReplyNotice)
        val craft = form(craftMode = true)
        assertNull("the toggle shows it", craft.hiddenReplyNotice)
        assertTrue("the same condition the toggle's 'on' text has", craft.showsAgenticToggles && craft.autoGenerateOn)
        // What Send does with that line: the reply is asked for.
        assertEquals(true, send(craftMode = false).single().second!!["auto_generate"]?.jsonPrimitive?.boolean)

        // No reply will come: no line.
        prefs.setBool(PrefKey.AUTO_GENERATE, false)
        assertNull("Auto-generate off", form(craftMode = false).hiddenReplyNotice)
        assertEquals(false, send(craftMode = false).single().second!!["auto_generate"]?.jsonPrimitive?.boolean)
        prefs.remove(PrefKey.AUTO_GENERATE)
        defaults(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        assertNull("a public entry gets no automatic reply", form(craftMode = false).hiddenReplyNotice)
        assertEquals("This entry will be public.", form(craftMode = false).hiddenPrivacyNotice)
        defaults(PrivacyLevel.PRIVATE, AIUsage.OFF)
        assertNull("AI usage None", form(craftMode = false).hiddenReplyNotice)

        // A reply, an edit and Text mode (no Agentic Reply or Auto-generate of its own): no line.
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        assertNull(NodeFormModel(NodeFormConfig(parentId = 7, hidePowerFeatures = true), app, scope).hiddenReplyNotice)
        assertNull(NodeFormModel(NodeFormConfig(edit = NodeFormConfig.Edit(9, "x"), hidePowerFeatures = true), app, scope).hiddenReplyNotice)
        assertNull(NodeFormModel(TextMode.config(false, false, app), app, scope).hiddenReplyNotice)
    }

    /** Review finding 3: with AI usage None and no AI usage control, Record names a place the person can reach. */
    @Test
    fun recordsReasonNamesAccountOrCraftMode() {
        defaults(PrivacyLevel.PRIVATE, AIUsage.OFF)
        assertEquals(NodeFormModel.AI_OFF_REASON_ACCOUNT, form(craftMode = false).audioDisabledReason)
        assertEquals(NodeFormModel.AI_OFF_REASON, form(craftMode = true).audioDisabledReason)
        // None chosen in the full form: only craft mode brings the selector back.
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        prefs.setString(PrefKey.LAST_AI_USAGE, "none")
        assertEquals(NodeFormModel.AI_OFF_REASON_CRAFT, form(craftMode = false).audioDisabledReason)
        // Text mode takes the account default, whatever was remembered.
        defaults(PrivacyLevel.PRIVATE, AIUsage.OFF)
        assertEquals(NodeFormModel.AI_OFF_REASON_ACCOUNT, NodeFormModel(TextMode.config(false, false, app), app, scope).audioDisabledReason)
    }
}
