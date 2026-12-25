package org.loore.core.feature

import kotlinx.coroutines.delay
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.audio.ChunkQueue
import org.loore.core.audio.ListenAloud
import org.loore.core.audio.ListenTarget
import org.loore.core.audio.QueueEngine
import org.loore.core.model.AIUsage
import org.loore.core.model.AccountAI
import org.loore.core.model.PrivacyLevel
import org.loore.core.net.ApiError
import org.loore.core.net.ServerErrorBody
import org.loore.core.net.SseClient

/**
 * Peter, 2026-12-14: "account ai usage None means no AI requests go out.
 * Already created AI content should be able to be viewed / heard" (PR 917;
 * ports of the iPhone's `AccountAIOffTests` and `SpeakerAIUsageTests`). While
 * the account's Default AI usage is None the writing form starts a new entry
 * at None, keeps an entry's or a thread's own mark, and nothing that would
 * start a request is on; stored speech plays. An account that allows AI is
 * unchanged.
 */
class AccountAIOffTest : StubbedAppTest() {
    private fun signIn(aiUsage: AIUsage) = app.useForTesting(USER.copy(defaultAIUsage = aiUsage, craftMode = true))

    private fun newEntry() = NodeFormModel(NodeFormConfig(parentId = null, allowAgenticPrompt = true), app, scope)

    @Test
    fun theSentenceIsTheServers() {
        assertEquals(
            "Your account's AI usage is set to None, so nothing is sent to an AI. You can change this on your Account page.",
            AccountAI.OFF_MESSAGE,
        )
        assertTrue(AccountAI.off(AIUsage.OFF))
        assertFalse(AccountAI.off(AIUsage.CHAT))
        assertFalse(AccountAI.off(AIUsage.TRAIN))
        assertFalse(AccountAI.off(null))
    }

    @Test
    fun aNewEntryIsNoneAndNothingStartsARequest() {
        signIn(AIUsage.OFF)
        val model = newEntry()
        assertTrue(model.accountAIOff)
        assertEquals(AIUsage.OFF, model.aiUsage)
        assertFalse(model.aiOn)
        assertFalse(model.showsAgenticToggles)
        assertTrue(model.dictationDisabled)
        assertEquals(NodeFormModel.AI_OFF_REASON_ACCOUNT, model.audioDisabledReason)
    }

    @Test
    fun anEntryMarkedChatKeepsItsMarkAndSendsNothing() {
        signIn(AIUsage.OFF)
        val model = NodeFormModel(
            NodeFormConfig(edit = NodeFormConfig.Edit(7, "older entry", PrivacyLevel.PRIVATE, AIUsage.CHAT)), app, scope,
        )
        assertEquals(AIUsage.CHAT, model.aiUsage)
        assertFalse(model.aiOn)
        assertEquals(NodeFormModel.AI_OFF_REASON_ACCOUNT, model.audioDisabledReason)
    }

    /** A reply keeps its thread's setting while the account is None (nothing is sent then), so the thread works again once the account allows AI. */
    @Test
    fun aReplyKeepsItsThreadsSetting() = test {
        signIn(AIUsage.OFF)
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/7" -> json(200, """{"id":7,"content":"p","privacy_level":"private","ai_usage":"chat","reply_ai_usage":"chat"}""")
                else -> json(404, """{"error":"No draft"}""")
            }
        }
        val model = NodeFormModel(NodeFormConfig(parentId = 7), app, scope)
        model.start()
        assertEquals(AIUsage.CHAT, model.aiUsage)
        assertFalse("nothing is sent while the account is None", model.aiOn)
        assertTrue(model.dictationDisabled)
    }

    @Test
    fun anAccountThatAllowsAIIsUnchanged() {
        signIn(AIUsage.CHAT)
        val model = newEntry()
        assertFalse(model.accountAIOff)
        assertEquals(AIUsage.CHAT, model.aiUsage)
        assertTrue(model.aiOn)
        assertTrue(model.showsAgenticToggles)
        assertFalse(model.dictationDisabled)
        assertNull(model.audioDisabledReason)
    }

    /** A new entry of an account at None goes as a plain entry: no Text mode start, no reply asked for. */
    @Test
    fun aNewEntrySendsNoReplyRequest() = test {
        signIn(AIUsage.OFF)
        backend.stub { r ->
            when (r.call) {
                "POST /api/nodes/" -> json(201, """{"id":40,"privacy_level":"private"}""")
                else -> json(404, """{"error":"No draft"}""")
            }
        }
        val model = newEntry()
        model.start()
        model.useAgenticPrompt = true
        model.useAutoGenerate = true
        model.content = "hello"
        model.submit()
        assertTrue(eventually { calls.contains("POST /api/nodes/") })
        delay(100)
        assertFalse(calls.any { it.startsWith("POST /api/textmode") || it.endsWith("/llm") })
        assertEquals("none", body("POST /api/nodes/")?.get("ai_usage")?.jsonPrimitive?.content)
    }

    /** Text mode: a plain entry and the sentence, also for an entry the form still marks Chat. */
    @Test
    fun textModeSavesAPlainEntryAndSaysTheSentence() = test {
        signIn(AIUsage.OFF)
        backend.stub { r ->
            when (r.call) {
                "POST /api/nodes/" -> json(201, """{"id":41}""")
                else -> json(500, """{"error":"unexpected"}""")
            }
        }
        val result = TextMode.submit(NodeFormSubmission("hi", null, PrivacyLevel.PRIVATE, AIUsage.CHAT, "k"), app)
        assertEquals(41, result.id)
        assertEquals(listOf("POST /api/nodes/"), calls)
        assertEquals("chat", body("POST /api/nodes/")?.get("ai_usage")?.jsonPrimitive?.content)
        assertTrue(app.toasts.toasts.value.any { it.message == AccountAI.OFF_MESSAGE })
    }

    // The thread page

    private val prefetch = NodePrefetch(scope, fetch = { ThreadModel.fetch(app.api, it) })

    private suspend fun thread(gleanThread: Boolean = false): ThreadModel {
        backend.stub { r ->
            when {
                r.call == "GET /api/nodes/10" -> json(
                    200,
                    """{"id":10,"content":"entry","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"private",
                       "ai_usage":"chat","child_count":0,"children":[],"glean_thread":$gleanThread,"ancestors":[]}""",
                )
                else -> json(200, "{}")
            }
        }
        return ThreadModel(10, null, app, prefetch, scope).also { it.load() }
    }

    @Test
    fun noControlOnAThreadStartsARequest() = test {
        app.useForTesting(USER.copy(defaultAIUsage = AIUsage.CHAT, gleanEnabled = true, gleanAvailable = true))
        val model = thread(gleanThread = true)
        assertTrue(model.showCraftBar(craftMode = true, autoGenerate = false))
        assertTrue(model.readActions())
        app.useForTesting(USER.copy(defaultAIUsage = AIUsage.OFF, gleanEnabled = true, gleanAvailable = true))
        assertTrue(model.accountAIOff)
        assertFalse("no LLM Response", model.showCraftBar(craftMode = true, autoGenerate = false))
        assertFalse("no Glean", model.readActions())
        val menu = thread(gleanThread = false)
        assertFalse(menu.offersGleanInMenu(owned = true, deleted = false, isSystemPrompt = false, aiUsage = AIUsage.CHAT))
    }

    /** An inline reply in a Chat thread of an account at None: a plain note, no reply asked for, the sentence said. */
    @Test
    fun anInlineReplyAsksForNoReply() = test {
        signIn(AIUsage.OFF)
        val model = thread()
        model.inlineReplySent(NodeFormResult(id = 11, privacy = PrivacyLevel.PRIVATE))
        delay(100)
        assertFalse(calls.any { it.endsWith("/llm") })
        assertTrue(app.toasts.toasts.value.any { it.message == AccountAI.OFF_MESSAGE })
        assertTrue("the auto-generate choice stays for when the account allows AI", model.autoGenerate.value)
    }

    // Speech

    @Test
    fun newSpeechIsRefusedBeforeItIsAskedFor() {
        // The entry's own setting first, in the server's words.
        assertEquals(ListenAloud.ROW_REFUSED_MESSAGE, ListenAloud.newSpeechRefusal(ListenTarget.Node(1), AIUsage.OFF, AIUsage.CHAT))
        assertEquals(ListenAloud.ROW_REFUSED_MESSAGE, ListenAloud.newSpeechRefusal(ListenTarget.Profile(2), AIUsage.OFF, AIUsage.OFF))
        assertEquals(ListenAloud.ACCOUNT_REFUSED_MESSAGE, ListenAloud.newSpeechRefusal(ListenTarget.Node(1), AIUsage.CHAT, AIUsage.OFF))
        assertEquals(ListenAloud.ACCOUNT_REFUSED_MESSAGE, ListenAloud.newSpeechRefusal(ListenTarget.Item(3), AIUsage.OFF, AIUsage.OFF))
        assertNull(ListenAloud.newSpeechRefusal(ListenTarget.Item(3), null, AIUsage.CHAT))
        assertNull(ListenAloud.newSpeechRefusal(ListenTarget.Item(3), null, null))
        assertNull(ListenAloud.newSpeechRefusal(ListenTarget.Node(1), AIUsage.TRAIN, AIUsage.TRAIN))
        assertNull(ListenAloud.newSpeechRefusal(ListenTarget.Node(1), null, null))
        // The server's words (backend/utils/privacy.py SPEECH_REFUSED_ACCOUNT_MESSAGE and SPEECH_REFUSED_MESSAGE).
        assertEquals(
            "Your Default AI usage is set to None, so no speech can be generated. You can change it in Account settings.",
            ListenAloud.ACCOUNT_REFUSED_MESSAGE,
        )
        assertEquals("AI usage is set to none here, so no speech can be generated.", ListenAloud.ROW_REFUSED_MESSAGE)
    }

    @Test
    fun aRefusalTheAppCouldNotForeseeShowsTheServersWords() {
        val refused = ApiError.Server(403, ServerErrorBody(error = ListenAloud.ROW_REFUSED_MESSAGE))
        assertEquals(ListenAloud.ROW_REFUSED_MESSAGE, ListenAloud.refusalWords(refused))
        assertNull(ListenAloud.refusalWords(ApiError.Server(500, ServerErrorBody(error = "x"))))
        assertNull(ListenAloud.refusalWords(ApiError.Transport(ApiError.TransportKind.OFFLINE, "offline")))
    }

    private class Engine : QueueEngine {
        override var listener: QueueEngine.Listener? = null
        var urls = listOf<String>()
        override fun load(urls: List<String>, index: Int, offset: Double) { this.urls = urls }
        override fun add(url: String) { urls = urls + url }
        override fun removeAt(index: Int) = Unit
        override fun seek(index: Int, offset: Double) = Unit
        override fun play(rate: Float) = Unit
        override fun pause() = Unit
        override fun setRate(rate: Float) = Unit
        override fun clear() { urls = emptyList() }
        override fun position(): Pair<Int, Double>? = null
    }

    /** Stored speech plays with the account at None; where nothing is stored, nothing is sent and the sentence is said. */
    @Test
    fun storedSpeechPlaysAndNoNewSpeechIsAskedFor() = test {
        val queue = ChunkQueue(Engine())
        val toasts = mutableListOf<String>()
        val listen = ListenAloud(
            api = { backend.client }, sse = { SseClient(backend.client) }, queue = queue, scope = scope,
            voiceModeEnabled = { true }, toast = { t, _ -> toasts += t }, playError = {},
            convertedRecording = { id -> "file:///cache/node-$id-recording.mp3" },
        )
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/5/audio" -> json(200, """{"original_url":null,"tts_url":"/media/tts/5.mp3","has_audio_chunks":false}""")
                "GET /api/nodes/6/audio" -> json(200, """{"original_url":null,"tts_url":null,"has_audio_chunks":false}""")
                "GET /api/nodes/6/audio-chunks" -> json(200, """{"chunks":[]}""")
                else -> json(200, """{"chapters":[]}""")
            }
        }
        val refusal = ListenAloud.newSpeechRefusal(ListenTarget.Node(5), AIUsage.CHAT, AIUsage.OFF)
        listen.listen(ListenTarget.Node(5), "text", refusal)
        assertTrue(eventually { queue.isLoaded })
        assertEquals(listOf("/media/tts/5.mp3"), queue.entries.map { it.url })
        listen.listen(ListenTarget.Node(6), "text", ListenAloud.newSpeechRefusal(ListenTarget.Node(6), AIUsage.CHAT, AIUsage.OFF))
        assertTrue(eventually { toasts.isNotEmpty() })
        assertEquals(listOf(ListenAloud.ACCOUNT_REFUSED_MESSAGE), toasts)
        assertFalse(calls.any { it.endsWith("/tts") })
    }

    /** A 403 to new speech the app could not foresee: the server's words. */
    @Test
    fun aRefusedNewSpeechSaysTheServersWords() = test {
        val toasts = mutableListOf<String>()
        val listen = ListenAloud(
            api = { backend.client }, sse = { SseClient(backend.client) }, queue = ChunkQueue(Engine()), scope = scope,
            voiceModeEnabled = { true }, toast = { t, _ -> toasts += t }, playError = {},
            convertedRecording = { id -> "file:///cache/node-$id-recording.mp3" },
        )
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/6/audio" -> json(200, """{"original_url":null,"tts_url":null,"has_audio_chunks":false}""")
                "GET /api/nodes/6/audio-chunks" -> json(200, """{"chunks":[]}""")
                "POST /api/nodes/6/tts" -> json(403, """{"error":"AI usage is set to none here, so no speech can be generated."}""")
                else -> json(404, "{}")
            }
        }
        listen.listen(ListenTarget.Node(6), "text")
        assertTrue(eventually { toasts.isNotEmpty() })
        assertEquals(listOf("AI usage is set to none here, so no speech can be generated."), toasts)
    }
}
