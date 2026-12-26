package org.loore.app.feature.write

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.addPathNodes
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.core.content.edit
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.more.shareDir
import org.loore.app.feature.more.shareFile
import org.loore.core.audio.AudioTimeFormat
import org.loore.core.audio.DictationController
import org.loore.core.audio.DictationPermissions
import org.loore.core.feature.NodeFormModel

/**
 * The notices above the form's buttons while it records (the iPhone's
 * `StreamingMicButton` notices): offline, and paused by an interruption.
 */
@Composable
fun DictationNotices(dictation: DictationController, online: Boolean) {
    val c = Loore.colors
    val d by dictation.snapshot.collectAsState()
    if (d.state != DictationController.State.RECORDING) return
    Column(Modifier.padding(top = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        if (!online) Notice(DictationTexts.OFFLINE, c.accent)
        if (d.isInterrupted) Notice(DictationTexts.INTERRUPTED, c.error)
    }
}

/**
 * Record into the writing form (port of `StreamingMicButton.swift`): Record →
 * the running clock (Stop) → finalizing → the transcript lands in the form.
 * After an interruption the button becomes Resume and "Stop & save" appears.
 * "Save audio" shares the recording so far. Apart from the clock and "Retry"
 * the buttons are icons with spoken labels (#398).
 */
@Composable
fun DictationButtons(
    model: NodeFormModel,
    dictation: DictationController,
    online: Boolean,
    // The form's, when the button can move between the form and the row pinned above the keyboard.
    permissions: DictationPermissions = rememberDictationPermissions(),
    scope: CoroutineScope = rememberCoroutineScope(),
) {
    val c = Loore.colors
    val d by dictation.snapshot.collectAsState()
    val form by model.state.collectAsState()
    val context = LocalContext.current
    val state = d.state
    val interrupted = d.isInterrupted && state == DictationController.State.RECORDING
    val idleOffline = !online && state == DictationController.State.IDLE
    // Only starting can be locked: AI usage None, the entry's or the account's (Peter, 2026-12-14), greys out
    // Record, and so does another recording's text on its way into the box. Stop, Resume and Retry always work,
    // also after None was chosen while it records.
    val disabled = state == DictationController.State.IDLE &&
        (form.loading || form.isRecoveringAudio || form.aiUsage == org.loore.core.model.AIUsage.OFF || model.accountAIOff)
    val blocked = disabled || idleOffline || state == DictationController.State.INITIALIZING ||
        state == DictationController.State.FINALIZING
    val words = (state == DictationController.State.RECORDING && !interrupted) || state == DictationController.State.ERROR
    val clock = AudioTimeFormat.clock(d.elapsed)
    val label = when (state) {
        DictationController.State.IDLE, DictationController.State.INITIALIZING -> if (idleOffline) "Offline" else "Record"
        DictationController.State.RECORDING -> if (interrupted) "Resume recording" else "Stop recording"
        DictationController.State.FINALIZING -> "Finalizing"
        DictationController.State.ERROR -> "Error. Retry recording"
    }
    val reason = when {
        state != DictationController.State.IDLE -> null
        idleOffline -> model.audioDisabledReason ?: "You're offline — reconnect to record audio."
        else -> model.audioDisabledReason
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        OutlineControl(
            onClick = { model.dictationPressed(permissions) },
            enabled = !blocked,
            dim = disabled || idleOffline,
            iconOnly = !words,
            modifier = Modifier
                .semantics {
                    contentDescription = label
                    stateDescription = if (state == DictationController.State.RECORDING && !interrupted) clock else reason ?: ""
                }
                .testTag("nodeForm.record"),
        ) {
            when (state) {
                DictationController.State.IDLE, DictationController.State.INITIALIZING ->
                    Glyph(if (idleOffline) DictationGlyphs.micSlash else DictationGlyphs.mic)
                DictationController.State.RECORDING -> if (interrupted) {
                    Glyph(DictationGlyphs.play)
                } else {
                    Glyph(DictationGlyphs.stop, size = 12)
                    Text(clock, style = LooreType.button.copy(fontFeatureSettings = "tnum"), color = c.textSecondary)
                }
                DictationController.State.FINALIZING ->
                    CircularProgressIndicator(Modifier.size(14.dp), color = c.accent, strokeWidth = 1.5.dp)
                DictationController.State.ERROR -> {
                    Glyph(DictationGlyphs.alert, size = 13)
                    Text("Retry", style = LooreType.button, color = c.textSecondary)
                }
            }
        }
        if (interrupted) {
            OutlineControl(
                onClick = dictation::stop,
                iconOnly = true,
                modifier = Modifier.semantics { contentDescription = "Stop & save" }.testTag("nodeForm.stopSave"),
            ) { Glyph(DictationGlyphs.stop) }
        }
        if (d.hasRecording) {
            OutlineControl(
                onClick = {
                    // The application's context: the form may be gone when the file is written.
                    val appContext = context.applicationContext
                    scope.launch {
                        val file = dictation.writeRecordingFile(shareDir(appContext)) ?: return@launch
                        shareFile(appContext, file, "audio/mp4")
                    }
                },
                iconOnly = true,
                modifier = Modifier.semantics { contentDescription = "Save audio" }.testTag("nodeForm.saveAudio"),
            ) { Glyph(DictationGlyphs.download) }
        }
    }
}

/**
 * The record tap's permissions (as the Voice screen asks them): the
 * microphone when not granted, and notifications once (Android 13 and later).
 * A form that leaves the screen while a question is open counts it as refused,
 * so its dictation never waits for an answer that cannot come.
 */
@Composable
internal fun rememberDictationPermissions(): DictationPermissions {
    val context = LocalContext.current
    val pending = remember { arrayOfNulls<CompletableDeferred<Boolean>>(2) }
    val micLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        pending[0]?.complete(granted)
    }
    val notificationLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        pending[1]?.complete(granted)
    }
    DisposableEffect(Unit) {
        onDispose { pending.forEach { it?.complete(false) } }
    }
    return remember(context) {
        object : DictationPermissions {
            override suspend fun microphone(): Boolean {
                if (granted(context, Manifest.permission.RECORD_AUDIO)) return true
                val answer = CompletableDeferred<Boolean>().also { pending[0] = it }
                micLauncher.launch(Manifest.permission.RECORD_AUDIO)
                return answer.await()
            }

            override suspend fun notifications() {
                if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
                if (granted(context, Manifest.permission.POST_NOTIFICATIONS)) return
                // The same record as the Voice screen's: asked once, at the first record tap.
                val prefs = context.getSharedPreferences("loore_device", Context.MODE_PRIVATE)
                if (prefs.getBoolean(ASKED_NOTIFICATIONS, false)) return
                prefs.edit { putBoolean(ASKED_NOTIFICATIONS, true) }
                val answer = CompletableDeferred<Boolean>().also { pending[1] = it }
                notificationLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                answer.await()
            }
        }
    }
}

private const val ASKED_NOTIFICATIONS = "loore_asked_notifications"

/** The notices' words (the iPhone's). */
internal object DictationTexts {
    const val OFFLINE = "Offline — recording continues, uploads will retry when connection returns"
    const val INTERRUPTED = "Recording paused — another app took the microphone. Audio up to the interruption is saved."
}

private fun granted(context: Context, permission: String): Boolean =
    ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED

/** The form's outline button (`LooreButtonStyle(kind: .outline)`), with icon content; icon-only ones are square-ish. */
@Composable
private fun OutlineControl(
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    dim: Boolean = !enabled,
    iconOnly: Boolean,
    content: @Composable () -> Unit,
) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.control)
    Row(
        modifier
            .alpha(if (dim) 0.35f else 1f)
            .heightIn(min = 40.dp)
            .widthIn(min = if (iconOnly) 44.dp else 0.dp)
            .border(1.dp, c.border, shape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .padding(horizontal = if (iconOnly) 12.dp else 16.dp, vertical = 10.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp, Alignment.CenterHorizontally),
        verticalAlignment = Alignment.CenterVertically,
    ) { content() }
}

@Composable
private fun Glyph(vector: ImageVector, size: Int = 18) {
    Icon(vector, contentDescription = null, tint = Loore.colors.textSecondary, modifier = Modifier.size(size.dp))
}

@Composable
private fun Notice(text: String, color: Color) {
    val c = Loore.colors
    Box(
        Modifier
            .fillMaxWidth()
            .background(c.bgCard, RoundedCornerShape(6.dp))
            .border(1.dp, color, RoundedCornerShape(6.dp))
            .padding(horizontal = 10.dp, vertical = 4.dp),
    ) {
        Text(text, style = LooreType.sans(12f), color = color)
    }
}

/** The dictation's glyphs on the app's 24-unit grid (the iPhone's mic, stop, play, save and alert symbols). */
private object DictationGlyphs {
    private fun build(name: String, outline: List<String>, filled: List<String> = emptyList()): ImageVector {
        val b = ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f)
        for (d in outline) {
            b.addPath(
                pathData = addPathNodes(d), stroke = SolidColor(Color.Black), strokeLineWidth = 1.6f,
                strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
            )
        }
        for (d in filled) b.addPath(pathData = addPathNodes(d), fill = SolidColor(Color.Black))
        return b.build()
    }

    private val micPaths = listOf("M9 6a3 3 0 0 1 6 0v5a3 3 0 0 1-6 0z", "M6 11a6 6 0 0 0 12 0", "M12 17v3.5", "M9 20.5h6")
    val mic = build("mic", micPaths)
    val micSlash = build("micSlash", micPaths + "M4.5 4.5l15 15")
    val stop = build("stop", emptyList(), listOf("M6.5 6.5h11v11h-11z"))
    val play = build("play", emptyList(), listOf("M8 5.5v13l10.5-6.5z"))
    val download = build("download", listOf("M12 21a9 9 0 1 0 0-18a9 9 0 1 0 0 18z", "M12 7.5v8.5", "M8.5 12.5l3.5 3.5l3.5-3.5"))
    val alert = build("alert", listOf("M12 21a9 9 0 1 0 0-18a9 9 0 1 0 0 18z", "M12 7.5v5.5"), listOf("M11 16.5a1 1 0 1 0 2 0a1 1 0 1 0-2 0z"))
}
