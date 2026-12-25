package org.loore.app.feature.call

import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.BackHandler
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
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
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import org.loore.app.call.CallPermissions
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreGlyphs
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.voice.ECG_BOX
import org.loore.app.feature.voice.EcgView
import org.loore.app.feature.voice.RecoveryButton
import org.loore.app.navigation.BackRow
import org.loore.app.state.AppContainer
import org.loore.core.call.CallController
import org.loore.core.call.CallEndReason
import org.loore.core.call.CallOutcome
import org.loore.core.call.CallPicture
import org.loore.core.call.CallPlace
import org.loore.core.call.CallProblem
import org.loore.core.call.CallScreenState
import org.loore.core.call.CallScreenState.Phase
import org.loore.core.call.CallWave
import org.loore.core.call.CallWords
import org.loore.core.model.CurrentUser
import org.loore.core.nav.AppRoute
import org.loore.core.voice.VoiceScreenModel

/** What the buttons of the call's screen do. */
class CallActions(
    val start: () -> Unit = {},
    val mute: (Boolean) -> Unit = {},
    val goOn: () -> Unit = {},
    val end: () -> Unit = {},
    val choose: (CallPlace) -> Unit = {},
    val openThread: (Int) -> Unit = {},
    val signIn: () -> Unit = {},
    val accountSettings: () -> Unit = {},
    val phoneSettings: () -> Unit = {},
    val back: () -> Unit = {},
)

/**
 * The call's screen on its route. The call itself lives in the app's
 * [org.loore.app.audio.AudioCenter] and follows the route, not this drawing of
 * it; here it gets what only an Activity can give: Android's question for the
 * microphone.
 */
@Composable
fun CallRoute(route: AppRoute.Call, container: AppContainer) {
    val app = container.app
    val call = container.audio.call
    val phone = container.audio.callPhone
    val context = LocalContext.current
    val activity = LocalActivity.current
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        phone.permissions?.answered()
    }
    DisposableEffect(phone, launcher) {
        // Turned on its side while Android asks: the answer comes to the new one, for the same question.
        phone.permissions = phone.permissions?.also { it.launch = launcher::launch } ?: CallPermissions(context.applicationContext, launcher::launch)
        // Swiped away while Android asks: nobody answers any more. (With a call on, the service hears of it.)
        onDispose { if (activity?.isFinishing == true && !call.screen.value.isLive) call.appCloses() }
    }
    val state by call.screen.collectAsState()
    val user by app.user.collectAsState()
    val actions = remember(call) {
        CallActions(
            start = call::start, mute = call::mute, goOn = call::goOn, end = call::end, choose = call::choose,
            openThread = { call.openThread(it) },
            signIn = { call.openThread(null) },
            accountSettings = { app.open(AppRoute.Account("ai-usage")) },
            phoneSettings = {
                runCatching {
                    context.startActivity(
                        Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null))
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                    )
                }
            },
            back = { app.router.pop() },
        )
    }
    // "End" ends a call; the phone's Back does nothing until it is over.
    BackHandler(enabled = state.isLive) { }
    // Written, also the first question: in a call Loore doesn't say it.
    val question = VoiceScreenModel.prompt(user?.freePeriod?.question, route.nodeId, spoken = false) ?: CurrentUser.EVERYDAY_QUESTION
    CallScreen(state, call.wave, question, actions)
}

/**
 * A live call with Loore (the web's `CallPage`, the iPhone's `CallView`,
 * `docs/LIVE-CALL.md`): what is said stands above the sound, what the call does
 * and its round buttons below. The words have their room whether they are there
 * or not, so that neither the sound nor the buttons move. Longer than their
 * room, the words scroll: the buttons stay in reach at every text size. On its
 * side: the words left, the rest right.
 */
@Composable
fun CallScreen(state: CallScreenState, wave: CallWave?, question: String, actions: CallActions) {
    val c = Loore.colors
    BoxWithConstraints(
        Modifier
            .fillMaxSize()
            .background(c.bgDeep)
            .windowInsetsPadding(WindowInsets.displayCutout.only(WindowInsetsSides.Horizontal))
            .then(if (state.isOn) Modifier.keepScreenOn() else Modifier)
            .testTag("call.screen"),
    ) {
        val isOnItsSide = maxHeight < 480.dp && maxWidth > maxHeight
        val isLow = isOnItsSide || maxHeight < 620.dp || LocalDensity.current.fontScale >= 1.5f
        // Words that are not saved get the pulse's room, too.
        val hasUnsaved = state.phase == Phase.OVER && !state.over?.unsaved.isNullOrEmpty()
        val height = if (hasUnsaved) 0.dp else if (isLow) 124.dp else ECG_BOX.height
        CallFrame(
            isOnItsSide, height, isEven = !hasUnsaved,
            modifier = Modifier.fillMaxSize()
                .padding(start = 24.dp, end = 24.dp, top = if (isOnItsSide) 0.dp else BACK_ROW, bottom = if (isOnItsSide) 8.dp else 20.dp),
            above = {
                val said = state.picture
                val showsEnd = state.isLive && !said?.words.isNullOrEmpty()
                CallAbove(isOnItsSide || hasUnsaved, showsEnd, said?.loore) {
                    when (state.phase) {
                        Phase.BEFORE, Phase.STARTING -> CallBefore(state, question, actions)
                        Phase.LIVE, Phase.ENDING -> CallSaid(state, question)
                        Phase.OVER -> CallOver(state.over)
                    }
                }
            },
            sound = {
                if (!hasUnsaved) Box(Modifier.widthIn(max = 440.dp).fillMaxSize(), contentAlignment = Alignment.Center) {
                    if (state.isLive) {
                        CallLine(wave, state.picture?.state ?: CallPicture.State.LISTENING, height)
                    } else {
                        // The pulse keeps its size where the sound has less room.
                        Box(Modifier.requiredSize(ECG_BOX)) {
                            EcgView(active = state.phase == Phase.STARTING, showScanline = false, dim = state.phase != Phase.STARTING, below = 0.dp)
                        }
                    }
                }
            },
            below = {
                when (state.phase) {
                    Phase.BEFORE, Phase.STARTING -> CallStartButtons(state, actions)
                    Phase.LIVE, Phase.ENDING -> CallButtons(state, actions)
                    Phase.OVER -> CallOverButtons(state, actions)
                }
            },
        )
        if (!state.isLive) Box(Modifier.align(Alignment.TopStart)) { BackRow(actions.back) }
    }
}

/** The back arrow's room, kept while it isn't there. */
private val BACK_ROW = 52.dp

/**
 * Three parts, one below the other: [below] takes what it needs, [sound] its
 * height, and [above] what is left, at least as much as below as long as there
 * is room, if they are [isEven] (so the sound stands in the middle). On its
 * side: [above] left.
 */
@Composable
private fun CallFrame(
    isOnItsSide: Boolean, soundHeight: Dp, isEven: Boolean, modifier: Modifier,
    above: @Composable () -> Unit, sound: @Composable () -> Unit, below: @Composable () -> Unit,
) {
    Layout(listOf(above, sound, below), modifier) { (aboves, sounds, belows), constraints ->
        val gap = if (isOnItsSide) 40.dp.roundToPx() else 0
        val width = if (isOnItsSide) (constraints.maxWidth - gap) / 2 else constraints.maxWidth
        val height = constraints.maxHeight
        val loose = Constraints(maxWidth = width, maxHeight = height)
        val buttons = belows.map { it.measure(loose) }
        val buttonsHeight = buttons.maxOfOrNull { it.height } ?: 0
        // On a very low screen the sound gives way, never the buttons.
        val line = soundHeight.roundToPx().coerceAtMost(height - buttonsHeight).coerceAtLeast(0)
        val rest = height - line
        val half = maxOf(if (isEven) rest / 2 else 0, buttonsHeight).coerceAtMost(rest)
        val wordsHeight = if (isOnItsSide) height else rest - half
        val words = aboves.map { it.measure(Constraints.fixed(width, wordsHeight)) }
        val lines = sounds.map { it.measure(Constraints(maxWidth = width, minHeight = line, maxHeight = line)) }
        layout(constraints.maxWidth, height) {
            words.forEach { it.place(0, 0) }
            val x = if (isOnItsSide) width + gap else 0
            val y = if (isOnItsSide) (rest - buttonsHeight) / 2 else wordsHeight
            lines.forEach { it.place(x + (width - it.width) / 2, y) }
            buttons.forEach { it.place(x + (width - it.width) / 2, y + line) }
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
private fun CallAbove(centred: Boolean, showsEnd: Boolean, sentence: String?, content: @Composable ColumnScope.() -> Unit) {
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
private fun Modifier.hazyEnds(scroll: ScrollState): Modifier = graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }
    .drawWithContent {
        drawContent()
        fun haze(from: Float, to: Float, ends: List<Color>) =
            drawRect(Brush.verticalGradient(ends, from, to), Offset(0f, from), Size(size.width, to - from), blendMode = BlendMode.DstIn)
        if (scroll.canScrollBackward) haze(0f, 14.dp.toPx(), listOf(Color.Transparent, Color.Black))
        if (scroll.canScrollForward) haze(size.height - 18.dp.toPx(), size.height, listOf(Color.Black, Color.Transparent))
    }

/** The question, and what has happened: the serif of the Voice screen's. */
@Composable
private fun CallTitle(text: String) = Text(
    text,
    style = LooreType.serif(19.2f, FontWeight.Light, italic = true).copy(lineHeight = 1.42.em),
    color = Loore.colors.textSecondary,
    textAlign = TextAlign.Center,
    modifier = Modifier.widthIn(max = WORDS_WIDTH).semantics { heading() },
)

@Composable
private fun CallText(text: String, modifier: Modifier = Modifier) = Text(
    text,
    style = LooreType.sans(15.2f, FontWeight.Light).copy(lineHeight = 1.52.em),
    color = Loore.colors.textSecondary,
    textAlign = TextAlign.Center,
    modifier = modifier.widthIn(max = WORDS_WIDTH),
)

private val WORDS_WIDTH = 560.dp

@Composable
private fun CallBefore(state: CallScreenState, question: String, actions: CallActions) {
    val problem = state.problem
    if (problem != null) {
        CallTitle("The call hasn't started")
        CallText(problem.text, Modifier.testTag("call.problem"))
        when (problem.help) {
            CallProblem.Help.ACCOUNT_SETTINGS -> CallLink("Account settings", "call.accountSettings", actions.accountSettings)
            CallProblem.Help.PHONE_SETTINGS -> CallLink("Open Settings", "call.phoneSettings", actions.phoneSettings)
            CallProblem.Help.NONE -> Unit
        }
        return
    }
    val isStarting = state.phase == Phase.STARTING
    // It goes when the call starts, and leaves its room.
    val shown by animateFloatAsState(if (isStarting) 0f else 1f, tween(400), label = "explanation")
    Column(
        Modifier.padding(bottom = 8.dp).alpha(shown).then(if (isStarting) Modifier.clearAndSetSemantics { } else Modifier),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        CallText("Speak as you would on the phone. When you pause, Loore answers aloud.")
        CallText("You can speak over it at any time: it stops and listens.")
        CallText("Headphones work best. What you both say is saved as a thread.")
    }
    CallTitle(question)
}

// INTRODUCED HEURISTICS (the web's): about six lines of the person's words, the
// newest; a sentence of Loore's longer than this is set smaller.
private const val SHOWN_WORDS = 280
private const val LONG_SENTENCE = 260

private const val RECONNECTING_TEXT =
    "The connection is gone for the moment. Go on speaking: Loore keeps what you say and answers when it is back."

/** What is said now: the person's newest words, or Loore's sentence whole. */
@Composable
private fun CallSaid(state: CallScreenState, question: String) {
    val c = Loore.colors
    val picture = state.picture
    val now = picture?.state ?: CallPicture.State.LISTENING
    val words = picture?.words?.takeIf { it.isNotEmpty() }
    val loore = picture?.loore?.takeIf { it.isNotEmpty() && words == null }
    val explanation = state.held ?: picture?.blocked ?: when (now) {
        CallPicture.State.RECONNECTING -> RECONNECTING_TEXT
        CallPicture.State.NO_MICROPHONE -> CallController.MICROPHONE_LOST_TEXT
        else -> picture?.note
    }
    if (words == null && loore == null && explanation == null) CallTitle(question)
    if (words != null) {
        Text(
            CallWords.tail(words, SHOWN_WORDS),
            style = LooreType.serif(19.2f, FontWeight.Normal).copy(lineHeight = 1.42.em),
            color = c.accentHover,
            textAlign = TextAlign.Center,
            modifier = Modifier.widthIn(max = WORDS_WIDTH).semantics { contentDescription = "You: $words" }.testTag("call.words"),
        )
    }
    if (loore != null) {
        // Loore's last sentence once it was said: still there, no longer now.
        val color by animateColorAsState(
            if (now == CallPicture.State.SPEAKING) c.textPrimary else c.textSecondary, tween(600), label = "said",
        )
        Text(
            loore,
            style = LooreType.serif(if (loore.length > LONG_SENTENCE) 16.8f else 19.2f, FontWeight.Normal).copy(lineHeight = 1.42.em),
            color = color,
            textAlign = TextAlign.Center,
            modifier = Modifier.widthIn(max = WORDS_WIDTH).semantics { contentDescription = "Loore: $loore" }.testTag("call.loore"),
        )
    }
    if (explanation != null) CallText(explanation, Modifier.testTag("call.explanation"))
}

@Composable
private fun CallOver(outcome: CallOutcome?) {
    CallTitle("The call is over")
    if (outcome == null) return
    val why = outcome.message ?: when (outcome.reason) {
        CallEndReason.QUIET -> "The call ended because nobody spoke for three minutes."
        CallEndReason.LEAVE -> "The call ended when you left."
        else -> null
    }
    if (why != null) CallText(why, Modifier.testTag("call.why"))
    val unsaved = outcome.unsaved
    if (unsaved != null) {
        val text = if (outcome.trying) {
            "Your last words are not saved yet. Loore keeps trying while this page is open."
        } else {
            "Your last words could not be saved."
        }
        CallText(text + if (unsaved.isEmpty()) "" else " To be safe, copy them:", Modifier.testTag("call.unsaved"))
        if (unsaved.isNotEmpty()) UnsavedWords(unsaved)
    } else if (outcome.node != null) {
        CallText("What you both said is in the thread.")
    }
}

@Composable
private fun UnsavedWords(text: String) {
    val c = Loore.colors
    val context = LocalContext.current
    var isCopied by remember(text) { mutableStateOf(false) }
    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        SelectionContainer(Modifier.widthIn(max = WORDS_WIDTH).fillMaxWidth()) {
            Text(
                text,
                style = LooreType.serif(19.2f, FontWeight.Normal).copy(lineHeight = 1.42.em),
                color = c.textPrimary,
                modifier = Modifier
                    .fillMaxWidth()
                    .border(1.dp, c.border, RoundedCornerShape(6.dp))
                    .padding(horizontal = 18.dp, vertical = 14.dp),
            )
        }
        CallLink(if (isCopied) "Copied" else "Copy", "call.copy") {
            context.getSystemService(android.content.ClipboardManager::class.java)
                ?.setPrimaryClip(android.content.ClipData.newPlainText("Loore", text))
            isCopied = true
        }
    }
}

// Below the sound

/** What the call does, in a word; or a line in its place. */
@Composable
private fun CallStateText(text: String, isWord: Boolean, tag: String) {
    val size = if (isWord) 19.2f else 15.2f
    Box(Modifier.heightIn(min = 50.dp).padding(bottom = 10.dp), contentAlignment = Alignment.TopCenter) {
        Text(
            text,
            style = LooreType.sans(size, FontWeight.Light).let { if (isWord) it.copy(letterSpacing = LooreType.tracking(1.9f, size)) else it },
            color = Loore.colors.textSecondary,
            textAlign = TextAlign.Center,
            maxLines = if (isWord) 1 else 3,
            modifier = Modifier.testTag(tag),
        )
    }
}

/** The Voice screen's round button, with its name under it. */
@Composable
private fun CallRing(
    name: String, tag: String, onClick: () -> Unit,
    label: String = name, width: Dp = 96.dp, isQuiet: Boolean = false, enabled: Boolean = true,
    icon: @Composable () -> Unit,
) {
    val c = Loore.colors
    val touches = remember { MutableInteractionSource() }
    val isPressed by touches.collectIsPressedAsState()
    Column(
        Modifier
            .widthIn(min = width, max = width)
            .alpha(if (enabled) 1f else 0.4f)
            .clickable(touches, indication = null, enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics(mergeDescendants = true) { contentDescription = label }
            .testTag(tag),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Box(
            Modifier
                .size(72.dp)
                .clip(CircleShape)
                .background(if (isPressed) c.accentGlow else Color.Transparent)
                .border(2.dp, if (isQuiet) c.borderHover else c.accent, CircleShape),
            contentAlignment = Alignment.Center,
        ) { icon() }
        // Three stand side by side at every text size.
        val density = LocalDensity.current
        CompositionLocalProvider(LocalDensity provides Density(density.density, density.fontScale.coerceAtMost(1.4f))) {
            Text(
                name, style = LooreType.sans(13.6f, FontWeight.Light), color = c.textSecondary,
                textAlign = TextAlign.Center, maxLines = 2, overflow = TextOverflow.Ellipsis, // a headset's name
                modifier = Modifier.clearAndSetSemantics { }, // said once, by the button
            )
        }
    }
}

@Composable
private fun RingIcon(glyph: ImageVector) = Icon(glyph, contentDescription = null, tint = Loore.colors.accent, modifier = Modifier.size(26.dp))

/** A quiet link on the call's screen. */
@Composable
private fun CallLink(text: String, tag: String, onClick: () -> Unit) {
    Box(
        Modifier.clickable(role = Role.Button, onClick = onClick).heightIn(min = 48.dp).padding(horizontal = 12.dp).testTag(tag),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text,
            style = LooreType.sans(14.4f, FontWeight.Light).copy(textDecoration = TextDecoration.Underline),
            color = Loore.colors.accentHover,
        )
    }
}

@Composable
private fun CallStartButtons(state: CallScreenState, actions: CallActions) {
    val isStarting = state.phase == Phase.STARTING
    val line = when {
        !isStarting -> ""
        state.asksForMicrophone -> "Starting. Your phone asks for the microphone."
        else -> "Starting"
    }
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        CallStateText(line, isWord = false, tag = "call.starting")
        CallRing("Start the call", "call.start", actions.start, width = 200.dp, enabled = !isStarting) {
            Box(Modifier.size(16.dp).clip(CircleShape).background(Loore.colors.accent))
        }
    }
}

/**
 * Said by TalkBack when it changes. Not that Loore thinks or speaks: that would
 * be read out over Loore's voice, in every turn.
 */
private val ALOUD = setOf(
    CallPicture.State.LISTENING, CallPicture.State.MUTED, CallPicture.State.RECONNECTING,
    CallPicture.State.NO_MICROPHONE, CallPicture.State.ENDING,
)

@Composable
private fun CallButtons(state: CallScreenState, actions: CallActions) {
    val picture = state.picture
    val now = when {
        state.phase == Phase.ENDING -> CallPicture.State.ENDING
        state.held != null -> CallPicture.State.NO_MICROPHONE
        else -> picture?.state ?: CallPicture.State.LISTENING
    }
    val word = CallController.word(now)
    var aloud by remember { mutableStateOf(word) }
    if (now in ALOUD && aloud != word) aloud = word
    val isEnding = state.phase == Phase.ENDING
    val isMuted = picture?.muted ?: false
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Box(contentAlignment = Alignment.TopCenter) {
            CallStateText(word, isWord = true, tag = "call.state")
            Box(Modifier.size(1.dp).semantics { liveRegion = LiveRegionMode.Polite; contentDescription = aloud })
        }
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            if (state.held != null) {
                CallRing("Continue", "call.continue", actions.goOn, enabled = !isEnding) { RingIcon(LooreGlyphs.microphone) }
            } else {
                CallRing(
                    if (isMuted) "Unmute" else "Mute", "call.mute", { actions.mute(!isMuted) }, isQuiet = !isMuted, enabled = !isEnding,
                ) { RingIcon(if (isMuted) LooreGlyphs.microphoneOff else LooreGlyphs.microphone) }
            }
            CallRing("End", "call.end", actions.end, enabled = !isEnding) {
                Box(Modifier.size(14.dp).clip(RoundedCornerShape(2.dp)).background(Loore.colors.accent))
            }
            PlaceMenu(state, actions, enabled = !isEnding && state.places.size > 1)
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
private fun PlaceMenu(state: CallScreenState, actions: CallActions, enabled: Boolean) {
    val c = Loore.colors
    var open by remember { mutableStateOf(false) }
    Box {
        CallRing(
            state.place.name, "call.place", { open = true }, label = "Sound: ${state.place.name}", isQuiet = true, enabled = enabled,
        ) { RingIcon(glyph(state.place)) }
        DropdownMenu(open && enabled, onDismissRequest = { open = false }, containerColor = c.bgCard) {
            state.places.forEach { place ->
                val isChosen = place == state.place
                val color = if (isChosen) c.accent else c.textPrimary
                DropdownMenuItem(
                    text = { Text(place.name, style = LooreType.menu, color = color) },
                    leadingIcon = { Icon(glyph(place), contentDescription = null, tint = color, modifier = Modifier.size(20.dp)) },
                    onClick = {
                        open = false
                        actions.choose(place)
                    },
                    modifier = Modifier.semantics { selected = isChosen }.testTag("call.place.${place.kind.name.lowercase()}"),
                )
            }
        }
    }
}

@Composable
private fun CallOverButtons(state: CallScreenState, actions: CallActions) {
    Column(
        Modifier.padding(top = 20.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        val node = state.nodeId
        if (state.isSignedOut) {
            // The sign-in ended with the call: its page goes, and the sign-in comes.
            RecoveryButton("Sign in", accent = true, tag = "call.signIn", onClick = actions.signIn)
            return@Column
        }
        if (node != null) RecoveryButton("Open the thread", accent = true, tag = "call.openThread") { actions.openThread(node) }
        if (state.over?.trying == true) return@Column
        if (node == null) {
            RecoveryButton("Start again", accent = true, tag = "call.startAgain", onClick = actions.start)
        } else {
            CallLink("Start again", "call.startAgain", actions.start)
        }
    }
}
