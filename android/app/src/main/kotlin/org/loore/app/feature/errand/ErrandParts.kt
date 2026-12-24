package org.loore.app.feature.errand

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.ProcessLifecycleOwner
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.HairlineDivider
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreGlyphs
import org.loore.app.designsystem.LooreTextField
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.write.rememberCopier
import org.loore.app.markdown.MarkdownStyle
import org.loore.app.markdown.MarkdownView
import org.loore.app.state.SessionModels
import org.loore.app.state.rememberKept
import org.loore.core.feature.ErrandJudgementModel
import org.loore.core.feature.ErrandResultModel
import org.loore.core.feature.Errands
import org.loore.core.model.Errand
import org.loore.core.model.ErrandState
import org.loore.core.model.ToolCallMeta
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState

/** The errand's texts (web `errand.css`): the page's paragraphs, the first of them, and small ones. */
internal object ErrandType {
    val text: TextStyle = LooreType.sans(16f).copy(lineHeight = 25.sp)
    val lead: TextStyle = LooreType.sans(17.3f).copy(lineHeight = 27.sp)
    val small: TextStyle = LooreType.sans(14.1f).copy(lineHeight = 22.sp)
    val heading: TextStyle = LooreType.serif(21.6f, FontWeight.Normal)
}

/** Asks and stops asking as the part comes into view and leaves it, and as the app leaves the foreground and returns. */
@Composable
internal fun WhileSeen(model: Any, appeared: () -> Unit, left: () -> Unit) {
    DisposableEffect(model) {
        appeared()
        var seen = true
        // Every "appeared" has one "left": the models count them.
        fun gone() {
            if (seen) left()
            seen = false
        }
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_STOP -> gone()
                Lifecycle.Event.ON_START -> if (!seen) {
                    seen = true
                    appeared()
                }
                else -> {}
            }
        }
        val process = ProcessLifecycleOwner.get().lifecycle
        process.addObserver(observer)
        onDispose {
            process.removeObserver(observer)
            gone()
        }
    }
}

/**
 * What a field is for, while it is empty. Once something stands in it TalkBack
 * reads that: a description would be read in its place, and nobody could
 * hear the note before sending it.
 */
internal fun Modifier.fieldLabel(label: String, value: String): Modifier = semantics { if (value.isEmpty()) contentDescription = label }

/** An outlined button (web `errand-button`), [filled] for the one that sends. */
@Composable
internal fun ErrandButton(text: String, tag: String, enabled: Boolean = true, filled: Boolean = false, onClick: () -> Unit) {
    LooreButton(
        text, onClick, kind = if (filled) ButtonKind.FILLED else ButtonKind.PRIMARY, enabled = enabled,
        modifier = Modifier.minimumInteractiveComponentSize().testTag(tag),
    )
}

/** An accent text to press (web `errand-link`): from the left, over as many lines as it needs. */
@Composable
internal fun ErrandLink(text: String, tag: String, enabled: Boolean = true, onClick: () -> Unit) {
    Box(
        Modifier.heightIn(min = 48.dp).alpha(if (enabled) 1f else 0.5f)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick).testTag(tag),
        contentAlignment = Alignment.CenterStart,
    ) {
        Text(text, style = LooreType.sans(15.2f).copy(lineHeight = 23.sp), color = Loore.colors.accent)
    }
}

/** Buttons and links in a row, over more lines on a narrow screen or with large text. */
@Composable
internal fun ErrandRow(modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    FlowRow(
        modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(24.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp), itemVerticalAlignment = Alignment.CenterVertically,
    ) { content() }
}

/** Why a press did not work, brought into view and read out. */
@Composable
internal fun ErrandProblem(problem: String?, modifier: Modifier = Modifier) {
    if (problem == null) return
    val inView = remember { BringIntoViewRequester() }
    LaunchedEffect(problem) { inView.bringIntoView() }
    Text(
        problem, style = ErrandType.text, color = Loore.colors.textPrimary,
        modifier = modifier.bringIntoViewRequester(inView).padding(vertical = 10.dp)
            .semantics { liveRegion = LiveRegionMode.Assertive }.testTag("errand.problem"),
    )
}

/** A part that is closed until it is opened (the web's `details`): [title] with its chevron, whose state TalkBack reads. */
@Composable
internal fun ErrandFold(title: String, tag: String, initiallyOpen: Boolean = false, content: @Composable ColumnScope.() -> Unit) {
    val c = Loore.colors
    var open by rememberSaveable(title) { mutableStateOf(initiallyOpen) }
    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(role = Role.Button) { open = !open }
                .semantics { stateDescription = if (open) "Expanded" else "Collapsed" }.testTag(tag).padding(vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Icon(
                LooreGlyphs.chevronRight, contentDescription = null, tint = c.textSecondary,
                modifier = Modifier.size(12.dp).rotate(if (open) 90f else 0f),
            )
            Text(title, style = ErrandType.text, color = c.textSecondary)
        }
        if (open) content()
    }
}

/**
 * The offer at the end of a reply (web `ErrandOffer`): its sentence, "Write
 * the note" and "Not now". Nothing goes out from here. [stay]: a voice
 * session goes on, so the note is a link instead of the next page.
 */
@Composable
fun ErrandOffer(nodeId: Int, content: String, toolCallsMeta: List<ToolCallMeta>?, app: AppState, models: SessionModels, stay: Boolean = false) {
    val offer = Errands.offer(toolCallsMeta, content) ?: return
    val offers = models.errandOffers
    val state by offers.state.collectAsState()
    val shown = state.shown(nodeId, offer)
    val c = Loore.colors
    Column(Modifier.fillMaxWidth().padding(top = 22.dp).testTag("errand.offer")) {
        if (shown.waiting) HairlineDivider(Modifier.padding(bottom = 18.dp))
        Text(shown.line, style = ErrandType.text, color = c.textPrimary)
        if (shown.waiting) {
            ErrandRow(Modifier.padding(top = 8.dp)) {
                ErrandButton("Write the note", "errand.write", enabled = !shown.busy) { offers.write(nodeId, stay) }
                ErrandLink("Not now", "errand.aside", enabled = !shown.busy) { offers.setAside(nodeId) }
            }
        }
        shown.errandId?.let { id -> ErrandLink("Open the errand", "errand.open") { app.open(AppRoute.Errand(id)) } }
        ErrandProblem(shown.problem)
    }
}

/**
 * Under a reply that heard a yes: the way to the note (the web's row in
 * "Actions taken", a list this app doesn't have), or that there is none.
 */
@Composable
fun ErrandAgreed(toolCallsMeta: List<ToolCallMeta>?, app: AppState) {
    val agreed = Errands.agreed(toolCallsMeta) ?: return
    val id = agreed.errandId
    when {
        id != null -> ErrandLink("Note for the errand, open it", "errand.agreed") { app.open(AppRoute.Errand(id)) }
        !agreed.written -> Text(
            "Note for the errand not written", style = ErrandType.small, color = Loore.colors.textMuted,
            modifier = Modifier.padding(top = 14.dp).testTag("errand.notWritten"),
        )
    }
}

/**
 * Loore's own words, directly under the answer and set apart from what the
 * web said: read alone, an answer that doesn't know the person misleads
 * more often than not.
 */
@Composable
internal fun ErrandMeaning(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    val c = Loore.colors
    Column(
        modifier.fillMaxWidth()
            .drawBehind { drawRect(c.accent, topLeft = Offset.Zero, size = Size(2.dp.toPx(), size.height)) }
            .padding(start = 16.dp).testTag("errand.meaning"),
    ) {
        Text(
            "What this means for you", style = ErrandType.heading, color = c.textPrimary,
            modifier = Modifier.padding(bottom = 5.dp).semantics { heading() },
        )
        content()
    }
}

/** The letter or message it brought, for wherever it is to be sent from. */
@Composable
internal fun CopyDraft(draft: String?) {
    if (draft.isNullOrEmpty()) return
    val copy = rememberCopier()
    var copied by remember(draft) { mutableStateOf(false) }
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        ErrandLink("Copy the draft", "errand.copyDraft") {
            copy(draft)
            copied = true
        }
        if (copied) {
            Text(
                "Copied.", style = ErrandType.small, color = Loore.colors.textMuted,
                modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
            )
        }
    }
}

/** "That's what I needed", or "Send it again" with what is missing (web `ErrandJudgement`). */
@Composable
internal fun ErrandJudgement(errand: Errand, app: AppState, onChange: (Errand) -> Unit) {
    val c = Loore.colors
    val model = rememberKept("errand/${errand.id}/judgement") { scope -> ErrandJudgementModel(errand.id, app, scope) }
    val s by model.state.collectAsState()
    val back = errand.state == ErrandState.BACK
    val next = errand.nextId
    // The field takes the keyboard when it was just opened, not when the page is made again.
    val field = remember { FocusRequester() }
    var opened by remember { mutableStateOf(false) }
    LaunchedEffect(s.open) {
        if (s.open && opened) field.requestFocus()
        opened = false
    }
    Column(Modifier.fillMaxWidth().testTag("errand.judgement")) {
        when {
            next != null -> ErrandLink("You sent it again: open that errand", "errand.next") { app.open(AppRoute.Errand(next)) }
            s.open -> {
                Text("What is missing?", style = ErrandType.text, color = c.textPrimary, modifier = Modifier.semantics { heading() })
                Text(
                    "Your own town, a sentence from a paper you have, a date. It is added to the note, and you read the note before it goes.",
                    style = ErrandType.small, color = c.textMuted, modifier = Modifier.padding(top = 4.dp, bottom = 10.dp),
                )
                LooreTextField(
                    s.missing, { model.setMissing(it.take(Errands.MAX_MISSING)) }, placeholder = "", singleLine = false, maxLines = 8,
                    enabled = !s.busy,
                    modifier = Modifier.focusRequester(field).fieldLabel("What is missing?", s.missing).testTag("errand.missing"),
                )
                ErrandRow(Modifier.padding(top = 10.dp)) {
                    ErrandButton("Add it to the note", "errand.addMissing", enabled = !s.busy) { model.again() }
                    ErrandLink("Cancel", "errand.cancelMissing", enabled = !s.busy) { model.open(false) }
                }
            }
            else -> ErrandRow {
                if (back) {
                    if (errand.fine) {
                        Text("This is what you needed.", style = ErrandType.text, color = c.textSecondary, modifier = Modifier.testTag("errand.isFine"))
                    } else {
                        ErrandButton("That's what I needed", "errand.fine", enabled = !s.busy) { model.fine(onChange) }
                    }
                }
                ErrandButton(
                    if (back) "Send it again with what is missing" else "Send it again", "errand.again", enabled = !s.busy,
                ) {
                    opened = true
                    model.open(true)
                }
            }
        }
        if (next == null) {
            ErrandProblem(s.problem)
            s.newer?.let { id -> ErrandLink("Open the new note", "errand.newer") { app.open(AppRoute.Errand(id)) } }
        }
    }
}

/**
 * What stands under the answer in the session (web `ErrandUnderResult`):
 * Loore's words, the rest of the entry ([sections]), the person's word on
 * it. When the errand is gone or errands are off, only the rest.
 */
@Composable
fun ErrandUnderResult(errandId: Int, sections: List<Errands.Section>, app: AppState, onLink: (String) -> Unit) {
    val model = rememberKept("errand/$errandId/result") { scope -> ErrandResultModel(errandId, app, scope) }
    WhileSeen(model, model::appeared, model::left)
    val errand by model.errand.collectAsState()
    val now = errand
    val back = now?.state == ErrandState.BACK
    // Loore's words, or that they are being written.
    val words = sections.isNotEmpty() && now != null && (!back || now.meaning.isNotEmpty())
    Column(Modifier.fillMaxWidth()) {
        if (words && now != null) {
            if (!back) {
                ErrandMeaning(Modifier.padding(vertical = 20.dp)) {
                    Text(
                        "Loore is writing it.", style = LooreType.sans(16f, FontWeight.Normal), color = Loore.colors.textPrimary,
                        modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                    )
                }
            } else {
                ErrandMeaning(Modifier.padding(vertical = 20.dp)) { MarkdownView(now.meaning, MarkdownStyle.focal, onLink) }
            }
        }
        sections.forEachIndexed { index, section ->
            val folded = section.title.isNotEmpty()
            val afterFold = index > 0 && sections[index - 1].title.isNotEmpty()
            // The space of a paragraph; between closed parts and under Loore's words there is one already.
            val space = if (afterFold || (index == 0 && words)) 0.dp else 14.dp
            if (folded || afterFold) HairlineDivider(Modifier.padding(top = space))
            if (folded) {
                key(index) {
                    ErrandFold(section.title, "errand.section.$index") {
                        MarkdownView(section.text, MarkdownStyle.focal, onLink, Modifier.padding(bottom = 14.dp))
                    }
                }
            } else {
                MarkdownView(section.text, MarkdownStyle.focal, onLink, Modifier.padding(top = if (afterFold) 14.dp else space))
            }
        }
        if (now != null && back) {
            HairlineDivider(Modifier.padding(top = 22.dp, bottom = 14.dp))
            ErrandJudgement(now, app, model::changed)
            ErrandRow(Modifier.padding(top = 4.dp)) {
                CopyDraft(now.result?.draft)
                ErrandLink("The note, and what it looked at", "errand.page") { app.open(AppRoute.Errand(errandId)) }
            }
        }
    }
}

/** The small dot that says something is being done. */
@Composable
internal fun ErrandPulse(modifier: Modifier = Modifier) {
    org.loore.app.feature.voice.PulsingDot(modifier, size = 6.dp)
}

/** The lit sheet: what stands on it goes out, everything beside it stays here. */
@Composable
internal fun ErrandSheet(modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    val c = Loore.colors
    Box(modifier.fillMaxWidth().background(c.sheet, SHEET_SHAPE).padding(start = 20.dp, end = 20.dp, top = 21.dp, bottom = 24.dp)) { content() }
}

internal val SHEET_SHAPE = androidx.compose.foundation.shape.RoundedCornerShape(2.dp)
