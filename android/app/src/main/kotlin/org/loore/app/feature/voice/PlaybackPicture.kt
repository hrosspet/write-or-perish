package org.loore.app.feature.voice

import androidx.compose.animation.core.withInfiniteAnimationFrameNanos
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import org.loore.core.audio.ChunkQueue
import org.loore.core.call.CallPicture
import org.loore.core.call.ReplyWave

// INTRODUCED HEURISTICS (the web's). After the last word the line has carried the last
// sound away in this time (a phone shows about 3 s of it), and the page is as today.
private const val AT_REST_MS = 3000L

/** So often it is looked whether the file that plays may be read. */
private const val ASKS_MS = 100L

/**
 * What moves over the player's buttons while Loore speaks. On an account that speaks
 * live: the conversation's own line, drawn by the sound of the reply. On any other: the
 * pulse and its bars, which take the same room.
 */
@Composable
internal fun PlaybackPicture(player: ChunkQueue.Snapshot, queue: ChunkQueue, atEnd: Boolean) {
    val wave = queue.wave?.takeIf { it.isOn() && player.source == ChunkQueue.Source.Voice }
    if (wave == null) Pulse(player.playing) else ReplyPicture(wave, player, queue, atEnd)
}

/**
 * The line rests as soon as the player is there, when it is paused, and for a moment
 * where a piece isn't read yet. The pulse and its bars are shown for a piece that can't
 * be read, or takes long: never a line that lies flat while Loore speaks.
 */
@Composable
private fun ReplyPicture(wave: ReplyWave, player: ChunkQueue.Snapshot, queue: ChunkQueue, atEnd: Boolean) {
    val known by wave.known.collectAsState()
    // (The snapshot is new with every step of the player, and with it the file.)
    val index = queue.currentIndex
    val isOver = atEnd && !player.playing
    LaunchedEffect(wave, isOver) {
        while (!isOver) {
            // With the screen's pictures: nothing is read while nobody can see it.
            withInfiniteAnimationFrameNanos { }
            wave.prepare(queue.currentIndex)
            delay(ASKS_MS)
        }
    }
    val needsPulse = known >= 0 && wave.needsPulse(index)
    var isLine by rememberSaveable { mutableStateOf(!isOver) }
    var hasBegun by rememberSaveable { mutableStateOf(false) }
    DisposableEffect(wave) {
        if (isLine && !hasBegun) wave.begin()
        hasBegun = true
        onDispose { }
    }
    LaunchedEffect(isOver, needsPulse) {
        if (isOver) {
            // The last sound is on its way out.
            if (isLine) delay(AT_REST_MS)
            isLine = false
        } else {
            if (!needsPulse && !isLine) wave.begin()
            isLine = !needsPulse
        }
    }
    if (isLine) {
        Box(Modifier.padding(bottom = PULSE_ROOM + BARS + BARS_ROOM).widthIn(max = 440.dp).testTag("voice.playback.line")) {
            CallLine(wave, CallPicture.State.SPEAKING, ECG_BOX.height)
        }
    } else {
        Pulse(player.playing)
    }
}

@Composable
private fun Pulse(moves: Boolean) {
    EcgView(active = moves, showScanline = false, dim = !moves, below = PULSE_ROOM)
    WaveformBars(animated = moves, modifier = Modifier.padding(bottom = BARS_ROOM).testTag("voice.playback.bars"))
}

private val PULSE_ROOM = 32.dp
private val BARS = 32.dp
private val BARS_ROOM = 24.dp
