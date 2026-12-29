package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.yield
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.mockwebserver.MockResponse
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import org.loore.core.model.AIUsage
import org.loore.core.model.ChosenSettings
import org.loore.core.model.Draft
import org.loore.core.model.NODE_CHAR_CAP
import org.loore.core.model.PrivacyLevel
import org.loore.core.state.DeviceChoices
import org.loore.core.state.PrefKey
import java.time.Instant
import java.time.ZoneOffset
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong

private fun kotlinx.serialization.json.JsonObject.str(key: String) = this[key]?.jsonPrimitive?.content
private fun kotlinx.serialization.json.JsonObject.integer(key: String) = this[key]?.jsonPrimitive?.int
private fun kotlinx.serialization.json.JsonObject.flag(key: String) = this[key]?.jsonPrimitive?.boolean

/** Port of `NodeFormModelTests`: `NodeForm.handleSubmit` against a stubbed backend. */
class NodeFormModelTest : StubbedAppTest() {
    private var captured: NodeFormResult? = null

    private fun form(config: NodeFormConfig): NodeFormModel =
        NodeFormModel(config, app, scope).also { it.onSuccess = { result -> captured = result } }

    private fun stubAll(status: Int, body: String) = backend.stub { json(status, body) }

    @Test
    fun emptyContentIsRequired() = test {
        val model = form(NodeFormConfig(parentId = 7))
        model.content = "   "
        model.submit()
        assertEquals("Content is required.", model.error)
        assertTrue(calls.isEmpty())
    }

    @Test
    fun plainReplyPostsTheNodeAndDeletesTheDraft() = test {
        backend.stub { r ->
            if (r.call == "POST /api/nodes/") json(201, """{"id":42,"content":"hi","node_type":"user","parent_id":7}""")
            else json(200, "{}")
        }
        val model = form(NodeFormConfig(parentId = 7))
        model.contentChanged("", "hi")
        model.submit()
        assertEquals(42, captured?.id)
        assertNull(captured?.awaitLLM)
        assertEquals(7, body("POST /api/nodes/")?.integer("parent_id"))
        assertEquals("hi", body("POST /api/nodes/")?.str("content"))
        assertTrue(eventually { calls.contains("DELETE /api/drafts/") })
    }

    /** A control sends exactly what its label says: Public and Train go out as "public" and "train". */
    @Test
    fun theChosenPrivacyAndAIUsageAreSentAsShown() = test {
        stubAll(201, """{"id":8}""")
        val model = form(NodeFormConfig(parentId = null))
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        model.chooseAIUsage(AIUsage.TRAIN)
        model.content = "for everyone"
        model.submit()
        assertEquals("public", body("POST /api/nodes/")?.str("privacy_level"))
        assertEquals("train", body("POST /api/nodes/")?.str("ai_usage"))
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        model.chooseAIUsage(AIUsage.OFF)
        model.content = "for me"
        model.submit()
        assertEquals("private", body("POST /api/nodes/")?.str("privacy_level"))
        assertEquals("none", body("POST /api/nodes/")?.str("ai_usage"))
    }

    @Test
    fun editWithGeneratedAudioAsksFirstThenSavesTheChoice() = test {
        stubAll(200, """{"node":{"id":9,"content":"new"},"descendants_updated":0}""")
        val model = form(NodeFormConfig(edit = NodeFormConfig.Edit(9, "old", PrivacyLevel.PRIVATE, AIUsage.CHAT, hasGeneratedTTS = true)))
        model.content = "new"
        model.submit()
        assertEquals(NodeFormModel.Dialog.Tts, model.dialog)
        assertTrue(calls.isEmpty())
        model.cancelDialog()
        model.submit(regenerateTts = true)
        assertEquals("new", captured?.editedNode?.content)
        assertEquals(true, body("PUT /api/nodes/9")?.flag("regenerate_tts"))
        assertNull(body("PUT /api/nodes/9")?.get("apply_to_descendants"))
        assertEquals("old", body("PUT /api/nodes/9")?.str("base_content"))
    }

    @Test
    fun editChangingAIUsageOnANodeWithRepliesAsksForScope() = test {
        stubAll(200, """{"node":{"id":9,"content":"same"},"descendants_updated":3}""")
        val model = form(NodeFormConfig(edit = NodeFormConfig.Edit(9, "same", PrivacyLevel.PRIVATE, AIUsage.CHAT, hasChildren = true)))
        model.aiUsage = AIUsage.OFF
        model.submit()
        assertEquals(NodeFormModel.Dialog.Scope, model.dialog)
        model.answerScope(true)
        model.dialogSubmit?.join()
        assertEquals(3, captured?.descendantsUpdated)
        assertEquals(true, body("PUT /api/nodes/9")?.flag("apply_to_descendants"))
        assertEquals("none", body("PUT /api/nodes/9")?.str("ai_usage"))
    }

    @Test
    fun editAboveTheCapIsAnErrorNotASplit() = test {
        val model = form(NodeFormConfig(edit = NodeFormConfig.Edit(9, "x")))
        model.content = "a".repeat(NODE_CHAR_CAP + 1)
        model.submit()
        assertEquals(
            "This entry is 100,001 characters — above the 100,000-character limit. Please move part of it into separate entries.",
            model.error,
        )
        assertFalse(model.dialog == NodeFormModel.Dialog.Split)
    }

    @Test
    fun aNewEntryAboveTheCapAsksToSplitOnce() = test {
        stubAll(201, """{"id":1,"tip_id":3,"split_into":2}""")
        val model = form(NodeFormConfig(parentId = null))
        model.content = "a".repeat(NODE_CHAR_CAP + 5)
        model.submit()
        assertEquals(NodeFormModel.Dialog.Split, model.dialog)
        model.confirmSplit()
        model.dialogSubmit?.join()
        assertEquals(1, captured?.id)
        assertEquals(3, captured?.tipId)
        assertEquals(3, NodeFormModel.splitParts(250_001))
        assertEquals(2, NodeFormModel.splitParts(100_001))
    }

    @Test
    fun aPasteOverTheCapIsHeldForTheSplitDialog() = test {
        val model = form(NodeFormConfig(parentId = null))
        val pasted = "b".repeat(NODE_CHAR_CAP + 10)
        model.contentChanged("", pasted)
        assertEquals("", model.content)
        assertEquals(NodeFormModel.Dialog.Split, model.dialog)
        model.confirmSplit()
        assertEquals(pasted, model.content)
    }

    @Test
    fun replyUnderAPublicNodeAsksOnceAndIsPublic() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/7" -> json(200, """{"id":7,"content":"p","privacy_level":"public","ai_usage":"chat","reply_ai_usage":"chat"}""")
                "GET /api/drafts/" -> json(404, """{"error":"No draft"}""")
                "POST /api/nodes/" -> json(201, """{"id":8}""")
                else -> json(200, "{}")
            }
        }
        val model = form(NodeFormConfig(parentId = 7))
        model.start()
        assertTrue(model.lockPrivacy)
        model.content = "reply"
        model.submit()
        assertEquals(NodeFormModel.Dialog.PublicReply, model.dialog)
        model.answerPublicReply()
        model.dialogSubmit?.join()
        assertEquals(8, captured?.id)
        assertEquals("public", body("POST /api/nodes/")?.str("privacy_level"))
    }

    private fun stubParent(json: String) = backend.stub { r ->
        when (r.call) {
            "GET /api/nodes/7" -> json(200, json)
            "GET /api/drafts/" -> json(404, """{"error":"No draft"}""")
            "POST /api/nodes/" -> json(201, """{"id":8}""")
            else -> json(200, "{}")
        }
    }

    private val ownPublicParents = listOf(
        """{"id":7,"content":"p","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"public","ai_usage":"chat"}""",
        """{"id":7,"content":"p","node_type":"llm","user":{"id":99,"username":"gpt-5"},"parent_user_id":5,"privacy_level":"public","ai_usage":"chat"}""",
    )

    /** A Private reply under one's own Public entry adheres to the form's selection (2026-11-24). */
    @Test
    fun aPrivateReplyUnderOnesOwnPublicNodeIsSentPrivate() = test {
        for (parent in ownPublicParents) {
            backend.seen.clear()
            stubParent(parent)
            prefs.remove(PrefKey.PUBLIC_REPLY_ACK)
            val model = form(NodeFormConfig(parentId = 7))
            model.start()
            assertFalse(model.lockPrivacy)
            assertEquals(PrivacyLevel.PUBLIC, model.privacy)
            model.privacy = PrivacyLevel.PRIVATE
            assertFalse(model.autoGenerateLocked)
            model.content = "for me only"
            model.submit()
            assertNull(model.dialog)
            assertEquals(8, captured?.id)
            assertEquals("private", body("POST /api/nodes/")?.str("privacy_level"))
        }
    }

    @Test
    fun aPublicReplyUnderOnesOwnPublicNodeStillAsks() = test {
        stubParent(ownPublicParents[0])
        val model = form(NodeFormConfig(parentId = 7))
        model.start()
        model.content = "for everyone"
        model.submit()
        assertEquals(NodeFormModel.Dialog.PublicReply, model.dialog)
        assertFalse(calls.contains("POST /api/nodes/"))
        model.answerPublicReply()
        model.dialogSubmit?.join()
        assertEquals(8, captured?.id)
        assertEquals("public", body("POST /api/nodes/")?.str("privacy_level"))
    }

    @Test
    fun underSomeoneElsesPublicNodeTheReplyStaysLockedEvenIfTheHostGuessedOwn() = test {
        stubParent("""{"id":7,"content":"p","node_type":"user","user":{"id":6,"username":"anna"},"privacy_level":"public","ai_usage":"chat"}""")
        val model = form(NodeFormConfig(parentId = 7, parentOwned = true))
        model.start()
        assertTrue(model.lockPrivacy)
        model.privacy = PrivacyLevel.PRIVATE
        assertEquals(PrivacyLevel.PUBLIC, model.effectivePrivacy)
    }

    /** The user's edit wins: a Private and a None picked while the parent is still loading stay, and are sent. */
    @Test
    fun choicesMadeBeforeTheParentLoadsAreKept() = test {
        val gate = CountDownLatch(1)
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/7" -> {
                    gate.await(5, TimeUnit.SECONDS)
                    json(200, ownPublicParents[0])
                }
                "GET /api/drafts/" -> json(404, """{"error":"No draft"}""")
                "POST /api/nodes/" -> json(201, """{"id":8}""")
                else -> json(200, "{}")
            }
        }
        prefs.setString(PrefKey.PUBLIC_REPLY_ACK, "true")
        val model = form(NodeFormConfig(parentId = 7, parentPrivacy = PrivacyLevel.PUBLIC, parentOwned = true))
        val starting = launch { model.start() }
        repeat(100) { if (model.parentPrivacy != PrivacyLevel.PUBLIC) yield() }
        assertFalse(model.lockPrivacy)
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        model.chooseAIUsage(AIUsage.OFF)
        gate.countDown()
        starting.join()
        assertEquals(PrivacyLevel.PRIVATE, model.privacy)
        assertEquals(AIUsage.OFF, model.aiUsage)
        model.content = "for me only"
        model.submit()
        assertEquals(8, captured?.id)
        assertEquals("private", body("POST /api/nodes/")?.str("privacy_level"))
        assertEquals("none", body("POST /api/nodes/")?.str("ai_usage"))
    }

    /** Untouched selectors take the parent's settings; someone else's public parent still pins the reply to public. */
    @Test
    fun theParentsSettingsStillApplyWhereNothingWasChosenOrItIsLocked() = test {
        stubParent("""{"id":7,"content":"p","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"private","ai_usage":"none"}""")
        val untouched = form(NodeFormConfig(parentId = 7))
        untouched.start()
        assertEquals(PrivacyLevel.PRIVATE, untouched.privacy)
        assertEquals(AIUsage.OFF, untouched.aiUsage)

        stubParent("""{"id":7,"content":"p","node_type":"user","user":{"id":6,"username":"anna"},"privacy_level":"public","ai_usage":"chat"}""")
        val theirs = form(NodeFormConfig(parentId = 7))
        theirs.choosePrivacy(PrivacyLevel.PRIVATE)
        theirs.start()
        assertTrue(theirs.lockPrivacy)
        assertEquals(PrivacyLevel.PUBLIC, theirs.effectivePrivacy)
    }

    // The reply's AI usage follows the entry's on its page

    private fun parentFor(replies: String) =
        """{"id":7,"content":"p","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"private","ai_usage":"chat","reply_ai_usage":"$replies"}"""

    private suspend fun NodeFormModel.sentAIUsage(): String? {
        content = "under it"
        submit()
        return body("POST /api/nodes/")?.str("ai_usage")
    }

    @Test
    fun aReplyFollowsTheEntryWhoseAIUsageIsChangedAboveTheForm() = test {
        stubParent(parentFor("chat"))
        val model = form(NodeFormConfig(parentId = 7, replyAIUsage = AIUsage.CHAT, hidePowerFeatures = true))
        model.start()
        model.content = "begun"
        model.replyAIUsageChanged(AIUsage.OFF)
        assertEquals("begun", model.content)
        assertEquals(AIUsage.OFF, model.aiUsage)
        model.replyAIUsageChanged(AIUsage.TRAIN)
        assertEquals(AIUsage.TRAIN, model.aiUsage)
        model.replyAIUsageChanged(AIUsage.OFF)
        assertEquals("none", model.sentAIUsage())
    }

    /** The account's default is Chat: it must not stand in for an entry at None. */
    @Test
    fun aReplyStartsWithWhatThePageHasAlsoWhenItsOwnRequestFails() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/7" -> json(500, """{"error":"boom"}""")
                "GET /api/drafts/" -> json(404, """{"error":"No draft"}""")
                else -> json(201, """{"id":8}""")
            }
        }
        val model = form(NodeFormConfig(parentId = 7, replyAIUsage = AIUsage.OFF))
        model.start()
        assertEquals("none", model.sentAIUsage())
    }

    /** The entry was changed elsewhere: the page still has the older values, and gives them again when it is drawn again. */
    @Test
    fun whatTheFormReadsItselfStandsOverThePagesOlderValue() = test {
        stubParent(parentFor("none"))
        val model = form(NodeFormConfig(parentId = 7, parentPrivacy = PrivacyLevel.PUBLIC, replyAIUsage = AIUsage.CHAT))
        model.start()
        assertEquals(AIUsage.OFF, model.aiUsage)
        model.replyAIUsageChanged(AIUsage.CHAT)
        model.parentPrivacyChanged(PrivacyLevel.PUBLIC)
        assertEquals("none", model.sentAIUsage())
        assertEquals("private", body("POST /api/nodes/")?.str("privacy_level"))
    }

    /** A form that asks for its entry, and gets [answer] only once [meanwhile] has happened. */
    private suspend fun CoroutineScope.answeredLate(
        answer: String, config: NodeFormConfig, meanwhile: (NodeFormModel) -> Unit,
    ): NodeFormModel {
        val gate = CountDownLatch(1)
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/7" -> {
                    gate.await(5, TimeUnit.SECONDS)
                    json(200, answer)
                }
                "GET /api/drafts/" -> json(404, """{"error":"No draft"}""")
                else -> json(201, """{"id":8}""")
            }
        }
        val model = form(config)
        val starting = launch { model.start() }
        assertTrue(eventually { calls.contains("GET /api/nodes/7") })
        meanwhile(model)
        gate.countDown()
        starting.join()
        return model
    }

    @Test
    fun anAnswerFromBeforeTheEditDoesNotUndoIt() = test {
        val model = answeredLate(parentFor("chat"), NodeFormConfig(parentId = 7, replyAIUsage = AIUsage.CHAT)) {
            it.replyAIUsageChanged(AIUsage.OFF)
        }
        assertEquals("none", model.sentAIUsage())
    }

    /** The same for the level: an entry of one's own made private on its page, and somebody else's that became public there. */
    @Test
    fun anAnswerFromBeforeTheEditDoesNotUndoTheLevel() = test {
        fun entry(owner: Int, level: String) =
            """{"id":7,"content":"p","node_type":"user","user":{"id":$owner,"username":"ines"},"privacy_level":"$level","ai_usage":"chat"}"""

        val own = NodeFormConfig(parentId = 7, parentPrivacy = PrivacyLevel.PUBLIC, parentOwned = true)
        val reply = answeredLate(entry(owner = 5, "public"), own) { it.parentPrivacyChanged(PrivacyLevel.PRIVATE) }
        assertEquals(PrivacyLevel.PRIVATE, reply.privacy)
        assertEquals(PrivacyLevel.PRIVATE, reply.parentPrivacy)
        assertFalse(reply.asksPublicReply)

        backend.seen.clear()
        val theirs = NodeFormConfig(parentId = 7, parentPrivacy = PrivacyLevel.CIRCLES, parentOwned = false)
        val answer = answeredLate(entry(owner = 6, "circles"), theirs) { it.parentPrivacyChanged(PrivacyLevel.PUBLIC) }
        assertTrue(answer.lockPrivacy)
        assertEquals(PrivacyLevel.PUBLIC, answer.effectivePrivacy)
        assertTrue(answer.asksPublicReply)
    }

    @Test
    fun aChoiceForTheReplyWinsUntilItsDraftIsDiscarded() = test {
        stubParent(parentFor("chat"))
        val chosen = form(NodeFormConfig(parentId = 7, replyAIUsage = AIUsage.CHAT))
        chosen.start()
        chosen.chooseAIUsage(AIUsage.TRAIN)
        chosen.replyAIUsageChanged(AIUsage.OFF)
        assertEquals(AIUsage.TRAIN, chosen.aiUsage)

        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/7" -> json(200, parentFor("chat"))
                "GET /api/drafts/" -> json(200, """{"id":3,"content":"begun","privacy_level":null,"ai_usage":"train"}""")
                else -> json(200, "{}")
            }
        }
        val kept = form(NodeFormConfig(parentId = 7, replyAIUsage = AIUsage.CHAT))
        kept.start()
        kept.replyAIUsageChanged(AIUsage.OFF)
        assertEquals(AIUsage.TRAIN, kept.aiUsage)
        kept.discardDraft()
        assertEquals("the entry's, as it is now", AIUsage.OFF, kept.aiUsage)
    }

    /** The form's request for the parent failed: the host's knowledge decides. */
    @Test
    fun whenTheParentCannotBeLoadedTheHostsOwnershipDecides() = test {
        backend.stub { r ->
            if (r.path == "/api/nodes/7") json(500, """{"error":"boom"}""") else json(404, """{"error":"No draft"}""")
        }
        for (owned in listOf(true, false)) {
            val model = form(NodeFormConfig(parentId = 7, parentPrivacy = PrivacyLevel.PUBLIC, parentOwned = owned))
            model.start()
            assertEquals(!owned, model.lockPrivacy)
        }
    }

    @Test
    fun writeNewEntryAgenticStartsATextmodeThread() = test {
        stubAll(202, """{"conversation_id":1,"user_node_id":2,"llm_node_id":3}""")
        prefs.setBool(PrefKey.AGENTIC_REPLY, true)
        prefs.setBool(PrefKey.AUTO_GENERATE, false)
        val model = form(NodeFormConfig(parentId = null, allowAgenticPrompt = true))
        model.aiUsage = AIUsage.CHAT
        model.content = "hello"
        model.submit()
        assertEquals(2, captured?.id)
        assertEquals(3, captured?.awaitLLM)
        assertEquals(false, body("POST /api/textmode/start")?.flag("auto_generate"))
    }

    /** An agentic entry above the cap goes to /textmode/start too, which splits it and replies under its last part. */
    @Test
    fun writeNewEntryAgenticAboveTheCapStartsATextmodeThreadWithAReply() = test {
        backend.stub { r ->
            if (r.path == "/api/textmode/start") json(202, """{"conversation_id":1,"user_node_id":2,"tip_id":4,"llm_node_id":5}""")
            else json(200, "{}")
        }
        prefs.setBool(PrefKey.AGENTIC_REPLY, true)
        prefs.setBool(PrefKey.AUTO_GENERATE, true)
        val model = form(NodeFormConfig(parentId = null, allowAgenticPrompt = true))
        model.aiUsage = AIUsage.CHAT
        val long = "line\n".repeat(NODE_CHAR_CAP / 2)
        model.content = long
        model.submit()
        assertEquals(NodeFormModel.Dialog.Split, model.dialog)
        model.confirmSplit()
        model.dialogSubmit?.join()
        assertEquals(2, captured?.id)
        assertEquals(5, captured?.awaitLLM)
        assertEquals(4, captured?.tipId)
        assertEquals(long, body("POST /api/textmode/start")?.str("content"))
        assertEquals(true, body("POST /api/textmode/start")?.flag("auto_generate"))
        assertFalse(calls.contains("POST /api/nodes/"))
    }

    @Test
    fun writeNewEntryWithoutAgenticButAutoGenerateRequestsAReply() = test {
        backend.stub { r ->
            when (r.path) {
                "/api/nodes/" -> json(201, """{"id":20}""")
                "/api/nodes/20/llm" -> json(202, """{"node_id":21,"status":"pending"}""")
                else -> json(200, "{}")
            }
        }
        prefs.setBool(PrefKey.AGENTIC_REPLY, false)
        prefs.setBool(PrefKey.AUTO_GENERATE, true)
        val model = form(NodeFormConfig(parentId = null, allowAgenticPrompt = true))
        model.aiUsage = AIUsage.CHAT
        model.content = "hello"
        model.submit()
        assertEquals(21, captured?.id)
        assertEquals(21, captured?.awaitLLM)
        assertEquals("textmode", body("POST /api/nodes/20/llm")?.str("source_mode"))
    }

    @Test
    fun writeNewEntryAboveTheCapAsksForTheReplyUnderItsLastPart() = test {
        backend.stub { r ->
            when (r.path) {
                "/api/nodes/" -> json(201, """{"id":20,"tip_id":22,"split_into":3}""")
                "/api/nodes/22/llm" -> json(202, """{"node_id":23,"status":"pending"}""")
                else -> json(200, "{}")
            }
        }
        prefs.setBool(PrefKey.AGENTIC_REPLY, false)
        prefs.setBool(PrefKey.AUTO_GENERATE, true)
        val model = form(NodeFormConfig(parentId = null, allowAgenticPrompt = true))
        model.aiUsage = AIUsage.CHAT
        model.content = "line\n".repeat(NODE_CHAR_CAP / 2)
        model.submit()
        model.confirmSplit()
        model.dialogSubmit?.join()
        assertEquals(23, captured?.id)
        assertEquals(23, captured?.awaitLLM)
        assertNotNull(body("POST /api/nodes/22/llm"))
        assertFalse(calls.contains("POST /api/nodes/20/llm"))
    }

    @Test
    fun aPlainFormNeverAutoGenerates() = test {
        stubAll(201, """{"id":20}""")
        prefs.setBool(PrefKey.AUTO_GENERATE, true)
        val model = form(NodeFormConfig(parentId = null))
        assertFalse(model.useAutoGenerate)
        model.content = "hello"
        model.submit()
        assertEquals(20, captured?.id)
        assertFalse(calls.any { it.endsWith("/llm") })
    }

    @Test
    fun customSubmitTakesOverAndDeletesTheDraft() = test {
        var got: NodeFormSubmission? = null
        stubAll(200, "{}")
        val model = form(
            NodeFormConfig(parentId = null, submitOverride = { submission ->
                got = submission
                NodeFormResult(id = 5, userNodeId = 5, llmNodeId = 6, llmError = "refused")
            }),
        )
        assertEquals(AIUsage.CHAT, model.aiUsage) // the account default
        model.contentChanged("", "typed")
        model.submit()
        assertEquals("typed", got?.content)
        assertEquals(6, captured?.llmNodeId)
        assertTrue(eventually { calls.contains("DELETE /api/drafts/") })
        assertEquals("refused", app.toasts.toasts.value.last().message)
    }

    /**
     * Peter, 2026-12-14: a new entry starts from the account's defaults, also in the full form;
     * what was chosen in the last one is neither stored nor read (web `NodeForm`, 1526bf74).
     */
    @Test
    fun freshEntriesStartFromTheAccountsDefaultsNotTheLastChoice() = test {
        val model = form(NodeFormConfig(parentId = null))
        assertEquals(PrivacyLevel.PRIVATE, model.privacy)
        assertEquals(AIUsage.CHAT, model.aiUsage)
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        model.chooseAIUsage(AIUsage.TRAIN)
        assertEquals(listOf(null, null), DeviceChoices.retiredKeys.map(prefs::string))
        val again = form(NodeFormConfig(parentId = null))
        assertEquals(PrivacyLevel.PRIVATE, again.privacy)
        assertEquals(AIUsage.CHAT, again.aiUsage)
        // A value an earlier version stored is not read either.
        prefs.setString("loore_last_privacy_level", "public")
        prefs.setString("loore_last_ai_usage", "train")
        assertEquals(PrivacyLevel.PRIVATE, form(NodeFormConfig(parentId = null)).privacy)
        assertEquals(AIUsage.CHAT, form(NodeFormConfig(parentId = null)).aiUsage)
        // The account's defaults changed: the next entry starts there.
        app.useForTesting(USER.copy(defaultPrivacyLevel = PrivacyLevel.PUBLIC, defaultAIUsage = AIUsage.OFF))
        val next = form(NodeFormConfig(parentId = null))
        assertEquals(PrivacyLevel.PUBLIC, next.privacy)
        assertEquals(AIUsage.OFF, next.aiUsage)
        // An edit shows the entry's own settings.
        val edit = form(NodeFormConfig(edit = NodeFormConfig.Edit(9, "x", PrivacyLevel.PRIVATE, AIUsage.TRAIN)))
        assertEquals(PrivacyLevel.PRIVATE, edit.privacy)
        assertEquals(AIUsage.TRAIN, edit.aiUsage)
    }

    @Test
    fun draftTimeAgo() {
        val now = Instant.now()
        assertEquals("just now", DraftAutosaver.timeAgo(now.minusSeconds(10), now))
        assertEquals("10m ago", DraftAutosaver.timeAgo(now.minusSeconds(600), now))
        assertEquals("2h ago", DraftAutosaver.timeAgo(now.minusSeconds(7300), now))
    }

    // An edit draft older than the entry's last change (#761)

    private val olderDraftJSON =
        """{"id":3,"content":"- [ ] milk\n- [ ] eggs","node_id":9,"updated_at":"2026-11-20T14:03:00Z","older_than_entry":true,"entry_updated_at":"2026-11-21T09:12:00Z"}"""

    /** The entry as the thread page shows it: the checkbox ticked after the edit was left. */
    private fun editForm(draftJSON: String, entry: String = "- [x] milk"): NodeFormModel {
        val node = buildJsonObject {
            put("id", 9)
            put("content", entry)
            put("node_type", "user")
            put("user", buildJsonObject { put("id", 5); put("username", "seowriter") })
            put("privacy_level", "private")
            put("ai_usage", "chat")
            put("child_count", 0)
        }.toString()
        backend.stub { r ->
            when {
                r.call == "GET /api/drafts/" -> json(200, draftJSON)
                // The form reads the entry when it opens (#799 review): as the page has it.
                r.call == "GET /api/nodes/9" -> json(200, node)
                r.method == "PUT" -> json(200, """{"node":{"id":9,"content":"saved"},"descendants_updated":0}""")
                else -> json(200, """{"id":5,"content":"saved","updated_at":"2026-11-22T10:00:00Z"}""")
            }
        }
        return NodeFormModel(NodeFormConfig(edit = NodeFormConfig.Edit(9, entry, PrivacyLevel.PRIVATE, AIUsage.CHAT)), app, scope)
    }

    /** What the deletions named, without the form's own name and count. */
    private fun deleteQueries(): List<String> = backend.seen.filter { it.method == "DELETE" }
        .map { it.query.orEmpty().split("&").filterNot { "form_key=" in it || "revision=" in it }.joinToString("&") }

    @Test
    fun anEditDraftOlderThanTheEntryIsOfferedNotLoaded() = test {
        val model = editForm(olderDraftJSON)
        model.start()
        assertEquals("the entry's newer text", "- [x] milk", model.content)
        assertEquals("- [ ] milk\n- [ ] eggs", model.olderDraft?.content)
        assertFalse(model.hasDraft)
        assertTrue(model.canUseOlderDraft)
        assertFalse("the person's text stays on the server", calls.any { it.startsWith("DELETE") })
    }

    @Test
    fun usingTheOlderEditMakesItTheFormsText() = test {
        val model = editForm(olderDraftJSON)
        model.start()
        model.useOlderDraft()
        assertEquals("- [ ] milk\n- [ ] eggs", model.content)
        assertNull(model.olderDraft)
        assertTrue(model.hasDraft)
        // Saved as the newest draft first, then its older row goes.
        assertTrue("${deleteQueries()}", eventually { deleteQueries() == listOf("node_id=9&draft_id=3") })
        assertEquals("- [ ] milk\n- [ ] eggs", body("POST /api/drafts/")?.str("content"))
        val post = backend.seen.indexOfFirst { it.method == "POST" }
        val delete = backend.seen.indexOfFirst { it.method == "DELETE" }
        assertTrue(post in 0 until delete)
    }

    @Test
    fun discardingTheOlderEditDeletesOnlyItsRow() = test {
        val model = editForm(olderDraftJSON)
        model.start()
        model.discardOlderDraft()
        assertNull(model.olderDraft)
        assertTrue("${deleteQueries()}", eventually { deleteQueries() == listOf("node_id=9&draft_id=3") })
        assertEquals("- [x] milk", model.content)
    }

    /** What the server answers after the person typed next to the older edit (#766). */
    private val typedNextToOlder =
        """{"id":4,"content":"- [x] milk\n- [x] bread","node_id":9,"updated_at":"2026-11-22T10:00:00Z","older_draft":{"id":3,"content":"- [ ] milk\n- [ ] eggs","updated_at":"2026-11-20T14:03:00Z"},"entry_updated_at":"2026-11-21T09:12:00Z"}"""

    @Test
    fun theOlderEditSurvivesTypingClosingAndReopening() = test {
        val model = editForm(olderDraftJSON)
        model.start()
        model.contentChanged("- [x] milk", "- [x] milk\n- [x] bread")
        assertFalse(model.canUseOlderDraft)
        model.useOlderDraft()
        assertEquals("typed text is never replaced", "- [x] milk\n- [x] bread", model.content)
        assertNotNull(model.olderDraft)
        model.drafts.flush() // the form closes
        assertEquals("- [x] milk\n- [x] bread", body("POST /api/drafts/")?.str("content"))
        assertTrue("nothing deletes the older edit", deleteQueries().isEmpty())

        val reopened = editForm(typedNextToOlder)
        reopened.start()
        assertEquals("the typed text loads", "- [x] milk\n- [x] bread", reopened.content)
        assertTrue(reopened.hasDraft)
        assertEquals(3, reopened.olderDraft?.id)
        assertEquals("- [ ] milk\n- [ ] eggs", reopened.olderDraft?.content)
        assertFalse("never replaces the typed text", reopened.canUseOlderDraft)
    }

    @Test
    fun discardingAsksOnlyForALongText() = test {
        val model = editForm(typedNextToOlder)
        model.start()
        val long = "x".repeat(NodeFormModel.ASK_BEFORE_DISCARD_CHARS + 1)
        model.contentChanged(model.content, long)
        model.discardPressed()
        assertEquals(NodeFormModel.Dialog.Discard, model.dialog)
        model.cancelDialog() // "Keep it"
        assertEquals(long, model.content)
        assertTrue(deleteQueries().isEmpty())
        model.discardPressed()
        model.answerDiscard()
        assertNull(model.dialog)
        assertEquals("- [x] milk", model.content)

        model.contentChanged(model.content, "x".repeat(NodeFormModel.ASK_BEFORE_DISCARD_CHARS))
        model.discardPressed()
        assertNull(model.dialog)
        assertEquals("- [x] milk", model.content)
    }

    @Test
    fun discardingTheTypedDraftKeepsTheOlderEdit() = test {
        val model = editForm(typedNextToOlder)
        model.start()
        model.discardDraft()
        assertEquals("- [x] milk", model.content)
        assertNotNull(model.olderDraft)
        assertTrue(model.canUseOlderDraft)
        assertTrue("${deleteQueries()}", eventually { deleteQueries() == listOf("node_id=9&draft_id=4") })
    }

    @Test
    fun aDraftNewerThanTheEntryLoadsAsBefore() = test {
        val model = editForm("""{"id":3,"content":"- [x] milk\n- [ ] eggs","node_id":9,"updated_at":"2026-11-22T09:00:00Z"}""")
        model.start()
        assertEquals("- [x] milk\n- [ ] eggs", model.content)
        assertTrue(model.hasDraft)
        assertNull(model.olderDraft)
    }

    @Test
    fun anOlderDraftWithTheEntrysOwnTextIsNotOffered() = test {
        val model = editForm("""{"id":3,"content":"- [x] milk","node_id":9,"updated_at":"2026-11-20T14:03:00Z","older_than_entry":true}""")
        model.start()
        assertNull(model.olderDraft)
        assertFalse(model.hasDraft)
        assertEquals("- [x] milk", model.content)
    }

    /** Save with the older edit on screen keeps the entry's text and clears the drafts the form showed. */
    @Test
    fun savingTheEditClearsTheEntrysDraft() = test {
        val model = editForm(olderDraftJSON)
        model.start()
        model.submit()
        assertEquals("- [x] milk", body("PUT /api/nodes/9")?.str("content"))
        assertTrue("${deleteQueries()}", eventually { deleteQueries() == listOf("node_id=9&draft_id=3") })
        assertNull(model.olderDraft)
    }

    @Test
    fun theOlderEditsNoticeSaysWhenEachWasMade() {
        val draft = Draft.from(LooreJson.parseObject(olderDraftJSON))
        assertTrue(draft.olderThanEntry)
        val older = draft.asOlder()
        val open = ChosenSettings(PrivacyLevel.PUBLIC, AIUsage.TRAIN)
        assertEquals(
            "Your unsaved edit from 2026/11/20 14:03. The entry changed after it (2026/11/21 09:12), " +
                "so the form shows the entry as it is now.",
            NodeFormModel.olderDraftNotice(older, draft.entryUpdatedAt, isEdit = true, formShowsNewerText = false, shown = open, zone = ZoneOffset.UTC),
        )
        val typed = Draft.from(LooreJson.parseObject(typedNextToOlder))
        assertFalse(typed.olderThanEntry)
        val kept = typed.olderDraft!!
        assertEquals(
            "Your unsaved edit from 2026/11/20 14:03. The entry changed after it (2026/11/21 09:12), " +
                "so the form shows what you typed since.",
            NodeFormModel.olderDraftNotice(kept, typed.entryUpdatedAt, isEdit = true, formShowsNewerText = true, shown = open, zone = ZoneOffset.UTC),
        )
        // Any other draft of the place.
        val other = Draft.OlderEdit(6, "x", draft.updatedAt, version = "6-x")
        assertEquals(
            "An older draft from 2026/11/20 14:03, not sent. Copy what you need into the form.",
            NodeFormModel.olderDraftNotice(other, null, isEdit = false, formShowsNewerText = true, shown = open, zone = ZoneOffset.UTC),
        )
        val plain = Draft.from(LooreJson.parseObject("""{"id":4,"content":"x"}"""))
        assertFalse(plain.olderThanEntry)
        assertNull(plain.entryUpdatedAt)
        assertNull(plain.olderDraft)
    }

    /** A copied text gets the form's settings. */
    @Test
    fun theNoticeSaysWhichStricterSettingsWereChosen() {
        fun said(chosen: Pair<PrivacyLevel?, AIUsage?>, shown: Pair<PrivacyLevel, AIUsage>, isEdit: Boolean = false) = NodeFormModel.olderDraftNotice(
            Draft.OlderEdit(6, "x", null, chosen.first, chosen.second, version = "6-x"), null, isEdit, formShowsNewerText = true,
            shown = ChosenSettings(shown.first, shown.second),
        ).substringAfter("Copy what you need into the form.")
        val open = PrivacyLevel.PUBLIC to AIUsage.TRAIN
        assertEquals(" It was set to Private.", said(PrivacyLevel.PRIVATE to null, open))
        assertEquals(" It was set to AI usage None.", said(null to AIUsage.OFF, open))
        assertEquals(" It was set to Private and AI usage None.", said(PrivacyLevel.PRIVATE to AIUsage.OFF, open, isEdit = true))
        assertEquals(" It was set to Circles and AI usage Chat.", said(PrivacyLevel.CIRCLES to AIUsage.CHAT, open))
        assertEquals(" It was set to AI usage None.", said(PrivacyLevel.PUBLIC to AIUsage.OFF, PrivacyLevel.PRIVATE to AIUsage.CHAT))
        assertEquals("", said(PrivacyLevel.PRIVATE to AIUsage.CHAT, PrivacyLevel.PRIVATE to AIUsage.OFF))
        assertEquals("", said(null to null, open))
        // One that is the text of a recording: what that has, chosen by hand or not.
        val spoken = Draft.OlderEdit(6, "x", null, version = "6-x", sessionId = "s1", recorded = ChosenSettings(PrivacyLevel.PRIVATE, AIUsage.OFF))
        val notice = NodeFormModel.olderDraftNotice(spoken, null, isEdit = false, formShowsNewerText = true, ChosenSettings(open.first, open.second))
        assertTrue(notice, notice.endsWith(" It was set to Private and AI usage None."))
    }

    /** The marks of other languages (A.260) aren't shown on the page: the form opens the text that has them. */
    @Test
    fun theEditFormOpensTheTextWithLanguageMarks() = test {
        val raw = "You wrote <lang cs>řeka</lang>."
        backend.stub { r ->
            when {
                r.method == "PUT" -> json(200, """{"node":{"id":9,"content":"saved"},"descendants_updated":0}""")
                r.path.contains("/drafts/") -> json(404, """{"error":"No draft found"}""")
                else -> json(200, """{"id":9,"content":"You wrote řeka.","raw_content":"$raw","privacy_level":"private","ai_usage":"chat"}""")
            }
        }
        val model = form(NodeFormConfig(edit = NodeFormConfig.Edit(9, "You wrote řeka.", PrivacyLevel.PRIVATE, AIUsage.CHAT)))
        model.start()
        assertEquals(raw, model.content)
        model.content = "$raw Yes."
        model.submit()
        assertEquals(raw, body("PUT /api/nodes/9")?.str("base_content"))
        assertEquals("$raw Yes.", body("PUT /api/nodes/9")?.str("content"))
    }

    /** An edit refused because the entry changed elsewhere keeps the text and saves it as a draft (#799). */
    @Test
    fun anEditRefusedForANewerVersionKeepsTheText() = test {
        backend.stub { r ->
            if (r.method == "PUT") json(409, """{"error":"changed","code":"content_changed"}""")
            else json(200, """{"id":5,"content":"mine"}""")
        }
        val model = form(NodeFormConfig(edit = NodeFormConfig.Edit(9, "old", PrivacyLevel.PRIVATE, AIUsage.CHAT)))
        model.content = "mine"
        model.submit()
        assertEquals(NodeFormModel.NEWER_ENTRY_EDIT_MESSAGE, model.error)
        assertTrue(model.state.value.newerVersion)
        assertEquals("mine", model.content)
        assertTrue(eventually { body("POST /api/drafts/")?.str("content") == "mine" })
        assertEquals("old", body("POST /api/drafts/")?.str("base_content"))
    }

    /** A public entry that quotes a private one is refused: the dialog lists the quoted entries. */
    @Test
    fun quotesNotPublicOpensItsDialog() = test {
        backend.stub {
            json(409, """{"error":"Make it public first","code":"quotes_not_public","quoted":[{"id":3,"can_open":true,"preview":"A thought"},{"id":4,"can_open":false}]}""")
        }
        val model = form(NodeFormConfig(parentId = null))
        model.choosePrivacy(PrivacyLevel.PUBLIC)
        model.content = "{quote:3}"
        model.submit()
        val refusal = (model.dialog as NodeFormModel.Dialog.QuotesRefused).refusal
        assertEquals("Make it public first", refusal.message)
        assertEquals(listOf("A thought", "An entry you can't open (#4). Remove its quote to publish."), refusal.quoted.map { it.rowText })
        assertEquals("{quote:3}", model.content)
    }
}

/** Port of `DraftAutosaverTests`: the draft survives the form leaving the screen. */
class DraftAutosaverTest : StubbedAppTest() {
    private val postedContents: List<String>
        get() = backend.seen.filter { it.method == "POST" }.mapNotNull { it.json?.str("content") }

    @Test
    fun leavingTheScreenSavesTheTextStillInTheDebounce() = test {
        backend.stub { json(200, """{"id":1,"content":"typed"}""") }
        val drafts = DraftAutosaver(app.api, null, 7, scope = scope, debounceMs = 5_000)
        drafts.save("typed")
        drafts.saveSoon()
        assertTrue(eventually { !drafts.hasPendingChanges })
        assertEquals(listOf("typed"), postedContents)
    }

    @Test
    fun aFailedSaveIsTriedAgain() = test {
        val fail = AtomicBoolean(true)
        backend.stub { if (fail.get()) json(500, """{"error":"down"}""") else json(200, """{"id":1,"content":"typed"}""") }
        val drafts = DraftAutosaver(app.api, null, 7, scope = scope, debounceMs = 5_000, againMs = 100)
        drafts.save("typed")
        drafts.flush()
        assertTrue("kept for a retry", drafts.hasPendingChanges)
        fail.set(false)
        assertTrue("tried again by itself", eventually { !drafts.hasPendingChanges })
        assertEquals("typed", postedContents.last())
        drafts.close()
    }

    @Test
    fun aFlushDuringASaveAlsoSavesTheNewerText() = test {
        backend.stub {
            MockResponse().setResponseCode(200).setHeader("Content-Type", "application/json")
                .setBody("""{"id":1,"content":"x"}""").setHeadersDelay(200, TimeUnit.MILLISECONDS)
        }
        val drafts = DraftAutosaver(app.api, null, 7, scope = scope, debounceMs = 5_000)
        drafts.save("first")
        val first = launch { drafts.flush() }
        assertTrue(eventually { postedContents.size == 1 })
        drafts.save("first and more")
        drafts.flush()
        first.join()
        assertEquals(listOf("first", "first and more"), postedContents)
        assertFalse(drafts.hasPendingChanges)
    }

    /** #425: a send deletes the draft while an autosave is on its way; the DELETE waits for that save. */
    @Test
    fun deletingWaitsForASaveAlreadyOnItsWay() = test {
        val postStarted = AtomicLong(0)
        val deleteStarted = AtomicLong(0)
        backend.stub { r ->
            if (r.method == "DELETE") {
                deleteStarted.set(System.nanoTime())
                json(200, """{"message":"Draft deleted"}""")
            } else {
                postStarted.set(System.nanoTime())
                MockResponse().setResponseCode(200).setHeader("Content-Type", "application/json")
                    .setBody("""{"id":1,"content":"sent"}""").setHeadersDelay(300, TimeUnit.MILLISECONDS)
            }
        }
        val drafts = DraftAutosaver(app.api, null, null, scope = scope, debounceMs = 5_000)
        drafts.save("sent")
        val save = launch { drafts.flush() }
        assertTrue(eventually { postStarted.get() > 0 })
        drafts.delete()!!.join()
        save.join()
        assertTrue(postStarted.get() > 0 && deleteStarted.get() > 0)
        assertTrue((deleteStarted.get() - postStarted.get()) / 1_000_000 >= 250)
        assertFalse(drafts.hasPendingChanges)
    }
}

/** Text mode's submit (`TextModeView.submit`, typed; SharedThreadTests' Text mode cases). */
class TextModeTest : StubbedAppTest() {
    private fun submission(privacy: PrivacyLevel = PrivacyLevel.PRIVATE, ai: AIUsage = AIUsage.CHAT) =
        NodeFormSubmission("hi", null, privacy, ai, "k")

    /** The stub refuses what `/api/textmode/start` refuses: it takes private, anonymous and public, not circles. */
    @Test
    fun aSharedEntryAsksForNoReply() = test {
        backend.stub { r ->
            val level = r.json?.get("privacy_level")?.jsonPrimitive?.content
            if (level != null && level !in setOf("private", "anonymous", "public")) {
                json(400, """{"error":"Invalid privacy_level: $level"}""")
            } else {
                json(202, """{"conversation_id":1,"user_node_id":2}""")
            }
        }
        prefs.setBool(PrefKey.AUTO_GENERATE, true)
        suspend fun send(privacy: PrivacyLevel): Boolean? {
            TextMode.submit(submission(privacy), app)
            return body("POST /api/textmode/start")?.flag("auto_generate")
        }
        assertEquals(false, send(PrivacyLevel.PUBLIC))
        assertEquals(true, send(PrivacyLevel.PRIVATE))
        assertEquals(true, prefs.bool(PrefKey.AUTO_GENERATE))
    }

    @Test
    fun theFormsSettingsAreSentAsShown() = test {
        backend.stub { json(202, """{"user_node_id":2,"llm_node_id":3}""") }
        val result = TextMode.submit(submission(PrivacyLevel.PUBLIC, AIUsage.TRAIN), app)
        val sent = body("POST /api/textmode/start")!!
        assertEquals("hi", sent.str("content"))
        assertEquals("public", sent.str("privacy_level"))
        assertEquals("train", sent.str("ai_usage"))
        assertNull(sent["entry"])
        assertEquals(org.loore.core.nav.AppRoute.Thread(2, 3), TextMode.destination(result))
    }

    @Test
    fun withAIUsageNoneTheEntryIsAPlainNote() = test {
        backend.stub { json(201, """{"id":8}""") }
        val result = TextMode.submit(submission(ai = AIUsage.OFF), app)
        assertEquals(listOf("POST /api/nodes/"), calls)
        assertEquals("none", body("POST /api/nodes/")?.str("ai_usage"))
        assertEquals("Turning off auto-generate. AI usage on some nodes is turned off.", app.toasts.toasts.value.last().message)
        assertEquals(org.loore.core.nav.AppRoute.Thread(8), TextMode.destination(result))
    }
}
