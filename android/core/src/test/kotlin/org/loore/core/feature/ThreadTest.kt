package org.loore.core.feature

import kotlinx.coroutines.delay
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.MockResponse
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.Seen
import org.loore.core.StubbedAppTest
import org.loore.core.fixture
import org.loore.core.markdown.MarkdownEdits
import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel
import org.loore.core.model.TaskStatus
import org.loore.core.model.ThreadLength
import org.loore.core.nav.AppRoute
import java.util.concurrent.TimeUnit

/**
 * Port of `ThreadModelTests` (WritingTests.swift), `ThreadReplyModelTests`,
 * and parts of `ThreadLengthModelTests`, `SharedThreadModelTests` and
 * `AutoReplyRefusalTests`: the thread page's actions and AI replies.
 */
class ThreadPageTest : StubbedAppTest() {
    private val prefetch = NodePrefetch(scope, fetch = { ThreadModel.fetch(app.api, it) })

    private fun focal(privacy: String = "private", rootAIUsage: String = "chat", extra: String = "") = """
        {"id":10,"content":"entry","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"$privacy",
         "ai_usage":"chat","child_count":0,"children":[]$extra,
         "ancestors":[{"id":9,"content":"root","node_type":"user","user_id":5,"ai_usage":"$rootAIUsage","privacy_level":"private"}]}
    """.trimIndent()

    private val path: List<AppRoute> get() = app.router.path(app.router.selectedTab.value)

    private fun model(id: Int = 10, awaitLLM: Int? = null) = ThreadModel(id, awaitLLM, app, prefetch, scope)

    private suspend fun loadedModel(
        json: String = focal(),
        id: Int = 10,
        llm: (Seen) -> MockResponse = { json(202, """{"node_id":77,"status":"pending"}""") },
    ): ThreadModel {
        backend.stub { r ->
            when {
                r.path == "/api/nodes/$id" && r.method == "GET" -> json(200, json)
                r.path.endsWith("/llm") -> llm(r)
                else -> json(200, "{}")
            }
        }
        return model(id).also { it.load() }
    }

    // Loading (#704)

    @Test
    fun anEntryNotSharedSaysSoPlainly() = test {
        backend.stub { json(404, """{"error":"Node not found"}""") }
        val model = model(41)
        model.start()
        assertEquals("This entry isn't shared with you. It may be private, or it may have been deleted.", model.state.value.pageError)
    }

    @Test
    fun otherFailuresSayTheFetchFailed() = test {
        backend.stub { json(500, "{}") }
        val model = model(41)
        model.start()
        assertEquals(ThreadModel.FETCH_FAILED, model.state.value.pageError)
    }

    @Test
    fun aLoadedThreadHasItsRowsAndItsOwner() = test {
        val model = loadedModel(fixture("node_detail.json"), id = 201084)
        assertEquals(5, model.state.value.rows.size)
        assertTrue(model.isOwner)
        assertEquals("GET /api/nodes/201084", calls.first())
    }

    /** Quotes are resolved once per set of markers, and again on a reload. */
    @Test
    fun quotesResolveOncePerSetOfMarkers() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/10" -> json(200, focal().replace("\"content\":\"entry\"", "\"content\":\"See {quote:3} and {quote_ext:4}\""))
                "GET /api/nodes/10/resolve-quotes" ->
                    json(200, """{"has_quotes":true,"quotes":{"3":{"id":3,"content":"quoted","username":"ann"}},"external_quotes":{"4":null}}""")
                else -> json(200, "{}")
            }
        }
        val model = model().also { it.load() }
        assertTrue(eventually { model.state.value.quotes.loaded })
        assertEquals("ann", model.state.value.quotes.quotes[3]?.username)
        assertTrue(model.state.value.quotes.external.containsKey(4))
        assertNull(model.state.value.quotes.external[4])
        model.load()
        delay(50)
        assertEquals(1, calls.count { it == "GET /api/nodes/10/resolve-quotes" })
        model.reload()
        assertTrue(eventually { calls.count { it == "GET /api/nodes/10/resolve-quotes" } == 2 })
    }

    // Ownership, replies and auto-generate

    @Test
    fun ownershipAndCraftBarRules() = test {
        val model = loadedModel()
        assertTrue(model.isOwner)
        assertTrue(model.showCraftBar(craftMode = true, autoGenerate = false))
        assertFalse(model.showCraftBar(craftMode = true, autoGenerate = true))
        assertFalse(model.showCraftBar(craftMode = false, autoGenerate = false))
        assertEquals("entry", model.tabTitle)
    }

    @Test
    fun inlineReplyAutoGeneratesWhenTheChainAllowsAI() = test {
        val model = loadedModel()
        model.inlineReplySent(NodeFormResult(id = 11))
        // No model, so the server continues on the thread's (#791).
        assertEquals(true, body("POST /api/nodes/11/llm")?.get("auto_generate")?.jsonPrimitive?.boolean)
        assertNull(body("POST /api/nodes/11/llm")?.get("model"))
        // The entry's page opens once its node is fetched (NodePrefetch).
        assertTrue(eventually { path.lastOrNull() == AppRoute.Thread(11, 77) })
        assertTrue(calls.contains("GET /api/nodes/11"))
        assertTrue(model.autoGenerate.value)
    }

    @Test
    fun inlineReplyToASplitEntryIsAskedUnderItsLastPart() = test {
        val model = loadedModel()
        model.inlineReplySent(NodeFormResult(id = 11, tipId = 13))
        assertNotNull(body("POST /api/nodes/13/llm"))
        assertFalse(calls.contains("POST /api/nodes/11/llm"))
        assertTrue(eventually { path.lastOrNull() == AppRoute.Thread(13, 77) })
    }

    /** The form stays open with what was changed after Send (#1014): the reply is asked for, and the page stays. */
    @Test
    fun aReplySavedMeanwhileIsAnsweredAndThePageStays() = test {
        val model = loadedModel()
        val before = path
        model.inlineReplySavedMeanwhile(NodeFormResult(id = 11, tipId = 13, privacy = PrivacyLevel.PRIVATE))
        assertNotNull(body("POST /api/nodes/13/llm"))
        delay(50)
        assertEquals(before, path)
        // A shared one gets none, as after any Send.
        backend.seen.clear()
        model.inlineReplySavedMeanwhile(NodeFormResult(id = 11, privacy = PrivacyLevel.PUBLIC))
        assertFalse(calls.any { it.endsWith("/llm") })
    }

    @Test
    fun aChainWithAIOffTurnsAutoGenerateOff() = test {
        val model = loadedModel(focal(rootAIUsage = "none"))
        model.inlineReplySent(NodeFormResult(id = 11))
        assertFalse(model.autoGenerate.value)
        assertFalse(calls.any { it.endsWith("/llm") })
        assertEquals("Turning off auto-generate. AI usage on some nodes is turned off.", app.toasts.toasts.value.last().message)
        assertTrue(eventually { path.lastOrNull() == AppRoute.Thread(11, null) })
    }

    @Test
    fun publicThreadsForceAutoGenerateOff() = test {
        val model = loadedModel(focal(privacy = "public"))
        assertTrue(model.isPublicThread)
        assertFalse(model.autoGenerateActive(true))
        assertTrue(model.showCraftBar(craftMode = false, autoGenerate = true))
    }

    /** Circles is shared too (2026-11-12): no automatic reply, LLM Response offered without craft mode. */
    @Test
    fun circlesThreadsLockAutoGenerateOffAndOfferLLMResponse() = test {
        val model = loadedModel(focal(privacy = "circles"))
        assertTrue(model.isSharedThread)
        assertFalse(model.autoGenerateActive(true))
        assertTrue(model.showCraftBar(craftMode = false, autoGenerate = true))
        model.inlineReplySent(NodeFormResult(id = 11, privacy = PrivacyLevel.CIRCLES))
        assertFalse("no automatic request in a shared thread", calls.any { it.endsWith("/llm") })
    }

    @Test
    fun theAutomaticRequestSaysSoAndLLMResponseDoesNot() = test {
        val model = loadedModel()
        model.inlineReplySent(NodeFormResult(id = 11, privacy = PrivacyLevel.PRIVATE))
        assertEquals(true, body("POST /api/nodes/11/llm")?.get("auto_generate")?.jsonPrimitive?.boolean)
        assertTrue(eventually { prefetch.isPending.value.not() })
        model.llmResponsePressed()
        assertTrue(eventually { calls.contains("POST /api/nodes/10/llm") })
        assertNull(body("POST /api/nodes/10/llm")?.get("auto_generate"))
    }

    @Test
    fun aRefusedAutomaticReplyIsQuiet() = test {
        val model = loadedModel(llm = { json(409, """{"error":"Auto-generate is off here","code":"auto_generate_off"}""") })
        model.inlineReplySent(NodeFormResult(id = 11, privacy = PrivacyLevel.PRIVATE))
        assertTrue(eventually { path.lastOrNull() == AppRoute.Thread(11, null) })
        assertTrue(app.toasts.toasts.value.isEmpty())
    }

    @Test
    fun anEntryAwaitingAnotherNodesReplyHandsOffToIt() = test {
        app.router.setPath(app.router.selectedTab.value, listOf(AppRoute.Thread(10, 55)))
        backend.stub { r -> if (r.path == "/api/nodes/10") json(200, focal()) else json(200, "{}") }
        val model = model(awaitLLM = 55)
        model.start()
        // The entry stays (with the spinner) until the reply's node is fetched.
        assertEquals(listOf<AppRoute>(AppRoute.Thread(10, null)), path)
        assertTrue(prefetch.isPending.value)
        assertTrue(eventually { path == listOf(AppRoute.Thread(10, null), AppRoute.Thread(55, 55)) })
        assertFalse(prefetch.isPending.value)
        model.stop()
    }

    @Test
    fun llmResponseWaitsWhileAnotherNodeLoads() = test {
        val model = loadedModel()
        backend.stub { r ->
            if (r.path == "/api/nodes/9") json(200, "{}").setHeadersDelay(500, TimeUnit.MILLISECONDS) else json(200, "{}")
        }
        prefetch.open(9, app.router) {}
        assertTrue(prefetch.isPending.value)
        model.llmResponsePressed()
        delay(200)
        assertFalse("a second reply started while another node loaded", calls.contains("POST /api/nodes/10/llm"))
        assertFalse(model.state.value.llmRequesting)
    }

    /** Review B6: a page opened again while LLM Response's request is on its way sends no second one. */
    @Test
    fun llmResponseIsOneRequestPerNodeAcrossPages() = test {
        val inFlight = LLMRequestsInFlight()
        backend.stub { r ->
            when {
                r.call == "GET /api/nodes/10" -> json(200, focal())
                r.path.endsWith("/llm") -> json(202, """{"node_id":77,"status":"pending"}""").setHeadersDelay(400, TimeUnit.MILLISECONDS)
                else -> json(200, "{}")
            }
        }
        val first = ThreadModel(10, null, app, prefetch, scope, inFlight = inFlight).also { it.load() }
        first.llmResponsePressed()
        assertTrue(eventually { calls.contains("POST /api/nodes/10/llm") })
        val again = ThreadModel(10, null, app, prefetch, scope, inFlight = inFlight).also { it.load() }
        assertTrue(10 in again.llmRequestsInFlight.value)
        again.llmResponsePressed()
        assertTrue(eventually { 10 !in inFlight.ids.value })
        assertEquals(1, calls.count { it == "POST /api/nodes/10/llm" })
    }

    @Test
    fun pinRulesAndTitles() = test {
        val model = loadedModel()
        assertFalse(model.canPin)
        assertEquals("Cannot pin a private node", model.pinTitle)
    }

    @Test
    fun pinningAPublicEntrySendsThePinAndShowsIt() = test {
        backend.stub { r ->
            when {
                r.call == "GET /api/nodes/10" -> json(200, focal(privacy = "public"))
                r.call == "POST /api/nodes/10/pin" -> json(200, """{"pinned_at":"2026-12-01T10:00:00Z"}""")
                else -> json(200, "{}")
            }
        }
        val model = model().also { it.load() }
        assertEquals("Pin to the top of your public page", model.pinTitle)
        model.togglePin()
        assertTrue(eventually { model.node?.pinnedAt != null })
        assertEquals("Unpin from your public page", model.pinTitle)
        model.togglePin()
        assertTrue(eventually { model.node?.pinnedAt == null })
        assertTrue(calls.contains("DELETE /api/nodes/10/pin"))
    }

    @Test
    fun audioGeneratedFromTheSpeakerMakesAnEditAskAboutRegenerating() = test {
        val model = loadedModel()
        assertFalse(model.target(model.node!!).hasTTS)
        model.ttsGenerated()
        assertTrue(model.target(model.node!!).hasTTS)
    }

    // The model a reply names (#791)

    @Test
    fun llmResponseNamesNoModelUntilThePersonPicksOne() = test {
        val model = loadedModel()
        model.modelSuggested("gpt-6-astra")
        assertNull("the model the picker fills in by itself is not sent", model.requestModel)
        model.modelPicked("claude-opus-5.5")
        assertEquals("claude-opus-5.5", model.requestModel)
        model.llmResponsePressed()
        assertTrue(eventually { calls.contains("POST /api/nodes/10/llm") })
        assertEquals("claude-opus-5.5", body("POST /api/nodes/10/llm")?.get("model")?.jsonPrimitive?.content)
        model.modelSuggested("gpt-6-astra")
        assertNull("a pick the picker has since replaced is not sent", model.requestModel)
    }

    // Watching a pending reply

    private val pendingJSON = """
        {"id":77,"content":"[LLM response generation pending...]","node_type":"llm","llm_model":"gpt-6-luna",
         "llm_task_status":"pending","user":{"id":99,"username":"gpt-6-luna"},"parent_user_id":5,
         "privacy_level":"private","ai_usage":"chat","streaming_content":"So far",
         "ancestors":[{"id":10,"content":"entry","node_type":"user","user_id":5,"ai_usage":"chat","privacy_level":"private"}]}
    """.trimIndent()

    private suspend fun watch(status: String): ThreadModel {
        backend.stub { r ->
            when (r.path) {
                "/api/nodes/77" -> json(200, pendingJSON)
                "/api/nodes/78" -> json(200, pendingJSON.replace("\"id\":77,", "\"id\":78,"))
                "/api/nodes/77/llm-status" -> json(200, status)
                else -> json(200, "{}")
            }
        }
        app.router.setPath(app.router.selectedTab.value, listOf(AppRoute.Thread(10), AppRoute.Thread(77, 77)))
        return model(77, 77).also { it.start() }
    }

    @Test
    fun aPendingReplyShowsItsTextSoFar() = test {
        val model = watch("""{"node_id":77,"status":"processing"}""")
        assertTrue(model.isLLMPending)
        assertEquals("So far", model.state.value.streamText)
        assertEquals("Thinking…", model.tabTitle)
        model.stop()
    }

    /** Review B4: stopped in the background, the page picks the pending reply up again on return. */
    @Test
    fun aStoppedPageResumesWatchingItsPendingReply() = test {
        val model = watch("""{"node_id":77,"status":"processing"}""")
        assertTrue(eventually { calls.count { it == "GET /api/nodes/77/llm-status" } >= 1 })
        model.stop()
        val stopped = calls.count { it == "GET /api/nodes/77/llm-status" }
        delay(2_300)
        assertEquals("no polling in the background", stopped, calls.count { it == "GET /api/nodes/77/llm-status" })
        model.appeared(again = true)
        assertTrue(eventually { calls.count { it == "GET /api/nodes/77/llm-status" } > stopped })
        assertEquals(77, model.state.value.llmTaskNodeId)
        model.stop()
    }

    @Test
    fun aCompletedReplyIsPatchedInPlace() = test {
        val model = watch("""{"node_id":77,"status":"completed","content":"Final text","tool_calls_meta":[],"thread_length":"notice"}""")
        assertTrue(eventually { model.node?.llmTaskStatus == TaskStatus.COMPLETED })
        assertEquals("Final text", model.node?.content)
        assertEquals(2, path.size)
        // How long the thread is now (#648) shows on the turn it is reached.
        assertEquals(ThreadLength.NOTICE, model.node?.threadLength)
        model.stop()
    }

    /** A live conversation's reply, spoken over while the page was open: its page names only what was said. */
    @Test
    fun aCompletedReplyThatWasSpokenOver() = test {
        val model = watch(
            """{"node_id":77,"status":"completed","content":"I hear you. More.",
                "interrupted":{"said":"I hear you.","line":"You spoke here. Loore didn't say the rest:","rest":"More."}}""",
        )
        assertTrue(eventually { model.node?.llmTaskStatus == TaskStatus.COMPLETED })
        assertEquals("More.", model.node?.spokenOver?.rest)
        assertEquals("I hear you.", model.tabTitle)
        assertEquals("editing has all of it", "I hear you. More.", model.target(model.node!!).content)
        model.stop()
    }

    @Test
    fun aReplyThatContinuesOpensTheNextNodeWithItsDataInHand() = test {
        val model = watch("""{"node_id":77,"status":"completed","content":"Let me look.","continuation_node_id":78}""")
        assertTrue(eventually { path.lastOrNull() == AppRoute.Thread(78, 78) })
        model.stop()
        // The continuation's page takes the fetched node: no second request.
        val next = model(78, 78)
        next.load()
        assertEquals(78, next.node?.id)
        assertEquals(1, calls.count { it == "GET /api/nodes/78" })
        next.stop()
    }

    @Test
    fun aFailedReplyToastsAndGoesBackToItsEntry() = test {
        val model = watch("""{"node_id":77,"status":"failed","error":"Provider overloaded"}""")
        assertTrue(eventually { path == listOf<AppRoute>(AppRoute.Thread(10)) })
        assertEquals("Provider overloaded", app.toasts.toasts.value.last().message)
        model.stop()
    }

    @Test
    fun aFailedReplyWithoutTextSaysTaskFailed() = test {
        val model = watch("""{"node_id":77,"status":"failed"}""")
        assertTrue(eventually { app.toasts.toasts.value.lastOrNull()?.message == "Task failed" })
        model.stop()
    }

    // Long threads (#648)

    private val tooLong = """{"error":"This thread is too long for another AI reply.","code":"thread_too_long"}"""

    @Test
    fun atTheLimitNoReplyIsOfferedAndWritingStays() = test {
        val extra = ",\"thread_length\":\"limit\",\"thread_length_message\":\"The thread is long.\""
        val model = loadedModel(focal(extra = extra))
        assertTrue(model.atThreadLimit)
        assertEquals("The thread is long.", model.threadLimitText)
        assertFalse(model.showCraftBar(craftMode = true, autoGenerate = false))
        model.inlineReplySent(NodeFormResult(id = 11, privacy = PrivacyLevel.PRIVATE))
        assertFalse("no automatic reply at the limit", calls.any { it.endsWith("/llm") })
    }

    @Test
    fun aRefusedLLMResponseSwitchesTheFormToTheLimit() = test {
        val model = loadedModel(llm = { json(409, tooLong) })
        assertNull(model.threadLength)
        model.llmResponsePressed()
        assertTrue(eventually { model.threadLength == ThreadLength.LIMIT })
        assertTrue(model.atThreadLimit)
        assertEquals("This thread is too long for another AI reply.", model.threadLimitText)
        assertTrue("the form says it, not a toast", app.toasts.toasts.value.isEmpty())
    }

    @Test
    fun anEntryThatReachedTheLimitOpensQuietly() = test {
        val model = loadedModel(focal(extra = ",\"thread_length\":\"notice\""), llm = { json(409, tooLong) })
        model.inlineReplySent(NodeFormResult(id = 11, privacy = PrivacyLevel.PRIVATE))
        assertTrue(eventually { path.lastOrNull() == AppRoute.Thread(11, null) })
        assertTrue(app.toasts.toasts.value.isEmpty())
        assertFalse("this page's own next reply would not include the entry", model.atThreadLimit)
    }

    // Edit and delete

    @Test
    fun anEditedFocalEntryIsPatchedInPlaceAndSaysWhatFollowed() = test {
        val model = loadedModel()
        model.setAutoGenerate(false)
        model.beginEdit(model.target(model.node!!))
        assertTrue(model.state.value.showEditForm)
        model.editSaved(
            NodeFormResult(
                id = 10, editedNode = model.node!!.copy(content = "edited"), keptFromTrain = 1,
            ),
        )
        assertEquals("edited", model.node?.content)
        assertFalse(model.state.value.showEditForm)
        assertEquals(
            "1 reply stays at Chat. Posts fetched from X can't be used for training, under X's rules for developers.",
            app.toasts.toasts.value.last().message,
        )
    }

    /** The edit form stays open with what was changed after Save (#1014): no reply is asked for before that is saved. */
    @Test
    fun anEditSavedMeanwhileIsShownBehindItsForm() = test {
        val model = loadedModel()
        model.beginEdit(model.target(model.node!!))
        model.editSavedMeanwhile(NodeFormResult(id = 10, editedNode = model.node!!.copy(content = "edited")))
        assertEquals("edited", model.node?.content)
        assertTrue(model.state.value.showEditForm)
        assertNotNull(model.state.value.editTarget)
        assertFalse(calls.any { it.endsWith("/llm") })

        model.editSaved(NodeFormResult(id = 10, editedNode = model.node!!.copy(content = "edited twice")))
        assertEquals("edited twice", model.node?.content)
        assertFalse(model.state.value.showEditForm)
        assertTrue("then as after any edit", calls.any { it.endsWith("/llm") })
    }

    /** Edits the page's entry to [aiUsage]; [replies]: what the server's answer names for replies under it. */
    private suspend fun ThreadModel.savedWith(aiUsage: AIUsage, replies: AIUsage?, descendants: Int = 0) {
        setAutoGenerate(false)
        beginEdit(target(node!!))
        editSaved(NodeFormResult(id = 10, editedNode = node!!.copy(aiUsage = aiUsage, replyAIUsage = replies), descendantsUpdated = descendants))
    }

    private val pageLoads: Int get() = calls.count { it == "GET /api/nodes/10" }

    @Test
    fun repliesStartWithTheAIUsageTheSavedEditNames() = test {
        val model = loadedModel(focal(extra = ",\"reply_ai_usage\":\"chat\""))
        model.savedWith(AIUsage.OFF, replies = AIUsage.OFF)
        assertEquals(AIUsage.OFF, model.node?.replyAIUsage)
        // Under a gleaning it is the thread's, whatever the gleaning itself is set to.
        model.savedWith(AIUsage.CHAT, replies = AIUsage.TRAIN)
        assertEquals(AIUsage.TRAIN, model.node?.replyAIUsage)
        // Only the text was edited: it stays.
        model.savedWith(AIUsage.CHAT, replies = null)
        assertEquals(AIUsage.TRAIN, model.node?.replyAIUsage)
        assertEquals("nothing left to ask", 1, pageLoads)
    }

    /** A server before A.245 names it only on the page itself: the entry's own counts until that has answered. */
    @Test
    fun thePageAsksWhatRepliesStartWithWhenTheSavedEditDoesNotSay() = test {
        val model = loadedModel(focal(extra = ",\"reply_ai_usage\":\"chat\""))
        backend.stub { r ->
            if (r.call == "GET /api/nodes/10") json(200, focal(extra = ",\"reply_ai_usage\":\"train\"")) else json(200, "{}")
        }
        model.savedWith(AIUsage.OFF, replies = null)
        assertEquals(AIUsage.TRAIN, model.node?.replyAIUsage)

        for (descendants in listOf(0, 2)) {
            val offline = loadedModel(focal(extra = ",\"reply_ai_usage\":\"chat\""))
            backend.stub { json(500, "{}") }
            val before = pageLoads
            offline.savedWith(AIUsage.OFF, replies = null, descendants = descendants)
            assertEquals(before + 1, pageLoads)
            assertEquals(AIUsage.OFF, offline.node?.aiUsage)
            assertEquals(AIUsage.OFF, offline.node?.replyAIUsage)
        }
    }

    @Test
    fun anEntryCarryingAPromptAsksBeforeItsEdit() = test {
        val model = loadedModel()
        val target = model.target(model.node!!).copy(hasPromptArtifact = true)
        model.beginEdit(target)
        assertTrue(model.state.value.showPromptEditConfirm)
        assertFalse(model.state.value.showEditForm)
        model.confirmPromptEdit()
        assertTrue(model.state.value.showEditForm)
    }

    @Test
    fun deletingTheFocalEntryOpensItsNearestLiveAncestor() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/10" -> json(200, focal())
                "DELETE /api/nodes/10" -> json(200, """{"scheduled":1}""")
                else -> json(200, "{}")
            }
        }
        app.router.setPath(app.router.selectedTab.value, listOf(AppRoute.Thread(10)))
        val model = model().also { it.load() }
        model.beginDelete(model.target(model.node!!))
        model.confirmDelete(withDescendants = false)
        assertTrue(eventually { calls.contains("DELETE /api/nodes/10") })
        assertEquals("delete_descendants=false&delete_orphaned_prompt=false", backend.seen.last { it.method == "DELETE" }.query)
        assertTrue(eventually { app.toasts.toasts.value.any { it.message == "Deleted 1 node" } })
        assertTrue(eventually { path.lastOrNull() == AppRoute.Thread(9) })
    }

    @Test
    fun underASystemPromptRootTheDeleteAsksAboutThePrompt() = test {
        val json = """
            {"id":10,"content":"entry","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"private",
             "ai_usage":"chat","child_count":0,"children":[],
             "ancestors":[{"id":9,"content":"prompt","node_type":"user","user_id":5,"ai_usage":"chat","privacy_level":"private","is_system_prompt":true}]}
        """.trimIndent()
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/10" -> json(200, json)
                "GET /api/nodes/10/delete-impact" -> json(200, """{"orphaned_system_prompt_id":9}""")
                "DELETE /api/nodes/10" -> json(200, """{"scheduled":1,"orphaned_prompt_deleted":1}""")
                else -> json(200, "{}")
            }
        }
        val model = model().also { it.load() }
        model.beginDelete(model.target(model.node!!))
        model.confirmDelete(withDescendants = true)
        assertTrue(eventually { model.state.value.pendingPromptDelete != null })
        assertFalse(calls.contains("DELETE /api/nodes/10"))
        model.confirmPromptDelete(includePrompt = true)
        assertTrue(eventually { calls.contains("DELETE /api/nodes/10") })
        assertEquals("delete_descendants=true&delete_orphaned_prompt=true", backend.seen.last { it.method == "DELETE" }.query)
        assertTrue(eventually { app.router.selectedTab.value == org.loore.core.nav.AppTab.LOG })
    }

    // Checklists (#795)

    @Test
    fun aTickIsShownAtOnceAndSavedOverTheShownText() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/10" -> json(200, focal().replace("\"content\":\"entry\"", "\"content\":\"- [ ] milk\\n- [ ] eggs\""))
                "PUT /api/nodes/10" -> json(200, """{"node":{"id":10,"content":"- [x] milk\n- [ ] eggs"}}""")
                else -> json(200, "{}")
            }
        }
        val model = model().also { it.load() }
        model.toggleCheckbox("milk", checked = false)
        assertEquals("- [x] milk\n- [ ] eggs", model.node?.content)
        model.checklistsSettled()
        val sent = body("PUT /api/nodes/10")
        assertEquals("- [x] milk\n- [ ] eggs", sent?.get("content")?.jsonPrimitive?.content)
        assertEquals("- [ ] milk\n- [ ] eggs", sent?.get("base_content")?.jsonPrimitive?.content)
    }

    @Test
    fun aTickRefusedForANewerVersionIsUndoneAndSaysSo() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/10" -> json(200, focal().replace("\"content\":\"entry\"", "\"content\":\"- [ ] milk\""))
                "PUT /api/nodes/10" -> json(409, """{"error":"changed","code":"content_changed"}""")
                else -> json(200, "{}")
            }
        }
        val model = model().also { it.load() }
        model.toggleCheckbox("milk", checked = false)
        model.checklistsSettled()
        assertEquals("- [ ] milk", model.node?.content)
        assertEquals(ThreadModel.NEWER_ENTRY_MESSAGE, app.toasts.toasts.value.last().message)
    }
}

/** Checklist edits (the web's `markdownEdits.js` cases the iPhone ports). */
class MarkdownEditsTest {
    @Test
    fun aTickMatchesTheLabelWithoutItsInlineMarkdown() {
        val content = "- [ ] buy **milk**\n- [ ] eggs\n  - [ ] buy milk"
        assertEquals(
            "- [x] buy **milk**\n- [ ] eggs\n  - [x] buy milk",
            MarkdownEdits.toggleCheckbox(content, "buy milk", currentChecked = false),
        )
        assertEquals("- [ ] done", MarkdownEdits.toggleCheckbox("- [x] done", "done", currentChecked = true))
    }

    @Test
    fun plusInsertsASiblingAfterTheItemAndItsChildren() {
        val content = "- [ ] a\n  - [ ] a1\n- [ ] b"
        assertEquals("- [ ] a\n  - [ ] a1\n- [ ] new\n- [ ] b", MarkdownEdits.insertItemAfter(content, "a", " new "))
        assertEquals("* x\n* y", MarkdownEdits.insertItemAfter("* x", "x", "y"))
        assertEquals(content, MarkdownEdits.insertItemAfter(content, "missing", "z"))
        assertEquals(content, MarkdownEdits.insertItemAfter(content, "a", "  "))
    }

    @Test
    fun inlineMarkdownIsStripped() {
        assertEquals(
            "alt text code strong em under strike",
            MarkdownEdits.stripInlineMarkdown("![alt](u) [text](v) `code` **strong** *em* _under_ ~~strike~~"),
        )
    }
}
