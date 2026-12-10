package org.loore.app.feature.listen

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreType
import org.loore.core.audio.AudioTimeFormat
import org.loore.core.audio.ChunkQueue

/**
 * The global player (the iPhone's `MiniPlayerView`, the web's
 * `GlobalAudioPlayer`), above the tab bar on every screen except Voice:
 * title, the chapter menu (more than one chapter), ✕ Close, play/pause (at
 * the end: replay), Stop, −10 / +10, the rate 1x → 1.25x → 1.5x → 2x,
 * `m:ss / m:ss` with a dot while audio is generated, and a tap-to-seek bar.
 * At large font sizes the controls take their own row.
 */
@Composable
fun MiniPlayer(queue: ChunkQueue, modifier: Modifier = Modifier) {
    val s by queue.state.collectAsState()
    if (!s.loaded || s.source == ChunkQueue.Source.Voice) return
    val c = Loore.colors
    val large = LocalDensity.current.fontScale >= 1.3f
    Box(modifier.fillMaxWidth().padding(horizontal = 12.dp).padding(bottom = 8.dp), contentAlignment = Alignment.Center) {
        Column(
            Modifier
                .widthIn(max = 480.dp)
                .fillMaxWidth()
                .clip(RoundedCornerShape(12.dp))
                .background(c.bgCard)
                .border(1.dp, c.border, RoundedCornerShape(12.dp))
                .padding(horizontal = 14.dp, vertical = 10.dp)
                .testTag("miniPlayer"),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    s.title.ifEmpty { "Audio" }, style = LooreType.sans(13f), color = c.textPrimary, maxLines = 1,
                    overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false).testTag("miniPlayer.title"),
                )
                if (s.chapters.size > 1) ChapterMenu(queue, s)
                Spacer(Modifier.weight(1f))
                Text(
                    "✕", style = LooreType.sans(16f), color = c.textMuted,
                    modifier = Modifier.clickable { queue.close() }.padding(4.dp)
                        .semantics { contentDescription = "Close player" }.testTag("miniPlayer.close"),
                )
            }
            if (large) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) { Controls(queue, s) }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TimeLabel(s)
                    ProgressBar(queue, s, Modifier.weight(1f))
                }
            } else {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Controls(queue, s)
                    TimeLabel(s)
                    ProgressBar(queue, s, Modifier.weight(1f))
                }
            }
        }
    }
}

@Composable
private fun Controls(queue: ChunkQueue, s: ChunkQueue.Snapshot) {
    val c = Loore.colors
    ControlButton(if (s.playing) Glyphs.pause else Glyphs.play, if (s.playing) "Pause" else "Play", c.accent, "miniPlayer.playPause") {
        when {
            s.playing -> queue.pause()
            queue.atEnd -> { queue.seek(0.0); queue.play() }
            else -> queue.play()
        }
    }
    ControlButton(Glyphs.stop, "Stop", c.textPrimary, "miniPlayer.stop") { queue.stop() }
    ControlButton(Glyphs.back10, "Skip back 10 seconds", c.textPrimary, "miniPlayer.back") { queue.skip(-10.0) }
    ControlButton(Glyphs.forward10, "Skip forward 10 seconds", c.textPrimary, "miniPlayer.forward") { queue.skip(10.0) }
    val rate = rateText(s.rate)
    Text(
        rate, style = LooreType.sans(11f, androidx.compose.ui.text.font.FontWeight.Medium), color = c.textPrimary,
        modifier = Modifier
            .border(1.dp, c.border, RoundedCornerShape(4.dp))
            .clickable { queue.cycleRate() }
            .padding(horizontal = 6.dp, vertical = 2.dp)
            .semantics { contentDescription = "Change playback speed, now $rate" }
            .testTag("miniPlayer.rate"),
    )
}

@Composable
private fun TimeLabel(s: ChunkQueue.Snapshot) {
    val c = Loore.colors
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp),
        modifier = Modifier.semantics { if (s.generating) stateDescription = "Audio still generating" },
    ) {
        Text("${AudioTimeFormat.clock(s.time)} / ${AudioTimeFormat.clock(s.total)}", style = LooreType.sans(11f), color = c.textMuted, maxLines = 1)
        if (s.generating) Box(Modifier.size(6.dp).clip(CircleShape).background(c.accent))
    }
}

@Composable
private fun ProgressBar(queue: ChunkQueue, s: ChunkQueue.Snapshot, modifier: Modifier) {
    val c = Loore.colors
    val fraction = if (s.total > 0) (s.time / s.total).toFloat().coerceIn(0f, 1f) else 0f
    Box(
        modifier
            .height(20.dp)
            .pointerInput(s.total) {
                detectTapGestures { offset -> if (s.total > 0) queue.seek(s.total * (offset.x / size.width)) }
            }
            .testTag("miniPlayer.progress"),
        contentAlignment = Alignment.CenterStart,
    ) {
        Box(Modifier.fillMaxWidth().height(5.dp).clip(RoundedCornerShape(3.dp)).background(c.bgSurface))
        Box(Modifier.fillMaxWidth(fraction).height(5.dp).clip(RoundedCornerShape(3.dp)).background(c.accent))
    }
}

@Composable
private fun ChapterMenu(queue: ChunkQueue, s: ChunkQueue.Snapshot) {
    val c = Loore.colors
    var open by remember { mutableStateOf(false) }
    Box {
        Text(
            (s.chapterIndex?.let { s.chapters.getOrNull(it)?.title } ?: "Chapters") + " ▾",
            style = LooreType.sans(11f), color = c.textSecondary, maxLines = 1, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.widthIn(max = 140.dp).clickable { open = true }.semantics { contentDescription = "Chapter" },
        )
        DropdownMenu(open, onDismissRequest = { open = false }) {
            s.chapters.forEach { chapter ->
                DropdownMenuItem(text = { Text(chapter.title) }, onClick = {
                    open = false
                    queue.seek(queue.math.chapterStart(chapter))
                    if (!queue.isPlaying) queue.play()
                })
            }
        }
    }
}

@Composable
private fun ControlButton(icon: ImageVector, label: String, tint: androidx.compose.ui.graphics.Color, tag: String, onClick: () -> Unit) {
    Box(
        Modifier.size(28.dp).clickable(onClick = onClick).semantics { contentDescription = label }.testTag(tag),
        contentAlignment = Alignment.Center,
    ) {
        Icon(icon, contentDescription = null, tint = tint, modifier = Modifier.size(18.dp))
    }
}

/** "1x", "1.25x", "1.5x", "2x". */
internal fun rateText(rate: Float): String = (if (rate == Math.round(rate).toFloat()) Math.round(rate).toString() else rate.toString()) + "x"

/** The player's glyphs, drawn for 24 × 24. */
internal object Glyphs {
    private fun filled(name: String, path: String): ImageVector =
        ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f).apply {
            addPath(PathParser().parsePathString(path).toNodes(), fill = SolidColor(androidx.compose.ui.graphics.Color.Black))
        }.build()

    val play = filled("play", "M7 4.5v15l12.5-7.5z")
    val pause = filled("pause", "M6.5 4.5h4v15h-4zM13.5 4.5h4v15h-4z")
    val stop = filled("stop", "M6 6h12v12h-12z")
    val back10 = filled("back10", "M11 6V3L6 7.5L11 12V9a5 5 0 1 1-5 5H4a7 7 0 1 0 7-8z")
    val forward10 = filled("forward10", "M13 6V3l5 4.5L13 12V9a5 5 0 1 0 5 5h2a7 7 0 1 1-7-8z")
}
