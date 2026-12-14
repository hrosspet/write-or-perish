package org.loore.app.feature.gates

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreLogo
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.write.WriteNewEntrySheet
import org.loore.app.state.SessionModels
import org.loore.core.feature.PrefillConsentModel
import org.loore.core.feature.PrefillText
import org.loore.core.feature.StartingPointModel
import org.loore.core.model.PrefillConsent
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState

/** The cards' frame (`looreCard`): card background, border, radius 14. */
@Composable
private fun Card(tag: String, content: @Composable () -> Unit) {
    val c = Loore.colors
    val shape = RoundedCornerShape(14.dp)
    Column(
        Modifier.fillMaxWidth().background(c.bgCard, shape).border(1.dp, c.border, shape).padding(horizontal = 28.dp, vertical = 30.dp).testTag(tag),
    ) { content() }
}

@Composable
private fun Eyebrow(text: String) =
    Text(text.uppercase(), style = LooreType.eyebrow, color = Loore.colors.accent, modifier = Modifier.padding(bottom = 16.dp))

/**
 * "Your public tweets are in the Community Archive" (port of the iPhone's
 * `PrefillConsentCard`, web `PrefillConsentCard`, A.202): asked only when
 * Loore knows what it has for the person's X account (the server's
 * `prefill_offer`), never when it found nothing. Two equal-weight buttons,
 * nothing preselected. On the waiting, not-let-in and welcome screens it is
 * one card the person can leave; in the flow before the first question
 * ([inFlow]) it is that step, with no label, and [onDone] follows the wait.
 * After a Yes, while the server brings the material in, the card follows it
 * (#698), also after a relaunch.
 */
@Composable
fun PrefillConsentCard(app: AppState, eyebrow: String = "While you wait", inFlow: Boolean = false, onDone: (() -> Unit)? = null) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    val user by app.user.collectAsState()
    val model = org.loore.app.state.rememberKept("prefillConsent") { PrefillConsentModel(app) }
    val s by model.state.collectAsState()
    val u = user ?: return
    val point = u.startingPoint
    if (point != null && point.isUnderWay) {
        StartingPointCard(app, point.status, point.kind, noted = null, asked = true, onDone = onDone)
        return
    }
    val answered = s.answered
    if (answered != null) {
        val noted = PrefillConsentModel.noted(u, answered) ?: return
        Card("prefillConsent") {
            if (!inFlow) Eyebrow(eyebrow)
            Text(noted, style = LooreType.sans(15f).copy(lineHeight = 24.sp), color = c.textSecondary)
        }
        return
    }
    if (u.prefillOffer?.asks != true) return
    Card("prefillConsent") {
        if (!inFlow) Eyebrow(eyebrow)
        Text(
            PrefillText.HEADING, style = LooreType.serif(22f), color = c.textPrimary,
            modifier = Modifier.padding(bottom = 12.dp).semantics { heading() }.testTag("prefill.heading"),
        )
        Text(
            PrefillText.body(u.prefillOffer), style = LooreType.sans(14.4f).copy(lineHeight = 23.sp), color = c.textSecondary,
            modifier = Modifier.padding(bottom = 20.dp).testTag("prefill.body"),
        )
        Row(horizontalArrangement = Arrangement.spacedBy(11.dp)) {
            LooreButton(if (s.busy == PrefillConsent.YES) "Saving…" else PrefillText.YES, {
                scope.launch { model.answer(PrefillConsent.YES) }
            }, kind = ButtonKind.PRIMARY, enabled = s.busy == null, modifier = Modifier.weight(1f).testTag("prefillConsent.yes"))
            LooreButton(if (s.busy == PrefillConsent.NO) "Saving…" else PrefillText.NOT_NOW, {
                scope.launch { model.answer(PrefillConsent.NO) }
            }, kind = ButtonKind.OUTLINE, enabled = s.busy == null, modifier = Modifier.weight(1f).testTag("prefillConsent.no"))
        }
        s.error?.let { Text(it, style = LooreType.sans(13.6f), color = c.error, modifier = Modifier.padding(top = 10.dp)) }
        Text(PrefillText.LATER, style = LooreType.sans(12.5f), color = c.textMuted, modifier = Modifier.padding(top = 14.dp))
    }
}

/**
 * "Preparing your starting point…" (port of the iPhone's `StartingPointCard`,
 * web `StartingPointProgress`, #698, A.202). While it looks the card shows
 * "Preparing…" when the Yes answered the question ([asked]), else [noted] or
 * nothing; while it loads, it says so; when a bundle is ready the app reloads
 * who the person is and opens their profile. With [onDone] (the flow before
 * the first question) the wait ends at ready, failure, nothing, or the
 * server's limit, and the caller goes on.
 */
@Composable
private fun StartingPointCard(app: AppState, initial: String, kind: String?, noted: String?, asked: Boolean, onDone: (() -> Unit)?) {
    val c = Loore.colors
    val model = remember(app) { StartingPointModel(app, initial, kind, endsWait = onDone != null) }
    val s by model.state.collectAsState()
    // Checks only while the app is in front (review 3, finding 5); again at once on return.
    val lifecycle = androidx.lifecycle.compose.LocalLifecycleOwner.current.lifecycle
    LaunchedEffect(model, lifecycle) {
        lifecycle.repeatOnLifecycle(androidx.lifecycle.Lifecycle.State.STARTED) { model.run() }
    }
    LaunchedEffect(s.waitEnded) { if (s.waitEnded) onDone?.invoke() }
    val status = s.status
    val refused = if (status == "none") PrefillText.refused(s.refused) else null
    when {
        refused != null -> Card("startingPoint") { Text(refused, style = LooreType.sans(15f).copy(lineHeight = 24.sp), color = c.textSecondary) }
        (status == "checking" && !asked) || status == "none" -> if (noted != null) {
            Card("startingPoint") { Text(noted, style = LooreType.sans(15f).copy(lineHeight = 24.sp), color = c.textSecondary) }
        }
        else -> Card("startingPoint") {
            Column(Modifier.semantics(mergeDescendants = true) {}) {
                Text(StartingPointModel.title(status), style = LooreType.serif(22f), color = c.textPrimary, modifier = Modifier.padding(bottom = 12.dp))
                Text(
                    StartingPointModel.text(status, s.kind, s.profileLater, inFlow = onDone != null),
                    style = LooreType.sans(14.4f).copy(lineHeight = 23.sp), color = c.textSecondary,
                )
            }
        }
    }
}

/**
 * First visit after approval (port of `WelcomeView`, the web's `/welcome`):
 * the first entry, the prefill consent card, import, practical tips and the
 * closing lines.
 */
@Composable
fun WelcomeScreen(app: AppState, models: SessionModels) {
    val c = Loore.colors
    var writing by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    val user by app.user.collectAsState()
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).verticalScroll(rememberScrollState()).testTag("welcome"),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(
            Modifier.widthIn(max = 560.dp).fillMaxWidth().padding(horizontal = LooreSpacing.gutter, vertical = 48.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(28.dp),
        ) {
            LooreLogo(size = 32.dp, modifier = Modifier.alpha(0.5f))
            Text(
                buildAnnotatedString {
                    append("Welcome to ")
                    withStyle(SpanStyle(color = c.accent, fontStyle = FontStyle.Italic)) { append("Loore") }
                    append(".")
                },
                style = LooreType.serif(32f), color = c.textPrimary, textAlign = TextAlign.Center, modifier = Modifier.semantics { heading() },
            )
            // With the Beta's wording (the user's `beta_wording`, #896) it says Beta instead of alpha.
            Text(
                org.loore.core.feature.WelcomeText.intro(user?.betaWording == true),
                style = LooreType.sans(16f).copy(lineHeight = 26.sp), color = c.textSecondary, textAlign = TextAlign.Center,
            )
            Card("welcome.firstEntry") {
                Eyebrow("Your first entry")
                // Without an invitation: the question Loore asks first, the server's words (PR 883).
                Text(org.loore.core.feature.WelcomeText.firstEntryPrompt(user?.freePeriod), style = LooreType.serif(21f), color = c.textPrimary,
                    modifier = Modifier.padding(bottom = 18.dp))
                LooreButton("Start writing", { writing = true }, kind = ButtonKind.FILLED)
                Text("You can type or record a voice note — whatever feels natural.", style = LooreType.sans(12.8f), color = c.textMuted,
                    modifier = Modifier.padding(top = 12.dp))
            }
            PrefillConsentCard(app, eyebrow = "Already on X?")
            Card("welcome.import") {
                Eyebrow("Already have a journal?")
                Text(
                    "Import your Obsidian journals, markdown files, or exported tweets. Your lore doesn't start from zero.",
                    style = LooreType.serif(21f), color = c.textPrimary, modifier = Modifier.padding(bottom = 18.dp),
                )
                LooreButton("Import data", { app.open(AppRoute.ImportData()) }, kind = ButtonKind.FILLED)
            }
            LooreButton("See practical tips & workflows →", { app.open(AppRoute.WebPage("/how-to")) }, kind = ButtonKind.LINK)
            Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(14.dp)) {
                Text("There's no wrong way to do this.", style = LooreType.serif(22f, FontWeight.Light, italic = true), color = c.textPrimary, textAlign = TextAlign.Center)
                Text(
                    "Write about today. Talk about a dream. Process something that's been sitting in you. Loore will meet you wherever you are.",
                    style = LooreType.sans(15f).copy(lineHeight = 24.sp), color = c.textSecondary, textAlign = TextAlign.Center,
                )
                Text(
                    "If something's broken or feels wrong, tell us.\nThis is ours to shape together.",
                    style = LooreType.sans(14f).copy(lineHeight = 22.sp), color = c.textMuted, textAlign = TextAlign.Center,
                )
            }
        }
    }
    if (writing) WriteNewEntrySheet(app, models, onClose = { writing = false })
}
