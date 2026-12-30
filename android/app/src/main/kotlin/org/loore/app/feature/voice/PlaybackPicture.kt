package org.loore.app.feature.voice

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

/** And so long it rests at the first word while nothing of the reply is read yet. */
private const val FIRST_LOOK_MS = 700L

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
 * The line rests as soon as the player is there, when it is paused, and where a piece's
 * sound isn't read yet. The pulse and its bars are shown for a piece that can't be read,
 * and as long as nothing of the reply is: never a line that lies flat while Loore speaks.
 */
@Composable
private fun ReplyPicture(wave: ReplyWave, player: ChunkQueue.Snapshot, queue: ChunkQueue, atEnd: Boolean) {
    val known by wave.known.collectAsState()
    // (The snapshot is new with every step of the player, and with it the file.)
    val index = queue.currentIndex
    val isOver = atEnd && !player.playing
    LaunchedEffect(wave, known, player.entryCount, index, isOver) { if (!isOver) wave.prepare(index) }
    val hasFailed = known >= 0 && wave.hasFailed(index)
    val speaksUnread = player.playing && !player.waitingForChunks && !wave.isKnown()
    var isLine by rememberSaveable { mutableStateOf(!isOver) }
    var hasBegun by rememberSaveable { mutableStateOf(false) }
    DisposableEffect(wave) {
        if (isLine && !hasBegun) wave.begin()
        hasBegun = true
        onDispose { }
    }
    LaunchedEffect(isOver, hasFailed, speaksUnread) {
        when {
            isOver -> {
                // The last sound is on its way out.
                if (isLine) delay(AT_REST_MS)
                isLine = false
            }
            hasFailed -> isLine = false
            speaksUnread -> {
                delay(FIRST_LOOK_MS)
                isLine = false
            }
            !isLine -> {
                wave.begin()
                isLine = true
            }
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
