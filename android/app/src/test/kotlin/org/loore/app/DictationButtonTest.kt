package org.loore.app

import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.state.SessionModels
import org.loore.core.audio.DictationController
import org.loore.core.audio.DictationPermissions
import org.loore.core.audio.DictationPlatform
import org.loore.core.audio.RecordedChunk
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.InMemorySecureStore
import org.loore.core.feature.NodeFormConfig
import org.loore.core.feature.NodeFormModel
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.net.ApiClient
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs
import org.loore.core.voice.LocalNotice
import org.loore.core.voice.VoiceRecording
import org.robolectric.shadows.ShadowLooper
import java.lang.reflect.Proxy

/**
 * The writing form's microphone under Robolectric: where it shows and when
 * it is greyed out, and the form's lifetime ending its dictation (the
 * iPhone's `testTheFormsDictationLeavesWhenTheFormsStateIsReleased`).
 * Nothing here reaches a server or a microphone.
 */
@RunWith(AndroidJUnit4::class)
class DictationButtonTest {
    @get:Rule
    val compose = createComposeRule()

    /** No device: nothing here records. */
    private object NoDevice : DictationPlatform {
        override val deviceKey = "KEY"
        override val usesDebugAudioFile = false
        override val voiceActive = false
        override fun makeRecorder(observer: (RecordedChunk) -> Unit): VoiceRecording = error("no recording in these tests")
        override fun activateRecording() = Unit
        override fun reactivateRecording() = Unit
        override fun deactivateRecording() = Unit
        override fun playErrorSound() = Unit
        override fun playInterruptionAlert() = Unit
        override fun playLongRecordingWarning() = Unit
        override fun postNotice(notice: LocalNotice, body: String?) = Unit
        override fun withdrawNotice(notice: LocalNotice) = Unit
        override fun dictationRecording(dictation: DictationController) = Unit
        override fun dictationStopped(dictation: DictationController) = Unit
        override fun dictationInProgress(dictation: DictationController, inProgress: Boolean) = Unit
    }

    /** A device whose recorder takes no sound and says only that its recording is lost ([fatal]). */
    private class Device : DictationPlatform by NoDevice {
        override val usesDebugAudioFile = true
        var fatal: (String) -> Unit = {}

        @Suppress("UNCHECKED_CAST")
        override fun makeRecorder(observer: (RecordedChunk) -> Unit): VoiceRecording = Proxy.newProxyInstance(
            VoiceRecording::class.java.classLoader, arrayOf(VoiceRecording::class.java),
        ) { _, method, args ->
            if (method.name == "setOnFatal") fatal = args[0] as (String) -> Unit
            if (method.name == "getElapsed") 3.0 else null
        } as VoiceRecording
    }

    /** The microphone question stays open: the dictation waits in its start. */
    private class OpenQuestion : DictationPermissions {
        val answer = CompletableDeferred<Boolean>()
        override suspend fun microphone(): Boolean = answer.await()
        override suspend fun notifications() = Unit
    }

    /** Pointed at a closed port, and answered inside the client: nothing here reaches a server. A recording gets its draft. */
    private val client = OkHttpClient.Builder().addInterceptor { chain ->
        val recording = chain.request().url.encodedPath == "/api/drafts/streaming/init"
        Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(if (recording) 201 else 404).message("stand-in")
            .body((if (recording) """{"session_id":"s1"}""" else "{}").toResponseBody("application/json".toMediaType())).build()
    }.build()

    private fun app(): AppState {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
        val api = ApiClient(AppEnvironment.PRODUCTION, baseClient = client, originOverride = "http://127.0.0.1:9")
        return AppState(api, AuthService(api, CookieVault(InMemorySecureStore(), AppEnvironment.PRODUCTION)), InMemoryPrefs(), scope).apply {
            useForTesting(CurrentUser(id = 5, approved = true, termsUpToDate = true, craftMode = true, defaultAIUsage = AIUsage.CHAT))
        }
    }

    private fun show(app: AppState, models: SessionModels, config: NodeFormConfig = NodeFormConfig(parentId = null)) {
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                androidx.compose.foundation.layout.Column {
                    org.loore.app.feature.write.NodeForm("test", config, app, models, onSuccess = {})
                }
            }
        }
    }

    private fun label(text: String) = SemanticsMatcher.expectValue(SemanticsProperties.ContentDescription, listOf(text))

    @Test
    fun theMicrophoneShowsBesideSendAndWaitsForAIUsage() {
        val app = app()
        val models = SessionModels(app) { NoDevice }
        show(app, models)
        // Below the selectors, past the test screen's height: present, not necessarily on screen.
        compose.onNodeWithTag("nodeForm.record").assertExists().assertIsEnabled().assert(label("Record"))
        compose.onNodeWithTag("nodeForm.saveAudio").assertDoesNotExist()

        models.form("test") { error("made by the form") }.chooseAIUsage(AIUsage.OFF)
        compose.onNodeWithTag("nodeForm.record").assertIsNotEnabled()

        models.form("test") { error("made by the form") }.chooseAIUsage(AIUsage.CHAT)
        app.online.value = false
        compose.onNodeWithTag("nodeForm.record").assertIsNotEnabled().assert(label("Offline"))
        models.close()
    }

    /** AI usage None locks only the start: one that runs can be stopped, a paused one resumed and a failed one cleared. */
    @Test
    fun noneChosenWhileItRecordsLocksNoButton() {
        val app = app()
        val device = Device()
        val models = SessionModels(app) { device }
        show(app, models)
        val model = models.form("test") { error("made by the form") }
        val button = compose.onNodeWithTag("nodeForm.record")
        button.performSemanticsAction(SemanticsActions.OnClick)
        compose.waitUntil(5_000) {
            ShadowLooper.idleMainLooper()
            model.dictation!!.state == DictationController.State.RECORDING
        }
        model.chooseAIUsage(AIUsage.OFF)
        button.assertIsEnabled().assert(label("Stop recording"))
        model.dictation!!.systemInterruptionBegan()
        button.assertIsEnabled().assert(label("Resume recording"))
        compose.onNodeWithTag("nodeForm.stopSave").assertIsEnabled()
        device.fatal("This recording could not be saved.")
        button.assertIsEnabled().assert(label("Error. Retry recording"))
        button.performSemanticsAction(SemanticsActions.OnClick)
        button.assertIsNotEnabled().assert(label("Record"))
        models.close()
    }

    @Test
    fun anEditFormAndAFormWithoutTheAppsAudioHaveNoMicrophone() {
        val app = app()
        val models = SessionModels(app) { NoDevice }
        show(app, models, NodeFormConfig(edit = NodeFormConfig.Edit(9, "text")))
        compose.onNodeWithTag("nodeForm.record").assertDoesNotExist()
        models.close()
    }

    /** Without a microphone nothing else on the row follows the connection: Send must do so itself. */
    @Test
    fun sendOfAnEditFormGoesOffWithTheConnectionAndComesBackWithIt() {
        val app = app()
        val models = SessionModels(app) { NoDevice }
        show(app, models, NodeFormConfig(edit = NodeFormConfig.Edit(9, "text")))
        compose.waitUntil(10_000) {
            ShadowLooper.idleMainLooper()
            models.form("test") { error("made by the form") }.state.value.ready
        }
        compose.onNodeWithTag("nodeForm.send.edit").assertIsEnabled()
        app.online.value = false
        compose.onNodeWithTag("nodeForm.send.edit").assertIsNotEnabled()
        app.online.value = true
        compose.onNodeWithTag("nodeForm.send.edit").assertIsEnabled()
        models.close()
    }

    /** The form went away for good (its sheet closed, its page left the stack): its dictation ends with it. */
    @Test
    fun theFormsDictationLeavesWhenTheFormIsDropped() {
        val app = app()
        val models = SessionModels(app) { NoDevice }
        val model = models.form("sheet") {
            NodeFormModel(NodeFormConfig(parentId = null), app, models.scope, makeDictation = models.makeDictation)
        }
        val dictation = model.dictation!!
        model.dictationPressed(OpenQuestion())
        ShadowLooper.idleMainLooper()
        assertEquals(DictationController.State.INITIALIZING, dictation.state)
        assertTrue(model.isRecording)

        models.dropForm("sheet")
        assertEquals("not while the form is there; once dropped", DictationController.State.IDLE, dictation.state)
        assertFalse(model.isRecording)
        models.close()
    }

    /** Text mode's form stays for its next visit; its dictation goes once no Text mode is on a stack. */
    @Test
    fun textModesDictationLeavesWhenTextModeLeavesTheStacks() {
        val app = app()
        val models = SessionModels(app) { NoDevice }
        val key = "${SessionModels.TEXT_MODE_FORM}0/true/false"
        val model = models.form(key) {
            NodeFormModel(NodeFormConfig(parentId = null), app, models.scope, makeDictation = models.makeDictation)
        }
        model.dictationPressed(OpenQuestion())
        ShadowLooper.idleMainLooper()
        assertEquals(DictationController.State.INITIALIZING, model.dictation!!.state)

        // A tab switch or a page pushed over it: Text mode is still on its stack.
        models.prune(mapOf(AppTab.REFLECT to listOf(AppRoute.TextMode())))
        assertEquals(DictationController.State.INITIALIZING, model.dictation!!.state)

        models.prune(mapOf(AppTab.REFLECT to emptyList()))
        assertEquals(DictationController.State.IDLE, model.dictation!!.state)
        assertSame("the form stays", model, models.form(key) { error("kept") })
        models.close()
    }

    @Test
    fun signOutStopsADictation() {
        val app = app()
        val models = SessionModels(app) { NoDevice }
        val model = models.form("sheet") {
            NodeFormModel(NodeFormConfig(parentId = null), app, models.scope, makeDictation = models.makeDictation)
        }
        model.dictationPressed(OpenQuestion())
        ShadowLooper.idleMainLooper()
        models.close()
        assertEquals(DictationController.State.IDLE, model.dictation!!.state)
    }
}
