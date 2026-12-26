package org.loore.app.feature.errand

import android.provider.Settings
import androidx.compose.animation.core.FastOutLinearInEasing
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.loore.app.designsystem.DialogBodyText
import org.loore.app.designsystem.DialogButtons
import org.loore.app.designsystem.ErrorLine
import org.loore.app.designsystem.HairlineDivider
import org.loore.app.designsystem.LoadingLine
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreFonts
import org.loore.app.designsystem.LooreTextField
import org.loore.app.designsystem.LooreType
import org.loore.app.designsystem.readableWidth
import org.loore.app.markdown.MarkdownStyle
import org.loore.app.markdown.MarkdownView
import org.loore.core.feature.ErrandModel
import org.loore.core.feature.Errands
import org.loore.core.model.Errand
import org.loore.core.model.ErrandState
import org.loore.core.model.ErrandStep
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState

/**
 * One errand (web `ErrandPage.js`, A.240; docs/ERRANDS.md): Loore's
 * questions, the note, the way, and how it ended. The sheet is what goes
 * out, word for word; everything beside it stays here. Only "Send it" sends.
 */
@Composable
fun ErrandScreen(model: ErrandModel, app: AppState, onLink: (String) -> Unit) {
    val c = Loore.colors
    val s by model.state.collectAsState()
    val errand = s.errand
    val context = LocalContext.current
    LaunchedEffect(model) {
        // Without animations nothing waits for the sheet to leave.
        val still = Settings.Global.getFloat(context.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f
        model.leaveMs = if (still) 0 else ErrandModel.LEAVE_MS
    }
    WhileSeen(model, model::appeared, model::left)
    Box(Modifier.fillMaxSize().background(c.bgDeep).imePadding().testTag("errand"), contentAlignment = Alignment.TopCenter) {
        // Each state is a page of its own: it begins at its top.
        key(errand?.state, s.gone) {
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()), horizontalAlignment = Alignment.CenterHorizontally) {
                Column(Modifier.readableWidth(700.dp).padding(start = 20.dp, end = 20.dp, top = 8.dp, bottom = 56.dp)) {
                    when {
                        s.gone -> Gone(app)
                        errand == null -> {
                            val problem = s.loadProblem
                            if (problem == null) LoadingLine() else ErrorLine(problem, retry = model::readAgain)
                        }
                        else -> {
                            when (errand.state) {
                                ErrandState.WRITING -> Writing(model, s)
                                ErrandState.QUESTIONS -> Questions(model, s, errand)
                                ErrandState.NOTE -> Note(model, s, errand)
                                ErrandState.AWAY -> Away(model, s, errand, onLink)
                                ErrandState.BACK, ErrandState.STOPPED, ErrandState.FAILED -> Ended(model, s, errand, app, onLink)
                                ErrandState.UNKNOWN -> ErrandLink("Back to the session", "errand.session", onClick = model::toSession)
                            }
                        }
                    }
                }
            }
        }
    }
    if (s.asks && errand != null) DeleteQuestion(errand, model)
}

@Composable
private fun Title(text: String) {
    Text(
        text, style = LooreType.pageTitle, color = Loore.colors.textPrimary,
        modifier = Modifier.padding(bottom = 14.dp).semantics { heading() }.testTag("errand.title"),
    )
}

@Composable
private fun Lead(text: String, modifier: Modifier = Modifier) {
    Text(text, style = ErrandType.lead, color = Loore.colors.textPrimary, modifier = modifier.padding(bottom = 14.dp))
}

@Composable
private fun Paragraph(text: String, modifier: Modifier = Modifier) {
    Text(text, style = ErrandType.text, color = Loore.colors.textSecondary, modifier = modifier.padding(bottom = 14.dp))
}

/** What Loore is doing, with the small dot after it; read out when it changes. */
@Composable
private fun Doing(text: String, style: TextStyle, color: androidx.compose.ui.graphics.Color) {
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.testTag("errand.now")) {
        Text(text, style = style, color = color, modifier = Modifier.weight(1f, fill = false).semantics { liveRegion = LiveRegionMode.Polite })
        ErrandPulse(Modifier.padding(start = 10.dp))
    }
}

@Composable
private fun ColumnScope.Gone(app: AppState) {
    Title("This errand is not there")
    Lead("It was deleted, or the entry it belonged to was.")
    ErrandLink("Home", "errand.home") { app.open(AppRoute.Home) }
}

@Composable
private fun ColumnScope.Writing(model: ErrandModel, s: ErrandModel.State) {
    Title("The note")
    Doing("Loore is writing it.", ErrandType.lead, Loore.colors.textPrimary)
    Paragraph("It reads your session for this, as for any answer. Nothing goes out: you read the note first.", Modifier.padding(top = 14.dp))
    ErrandProblem(s.problem)
    ErrandLink("Don't write it", "errand.dontWrite", enabled = !s.busy, onClick = model::stop)
}

@Composable
private fun ColumnScope.Questions(model: ErrandModel, s: ErrandModel.State, errand: Errand) {
    val c = Loore.colors
    Title(Errands.questionsTitle(errand.questions.size))
    Lead(Errands.questionsLead(errand.questions.size))
    errand.questions.forEachIndexed { i, question ->
        Text(question, style = ErrandType.text, color = c.textPrimary, modifier = Modifier.padding(top = 14.dp, bottom = 8.dp))
        LooreTextField(
            s.answers.getOrElse(i) { "" }, { model.answer(i, it.take(Errands.MAX_ANSWER)) }, placeholder = "", singleLine = false, maxLines = 6,
            enabled = !s.busy, keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
            modifier = Modifier.fieldLabel(question, s.answers.getOrElse(i) { "" }).testTag("errand.answer.$i"),
        )
    }
    ErrandRow(Modifier.padding(top = 24.dp)) {
        ErrandButton("Write the note", "errand.sendAnswers", enabled = !s.busy, onClick = model::sendAnswers)
    }
    ErrandProblem(s.problem)
    ErrandRow(Modifier.padding(top = 24.dp)) {
        ErrandLink("Back to the session", "errand.session", onClick = model::toSession)
        ErrandLink("Don't write it", "errand.dontWrite", enabled = !s.busy, onClick = model::delete)
    }
}

@Composable
private fun ColumnScope.Note(model: ErrandModel, s: ErrandModel.State, errand: Errand) {
    val c = Loore.colors
    val focus = LocalFocusManager.current
    Title("The note")
    if (errand.intention.isNotEmpty()) {
        Text(
            Errands.forIntention(errand.intention), style = ErrandType.heading.copy(lineHeight = 29.sp), color = c.accent,
            modifier = Modifier.padding(bottom = 14.dp),
        )
    }
    Lead("Whoever goes has only this sheet and knows nothing else about you. Change it as you like.")
    SheetEditor(model, s, Modifier.padding(top = 10.dp))
    LeftOut(errand.leftOut)
    val hers = errand.hers.ifEmpty { s.struck }
    if (hers.isNotEmpty()) {
        Hers(hers, struck = errand.hers.isEmpty())
        ErrandLink(if (errand.hers.isEmpty()) "Put it back" else "Strike it", "errand.strike", onClick = model::strike)
    }
    ErrandRow(Modifier.padding(top = 22.dp, bottom = 12.dp)) {
        ErrandButton("Send it", "errand.send", enabled = s.canSend, filled = true) {
            // The sheet can't be written on from here on; its keyboard would come back when the sending fails.
            focus.clearFocus()
            model.send()
        }
    }
    ErrandProblem(s.problem)
    Text(Errands.whereItGoes(errand), style = ErrandType.small.copy(fontSize = 14.7.sp), color = c.textSecondary, modifier = Modifier.testTag("errand.where"))
    ErrandRow(Modifier.padding(top = 32.dp)) {
        ErrandLink("Back to the session", "errand.session", onClick = model::toSession)
        ErrandLink("Delete the note", "errand.delete", enabled = !s.busy) { model.askDelete(true) }
    }
}

/**
 * The sheet with its text: as long as the text, so nothing that goes out is
 * out of sight. Under it, whether the last change is saved: on a phone the
 * foot of the page is far from the line being written.
 */
@Composable
private fun SheetEditor(model: ErrandModel, s: ErrandModel.State, modifier: Modifier) {
    val c = Loore.colors
    var focused by remember { mutableStateOf(false) }
    // The field owns its text (review B3): typing never waits for the model's flow to come back.
    // The model's own changes (a note read again) come in when they are the model's current text.
    var field by remember(model) { mutableStateOf(TextFieldValue(s.text, TextRange(s.text.length))) }
    LaunchedEffect(s.text) {
        if (s.text != field.text && s.text == model.state.value.text) field = TextFieldValue(s.text, TextRange(s.text.length))
    }
    val leaving by animateFloatAsState(if (s.leaving) 1f else 0f, tween(ErrandModel.LEAVE_MS.toInt(), easing = FastOutLinearInEasing), label = "leave")
    ErrandSheet(
        modifier
            .graphicsLayer {
                translationY = -90.dp.toPx() * leaving
                alpha = 1f - leaving
            }
            .then(if (focused) Modifier.border(2.dp, c.accent, SHEET_SHAPE) else Modifier),
    ) {
        BasicTextField(
            value = field,
            onValueChange = { next ->
                if (next.text != field.text) model.change(next.text)
                field = next
            },
            // What was pressed is what goes: nothing is written on it while it is sent.
            readOnly = s.sending,
            textStyle = sheetText(),
            cursorBrush = SolidColor(c.ink),
            keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
            modifier = Modifier.fillMaxWidth().heightIn(min = 160.dp).onFocusChanged { focused = it.isFocused }
                .fieldLabel("The note", field.text).testTag("errand.sheet"),
        )
    }
    // The line keeps its place, so nothing below the sheet moves when it is saved.
    Text(
        s.saved.text, style = ErrandType.small, color = c.textMuted,
        modifier = Modifier.padding(top = 8.dp).semantics { liveRegion = LiveRegionMode.Polite }.testTag("errand.saved"),
    )
}

@Composable
private fun sheetText() = TextStyle(
    fontFamily = LooreFonts.reading, fontWeight = FontWeight.Normal, fontSize = 17.9.sp, lineHeight = 28.5.sp, color = Loore.colors.ink,
)

@Composable
private fun LeftOut(items: List<String>) {
    if (items.isEmpty()) return
    val c = Loore.colors
    Column(Modifier.padding(top = 18.dp).testTag("errand.leftOut")) {
        Text(
            "What Loore left out", style = ErrandType.heading, color = c.textPrimary,
            modifier = Modifier.padding(bottom = 8.dp).semantics { heading() },
        )
        items.forEachIndexed { i, item ->
            if (i > 0) HairlineDivider()
            Text(item, style = LooreType.sans(15.2f).copy(lineHeight = 23.sp), color = c.textSecondary, modifier = Modifier.padding(vertical = 7.dp))
        }
        Text(
            "No other user sees this list. If the errand should know something from it, write it into the note.",
            style = ErrandType.small, color = c.textMuted, modifier = Modifier.padding(top = 10.dp),
        )
    }
}

/** What stays with the person: outside the sheet, and theirs to strike. */
@Composable
private fun Hers(words: String, struck: Boolean) {
    val c = Loore.colors
    Text(
        androidx.compose.ui.text.buildAnnotatedString {
            append("What stays yours: ")
            pushStyle(androidx.compose.ui.text.SpanStyle(
                color = if (struck) c.textSecondary else c.textPrimary,
                textDecoration = if (struck) TextDecoration.LineThrough else null,
            ))
            append(words)
            pop()
        },
        style = ErrandType.text, color = c.textSecondary, modifier = Modifier.padding(top = 20.dp).testTag("errand.hers"),
    )
}

/** What it said it was looking for, with the words or the pages under it; [now] is what it does at this moment. */
@Composable
private fun Trail(steps: List<ErrandStep>, now: String?, onLink: (String) -> Unit) {
    val c = Loore.colors
    val groups = remember(steps) { Errands.together(steps) }
    Column(Modifier.testTag("errand.trail")) {
        groups.forEach { group ->
            Column(Modifier.padding(vertical = 8.dp)) {
                if (group.line.isNotEmpty()) Text(group.line, style = ErrandType.text, color = c.textPrimary)
                group.steps.forEach { step ->
                    if (step.url.isNotEmpty()) {
                        Box(
                            Modifier.fillMaxWidth().heightIn(min = 40.dp).clickable(role = Role.Button) { onLink(step.url) },
                            contentAlignment = Alignment.CenterStart,
                        ) {
                            Text(step.host, style = ErrandType.small.copy(textDecoration = TextDecoration.Underline), color = c.textMuted)
                        }
                    } else {
                        Text(
                            Errands.searchedFor(step.words), style = ErrandType.small, color = c.textMuted,
                            modifier = Modifier.padding(vertical = 4.dp),
                        )
                    }
                }
            }
        }
        if (now != null) Box(Modifier.padding(vertical = 8.dp)) { Doing(now, ErrandType.text, c.textSecondary) }
    }
}

/** The note that went out, word for word. */
@Composable
private fun Sent(errand: Errand, open: Boolean) {
    if (errand.sent.isEmpty()) return
    Column(Modifier.padding(top = 28.dp)) {
        ErrandFold("The note that went out", "errand.sent", initiallyOpen = open) {
            ErrandSheet(Modifier.padding(top = 8.dp)) {
                SelectionContainer { Text(errand.sent, style = sheetText()) }
            }
            if (errand.hers.isNotEmpty()) Hers(errand.hers, struck = false)
        }
    }
}

@Composable
private fun ColumnScope.Away(model: ErrandModel, s: ErrandModel.State, errand: Errand, onLink: (String) -> Unit) {
    Title("On its way")
    Lead("It takes some minutes, up to half an hour. You can close this page. What comes back will stand in your session.")
    // Above the trail, which grows: here it stays where it is. Once there is
    // nothing left to stop, its room stays, so that the trail doesn't jump.
    val stops = Errands.canStop(errand)
    ErrandRow(Modifier.padding(top = 14.dp, bottom = 10.dp).then(if (stops) Modifier else Modifier.alpha(0f).clearAndSetSemantics {})) {
        ErrandButton("Stop", "errand.stop", enabled = stops && !s.busy, onClick = model::stop)
    }
    ErrandProblem(s.problem)
    Trail(Errands.trailNow(errand), Errands.now(errand), onLink)
    Sent(errand, open = false)
}

@Composable
private fun ColumnScope.Ended(model: ErrandModel, s: ErrandModel.State, errand: Errand, app: AppState, onLink: (String) -> Unit) {
    val c = Loore.colors
    val back = errand.state == ErrandState.BACK
    val result = errand.result
    Title(Errands.endTitle(errand))
    SelectionContainer { Lead(Errands.endText(errand), Modifier.testTag("errand.said")) }
    // The server's sentences about the work itself, before Loore's own words.
    if (back) result?.remarks?.forEach { remark ->
        SelectionContainer { Text(remark, style = ErrandType.text, color = c.textSecondary, modifier = Modifier.padding(bottom = 14.dp).testTag("errand.remark")) }
    }
    if (errand.meaning.isNotEmpty()) {
        ErrandMeaning(Modifier.padding(top = 8.dp, bottom = 18.dp)) { MarkdownView(errand.meaning, MEANING_STYLE, onLink) }
    }
    if (back && result != null) {
        ErrandRow {
            ErrandLink("Read all of it in your session", "errand.session", onClick = model::toSession)
            CopyDraft(result.draft)
        }
    }
    Column(Modifier.padding(top = 10.dp)) {
        if (Errands.neverSent(errand)) {
            ErrandButton("Try again", "errand.retry", enabled = !s.busy, onClick = model::retry)
        } else {
            ErrandJudgement(errand, app, model::judged)
        }
    }
    ErrandProblem(s.problem)
    if (errand.trail.isNotEmpty()) {
        Text(
            "What it looked for", style = ErrandType.heading, color = c.textPrimary,
            modifier = Modifier.padding(top = 36.dp, bottom = 4.dp).semantics { heading() },
        )
        Trail(errand.trail, now = null, onLink)
    }
    Sent(errand, open = !back)
    ErrandRow(Modifier.padding(top = 32.dp)) {
        if (!back) ErrandLink("Back to the session", "errand.session", onClick = model::toSession)
        ErrandLink("Delete this errand", "errand.delete", enabled = !s.busy) { model.askDelete(true) }
    }
}

/** Loore's words on the errand's own page: a paragraph of that page. */
private val MEANING_STYLE = MarkdownStyle(fontSize = 16f, weight = FontWeight.Light, lineHeight = 1.6f)

/** The web asks in the page; here, as everywhere in the app before something is deleted, a dialog does. */
@Composable
private fun DeleteQuestion(errand: Errand, model: ErrandModel) {
    val question = Errands.deleteQuestion(errand)
    LooreDialog(question.substringBefore("? ").removeSuffix("?") + "?", onDismiss = { model.askDelete(false) }, tag = "errand.sure") {
        question.substringAfter("? ", "").takeIf { it.isNotEmpty() }?.let { DialogBodyText(it) }
        DialogButtons {
            ErrandLink("Keep it", "errand.keep") { model.askDelete(false) }
            ErrandButton("Delete", "errand.deleteNow") {
                model.askDelete(false)
                model.delete()
            }
        }
    }
}
