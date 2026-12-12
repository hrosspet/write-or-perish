package org.loore.core.feature

import okhttp3.mockwebserver.MockResponse
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.Seen
import org.loore.core.StubbedAppTest
import org.loore.core.nav.AppRoute

/** The thread page's Voice Mode (the iPhone's `ThreadModel.startVoice` and `testVoiceModeNamesNoModel`). */
class VoiceModeButtonTest : StubbedAppTest() {
    private val prefetch = NodePrefetch(scope, fetch = { ThreadModel.fetch(app.api, it) })
    private val path: List<AppRoute> get() = app.router.path(app.router.selectedTab.value)

    private val entry = """
        {"id":10,"content":"entry","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"private",
         "ai_usage":"chat","child_count":0,"children":[],"ancestors":[]}
    """.trimIndent()

    private suspend fun loaded(voice: (Seen) -> MockResponse): ThreadModel {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/10" -> json(200, entry)
                "POST /api/voice/from-node/10" -> voice(r)
                else -> json(200, "{}")
            }
        }
        return ThreadModel(10, null, app, prefetch, scope).also { it.load() }
    }

    @Test
    fun voiceModeNamesNoModelAndOpensVoiceOnTheAnsweredNode() = test {
        val model = loaded { json(200, """{"mode":"ready","llm_node_id":12,"parent_id":12,"fresh":false}""") }
        model.startVoice()
        assertTrue(eventually { path.lastOrNull() is AppRoute.Voice })
        assertEquals(AppRoute.Voice(parentId = 12, resumeLLMId = null, glean = false), path.last())
        assertEquals(emptyMap<String, Any>(), body("POST /api/voice/from-node/10"))
        assertFalse(model.voiceLoading.value)
    }

    @Test
    fun aReplyBeingWrittenIsResumedInVoice() = test {
        val model = loaded { json(200, """{"mode":"processing","llm_node_id":13,"parent_id":10,"fresh":true}""") }
        model.startVoice()
        assertTrue(eventually { path.lastOrNull() is AppRoute.Voice })
        assertEquals(AppRoute.Voice(parentId = 10, resumeLLMId = 13), path.last())
    }

    @Test
    fun aThreadClosedToAIOpensVoiceToSayWhy() = test {
        val model = loaded { json(403, """{"error":"Voice mode needs AI to listen and reply.","code":"ai_usage_none","scope":"thread"}""") }
        model.startVoice()
        assertTrue(eventually { path.lastOrNull() is AppRoute.Voice })
        assertEquals(AppRoute.Voice(parentId = 10), path.last())
        assertNull(model.state.value.pageError)
    }

    @Test
    fun aDeletedNodeIsAToastAndOtherFailuresTheLine() = test {
        val model = loaded { json(410, """{"error":"This node has been deleted."}""") }
        model.startVoice()
        assertTrue(eventually { app.toasts.toasts.value.any { it.message == "This node has been deleted." } })
        assertNull(model.state.value.pageError)

        backend.stub { r -> if (r.call == "GET /api/nodes/10") json(200, entry) else json(500, "{}") }
        model.startVoice()
        assertTrue(eventually { model.state.value.pageError != null })
        assertEquals("Error starting voice session.", model.state.value.pageError)
        assertFalse(path.any { it is AppRoute.Voice })
    }
}
