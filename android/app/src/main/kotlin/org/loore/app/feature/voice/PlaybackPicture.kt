package org.loore.app.feature.voice

import androidx.compose.animation.core.withInfiniteAnimationFrameNanos
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import org.loore.core.audio.ChunkQueue
import org.loore.core.call.CallPicture
import org.loore.core.call.ReplyWave
import org.loore.core.voice.VoiceTurnController.Closing
import org.loore.core.voice.VoiceTurnController.Phase

// INTRODUCED HEURISTICS (the web's). After the last word the line has carried the last
// sound away in this time (a phone shows about 3 s of it), and the page is as today.
private const val AT_REST_MS = 3000L

/** So often it is looked whether the file that plays may be read. */
private const val ASKS_MS = 100L

/**
 * How the Voice page is laid out. [rest]: from the upper edge of the column to where the
 * line rests; null: the page is centred, as it is without a live conversation.
 * [isLarge]: with large text nothing is squeezed into the room above the line.
 */
internal data class VoicePageLayout(val rest: Dp? = null, val boxHeight: Dp = ECG_BOX.height, val isLarge: Boolean = false) {
    val arrangement: Arrangement.Vertical get() = if (rest == null) Arrangement.Center else Arrangement.Top
}

internal val LocalVoicePage = compositionLocalOf { VoicePageLayout() }

/** The column's room at its upper and lower edge. */
internal val PAGE_ROOM = 40.dp

/**
 * The page that scrolls. On an account that speaks live the line and the pulse stand,
 * from Stop on, where the live conversation's line had stood, whatever is above and below
 * them: while Loore notes things down or thinks, and while a reply is played.
 */
@Composable
internal fun VoiceColumn(state: VoiceScreenState, queue: ChunkQueue, width: Dp, height: Dp, content: @Composable ColumnScope.() -> Unit) {
    val fontScale = LocalDensity.current.fontScale
    val place = SoundPlace(width, height, fontScale)
    val turn = state.turn
    val isClosing = turn.closes || (turn.phase == Phase.READY && turn.closing != Closing.NONE)
    val isPlayed = turn.phase == Phase.PLAYBACK && state.player.source == ChunkQueue.Source.Voice
    val isPlaced = queue.wave?.isOn() == true && !place.isOnItsSide && state.screen.ready && state.screen.interrupted == null &&
        (isClosing || isPlayed || turn.phase == Phase.PROCESSING)
    // With large text the "Text Mode" button stands above the column, not over it.
    val isLarge = fontScale >= 1.3f
    val above = if (isLarge) (24 + 16 * fontScale).dp else 0.dp
    val layout = if (isPlaced) VoicePageLayout(place.rest - PAGE_ROOM - above, place.boxHeight, isLarge) else VoicePageLayout()
    CompositionLocalProvider(LocalVoicePage provides layout) {
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()), content = content)
    }
}

/**
 * What stands above the line, or above the pulse of Record's page and of "Thinking"
 * ([isPulse]), which has always its full size: it ends where that begins, and has no more
 * room (`inRoom`). With large text long words push the line down instead, and the page
 * scrolls. On a centred page it is as high as it is.
 */
@Composable
internal fun OverTheLine(isPulse: Boolean = false, content: @Composable ColumnScope.(inRoom: Boolean) -> Unit = {}) {
    val page = LocalVoicePage.current
    val room = page.rest?.let { (it - (if (isPulse) ECG_BOX.height else page.boxHeight) * LINE_REST).coerceAtLeast(0.dp) }
    Column(
        if (room == null) Modifier else if (page.isLarge) Modifier.heightIn(min = room) else Modifier.height(room),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Bottom,
    ) { content(room != null) }
}

/**
 * What moves over the player's buttons while Loore speaks. On an account that speaks
 * live: the conversation's own line, drawn by the sound of the reply, and right under it
 * the player. On any other: the pulse and its bars.
 */
@Composable
internal fun PlaybackPicture(player: ChunkQueue.Snapshot, queue: ChunkQueue, atEnd: Boolean) {
    val wave = queue.wave?.takeIf { it.isOn() && player.source == ChunkQueue.Source.Voice }
    if (wave == null) {
        EcgView(active = player.playing, showScanline = false, dim = !player.playing)
        WaveformBars(animated = player.playing, modifier = Modifier.padding(bottom = 24.dp).testTag("voice.playback.bars"))
    } else {
        ReplyPicture(wave, player, queue, atEnd)
    }
}

/**
 * The line rests as soon as the player is there, when it is paused, and for a moment
 * where a piece isn't read yet. The pulse and its bars stand in the same box for a piece
 * that can't be read, or takes long: never a line that lies flat while Loore speaks. The
 * player under them never moves.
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
    val height = LocalVoicePage.current.boxHeight
    Box(Modifier.height(height).widthIn(max = 440.dp), contentAlignment = Alignment.Center) {
        if (isLine) {
            Box(Modifier.testTag("voice.playback.line")) { CallLine(wave, CallPicture.State.SPEAKING, height) }
        } else {
            // The pulse keeps its size where the sound has less room. Below its lowest point the bars fit in, there not.
            Box(Modifier.requiredSize(ECG_BOX)) {
                EcgView(active = player.playing, showScanline = false, dim = !player.playing, below = 0.dp)
                if (height == ECG_BOX.height) {
                    WaveformBars(animated = player.playing, modifier = Modifier.align(Alignment.BottomCenter).testTag("voice.playback.bars"))
                }
            }
        }
    }
}
