package org.loore.app.feature.voice

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.launch
import org.loore.app.state.AppContainer
import org.loore.app.state.SessionModels
import org.loore.core.nav.AppRoute
import org.loore.core.voice.VoiceScreenHost
import org.loore.core.voice.VoiceScreenModel

/**
 * The Voice screen on its route (design §3.10): the conversation lives in
 * the app's [org.loore.app.audio.AudioCenter]; this screen observes it. The
 * microphone permission is asked at the record tap, before `init`, and the
 * notification permission at the first tap (Android 13 and later), as on
 * the iPhone; refusing either leaves the app usable.
 */
@Composable
fun VoiceRoute(route: AppRoute.Voice, tab: org.loore.core.nav.AppTab, index: Int, container: AppContainer, models: SessionModels) {
    val context = LocalContext.current
    val audio = container.audio
    val pending = remember { arrayOfNulls<CompletableDeferred<Boolean>>(2) }
    val micLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        pending[0]?.complete(granted)
    }
    val notificationLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        pending[1]?.complete(granted)
    }
    val host = remember(audio) {
        object : VoiceScreenHost {
            override suspend fun ensureMicrophone(): Boolean {
                // A debug build reading a file needs no microphone (the iPhone's debug file source).
                if (audio.usesDebugSound) return true
                return org.loore.core.audio.MicrophoneAccess.ensure(
                    granted = granted(context, Manifest.permission.RECORD_AUDIO),
                    request = {
                        val answer = CompletableDeferred<Boolean>().also { pending[0] = it }
                        micLauncher.launch(Manifest.permission.RECORD_AUDIO)
                        answer.await()
                    },
                    toast = { text, seconds -> container.app.toasts.show(text, seconds) },
                )
            }

            override suspend fun requestNotificationPermission() {
                if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
                if (granted(context, Manifest.permission.POST_NOTIFICATIONS)) return
                val prefs = context.getSharedPreferences("loore_device", android.content.Context.MODE_PRIVATE)
                // Asked once, at the first record tap; the system remembers a refusal.
                if (prefs.getBoolean(ASKED_NOTIFICATIONS, false)) return
                prefs.edit().putBoolean(ASKED_NOTIFICATIONS, true).apply()
                val answer = CompletableDeferred<Boolean>().also { pending[1] = it }
                notificationLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                answer.await()
            }

            override fun voiceScreenVisible(visible: Boolean) = audio.setVoiceScreenVisible(visible)

            override val waiting get() = container.uploads.unopened.waiting

            override fun discardWaiting(name: String) = container.uploads.unopened.discard(name)
        }
    }
    val scope = rememberCoroutineScope()
    val model = remember(route, audio) {
        VoiceScreenModel(
            app = container.app,
            voice = audio.voice,
            approvals = audio.approvals,
            checks = audio.backend,
            player = audio.player,
            host = host,
            prefetch = models.prefetch,
            scope = scope,
            parentId = route.parentId,
            resumeLLMId = route.resumeLLMId,
            glean = route.glean,
            page = models.voicePage(tab, index, route),
        )
    }
    DisposableEffect(model) {
        model.appear()
        // A new conversation goes by the account's AI usage, which can have changed on another device.
        if (model.routeThreadId == null) models.scope.launch { container.app.refreshAccountDefaults() }
        onDispose { model.disappear() }
    }
    LaunchedEffect(model) { model.load() }
    val actions = remember(audio) {
        LiveActions(
            stop = audio.voice::stop, mute = audio.voice::mute, goOn = { audio.call.goOn() },
            resume = audio.voice::resumeRecording, choose = audio.call::choose,
        )
    }
    val live: LiveRecordingSlot = { turn, question ->
        val state by audio.call.state.collectAsState()
        LiveRecording(turn, state, audio.call.wave, question, actions)
    }
    VoiceScreen(model, audio.inputLevel, live, proposal = { content, nodeId, meta ->
        VoiceProposal(container, models, audio.voice, content, nodeId, meta)
    }, errand = { content, nodeId, meta ->
        // The session goes on: the note is a link, not the next page (A.240).
        org.loore.app.feature.errand.ErrandOffer(nodeId, content, meta, container.app, models, stay = true)
    })
}

/**
 * The reply's proposal card under the player (the iPhone's `VoiceProposalSlot`):
 * the thread's card over the voice turn's copy of the reply. A tick is
 * shown at once and saved over the text on screen; an accepted proposal's
 * status stays with the turn.
 */
@Composable
private fun VoiceProposal(
    container: AppContainer,
    models: SessionModels,
    voice: org.loore.core.voice.VoiceTurnController,
    content: String,
    nodeId: Int,
    meta: List<org.loore.core.model.ToolCallMeta>?,
) {
    val app = container.app
    val edits = remember(nodeId) { org.loore.core.feature.ContentEditQueue(models.scope) }
    val host = remember(nodeId, voice) {
        org.loore.app.feature.thread.ProposalCardHost(
            // The reply is the model's answer in the person's own conversation.
            canAct = true,
            shareOnly = false,
            applyContentEdit = { edit, failure ->
                edits.apply(
                    edit,
                    org.loore.core.feature.ContentEditQueue.Target(
                        onScreen = { voice.replyContent },
                        show = voice::setReplyContent,
                        save = { text, base ->
                            app.api.put(org.loore.core.net.ApiPath.node(nodeId), kotlinx.serialization.json.buildJsonObject {
                                put("content", kotlinx.serialization.json.JsonPrimitive(text))
                                put("base_content", kotlinx.serialization.json.JsonPrimitive(base))
                            }, org.loore.core.model.NodeUpdateResponse::from)
                        },
                        notify = { app.toasts.show(it, 8.0) },
                        newerMessage = org.loore.core.feature.ThreadModel.NEWER_ENTRY_MESSAGE,
                    ),
                    failure,
                )
            },
            toolMetaUpdated = { name, updates -> voice.updateToolMeta(name, updates) },
        )
    }
    org.loore.app.feature.thread.ProposalCard(nodeId, content, meta, host, app, models, onLink = { link ->
        val route = AppRoute.parse(link, app.environment) ?: return@ProposalCard
        if (route is AppRoute.Thread) models.openThread(route.id) else app.open(route)
    })
}

private const val ASKED_NOTIFICATIONS = "loore_asked_notifications"

private fun granted(context: android.content.Context, permission: String): Boolean =
    ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED
