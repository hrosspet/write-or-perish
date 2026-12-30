package org.loore.app.feature.voice

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.testTag
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.flow.StateFlow
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.listen.Glyphs
import org.loore.app.feature.thread.ToolApprovalDialog
import org.loore.app.markdown.MarkdownStyle
import org.loore.app.markdown.MarkdownView
import org.loore.core.audio.AudioTimeFormat
import org.loore.core.audio.ChunkQueue
import org.loore.core.audio.UnopenedRecordings
import org.loore.core.call.CallClosing
import org.loore.core.feature.ProposalParser
import org.loore.core.model.ThreadLength
import org.loore.core.model.ToolCallMeta
import org.loore.core.text.LooreDateFormat
import org.loore.core.voice.ChapterTitle
import org.loore.core.voice.InterruptedDraft
import org.loore.core.voice.VoiceAIBlock
import org.loore.core.voice.VoiceApproval
import org.loore.core.voice.VoiceScreenModel
import org.loore.core.voice.VoiceTurnController
import org.loore.core.voice.VoiceTurnController.Closing
import org.loore.core.voice.VoiceTurnController.Phase

/**
 * Everything the Voice screen draws: the conversation's state, the screen's
 * checks, and the reply's player.
 */
data class VoiceScreenState(
    val turn: VoiceTurnController.Snapshot,
    val screen: VoiceScreenModel.ScreenState,
    /** Why Voice mode is closed here, or null ([VoiceScreenModel.aiBlock]). */
    val aiBlock: VoiceAIBlock?,
    val online: Boolean,
    val showsGleanButton: Boolean,
    val canGlean: Boolean,
    val gleanLabel: String,
    val gleanHint: String,
    val player: ChunkQueue.Snapshot,
    /** Where each chapter starts, in seconds of the whole queue. */
    val chapterStarts: List<Double> = emptyList(),
    val atEnd: Boolean = false,
    /** What was said without a recording on the server and still waits on this phone. */
    val waiting: List<UnopenedRecordings.Waiting> = emptyList(),
)

/** The screen while an account that speaks live records ([LiveRecording], which the app passes in). */
typealias LiveRecordingSlot = @Composable (turn: VoiceTurnController.Snapshot, question: String) -> Unit

/** The reply's proposal card under the player (the thread page's card, which the app passes in). */
typealias VoiceProposalSlot = @Composable (content: String, nodeId: Int, toolCallsMeta: List<ToolCallMeta>?) -> Unit

/**
 * Voice mode (port of `VoiceView.swift`, web `VoicePage`, route
 * `/voice?resume=&parent=`): record → Thinking → the reply plays by itself,
 * then Continue. The conversation lives in [VoiceScreenModel.voice] (the app's
 * audio center), so it survives tab switches; popping the screen ends it.
 * Where AI usage is `none`, or the thread is too long for another reply, the
 * screen says why instead of offering the record button.
 *
 * [inputLevel]: the microphone's level (0…1) for the bars while recording.
 * [proposal]: the reply's proposal card, shown when the reply has proposal
 * sections. [onLink]: a link in Loore's closing text.
 */
@Composable
fun VoiceScreen(
    model: VoiceScreenModel, inputLevel: StateFlow<Float>, live: LiveRecordingSlot = { _, _ -> },
    proposal: VoiceProposalSlot = { _, _, _ -> }, onLink: (String) -> Unit = {},
) {
    val turn by model.voice.snapshot.collectAsState()
    val screen by model.screen.collectAsState()
    val online by model.online.collectAsState()
    val user by model.user.collectAsState()
    val player by model.player.state.collectAsState()
    val level by inputLevel.collectAsState()
    val approvals by model.approvals.model.state.collectAsState()
    val waiting by model.waiting.collectAsState()
    val scope = rememberCoroutineScope()

    DisposableEffect(model) {
        model.appear()
        onDispose { model.disappear() }
    }
    LaunchedEffect(model) { model.load() }

    // `user` is read so a changed Default AI usage or Glean switch redraws the screen.
    val gleans = user.let { model.voice.userGleans() }
    val state = VoiceScreenState(
        turn = turn,
        screen = screen,
        aiBlock = model.aiBlock(turn, screen),
        online = online,
        showsGleanButton = turn.showsGleanButton(gleans),
        canGlean = turn.canGlean(gleans),
        gleanLabel = model.gleanLabel,
        gleanHint = model.gleanHint(turn),
        player = player,
        chapterStarts = player.chapters.map { model.player.math.chapterStart(it) },
        atEnd = model.player.atEnd,
        waiting = waiting.filter { it.account != null && it.account == user?.id },
    )
    VoiceScreenContent(state, model, level, live, proposal, onLink)

    // Changes waiting for approval (2026-11-12): the thread screen's dialog,
    // without "Later" and not dismissed by a tap outside, since no new turn
    // starts while a call waits.
    if (approvals.shownGroup != null) {
        ToolApprovalDialog(model.approvals.model, scope, onOpenThread = model::openThreadForApprovals)
    }
}

/** The screen's drawing for [state]; presses go to [model] and its player. */
@Composable
fun VoiceScreenContent(
    state: VoiceScreenState, model: VoiceScreenModel, level: Float, live: LiveRecordingSlot = { _, _ -> },
    proposal: VoiceProposalSlot = { _, _, _ -> }, onLink: (String) -> Unit = {},
) {
    val c = Loore.colors
    if (state.turn.phase == Phase.RECORDING && !state.turn.closes && (state.turn.isLive || state.turn.alone != null)) {
        val user by model.user.collectAsState()
        Box(Modifier.fillMaxSize().background(c.bgDeep).testTag("voice.screen")) {
            live(state.turn, VoiceScreenModel.prompt(user?.freePeriod?.question, model.parentId))
            Box(Modifier.align(Alignment.TopEnd).padding(top = 12.dp, end = 20.dp)) { TextModeButton(model) }
        }
        return
    }
    val large = LocalDensity.current.fontScale >= 1.3f
    BoxWithConstraints(Modifier.fillMaxSize().background(c.bgDeep).testTag("voice.screen")) {
        val viewport = maxHeight
        VoiceColumn(state, model.player, maxWidth, viewport) {
            // Large text: the button scrolls with the page instead of covering its heading.
            if (large) {
                Box(Modifier.fillMaxWidth().padding(top = 12.dp, end = 20.dp), contentAlignment = Alignment.CenterEnd) {
                    TextModeButton(model)
                }
            }
            // Centred when it fits; taller content (a long proposal card) scrolls.
            Column(
                Modifier
                    .fillMaxWidth()
                    .heightIn(min = viewport)
                    .padding(horizontal = LooreSpacing.lg, vertical = PAGE_ROOM),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = LocalVoicePage.current.arrangement,
            ) {
                PhaseContent(state, model, level, proposal, onLink)
            }
        }
        if (!large) {
            Box(Modifier.align(Alignment.TopEnd).padding(top = 12.dp, end = 20.dp)) { TextModeButton(model) }
        }
    }
}

@Composable
private fun ColumnScope.PhaseContent(
    state: VoiceScreenState, model: VoiceScreenModel, level: Float, proposal: VoiceProposalSlot, onLink: (String) -> Unit,
) {
    val draft = state.screen.interrupted
    val phase = state.turn.phase
    when {
        !state.screen.ready -> Spacer(Modifier.height(1.dp))
        draft != null && phase != Phase.RECORDING -> RecoveryBanner(draft, model)
        phase == Phase.READY || state.turn.closes -> {
            val block = state.aiBlock
            OverTheLine(isPulse = true) { ClosingTurn(state.turn, onLink, it) }
            if (block != null) AIBlockView(block, state, model) else RecordingPhase(state, model, level)
            ClosingProposal(state.turn, proposal)
        }
        phase == Phase.RECORDING -> RecordingPhase(state, model, level)
        phase == Phase.PROCESSING -> ProcessingPhase(model)
        else -> PlaybackPhase(state, model, proposal, onLink)
    }
    if (state.screen.ready && phase == Phase.READY) state.waiting.forEach { key(it.name) { WaitingRecording(it, model) } }
}

/**
 * Over Record, and over the player, after a live conversation: the few words Loore closes
 * with, and that it notes things down. Nothing here waits for the person. [inRoom]: words
 * that are longer than the room above the line scroll in it (large text doesn't).
 */
@Composable
private fun ColumnScope.ClosingTurn(turn: VoiceTurnController.Snapshot, onLink: (String) -> Unit, inRoom: Boolean) {
    if (turn.closing == Closing.NONE && !turn.closes) return
    val c = Loore.colors
    // Below the "Text Mode" button when the page is long.
    if (!inRoom) Spacer(Modifier.height(32.dp))
    val scroll = rememberScrollState()
    val scrolls = inRoom && !LocalVoicePage.current.isLarge
    val content = turn.replyContent.takeIf { turn.closing != Closing.NONE }.orEmpty()
    val said = ProposalParser.stripProposalSections(content).trim()
    if (said.isNotEmpty()) {
        MarkdownView(
            said, MarkdownStyle.focal, onLink,
            Modifier.widthIn(max = 560.dp)
                .then(if (scrolls) Modifier.weight(1f, fill = false).hazyEnds(scroll).verticalScroll(scroll) else Modifier)
                .padding(bottom = if (inRoom) 16.dp else 40.dp)
                .semantics { liveRegion = LiveRegionMode.Polite }.testTag("voice.closing.text"),
        )
    }
    if (turn.closing == Closing.NOTING || turn.closes) {
        Text(
            CallClosing.NOTING_TEXT,
            style = LooreType.sans(14.4f, FontWeight.Light),
            color = c.textMuted,
            textAlign = TextAlign.Center,
            modifier = Modifier.padding(bottom = if (inRoom) 24.dp else 40.dp)
                .semantics { liveRegion = LiveRegionMode.Polite }.testTag("voice.closing.noting"),
        )
    }
}

/** What the closing turn proposes, under Record; it is complete when the turn is done. */
@Composable
private fun ClosingProposal(turn: VoiceTurnController.Snapshot, proposal: VoiceProposalSlot) {
    val content = turn.replyContent ?: return
    val nodeId = turn.lastReplyNodeId ?: return
    if (turn.closing != Closing.SAID || !ProposalParser.hasProposalSections(content)) return
    Box(Modifier.widthIn(max = 620.dp).fillMaxWidth().padding(top = 32.dp)) { proposal(content, nodeId, turn.toolCallsMeta) }
}

/** What was said before a recording was open and the server does not have yet ([UnopenedRecordings]); Record stays usable above it. */
@Composable
private fun WaitingRecording(waiting: UnopenedRecordings.Waiting, model: VoiceScreenModel) {
    val c = Loore.colors
    Column(
        Modifier.padding(top = 40.dp).widthIn(max = 320.dp).testTag("voice.waiting"),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(
            UnopenedRecordings.WAITING_TITLE,
            style = LooreType.serif(16f, FontWeight.Light, italic = true),
            color = c.textSecondary,
            textAlign = TextAlign.Center,
        )
        Text(
            "${LooreDateFormat.dateTime(waiting.saidAt)} · ${AudioTimeFormat.recording(waiting.seconds)}",
            style = LooreType.sans(13.6f, FontWeight.Light),
            color = c.textMuted,
            textAlign = TextAlign.Center,
        )
        Text(
            waiting.refusal ?: UnopenedRecordings.UNREACHED_MESSAGE,
            style = LooreType.sans(13.6f, FontWeight.Light),
            color = c.textSecondary,
            textAlign = TextAlign.Center,
            modifier = Modifier.padding(bottom = 8.dp),
        )
        RecoveryButton("Discard", accent = false, tag = "voice.waiting.discard") { model.discard(waiting) }
    }
}

@Composable
private fun RecordingPhase(state: VoiceScreenState, model: VoiceScreenModel, level: Float) {
    val c = Loore.colors
    val turn = state.turn
    val recording = turn.phase == Phase.RECORDING && !turn.closes
    // Under a first question without an invitation, that question (PR 883).
    val user by model.user.collectAsState()
    // Right after a conversation nothing is asked: what Loore closes with stands there.
    if (turn.closing == Closing.NONE && !turn.closes) {
        Text(
            VoiceScreenModel.prompt(user?.freePeriod?.question, model.parentId),
            style = LooreType.serif(19.2f, FontWeight.Light, italic = true),
            color = c.textMuted,
            textAlign = TextAlign.Center,
            modifier = Modifier.padding(bottom = 40.dp).semantics { heading() },
        )
    }
    key(recording) {
        EcgView(active = recording && !turn.isPaused, showScanline = recording && !turn.isPaused, dim = !recording)
    }
    if (recording) {
        WaveformBars(animated = !turn.isStopping && !turn.isPaused, level = level)
        Text(
            AudioTimeFormat.recording(turn.elapsed) + if (turn.isPaused) " · paused" else "",
            style = LooreType.sans(19.2f, FontWeight.Light).copy(letterSpacing = LooreType.tracking(1.9f, 19.2f)),
            color = c.textSecondary,
            modifier = Modifier.padding(top = 16.dp, bottom = 32.dp).testTag("voice.elapsed"),
        )
        if (turn.isInterrupted) {
            Text(
                "Recording paused — another app took the microphone. Everything up to the interruption is saved.",
                style = LooreType.sans(13.6f, FontWeight.Light),
                color = c.error,
                textAlign = TextAlign.Center,
                modifier = Modifier.widthIn(max = 320.dp).padding(bottom = 24.dp).testTag("voice.interrupted"),
            )
        }
    } else {
        OfflineNotice(state.online)
        if (turn.lengthNotice) ThreadLengthNotice()
        if (turn.hasError) {
            // The web shows only the red dot; TalkBack gets words for it.
            PulsingDot(
                color = c.error,
                modifier = Modifier.padding(bottom = 16.dp).clearAndSetSemantics {
                    contentDescription = "Something went wrong."
                    testTag = "voice.errorDot"
                },
            )
        }
    }
    RecordControl(state, model)
}

@Composable
private fun RecordControl(state: VoiceScreenState, model: VoiceScreenModel) {
    val c = Loore.colors
    val turn = state.turn
    when {
        turn.phase == Phase.READY || turn.closes -> {
            VoiceRoundButton(
                "Record", "voice.record", onClick = model::startRecording,
                enabled = state.online && !turn.isGleaning && !turn.approvalWaiting && !turn.closes,
            ) { RecordGlyph(enabled = state.online && !turn.approvalWaiting && !turn.closes) }
            ApprovalLine(state, model)
            GleanButton(state, model)
        }
        turn.isPaused && !turn.isStopping -> {
            VoiceRoundButton("Resume recording", "voice.resume", onClick = model.voice::resumeRecording) {
                Icon(Glyphs.play, contentDescription = null, tint = c.accent, modifier = Modifier.size(22.dp).offset(x = 2.dp))
            }
        }
        else -> {
            VoiceRoundButton(
                "Stop and send", "voice.stop",
                onClick = { if (!model.voice.isStopping) model.voice.stop() },
                dimmed = if (turn.isStopping) 0.5f else 1f,
            ) {
                if (turn.isStopping) {
                    CircularProgressIndicator(Modifier.size(22.dp), color = c.accent, strokeWidth = 2.dp)
                } else {
                    Box(Modifier.size(14.dp).clip(RoundedCornerShape(2.dp)).background(c.accent))
                }
            }
        }
    }
}

@Composable
private fun ProcessingPhase(model: VoiceScreenModel) {
    val c = Loore.colors
    OverTheLine(isPulse = true)
    EcgView(active = true, showScanline = false)
    PulsingDot()
    Text(
        "Thinking...",
        style = LooreType.sans(14.4f, FontWeight.Light),
        color = c.textMuted,
        modifier = Modifier.padding(top = 16.dp).testTag("voice.thinking"),
    )
    Text(
        "✕",
        style = LooreType.sans(12.8f, FontWeight.Normal),
        color = c.textMuted,
        modifier = Modifier
            .padding(top = 32.dp)
            .alpha(0.5f)
            .clickable(role = Role.Button, onClick = model.voice::cancelProcessing)
            .padding(horizontal = 16.dp, vertical = 8.dp)
            .semantics { contentDescription = "Cancel" }
            .testTag("voice.cancel"),
    )
}

@Composable
private fun PlaybackPhase(state: VoiceScreenState, model: VoiceScreenModel, proposal: VoiceProposalSlot, onLink: (String) -> Unit) {
    val c = Loore.colors
    val turn = state.turn
    OverTheLine { ClosingTurn(turn, onLink, it) }
    PlaybackPicture(state.player, model.player, state.atEnd)
    PlayerControls(state, model.player)
    ChapterList(state, model.player)
    val content = turn.replyContent
    val nodeId = turn.lastReplyNodeId
    if (turn.closing != Closing.NONE) {
        ClosingProposal(turn, proposal)
    } else if (content != null && nodeId != null && ProposalParser.hasProposalSections(content)) {
        Box(Modifier.widthIn(max = 620.dp).fillMaxWidth()) { proposal(content, nodeId, turn.toolCallsMeta) }
    }
    Spacer(Modifier.height(32.dp))
    OfflineNotice(state.online)
    val block = turn.aiBlock
    if (block != null && block.isThreadTooLong) {
        // This reply took the thread to its limit (#648): no Continue; the reply
        // stays playable above. A change the reply proposed still waits first:
        // its line stays, and its dialog opens after the audio.
        Text(
            block.body,
            style = LooreType.sans(14.4f, FontWeight.Light),
            color = c.textSecondary,
            textAlign = TextAlign.Center,
            modifier = Modifier.widthIn(max = 340.dp).padding(bottom = 24.dp).testTag("voice.aiBlock"),
        )
        AIBlockButtons(block, model)
        ApprovalLine(state, model)
    } else {
        if (turn.lengthNotice) ThreadLengthNotice()
        VoiceRoundButton(
            if (state.online) "Continue" else "You're offline", "voice.continue",
            onClick = model::continueConversation,
            size = 56.dp,
            enabled = state.online && !turn.isGleaning && !turn.approvalWaiting,
            dimmed = 0.7f,
        ) { RecordGlyph(enabled = state.online && !turn.approvalWaiting, scale = 0.84f) }
        ApprovalLine(state, model)
        GleanButton(state, model)
    }
}

/** Skip −10 s, play/pause (replay from 0 at the end), skip +10 s, the progress bar with chapter ticks, time and duration with the generating dot. */
@Composable
private fun PlayerControls(state: VoiceScreenState, queue: ChunkQueue) {
    val c = Loore.colors
    val s = state.player
    Row(Modifier.padding(bottom = 16.dp), horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
        PlayerButton(Glyphs.back10, "Skip back 10 seconds", "voice.back") { queue.skip(-10.0) }
        Box(
            Modifier
                .size(48.dp)
                .clip(CircleShape)
                .border(2.dp, c.accent, CircleShape)
                .clickable(role = Role.Button) {
                    when {
                        s.playing -> queue.pause()
                        state.atEnd -> {
                            queue.seek(0.0)
                            queue.play()
                        }
                        else -> queue.play()
                    }
                }
                .semantics { contentDescription = if (s.playing) "Pause" else "Play" }
                .testTag("voice.playPause"),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                if (s.playing) Glyphs.pause else Glyphs.play, contentDescription = null, tint = c.accent,
                modifier = Modifier.size(18.dp).offset(x = if (s.playing) 0.dp else 2.dp),
            )
        }
        PlayerButton(Glyphs.forward10, "Skip forward 10 seconds", "voice.forward") { queue.skip(10.0) }
    }
    ProgressBar(state, queue)
    Row(
        Modifier.widthIn(max = 300.dp).fillMaxWidth().padding(bottom = 8.dp).testTag("voice.time"),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(AudioTimeFormat.clock(s.time), style = LooreType.sans(12f), color = c.textMuted)
        Spacer(Modifier.weight(1f))
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
            modifier = Modifier.semantics { if (s.generating) stateDescription = "Audio still generating" },
        ) {
            Text(AudioTimeFormat.clock(s.total), style = LooreType.sans(12f), color = c.textMuted)
            if (s.generating) PulsingDot(size = 6.dp)
        }
    }
}

@Composable
private fun PlayerButton(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, tag: String, onClick: () -> Unit) {
    Box(
        Modifier.size(40.dp).clip(CircleShape).clickable(role = Role.Button, onClick = onClick)
            .semantics { contentDescription = label }.testTag(tag),
        contentAlignment = Alignment.Center,
    ) {
        Icon(icon, contentDescription = null, tint = Loore.colors.accent, modifier = Modifier.size(20.dp))
    }
}

/** A tappable progress bar with chapter ticks. */
@Composable
private fun ProgressBar(state: VoiceScreenState, queue: ChunkQueue) {
    val c = Loore.colors
    val s = state.player
    val total = s.total
    val fraction = if (total > 0) (s.time / total).toFloat().coerceIn(0f, 1f) else 0f
    BoxWithConstraints(
        Modifier
            .widthIn(max = 300.dp)
            .fillMaxWidth()
            .padding(bottom = 4.dp)
            .height(6.dp)
            .clip(RoundedCornerShape(3.dp))
            .background(c.bgCard)
            .pointerInput(total) {
                detectTapGestures { offset -> if (total > 0) queue.seek((offset.x / size.width).coerceIn(0f, 1f) * total) }
            }
            .semantics {
                contentDescription = "Playback position"
                stateDescription = "${AudioTimeFormat.clock(s.time)} of ${AudioTimeFormat.clock(total)}"
            }
            .testTag("voice.progress"),
    ) {
        val width = maxWidth
        Box(Modifier.fillMaxWidth(fraction).height(6.dp).background(c.accent))
        if (total > 0 && state.chapterStarts.size > 1) {
            state.chapterStarts.drop(1).forEach { start ->
                Box(Modifier.offset(x = width * (start / total).toFloat().coerceIn(0f, 1f)).width(1.dp).height(6.dp).background(c.bgDeep))
            }
        }
    }
}

/** One movement per chain node: Roman numeral and first words; the one under the playhead is lit; tap to jump and play. */
@Composable
private fun ChapterList(state: VoiceScreenState, queue: ChunkQueue) {
    val c = Loore.colors
    val chapters = state.player.chapters
    if (chapters.size <= 1) return
    val active = state.player.chapterIndex
    val large = LocalDensity.current.fontScale >= 1.3f
    Column(
        Modifier.widthIn(max = 420.dp).padding(top = 2.dp, bottom = 10.dp).testTag("voice.chapters"),
        verticalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        chapters.forEachIndexed { i, chapter ->
            val lit = active == i
            Row(
                Modifier
                    .alpha(if (lit) 1f else 0.5f)
                    .clickable(role = Role.Button) {
                        queue.seek(state.chapterStarts.getOrElse(i) { chapter.startTime })
                        if (!queue.isPlaying) queue.play()
                    }
                    .padding(vertical = 2.dp)
                    .testTag("voice.chapter.$i"),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                val style = LooreType.sans(11.5f, FontWeight.Light).copy(letterSpacing = LooreType.tracking(0.2f, 11.5f))
                Text(ChapterTitle.numeral(i), style = style, color = if (lit) c.accent else c.textMuted)
                Text(
                    chapter.title, style = style, color = if (lit) c.textSecondary else c.textMuted,
                    maxLines = if (large) 3 else 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 280.dp),
                )
            }
        }
    }
}

/** The thread is getting long (#648): AI replies will stop soon. Calm, muted, above the record (or Continue) button; no numbers. */
@Composable
private fun ThreadLengthNotice() {
    Text(
        ThreadLength.NOTICE_TEXT,
        style = LooreType.sans(13.6f, FontWeight.Light),
        color = Loore.colors.textMuted,
        textAlign = TextAlign.Center,
        modifier = Modifier.widthIn(max = 320.dp).padding(bottom = 20.dp).testTag("voice.threadLengthNotice"),
    )
}

/**
 * Under the record (or Continue) button while a change in the thread waits for
 * approval: why it is off, and Review, which opens the dialog.
 */
@Composable
private fun ApprovalLine(state: VoiceScreenState, model: VoiceScreenModel) {
    val turn = state.turn
    if (!turn.approvalWaiting) return
    val c = Loore.colors
    val line = VoiceApproval.waitingLine(turn.waitingApprovals.size)
    Text(
        buildAnnotatedString {
            // No-break spaces: "· Review" never starts a line on its own.
            withStyle(SpanStyle(color = c.textMuted)) { append(line + " · ") }
            withStyle(SpanStyle(color = c.accent)) { append("Review") }
        },
        style = LooreType.sans(13.6f, FontWeight.Light),
        textAlign = TextAlign.Center,
        modifier = Modifier
            .padding(top = 14.dp)
            .widthIn(max = 320.dp)
            .heightIn(min = 32.dp)
            .clickable(role = Role.Button, onClickLabel = "Opens the changes to approve or reject", onClick = model::reviewApprovals)
            .semantics { contentDescription = line }
            .testTag("voice.approvals.line"),
    )
}

/**
 * Under the record (or Continue) button in a Glean session, once the thread has
 * a recorded message (web VoicePage): a labeled pill, so it never reads as a
 * second record button. Off while the turn's reply is coming. No model picker
 * here, as on the web (#473): a voice glean runs on the server's default.
 */
@Composable
private fun GleanButton(state: VoiceScreenState, model: VoiceScreenModel) {
    if (!state.showsGleanButton) return
    val c = Loore.colors
    val enabled = state.canGlean && state.online
    val gleaning = state.turn.isGleaning
    Row(
        Modifier
            .padding(top = 22.dp)
            .alpha(if (enabled) 1f else 0.5f)
            .widthIn(min = 150.dp)
            .heightIn(min = 44.dp)
            .clip(RoundedCornerShape(50))
            .background(c.accentSubtle)
            .border(1.dp, c.accent, RoundedCornerShape(50))
            .clickable(enabled = enabled, role = Role.Button, onClickLabel = state.gleanHint, onClick = model::gleanPressed)
            .padding(horizontal = 24.dp)
            .testTag("voice.glean"),
        horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (gleaning) CircularProgressIndicator(Modifier.size(14.dp), color = c.accent, strokeWidth = 1.5.dp)
        Text(if (gleaning) "Gleaning" else state.gleanLabel, style = LooreType.sans(15.2f, FontWeight.Normal), color = c.accent)
    }
}

@Composable
private fun RecoveryBanner(draft: InterruptedDraft, model: VoiceScreenModel) {
    val c = Loore.colors
    EcgView(active = false, showScanline = false, dim = true)
    Text(
        "Unfinished ${draft.label ?: "Voice"} recording",
        style = LooreType.serif(16f, FontWeight.Light, italic = true),
        color = c.textSecondary,
        textAlign = TextAlign.Center,
        modifier = Modifier.padding(bottom = 32.dp).testTag("voice.recovery"),
    )
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterHorizontally),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        RecoveryButton("Continue recording", accent = true, tag = "voice.recovery.continue") { model.continueRecording(draft) }
        RecoveryButton("Discard", accent = false, tag = "voice.recovery.discard") { model.discard(draft) }
    }
}

/** Instead of the record button where AI usage is `none`, or where the thread is too long for another reply (#648). */
@Composable
private fun AIBlockView(block: VoiceAIBlock, state: VoiceScreenState, model: VoiceScreenModel) {
    val c = Loore.colors
    Text(
        block.heading,
        style = LooreType.serif(19.2f, FontWeight.Light, italic = true),
        color = c.textMuted,
        textAlign = TextAlign.Center,
        modifier = Modifier.padding(bottom = 40.dp).semantics { heading() }.testTag("voice.aiBlock.heading"),
    )
    EcgView(active = false, showScanline = false, dim = true)
    Text(
        block.body,
        style = LooreType.sans(14.4f, FontWeight.Light),
        color = c.textSecondary,
        textAlign = TextAlign.Center,
        modifier = Modifier.widthIn(max = 340.dp).padding(bottom = 32.dp).testTag("voice.aiBlock"),
    )
    AIBlockButtons(block, model)
    // A change in the conversation's thread still waits for approval: it is
    // decided first, so its line (and Review) stays under the block.
    ApprovalLine(state, model)
}

@Composable
private fun AIBlockButtons(block: VoiceAIBlock, model: VoiceScreenModel) {
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterHorizontally),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (block.isThreadTooLong) {
            RecoveryButton(ThreadLength.NEW_THREAD_LABEL, accent = true, tag = "voice.aiBlock.newThread", onClick = model::startNewThread)
        } else {
            RecoveryButton("Account settings", accent = true, tag = "voice.aiBlock.account", onClick = model::openAccountSettings)
        }
        val threadId = model.backThreadId(block)
        if (threadId != null) {
            RecoveryButton("Back to the thread", accent = false, tag = "voice.aiBlock.back") { model.backToThread(threadId) }
        }
    }
}

@Composable
internal fun RecoveryButton(text: String, accent: Boolean, tag: String, onClick: () -> Unit) {
    val c = Loore.colors
    Text(
        text,
        style = LooreType.sans(13.6f, FontWeight.Normal),
        color = if (accent) c.accent else c.textMuted,
        modifier = Modifier
            .clip(RoundedCornerShape(6.dp))
            .border(1.dp, if (accent) c.accent else c.border, RoundedCornerShape(6.dp))
            .clickable(role = Role.Button, onClick = onClick)
            .padding(horizontal = 24.dp, vertical = 10.dp)
            .testTag(tag),
    )
}

/** "Text Mode" at the top right: the last reply's thread, or Text mode. */
@Composable
private fun TextModeButton(model: VoiceScreenModel) {
    val c = Loore.colors
    Row(
        Modifier
            .clip(RoundedCornerShape(6.dp))
            .border(1.dp, c.border, RoundedCornerShape(6.dp))
            .clickable(role = Role.Button, onClickLabel = "Continue in Text Mode", onClick = model::openTextMode)
            .padding(horizontal = 12.dp, vertical = 6.dp)
            .testTag("voice.textMode"),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        KeyboardGlyph()
        Text("Text Mode", style = LooreType.sans(12.5f, FontWeight.Light), color = c.textMuted)
    }
}

/** A small keyboard outline (the iPhone's `keyboard` symbol), decorative. */
@Composable
private fun KeyboardGlyph() {
    val color = Loore.colors.textMuted
    androidx.compose.foundation.Canvas(Modifier.size(14.dp, 10.dp).clearAndSetSemantics { }) {
        val stroke = 1.dp.toPx()
        drawRoundRect(
            color, size = size, cornerRadius = androidx.compose.ui.geometry.CornerRadius(2.dp.toPx()),
            style = androidx.compose.ui.graphics.drawscope.Stroke(stroke),
        )
        val keyW = size.width / 7
        for (row in 0..1) for (col in 0..4) {
            drawRect(
                color,
                topLeft = androidx.compose.ui.geometry.Offset(keyW * (col + 1) - stroke / 2, size.height * (0.28f + row * 0.24f)),
                size = androidx.compose.ui.geometry.Size(stroke, stroke),
            )
        }
        drawLine(
            color,
            androidx.compose.ui.geometry.Offset(size.width * 0.3f, size.height * 0.78f),
            androidx.compose.ui.geometry.Offset(size.width * 0.7f, size.height * 0.78f),
            strokeWidth = stroke,
        )
    }
}
