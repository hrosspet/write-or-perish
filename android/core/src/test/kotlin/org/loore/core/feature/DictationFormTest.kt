package org.loore.core.feature

import kotlinx.coroutines.CompletableDeferred
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.audio.DictationController
import org.loore.core.audio.FakeDictationPlatform
import org.loore.core.audio.FakePermissions
import org.loore.core.audio.FakeStreams
import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel
import org.loore.core.state.PrefKey
import org.loore.core.voice.FakeRecorder

private fun JsonObject.str(key: String) = this[key]?.jsonPrimitive?.content
private fun JsonObject.flag(key: String) = this[key]?.jsonPrimitive?.boolean

/**
 * A recorded entry in the writing form (ports of the recorded cases of
 * `SharedThreadTests` and `AutoReplyRefusalTests`, and of the form's
 * dictation hooks and recovered audio in `NodeFormModel.swift`).
 */
class DictationFormTest : StubbedAppTest() {
    private var captured: NodeFormResult? = null
    private val recorder = FakeRecorder(scope)
    private val platform = FakeDictationPlatform { recorder }
    private val streams = FakeStreams()
    private val permissions = FakePermissions()

    private fun form(config: NodeFormConfig, dictating: Boolean = false): NodeFormModel =
        NodeFormModel(
            config, app, scope,
            makeDictation = if (dictating) {
                {
                    DictationController(
                        app, platform, scope, streams.opener,
                        DictationController.Timings(tick = 0.01, statusPoll = 0.02, statusGiveUp = 5.0),
                    )
                }
            } else {
                null
            },
            recoveryPoll = org.loore.core.net.Poller.Options(intervalMs = 20, maxDurationMs = 5_000, maxConsecutiveErrors = 1),
        ).also { it.onSuccess = { result -> captured = result } }

    /** Write New Entry with the stored Agentic Reply choice and Auto-generate on. */
    private fun writeNewEntry(agentic: Boolean): NodeFormModel {
        prefs.setBool(PrefKey.AGENTIC_REPLY, agentic)
        prefs.setBool(PrefKey.AUTO_GENERATE, true)
        return form(NodeFormConfig(parentId = null, allowAgenticPrompt = true)).also {
            it.aiUsage = AIUsage.CHAT
            it.content = "hello"
        }
    }

    private val saveAsNode = "POST /api/drafts/streaming/s1/save-as-node"
    private val toasts: List<String> get() = app.toasts.toasts.value.map { it.message }

    // SharedThreadTests

    @Test
    fun aRecordedPublicEntryAsksForNoReply() = test {
        backend.stub { json(201, """{"id":30,"user_node_id":30,"privacy_level":"public"}""") }
        val model = writeNewEntry(agentic = true)
        model.privacy = PrivacyLevel.PUBLIC
        model.streamingSessionId = "s1"
        model.submit()
        val sent = body(saveAsNode)!!
        assertEquals(true, sent.flag("agentic"))
        assertNull(sent["auto_generate"])
    }

    /** A recorded entry is saved with the settings the form shows when it is sent. */
    @Test
    fun aRecordedEntryIsSavedWithTheSettingsTheFormShows() = test {
        backend.stub { json(201, """{"id":30,"user_node_id":30,"privacy_level":"private"}""") }
        val model = writeNewEntry(agentic = true)
        model.privacy = PrivacyLevel.PRIVATE
        model.aiUsage = AIUsage.OFF
        model.streamingSessionId = "s1"
        model.submit()
        val sent = body(saveAsNode)!!
        assertEquals("private", sent.str("privacy_level"))
        assertEquals("none", sent.str("ai_usage"))
        assertNull(sent["agentic"])
        assertNull("AI usage None asks for no reply", sent["auto_generate"])
        assertEquals("hello", sent.str("content"))
        assertNull("sent once", model.streamingSessionId)
        assertTrue(calls.contains("DELETE /api/drafts/"))
    }

    @Test
    fun textModeSavesARecordedEntryWithTheFormsSettings() = test {
        backend.stub { json(201, """{"id":31,"user_node_id":31}""") }
        TextMode.submit(NodeFormSubmission("hi", null, PrivacyLevel.PRIVATE, AIUsage.OFF, "k", streamingSessionId = "s2"), app)
        val plain = body("POST /api/drafts/streaming/s2/save-as-node")!!
        assertEquals("private", plain.str("privacy_level"))
        assertEquals("none", plain.str("ai_usage"))
        assertNull(plain["agentic"])
        assertNull(plain["auto_generate"])
        TextMode.submit(NodeFormSubmission("hi", null, PrivacyLevel.PUBLIC, AIUsage.TRAIN, "k", streamingSessionId = "s3"), app)
        val agentic = body("POST /api/drafts/streaming/s3/save-as-node")!!
        assertEquals("public", agentic.str("privacy_level"))
        assertEquals("train", agentic.str("ai_usage"))
        assertEquals(true, agentic.flag("agentic"))
        assertEquals("a public entry asks for no reply", false, agentic.flag("auto_generate"))
        assertFalse("no other route", calls.any { it == "POST /api/nodes/" || it == "POST /api/textmode/start" })
    }

    // AutoReplyRefusalTests, recorded

    private suspend fun sendRecorded(saved: String): NodeFormResult? {
        backend.stub { r -> if (r.call == saveAsNode) json(201, saved) else json(200, "{}") }
        prefs.setBool(PrefKey.AGENTIC_REPLY, false)
        prefs.setBool(PrefKey.AUTO_GENERATE, true)
        val model = form(NodeFormConfig(parentId = null, allowAgenticPrompt = true))
        model.aiUsage = AIUsage.CHAT
        model.privacy = PrivacyLevel.PRIVATE
        model.content = "Use {user_export}"
        model.streamingSessionId = "s1"
        model.submit()
        assertEquals(true, body(saveAsNode)?.flag("auto_generate"))
        return captured
    }

    @Test
    fun aRecordedEntrysRefusedReplySaysWhy() = test {
        val refusal = "{user_export} without a token limit loads your whole archive into every reply."
        val result = sendRecorded("""{"id":30,"user_node_id":30,"llm_error":"$refusal"}""")
        assertEquals(listOf(refusal), toasts)
        assertEquals(30, result?.id)
        assertNull(result?.awaitLLM)
    }

    @Test
    fun aRecordedEntryTooLongForAReplyIsNotToasted() = test {
        val result = sendRecorded(
            """{"id":30,"user_node_id":30,"llm_error":"This thread is too long for another AI reply.","llm_error_code":"thread_too_long"}""",
        )
        assertTrue("the entry's page shows the limit", toasts.isEmpty())
        assertEquals("thread_too_long", result?.llmErrorCode)
    }

    @Test
    fun aRecordedEntrysReplyThatStartsIsNotToasted() = test {
        val result = sendRecorded("""{"id":30,"user_node_id":30,"llm_node_id":31}""")
        assertTrue(toasts.isEmpty())
        assertEquals(31, result?.awaitLLM)
    }

    // The inline reply and the dictation hooks

    /** A reply's transcript: the form's settings, no agentic prompt, no reply asked for (the thread page decides). */
    @Test
    fun aRecordedReplyIsSavedWithTheFormsSettingsOnly() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/7" -> json(404, """{"error":"not found"}""")
                saveAsNode -> json(201, """{"id":40,"privacy_level":"private"}""")
                else -> json(200, "{}")
            }
        }
        val model = form(NodeFormConfig(parentId = 7))
        model.aiUsage = AIUsage.CHAT
        model.content = "spoken reply"
        model.streamingSessionId = "s1"
        model.submit()
        val sent = body(saveAsNode)!!
        assertEquals(setOf("content", "privacy_level", "ai_usage", "send_key", "parent_id"), sent.keys)
        assertEquals(40, captured?.id)
        assertEquals(PrivacyLevel.PRIVATE, captured?.privacy)
        assertFalse(calls.contains("POST /api/nodes/"))
    }

    @Test
    fun theTranscriptGoesAfterTheTextWithABlankLineAndSendWaitsForIt() = test {
        backend.stub { json(200, """{"id":5,"content":"x","updated_at":"2026-12-11T10:00:00Z"}""") }
        val model = form(NodeFormConfig(parentId = null))
        model.content = "Typed first."
        assertTrue(model.canSubmit)
        model.dictationStarted()
        assertTrue(model.isRecording)
        assertFalse("Send waits for the transcript", model.canSubmit)
        assertEquals("Finish the current recording first.", model.audioDisabledReason)

        model.dictationTranscript("spoken")
        assertEquals("Typed first.\n\nspoken", model.content)
        model.dictationTranscript("spoken words")
        assertEquals("the whole transcript replaces the last", "Typed first.\n\nspoken words", model.content)

        model.dictationFinished("s9", "spoken words, all of them")
        assertEquals("Typed first.\n\nspoken words, all of them", model.content)
        assertEquals("s9", model.streamingSessionId)
        assertFalse(model.isRecording)
        assertTrue(model.hasDraft)
        assertTrue(model.canSubmit)
        assertTrue("the draft is saved", eventually { calls.contains("POST /api/drafts/") })
    }

    @Test
    fun anEmptyFormTakesTheTranscriptAsItIs() = test {
        val model = form(NodeFormConfig(parentId = null))
        model.dictationStarted()
        model.dictationTranscript("only spoken")
        assertEquals("only spoken", model.content)
    }

    @Test
    fun aFailedDictationSaysWhyAndARefusedOneLeavesItToTheBanner() = test {
        val model = form(NodeFormConfig(parentId = null))
        model.dictationStarted()
        model.dictationFailed("The microphone could not start.", spendCapped = false)
        assertEquals("The microphone could not start.", model.error)
        assertFalse(model.isRecording)

        val other = form(NodeFormConfig(parentId = null))
        other.dictationStarted()
        other.dictationFailed(null, spendCapped = true)
        assertNull(other.error)
        assertFalse(other.isRecording)

        val third = form(NodeFormConfig(parentId = null))
        third.dictationFailed(null, spendCapped = false)
        assertEquals("Streaming transcription failed", third.error)
    }

    // The microphone button through the form

    private val publicParent = """{"id":7,"content":"theirs","node_type":"user","user":{"id":99,"username":"other"},""" +
        """"privacy_level":"public","ai_usage":"chat","child_count":0}"""

    /**
     * Record → the live text → Stop → the transcript → Send. The recording's
     * draft starts with the privacy the form shows (a reply under someone
     * else's public entry is public), and Send saves it through `save-as-node`.
     */
    @Test
    fun theMicrophoneRecordsIntoTheFormAndSendSavesTheRecording() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/7" -> json(200, publicParent)
                "GET /api/drafts/" -> json(404, """{"error":"no draft"}""")
                "POST /api/drafts/streaming/init" -> json(201, """{"session_id":"s1"}""")
                "GET /api/drafts/streaming/s1/status" ->
                    json(200, """{"session_id":"s1","streaming_status":"completed","content":"hello from the phone","chunks":[]}""")
                saveAsNode -> json(201, """{"id":41,"privacy_level":"public"}""")
                else -> json(200, """{"id":5,"content":"x","updated_at":"2026-12-11T10:00:00Z"}""")
            }
        }
        val model = form(NodeFormConfig(parentId = 7), dictating = true)
        model.start()
        assertTrue(model.lockPrivacy)
        val dictation = model.dictation!!

        model.dictationPressed(permissions)
        assertTrue(model.isRecording)
        assertTrue(eventually { dictation.state == DictationController.State.RECORDING })
        assertEquals("public", body("POST /api/drafts/streaming/init")?.str("privacy_level"))
        assertEquals("chat", body("POST /api/drafts/streaming/init")?.str("ai_usage"))
        assertEquals("7", body("POST /api/drafts/streaming/init")?.get("parent_id")?.jsonPrimitive?.content)

        streams.push("content_update", """{"content":"hello","completed_chunks":1}""")
        assertTrue(eventually { model.content == "hello" })

        model.dictationPressed(permissions) // Stop
        assertTrue(eventually { !model.isRecording })
        assertEquals("hello from the phone", model.content)
        assertEquals("s1", model.streamingSessionId)

        model.submit()
        assertEquals("a public reply asks first, as a typed one does", NodeFormModel.Dialog.PublicReply, model.dialog)
        model.submit(publicConfirmed = true)
        val sent = body(saveAsNode)!!
        assertEquals("public", sent.str("privacy_level"))
        assertEquals("hello from the phone", sent.str("content"))
        assertEquals(41, captured?.id)
    }

    @Test
    fun aiUsageNoneOrOfflineNeverStartsADictation() = test {
        backend.stub { json(200, "{}") }
        val model = form(NodeFormConfig(parentId = null), dictating = true)
        model.aiUsage = AIUsage.OFF
        assertTrue(model.dictationDisabled)
        assertEquals(
            "Set AI Usage to Chat or Train to record or upload audio — transcription needs AI access.",
            model.audioDisabledReason,
        )
        model.dictationPressed(permissions)
        model.aiUsage = AIUsage.CHAT
        app.online.value = false
        assertEquals("You're offline — reconnect to record or upload audio.", model.audioDisabledReason)
        model.dictationPressed(permissions)
        assertEquals(DictationController.State.IDLE, model.dictation!!.state)
        assertFalse(model.isRecording)
        assertEquals(0, permissions.microphoneAsked)
        assertTrue(calls.isEmpty())
    }

    @Test
    fun anEditFormHasNoMicrophone() = test {
        val model = form(NodeFormConfig(edit = NodeFormConfig.Edit(9, "text")), dictating = true)
        assertNull(model.dictation)
        assertNotNull(form(NodeFormConfig(parentId = 3), dictating = true).dictation)
    }

    /** The form went away for good while its dictation was starting: nothing records into it. */
    @Test
    fun aFormLeftWhileItsDictationStartsRecordsNothing() = test {
        backend.stub { json(200, "{}") }
        val model = form(NodeFormConfig(parentId = null), dictating = true)
        val question = CompletableDeferred<Boolean>().also { permissions.answer = it }
        model.dictationPressed(permissions)
        assertEquals(DictationController.State.INITIALIZING, model.dictation!!.state)
        model.leave()
        assertEquals(DictationController.State.IDLE, model.dictation!!.state)
        assertFalse(model.isRecording)
        question.complete(true)
        assertTrue(eventually { permissions.microphoneAsked == 1 })
        kotlinx.coroutines.delay(50)
        assertTrue("no session was made", calls.isEmpty())
    }

    /**
     * Text mode's form outlives its screen; when Text mode leaves the stacks
     * its recording is left for recovery and takes its live text with it.
     */
    @Test
    fun aRecordingLeftByItsFormTakesItsTextAndKeepsWhatWasTyped() = test {
        backend.stub { r ->
            when (r.call) {
                "POST /api/drafts/streaming/init" -> json(201, """{"session_id":"s1"}""")
                else -> json(200, "{}")
            }
        }
        val model = form(NodeFormConfig(parentId = null), dictating = true)
        model.content = "Typed."
        model.dictationPressed(permissions)
        assertTrue(eventually { model.dictation!!.state == DictationController.State.RECORDING })
        streams.push("content_update", """{"content":"spoken","completed_chunks":1}""")
        assertTrue(eventually { model.content == "Typed.\n\nspoken" })

        model.leave()
        assertEquals("Typed.", model.content)
        assertFalse(model.isRecording)
        assertNull(model.streamingSessionId)
        assertTrue(recorder.calls.contains("leave"))
        assertTrue("released for the Voice page's recovery", eventually { calls.contains("POST /api/drafts/streaming/s1/release") })
        assertFalse(calls.any { it.endsWith("/finalize") })
    }

    // Recovered audio

    @Test
    fun aRecoveredRecordingIsTranscribedIntoTheForm() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/drafts/" ->
                    json(200, """{"id":12,"content":"","session_id":"r1","has_stored_chunks":true,"updated_at":"2026-12-11T09:00:00Z"}""")
                "POST /api/drafts/streaming/r1/transcribe-remaining" -> json(200, """{"message":"ok"}""")
                "GET /api/drafts/streaming/r1/status" ->
                    json(200, """{"session_id":"r1","streaming_status":"completed","content":"words kept on the server","chunks":[]}""")
                else -> json(200, """{"id":12,"content":"x","updated_at":"2026-12-11T10:00:00Z"}""")
            }
        }
        val model = form(NodeFormConfig(parentId = null))
        model.start()
        assertEquals("words kept on the server", model.content)
        assertEquals("r1", model.streamingSessionId)
        assertTrue(model.hasDraft)
        assertFalse(model.isRecoveringAudio)
        val transcribe = calls.indexOf("POST /api/drafts/streaming/r1/transcribe-remaining")
        assertTrue(transcribe >= 0 && transcribe < calls.indexOf("GET /api/drafts/streaming/r1/status"))
        assertTrue("the text is saved in the draft", eventually { calls.contains("POST /api/drafts/") })
    }

    /** What is written after "Discard draft" is no recording's text: it goes the way of a typed entry. */
    @Test
    fun afterDiscardDraftTheNextTextIsSentAsTyped() = test {
        suspend fun discardsAndWrites(model: NodeFormModel, sent: String) {
            backend.seen.clear()
            model.discardDraft()
            assertNull(model.streamingSessionId)
            model.contentChanged("", "Typed.")
            model.submit()
            assertEquals("Typed.", body(sent)?.str("content"))
            assertFalse("$calls", calls.any { it.endsWith("/save-as-node") })
        }
        backend.stub { r ->
            when (r.call) {
                "GET /api/drafts/" ->
                    json(200, """{"id":12,"content":"","session_id":"r1","has_stored_chunks":true,"updated_at":"2026-12-11T09:00:00Z"}""")
                "POST /api/drafts/streaming/r1/transcribe-remaining" -> json(500, """{"error":"boom"}""")
                "POST /api/textmode/start" -> json(202, """{"conversation_id":1,"user_node_id":2,"llm_node_id":3}""")
                "POST /api/nodes/" -> json(201, """{"id":20}""")
                else -> json(200, """{"id":12,"content":"x","updated_at":"2026-12-11T10:00:00Z"}""")
            }
        }
        val dictated = writeNewEntry(agentic = true)
        dictated.dictationStarted()
        dictated.dictationFinished("s1", "Said aloud.")
        discardsAndWrites(dictated, "POST /api/textmode/start")

        val recovered = form(NodeFormConfig(parentId = null))
        recovered.start()
        assertFalse("its text did not come", recovered.isRecoveringAudio)
        discardsAndWrites(recovered, "POST /api/nodes/")
    }

    @Test
    fun aDraftWithoutStoredChunksIsNotRecovered() = test {
        backend.stub { r ->
            if (r.call == "GET /api/drafts/") json(200, """{"id":12,"content":"typed","session_id":"r1","has_stored_chunks":false}""")
            else json(200, "{}")
        }
        val model = form(NodeFormConfig(parentId = null))
        model.start()
        assertEquals("typed", model.content)
        assertNull(model.streamingSessionId)
        assertFalse(calls.any { it.contains("/streaming/") })
    }
}
