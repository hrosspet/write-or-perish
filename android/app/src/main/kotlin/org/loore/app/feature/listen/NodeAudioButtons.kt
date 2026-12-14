package org.loore.app.feature.listen

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import org.loore.app.audio.AudioCenter
import org.loore.app.audio.AudioFiles
import org.loore.app.designsystem.Loore
import org.loore.app.feature.more.shareDir
import org.loore.app.feature.more.shareFile
import org.loore.core.audio.ListenTarget
import org.loore.core.model.AIUsage

/** The app's audio for the screens that show speaker and download buttons. */
val LocalAudioCenter = staticCompositionLocalOf<AudioCenter?> { null }

/**
 * Speech sends the text to a speech model, so the server makes it only where
 * AI may read: nodes and profile versions whose AI usage is chat or train.
 * Saved references have no AI usage. An unknown AI usage does not turn it off.
 */
fun speechOff(target: ListenTarget, aiUsage: AIUsage?): Boolean = when (target) {
    is ListenTarget.Item -> false
    else -> aiUsage != null && !aiUsage.allowsAI
}

/**
 * The speaker (the iPhone's `SpeakerButton`, web `SpeakerIcon`): shown with
 * Voice mode, on a public node, or for the person's own recording; at 35 %
 * and inert where AI usage does not let AI read; a spinner while loading;
 * accent while it plays. The audio plays in the mini-player.
 */
@Composable
fun SpeakerButton(
    target: ListenTarget,
    content: String?,
    voiceMode: Boolean,
    isPublic: Boolean = false,
    aiUsage: AIUsage? = null,
    ownRecording: Boolean = false,
    onTtsGenerated: (() -> Unit)? = null,
) {
    val audio = LocalAudioCenter.current ?: return
    if (!voiceMode && !isPublic && !ownRecording) return
    val c = Loore.colors
    val off = speechOff(target, aiUsage)
    val loadingSource by audio.listen.loading.collectAsState()
    val queue by audio.player.state.collectAsState()
    val loading = loadingSource == target.source
    val playing = queue.source == target.source && queue.playing
    Box(
        Modifier
            .size(28.dp)
            .alpha(if (off) 0.35f else 1f)
            .clickable(enabled = !off && !loading) { audio.listen.listen(target, content, onTtsGenerated) }
            .semantics { contentDescription = if (off) "Audio off — No AI access" else if (loading) "Generating audio" else "Play audio" }
            .testTag("speaker.${target.id}"),
        contentAlignment = Alignment.Center,
    ) {
        if (loading) {
            CircularProgressIndicator(Modifier.size(14.dp), color = c.textSecondary, strokeWidth = 1.5.dp)
        } else {
            Icon(AudioGlyphs.speaker, contentDescription = null, tint = if (playing) c.accent else c.textSecondary, modifier = Modifier.size(16.dp))
        }
    }
}

/**
 * Download a node's audio (the iPhone's `DownloadAudioButton`): the
 * recording, the merged MP3 or the speech, offered in the share sheet from
 * the share folder (emptied at the next launch and at sign-out).
 */
@Composable
fun DownloadAudioButton(nodeId: Int, voiceMode: Boolean, isPublic: Boolean = false, aiUsage: AIUsage? = null, ownRecording: Boolean = false) {
    val audio = LocalAudioCenter.current ?: return
    if (!voiceMode && !isPublic && !ownRecording) return
    val c = Loore.colors
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var loading by remember { mutableStateOf(false) }
    val off = aiUsage == AIUsage.OFF
    Box(
        Modifier
            .size(28.dp)
            .alpha(if (off) 0.35f else 1f)
            .clickable(enabled = !off && !loading) {
                loading = true
                scope.launch {
                    try {
                        val file = AudioFiles.download(audio.backendApi, nodeId, shareDir(context))
                        shareFile(context, file, if (file.name.endsWith(".mp3")) "audio/mpeg" else "audio/*")
                    } catch (_: Exception) {
                        // Nothing to download, or it failed: the button can be tapped again.
                    } finally {
                        loading = false
                    }
                }
            }
            .semantics { contentDescription = if (off) "Download off — No AI access" else "Download audio" }
            .testTag("download.$nodeId"),
        contentAlignment = Alignment.Center,
    ) {
        if (loading) {
            CircularProgressIndicator(Modifier.size(14.dp), color = c.textSecondary, strokeWidth = 1.5.dp)
        } else {
            Icon(AudioGlyphs.download, contentDescription = null, tint = c.textSecondary, modifier = Modifier.size(16.dp))
        }
    }
}

internal object AudioGlyphs {
    private fun filled(name: String, path: String): ImageVector =
        ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f).apply {
            addPath(PathParser().parsePathString(path).toNodes(), fill = SolidColor(androidx.compose.ui.graphics.Color.Black))
        }.build()

    val speaker = filled("speaker", "M4 9v6h4l5 4V5L8 9H4zm12.5 3a4.5 4.5 0 0 0-2.5-4v8a4.5 4.5 0 0 0 2.5-4zM14 3.2v2.1a7 7 0 0 1 0 13.4v2.1a9 9 0 0 0 0-17.6z")
    val download = filled("download", "M12 2a10 10 0 1 0 0 20a10 10 0 1 0 0-20zm0 2a8 8 0 1 1 0 16a8 8 0 1 1 0-16zm-1 3v6.2l-2.3-2.3l-1.4 1.4L12 17l4.7-4.7l-1.4-1.4L13 13.2V7z")
}
