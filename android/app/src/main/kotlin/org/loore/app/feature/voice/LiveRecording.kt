package org.loore.app.feature.voice

import android.os.SystemClock
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.displayCutout
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.keepScreenOn
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalViewConfiguration
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreGlyphs
import org.loore.app.designsystem.LooreType
import org.loore.app.designsystem.NameOnLongPress
import org.loore.app.feature.listen.Glyphs
import org.loore.core.audio.AudioTimeFormat
import org.loore.core.call.CallPicture
import org.loore.core.call.CallPlace
import org.loore.core.call.CallWave
import org.loore.core.call.CallWords
import org.loore.core.call.LiveState
import org.loore.core.voice.LiveWord
import org.loore.core.voice.VoiceTurnController

/** What the buttons do while an account that speaks live records. */
class LiveActions(
    val stop: () -> Unit = {},
    val mute: (Boolean) -> Unit = {},
    val goOn: () -> Unit = {},
    val resume: () -> Unit = {},
    val choose: (CallPlace) -> Unit = {},
)

/**
 * The Voice screen while it records, for an account that speaks live with Loore
 * (the web's `CallScreen`, `docs/LIVE-CALL.md`): what is said stands above the
 * sound, what happens and the buttons below. When the recording goes on without
 * the conversation, the same screen says so.
 *
 * The sound and Stop stand where the pulse and Record were. The words have their
 * room whether they are there or not, so that neither moves. Longer than their
 * room, the words scroll: the buttons stay in reach at every text size. On its
 * side: the words left, the rest right.
 */
@Composable
fun LiveRecording(
    turn: VoiceTurnController.Snapshot, live: LiveState, wave: CallWave?, question: String, actions: LiveActions,
) {
    val word = LiveWord.of(turn, live)
    BoxWithConstraints(
        Modifier
            .fillMaxSize()
            .windowInsetsPadding(WindowInsets.displayCutout.only(WindowInsetsSides.Horizontal))
            .keepScreenOn()
            .testTag("voice.live"),
    ) {
        val place = SoundPlace(maxWidth, maxHeight, LocalDensity.current.fontScale)
        val isOnItsSide = place.isOnItsSide
        val height = place.boxHeight
        LiveFrame(
            isOnItsSide, height,
            modifier = Modifier.fillMaxSize().padding(start = 24.dp, end = 24.dp, bottom = BELOW_THE_BUTTONS),
            above = {
                val said = live.picture.takeIf { live.isOn }
                val showsEnd = !said?.words.isNullOrEmpty()
                // Under the "Text Mode" button, which grows with the text.
                val belowTextMode = (24 + 20 * LocalDensity.current.fontScale).dp
                Box(Modifier.padding(top = if (isOnItsSide) 0.dp else belowTextMode)) {
                    WordsRoom(isOnItsSide, showsEnd, said?.loore) { Said(word, live, said, question, actions) }
                }
            },
            sound = {
                Box(Modifier.widthIn(max = 440.dp).fillMaxSize().testTag("voice.live.sound"), contentAlignment = Alignment.Center) {
                    if (live.isOn && wave != null) {
                        CallLine(wave, live.picture?.state ?: CallPicture.State.LISTENING, height)
                    } else {
                        // The pulse keeps its size where the sound has less room.
                        val isActive = !turn.isInterrupted && !turn.isPaused
                        Box(Modifier.requiredSize(ECG_BOX)) { EcgView(active = isActive, showScanline = isActive, below = 0.dp) }
                    }
                }
            },
            below = { Buttons(word, turn, live, actions) },
        )
    }
}

/** From the middle of the Voice screen to the lower edge of its pulse: its question, the pulse and Record stand in the middle. */
private val BELOW_THE_MIDDLE = 64.dp
private val BELOW_THE_BUTTONS = 8.dp

/** Where the sound stands on a screen of this size. After Stop, what Loore says is drawn in the same place. */
internal class SoundPlace(width: Dp, height: Dp, fontScale: Float) {
    val isOnItsSide = height < 480.dp && width > height

    /** Less of it where there is little room. */
    val boxHeight = if (isOnItsSide || height < 520.dp || fontScale >= 1.5f) 124.dp else ECG_BOX.height

    /** From the upper edge of the screen to where the line rests ([LiveFrame]; not on its side). */
    val rest = (height - BELOW_THE_BUTTONS) / 2 + BELOW_THE_MIDDLE - boxHeight * (1 - LINE_REST)
}

/**
 * Three parts, one below the other: [below] begins under the pulse of the Voice
 * screen, or higher where it would have no room, [sound] stands on it, and
 * [above] has what is left. On its side: [above] left, the others in the middle
 * of the right half.
 */
@Composable
private fun LiveFrame(
    isOnItsSide: Boolean, soundHeight: Dp, modifier: Modifier,
    above: @Composable () -> Unit, sound: @Composable () -> Unit, below: @Composable () -> Unit,
) {
    Layout(listOf(above, sound, below), modifier) { (aboves, sounds, belows), constraints ->
        val gap = if (isOnItsSide) 40.dp.roundToPx() else 0
        val width = if (isOnItsSide) (constraints.maxWidth - gap) / 2 else constraints.maxWidth
        val height = constraints.maxHeight
        val buttons = belows.map { it.measure(Constraints(maxWidth = width, maxHeight = height)) }
        val buttonsHeight = buttons.maxOfOrNull { it.height } ?: 0
        // On a very low screen the sound gives way, never the buttons.
        val line = soundHeight.roundToPx().coerceAtMost(height - buttonsHeight).coerceAtLeast(0)
        val lowest = height - buttonsHeight
        val buttonsTop = if (isOnItsSide) (lowest + line) / 2 else (height / 2 + BELOW_THE_MIDDLE.roundToPx()).coerceIn(line, maxOf(line, lowest))
        val wordsHeight = if (isOnItsSide) height else buttonsTop - line
        val words = aboves.map { it.measure(Constraints.fixed(width, wordsHeight)) }
        val lines = sounds.map { it.measure(Constraints(maxWidth = width, minHeight = line, maxHeight = line)) }
        layout(constraints.maxWidth, height) {
            words.forEach { it.place(0, 0) }
            val x = if (isOnItsSide) width + gap else 0
            lines.forEach { it.place(x + (width - it.width) / 2, buttonsTop - line) }
            buttons.forEach { it.place(x + (width - it.width) / 2, buttonsTop) }
        }
    }
}

// Above the sound

/**
 * The words' room: they stand at its lower edge and grow upwards; only what is
 * longer than the room scrolls. [showsEnd]: of the person's own words the newest
 * matter. [sentence]: another one of Loore's is read from its beginning.
 */
@Composable
private fun WordsRoom(centred: Boolean, showsEnd: Boolean, sentence: String?, content: @Composable ColumnScope.() -> Unit) {
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val room = maxHeight
        val scroll = rememberScrollState()
        LaunchedEffect(showsEnd, sentence) {
            if (showsEnd) snapshotFlow { scroll.maxValue }.collect { scroll.scrollTo(it) } else scroll.scrollTo(0)
        }
        Column(
            Modifier.fillMaxWidth().hazyEnds(scroll).verticalScroll(scroll).heightIn(min = room).padding(top = 8.dp, bottom = 12.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(16.dp, if (centred) Alignment.CenterVertically else Alignment.Bottom),
            content = content,
        )
    }
}

/** Words end in a haze where more of them follow, not in a cut line. */
internal fun Modifier.hazyEnds(scroll: ScrollState): Modifier = graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }
    .drawWithContent {
        drawContent()
        fun haze(from: Float, to: Float, ends: List<Color>) =
            drawRect(Brush.verticalGradient(ends, from, to), Offset(0f, from), Size(size.width, to - from), blendMode = BlendMode.DstIn)
        if (scroll.canScrollBackward) haze(0f, 14.dp.toPx(), listOf(Color.Transparent, Color.Black))
        if (scroll.canScrollForward) haze(size.height - 18.dp.toPx(), size.height, listOf(Color.Black, Color.Transparent))
    }

private val WORDS_WIDTH = 560.dp

// INTRODUCED HEURISTICS (the web's): about six lines of the person's words, the
// newest; a sentence of Loore's longer than this is set smaller.
private const val SHOWN_WORDS = 280
private const val LONG_SENTENCE = 260

/** What is said now: the person's newest words, or Loore's sentence whole; before them the question. */
@Composable
private fun Said(word: LiveWord, live: LiveState, picture: CallPicture?, question: String, actions: LiveActions) {
    val c = Loore.colors
    val words = picture?.words?.takeIf { it.isNotEmpty() }
    val loore = picture?.loore?.takeIf { it.isNotEmpty() && words == null }
    val held = live.held.takeIf { live.isOn && word != LiveWord.STOPPING }
    val explanation = held ?: word.explanation ?: picture?.note
    if (words == null && loore == null) {
        Text(
            question,
            style = LooreType.serif(19.2f, FontWeight.Light, italic = true),
            color = c.textMuted,
            textAlign = TextAlign.Center,
            // Where it stands before Record is pressed.
            modifier = Modifier.widthIn(max = WORDS_WIDTH).padding(bottom = if (explanation == null) 28.dp else 0.dp).semantics { heading() },
        )
    }
    if (words != null) {
        Text(
            CallWords.tail(words, SHOWN_WORDS),
            style = LooreType.serif(19.2f, FontWeight.Normal).copy(lineHeight = 1.42.em),
            color = c.accentHover,
            textAlign = TextAlign.Center,
            modifier = Modifier.widthIn(max = WORDS_WIDTH).semantics { contentDescription = "You: $words" }.testTag("voice.live.words"),
        )
    }
    if (loore != null) {
        // Loore's last sentence once it was said: still there, no longer now.
        val color by animateColorAsState(
            if (word == LiveWord.SPEAKING) c.textPrimary else c.textSecondary, tween(600), label = "said",
        )
        Text(
            loore,
            style = LooreType.serif(if (loore.length > LONG_SENTENCE) 16.8f else 19.2f, FontWeight.Normal).copy(lineHeight = 1.42.em),
            color = color,
            textAlign = TextAlign.Center,
            modifier = Modifier.widthIn(max = WORDS_WIDTH).semantics { contentDescription = "Loore: $loore" }.testTag("voice.live.loore"),
        )
    }
    if (explanation != null) {
        Text(
            explanation,
            style = LooreType.sans(15.2f, FontWeight.Light).copy(lineHeight = 1.52.em),
            color = c.textSecondary,
            textAlign = TextAlign.Center,
            modifier = Modifier.widthIn(max = WORDS_WIDTH).semantics { liveRegion = LiveRegionMode.Polite }.testTag("voice.live.explanation"),
        )
    }
    if (held != null) RecoveryButton("Continue", accent = true, tag = "voice.live.continue", onClick = actions.goOn)
}

// Below the sound

/** What happens, in a word; and how long it has recorded, when no conversation goes on. */
@Composable
private fun StateLine(word: LiveWord, time: String?) {
    val c = Loore.colors
    var aloud by remember { mutableStateOf(word) }
    if (word.isSaidAloud && aloud != word) aloud = word
    // The room that is under the pulse before Record is pressed.
    Box(Modifier.heightIn(min = 32.dp), contentAlignment = Alignment.TopCenter) {
        val size = if (word == LiveWord.UNTIL_STOP) 15.2f else 19.2f
        Text(
            buildAnnotatedString {
                append(word.text)
                if (time != null) withStyle(SpanStyle(color = c.textMuted, fontSize = LooreType.sans(15.2f).fontSize)) { append("  $time") }
            },
            style = LooreType.sans(size, FontWeight.Light).let {
                if (word == LiveWord.UNTIL_STOP) it else it.copy(letterSpacing = LooreType.tracking(1.9f, size))
            },
            color = c.textSecondary,
            textAlign = TextAlign.Center,
            modifier = Modifier.testTag("voice.live.state"),
        )
        Box(Modifier.size(1.dp).semantics { liveRegion = LiveRegionMode.Polite; contentDescription = aloud.text })
    }
}

/** Stop is in the middle, where Record was; "Mute" and the place of Loore's voice stand beside it. */
@Composable
private fun Buttons(word: LiveWord, turn: VoiceTurnController.Snapshot, live: LiveState, actions: LiveActions) {
    val c = Loore.colors
    val isStopping = word == LiveWord.STOPPING
    val isMuted = live.isMuted || (turn.isPaused && !turn.isInterrupted)
    // The second tap of a double tap on Record is no Stop.
    val shownAt = remember { SystemClock.uptimeMillis() }
    val doubleTap = LocalViewConfiguration.current.doubleTapTimeoutMillis
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        StateLine(word, if (live.isOn || turn.isLive || isStopping) null else AudioTimeFormat.recording(turn.elapsed))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            if (turn.isInterrupted && !live.isOn && !isStopping) {
                // As without the conversation: a single button.
                VoiceRoundButton("Resume recording", "voice.resume", onClick = actions.resume) {
                    Icon(Glyphs.play, contentDescription = null, tint = c.accent, modifier = Modifier.size(22.dp).offset(x = 2.dp))
                }
                return@Row
            }
            SideButton(
                if (isMuted) "Unmute" else "Mute", "voice.live.mute", if (isMuted) LooreGlyphs.microphoneOff else LooreGlyphs.microphone,
                isOn = isMuted, enabled = !isStopping && !live.isLast,
            ) { actions.mute(!isMuted) }
            VoiceRoundButton(
                "Stop", "voice.stop",
                onClick = { if (!isStopping && SystemClock.uptimeMillis() - shownAt > doubleTap) actions.stop() },
                dimmed = if (isStopping) 0.5f else 1f,
            ) {
                if (isStopping) {
                    CircularProgressIndicator(Modifier.size(22.dp), color = c.accent, strokeWidth = 2.dp)
                } else {
                    Box(Modifier.size(14.dp).clip(RoundedCornerShape(2.dp)).background(c.accent))
                }
            }
            // Without the conversation Loore says nothing here; its room stays, and Stop in the middle.
            if (live.isOn) PlaceMenu(live, actions, enabled = !isStopping && live.places.size > 1) else Box(Modifier.width(SIDE_WIDTH))
        }
    }
}

private val SIDE_WIDTH = 72.dp

/** The web's: a smaller ring, whose name a long press shows. */
@Composable
private fun SideButton(
    name: String, tag: String, glyph: ImageVector, isOn: Boolean = false, enabled: Boolean = true, label: String = name, onClick: () -> Unit,
) {
    val c = Loore.colors
    Box(Modifier.width(SIDE_WIDTH), contentAlignment = Alignment.Center) {
        NameOnLongPress(name) {
            Box(
                Modifier
                    .size(48.dp)
                    .alpha(if (enabled) 1f else 0.5f)
                    .clip(CircleShape)
                    .border(1.dp, if (isOn) c.accent else c.borderHover, CircleShape)
                    .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
                    .semantics { contentDescription = label }
                    .testTag(tag),
                contentAlignment = Alignment.Center,
            ) {
                Icon(glyph, contentDescription = null, tint = if (isOn) c.accent else c.textSecondary, modifier = Modifier.size(20.dp))
            }
        }
    }
}

private fun glyph(place: CallPlace): ImageVector = when (place.kind) {
    CallPlace.Kind.SPEAKER -> LooreGlyphs.speaker
    CallPlace.Kind.PHONE -> LooreGlyphs.phone
    CallPlace.Kind.HEADSET -> LooreGlyphs.headphones
}

/** Where Loore's voice is heard. Pale where there is no other place (a tablet without a headset). */
@Composable
private fun PlaceMenu(live: LiveState, actions: LiveActions, enabled: Boolean) {
    val c = Loore.colors
    var open by remember { mutableStateOf(false) }
    Box {
        SideButton(live.place.name, "voice.live.place", glyph(live.place), enabled = enabled, label = "Sound: ${live.place.name}") { open = true }
        DropdownMenu(open && enabled, onDismissRequest = { open = false }, containerColor = c.bgCard) {
            live.places.forEach { place ->
                val isChosen = place == live.place
                val color = if (isChosen) c.accent else c.textPrimary
                DropdownMenuItem(
                    text = { Text(place.name, style = LooreType.menu, color = color) },
                    leadingIcon = { Icon(glyph(place), contentDescription = null, tint = color, modifier = Modifier.size(20.dp)) },
                    onClick = {
                        open = false
                        actions.choose(place)
                    },
                    modifier = Modifier.semantics { selected = isChosen }.testTag("voice.live.place.${place.kind.name.lowercase()}"),
                )
            }
        }
    }
}
