package org.loore.app.feature.voice

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CompletableDeferred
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
fun VoiceRoute(route: AppRoute.Voice, container: AppContainer, models: SessionModels) {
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
                if (audio.debugAudioFile != null) return true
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

            override fun forgetLocalChunks(sessionId: String) = container.uploads.uploader.forget(sessionId)

            override suspend fun awaitAbandonedReleased() {
                container.uploads.releasing?.join()
            }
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
        )
    }
    DisposableEffect(model) {
        model.appear()
        onDispose { model.disappear() }
    }
    LaunchedEffect(model) { model.load() }
    VoiceScreen(model, audio.inputLevel)
}

private const val ASKED_NOTIFICATIONS = "loore_asked_notifications"

private fun granted(context: android.content.Context, permission: String): Boolean =
    ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED
