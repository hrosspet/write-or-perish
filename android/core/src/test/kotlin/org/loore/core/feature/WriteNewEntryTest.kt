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
import org.loore.core.state.DeviceChoices
import org.loore.core.state.PrefKey

/**
 * The Log's plus (Peter, 2026-12-11): Write New Entry for everyone. Without
 * craft mode the form leaves out privacy, AI usage, Agentic Reply and
 * Auto-generate, and sends what they would have been prefilled with; with
 * craft mode it is the form More opened before.
 */
class WriteNewEntryTest : StubbedAppTest() {
    private fun form(craftMode: Boolean): NodeFormModel = NodeFormModel(WriteNewEntry.config(craftMode), app, scope)

    /** The entry's requests (drafts left out: they carry only the typed text), without the random `send_key` (`SendOnceTest`). */
    private fun sent(): List<Pair<String, JsonObject?>> =
        backend.seen.filterNot { it.path.startsWith("/api/drafts") }.map { it.call to it.json?.let { o -> JsonObject(o - "send_key") } }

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

    /** The keys earlier versions stored a new entry's privacy and AI usage under, and the two toggles. */
    private val storedKeys = DeviceChoices.retiredKeys + listOf(PrefKey.AGENTIC_REPLY, PrefKey.AUTO_GENERATE)

    private fun clearStored() = storedKeys.forEach(prefs::remove)

    private fun stored(): List<Any?> = storedKeys.map { prefs.values[it] }

    /** What an earlier version of the app may have left on the phone. */
    private fun storedByAnEarlierVersion(privacy: String, ai: String) {
        prefs.setString("loore_last_privacy_level", privacy)
        prefs.setString("loore_last_ai_usage", ai)
    }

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

    /**
     * Both forms start from the same prefill: the account's default privacy and AI usage (Peter,
     * 2026-12-14: in the simplified view and in craft mode alike, never the last setting used), and
     * the stored Agentic Reply and Auto-generate choices, else "on".
     */
    @Test
    fun bothFormsArePrefilledAlike() {
        for (setup in listOf<() -> Unit>(
            {},
            {
                storedByAnEarlierVersion("public", "train")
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
        // The last setup: the account's defaults, whatever an earlier version stored; the toggles as stored.
        val s = form(craftMode = false).state.value
        assertEquals(PrivacyLevel.PRIVATE, s.privacy)
        assertEquals(AIUsage.CHAT, s.aiUsage)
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

    /**
     * Every combination of the account's defaults and the stored toggles goes out from the
     * simplified form exactly as from the full one (the privacy and AI usage are the account's).
     */
    @Test
    fun theSimplifiedFormSendsWhatTheFullFormSendsUntouched() = test {
        stubWriting()
        data class Setup(val privacy: String?, val ai: String?, val agentic: Boolean?, val auto: Boolean?)
        val cases = listOf(
            Setup(null, null, null, null),
            Setup("private", "chat", true, false),
            Setup("private", "chat", false, true),
            Setup("private", "train", false, false),
            Setup("private", "none", true, true),
            Setup("public", "chat", true, true),
            Setup("public", "chat", false, true),
            Setup("circles", "train", false, true),
            Setup("circles", "chat", true, true),
        )
        val expectedCalls = listOf(
            listOf("POST /api/textmode/start"),
            listOf("POST /api/textmode/start"),
            listOf("POST /api/nodes/", "POST /api/nodes/20/llm"),
            listOf("POST /api/nodes/"),
            listOf("POST /api/nodes/"),
            listOf("POST /api/textmode/start"),
            listOf("POST /api/nodes/"),
            // An account default of Circles goes out as Private: the reply follows.
            listOf("POST /api/nodes/", "POST /api/nodes/20/llm"),
            listOf("POST /api/textmode/start"),
        )
        cases.forEachIndexed { i, c ->
            clearStored()
            defaults(c.privacy?.let(::PrivacyLevel) ?: PrivacyLevel.PRIVATE, c.ai?.let(::AIUsage) ?: AIUsage.CHAT)
            c.agentic?.let { prefs.setBool(PrefKey.AGENTIC_REPLY, it) }
            c.auto?.let { prefs.setBool(PrefKey.AUTO_GENERATE, it) }
            val full = send(craftMode = true)
            val simple = send(craftMode = false)
            assertEquals("case $i ($c)", expectedCalls[i], simple.map { it.first })
            assertEquals("case $i ($c)", full, simple)
            val entry = simple.first().second!!
            // An account default of Circles cannot be sent from a new entry: Private goes out.
            assertEquals("case $i", c.privacy?.takeUnless { it == "circles" } ?: "private", entry["privacy_level"]?.jsonPrimitive?.content)
            assertEquals("case $i", c.ai ?: "chat", entry["ai_usage"]?.jsonPrimitive?.content)
        }
    }

    /** The simplified form changes no stored choice: nothing in it can. */
    @Test
    fun theSimplifiedFormLeavesTheStoredChoicesAlone() = test {
        stubWriting()
        prefs.setBool(PrefKey.AGENTIC_REPLY, false)
        prefs.setBool(PrefKey.AUTO_GENERATE, true)
        send(craftMode = false)
        assertEquals(false, prefs.bool(PrefKey.AGENTIC_REPLY))
        assertEquals(true, prefs.bool(PrefKey.AUTO_GENERATE))
        assertEquals(listOf(null, null), DeviceChoices.retiredKeys.map(prefs::string))
    }

    /**
     * Review finding 1 (web, 2026-12-11), and since 2026-12-14 for the full form too: no form
     * stores a new entry's privacy or AI usage, so a later change of the account's defaults
     * reaches the next entry. Defaults Chat / Public, the form opened and sent; then defaults
     * None / Private: the next entry goes out Private with None. Write New Entry and Text mode,
     * with craft mode off and on.
     */
    @Test
    fun noFormStoresTheSettingsSoTheAccountsNewDefaultsReachTheNextEntry() = test {
        stubWriting()
        for (makeConfig in listOf(
            { WriteNewEntry.config(craftMode = false) }, { TextMode.config(false, false, app) },
            { WriteNewEntry.config(craftMode = true) }, { TextMode.config(true, false, app) },
        )) {
            clearStored()
            defaults(PrivacyLevel.PUBLIC, AIUsage.CHAT)
            backend.seen.clear()
            val first = NodeFormModel(makeConfig(), app, scope)
            first.start()
            // In the full form the person picks in the selector: still nothing is stored.
            if (!first.config.hidePowerFeatures) first.chooseAIUsage(AIUsage.TRAIN)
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

    /**
     * Review of PR 913, finding 2: Text mode's form is kept until it is sent. A person who
     * changes Default privacy in Account and comes back gets the new default in a form whose
     * settings they did not touch: Public → Private, and the entry is sent Private.
     */
    @Test
    fun aKeptUntouchedFormFollowsTheAccountsNewDefaults() = test {
        stubWriting()
        prefs.setBool(PrefKey.AGENTIC_REPLY, true)
        defaults(PrivacyLevel.PUBLIC, AIUsage.TRAIN)
        val kept = NodeFormModel(TextMode.config(false, false, app), app, scope)
        kept.formAppeared()
        kept.start()
        kept.content = "typed before Account"
        assertEquals(PrivacyLevel.PUBLIC, kept.privacy)
        assertEquals("This entry will be public.", kept.hiddenPrivacyNotice)
        // Away to Account (the form leaves the screen), the defaults changed there, and back.
        kept.formDisappeared()
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        kept.formAppeared()
        assertEquals(PrivacyLevel.PRIVATE, kept.privacy)
        assertEquals(AIUsage.CHAT, kept.aiUsage)
        assertNull(kept.hiddenPrivacyNotice)
        backend.seen.clear()
        kept.submit()
        val entry = sent().first().second!!
        assertEquals("private", entry["privacy_level"]?.jsonPrimitive?.content)
        assertEquals("chat", entry["ai_usage"]?.jsonPrimitive?.content)
        assertEquals("typed before Account", entry["content"]?.jsonPrimitive?.content)

        // While the form is on screen, a change of the user reaches it too.
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        val shown = form(craftMode = false)
        shown.formAppeared()
        defaults(PrivacyLevel.PUBLIC, AIUsage.TRAIN)
        assertTrue(eventually { shown.privacy == PrivacyLevel.PUBLIC && shown.aiUsage == AIUsage.TRAIN })
        shown.formDisappeared()
    }

    /** Record opens again once Default AI usage allows it, without sending or restarting. */
    @Test
    fun recordOpensOnceTheDefaultAIUsageAllowsIt() = test {
        defaults(PrivacyLevel.PRIVATE, AIUsage.OFF)
        val kept = NodeFormModel(TextMode.config(false, false, app), app, scope)
        kept.formAppeared()
        assertEquals(NodeFormModel.AI_OFF_REASON_ACCOUNT, kept.audioDisabledReason)
        kept.formDisappeared()
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        kept.formAppeared()
        assertNull(kept.audioDisabledReason)
        kept.formDisappeared()
    }

    /** A value the person picked by hand stays; the other one still follows the account. */
    @Test
    fun aHandPickedValueStaysWhenTheDefaultsChange() = test {
        defaults(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        val full = form(craftMode = true)
        full.formAppeared()
        full.chooseAIUsage(AIUsage.TRAIN)
        full.formDisappeared()
        defaults(PrivacyLevel.PRIVATE, AIUsage.OFF)
        full.formAppeared()
        assertEquals(AIUsage.TRAIN, full.aiUsage)
        assertEquals(PrivacyLevel.PRIVATE, full.privacy)
        full.choosePrivacy(PrivacyLevel.PUBLIC)
        full.formDisappeared()
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        full.formAppeared()
        assertEquals(PrivacyLevel.PUBLIC, full.privacy)
        assertEquals(AIUsage.TRAIN, full.aiUsage)
        full.formDisappeared()
    }

    /** Replies keep following their thread and edits keep the entry's own settings. */
    @Test
    fun repliesAndEditsDoNotFollowTheDefaults() = test {
        backend.stub { r: Seen ->
            if (r.path == "/api/nodes/7") {
                json(200, """{"id":7,"content":"p","privacy_level":"private","ai_usage":"train","reply_ai_usage":"train"}""")
            } else {
                json(404, """{"error":"No draft"}""")
            }
        }
        defaults(PrivacyLevel.PRIVATE, AIUsage.OFF)
        val reply = NodeFormModel(NodeFormConfig(parentId = 7, hidePowerFeatures = true), app, scope)
        reply.formAppeared()
        reply.start()
        assertEquals(PrivacyLevel.PRIVATE, reply.privacy)
        assertEquals(AIUsage.TRAIN, reply.aiUsage)
        val edit = NodeFormModel(NodeFormConfig(edit = NodeFormConfig.Edit(9, "x", PrivacyLevel.PRIVATE, AIUsage.OFF)), app, scope)
        edit.formAppeared()
        reply.formDisappeared()
        edit.formDisappeared()
        defaults(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        reply.formAppeared()
        edit.formAppeared()
        assertEquals(PrivacyLevel.PRIVATE, reply.privacy)
        assertEquals(AIUsage.TRAIN, reply.aiUsage)
        assertEquals(PrivacyLevel.PRIVATE, edit.privacy)
        assertEquals(AIUsage.OFF, edit.aiUsage)
        reply.formDisappeared()
        edit.formDisappeared()
    }

    /** A choice made in the full form is not carried to the next entry, in either form; the toggles still are. */
    @Test
    fun aChoiceMadeWithCraftModeOnIsNotCarriedToTheNextEntry() = test {
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        val full = form(craftMode = true)
        full.choosePrivacy(PrivacyLevel.PUBLIC)
        full.chooseAIUsage(AIUsage.TRAIN)
        full.useAgenticPrompt = false
        for (craftMode in listOf(false, true)) {
            val next = form(craftMode).state.value
            assertEquals(PrivacyLevel.PRIVATE, next.privacy)
            assertEquals(AIUsage.CHAT, next.aiUsage)
            assertFalse(next.useAgenticPrompt)
        }
        assertEquals(listOf(null, null), DeviceChoices.retiredKeys.map(prefs::string))
    }

    /**
     * Review finding 2: `/api/textmode/start` refuses "circles". An account default of Circles
     * (set only through the API) starts a new entry at Private in every new-entry form, so Send
     * from the simplified form (agentic, Text mode) goes through. A Circles an earlier version
     * stored is not read.
     */
    @Test
    fun anAccountDefaultOfCirclesStartsPrivateAndSendGoesThrough() = test {
        stubWriting()
        storedByAnEarlierVersion("circles", "chat")
        prefs.setBool(PrefKey.AGENTIC_REPLY, true)
        defaults(PrivacyLevel.PUBLIC, AIUsage.CHAT)
        assertEquals(PrivacyLevel.PUBLIC, form(craftMode = true).privacy)
        assertEquals(listOf("POST /api/textmode/start"), send(craftMode = false).map { it.first })
        assertEquals("public", sent().single().second!!["privacy_level"]?.jsonPrimitive?.content)

        defaults(PrivacyLevel.CIRCLES, AIUsage.CHAT)
        assertEquals(PrivacyLevel.PRIVATE, form(craftMode = false).privacy)
        assertEquals(PrivacyLevel.PRIVATE, form(craftMode = true).privacy)
        assertEquals("private", send(craftMode = false).single().second!!["privacy_level"]?.jsonPrimitive?.content)

        // Text mode without craft mode, the same rule.
        val textMode = NodeFormModel(TextMode.config(false, false, app), app, scope)
        assertEquals(PrivacyLevel.PRIVATE, textMode.privacy)
        // An edit keeps the entry's level.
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
        // A Public an earlier version stored, the account default private: not read, nothing said.
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        storedByAnEarlierVersion("public", "chat")
        assertNull(form(craftMode = false).hiddenPrivacyNotice)
    }

    /** Review finding 3: with AI usage None and no AI usage control, Record names a place the person can reach. */
    @Test
    fun recordsReasonNamesAccountOrCraftMode() = test {
        defaults(PrivacyLevel.PRIVATE, AIUsage.OFF)
        assertEquals(NodeFormModel.AI_OFF_REASON_ACCOUNT, form(craftMode = false).audioDisabledReason)
        // The account is None: the Account page is the place, also where the selector is there
        // (choosing Chat in it would not help; Peter, 2026-12-14).
        assertEquals(NodeFormModel.AI_OFF_REASON_ACCOUNT, form(craftMode = true).audioDisabledReason)
        // None chosen in the craft form of an account that allows AI: the selector.
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        assertEquals(NodeFormModel.AI_OFF_REASON, form(craftMode = true).also { it.chooseAIUsage(AIUsage.OFF) }.audioDisabledReason)
        defaults(PrivacyLevel.PRIVATE, AIUsage.OFF)
        // Text mode takes the account default too.
        assertEquals(NodeFormModel.AI_OFF_REASON_ACCOUNT, NodeFormModel(TextMode.config(false, false, app), app, scope).audioDisabledReason)
        // A None an earlier version stored is not read: the account's Chat stands, Record is open.
        defaults(PrivacyLevel.PRIVATE, AIUsage.CHAT)
        storedByAnEarlierVersion("private", "none")
        assertNull(form(craftMode = false).audioDisabledReason)
        // A reply without the control under an entry with None: only craft mode brings the selector back.
        backend.stub { r: Seen ->
            if (r.path == "/api/nodes/7") {
                json(200, """{"id":7,"content":"p","privacy_level":"private","ai_usage":"none","reply_ai_usage":"none"}""")
            } else {
                json(404, """{"error":"No draft"}""")
            }
        }
        val reply = NodeFormModel(NodeFormConfig(parentId = 7, hidePowerFeatures = true), app, scope)
        reply.start()
        assertEquals(AIUsage.OFF, reply.aiUsage)
        assertEquals(NodeFormModel.AI_OFF_REASON_CRAFT, reply.audioDisabledReason)
    }
}
