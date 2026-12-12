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
 * "Start from what you've already written?" (port of `PrefillConsentCard`):
 * shown to X sign-ins who have not answered, two equal buttons, nothing
 * preselected. After a Yes, while the server prepares the starting point,
 * the card follows it (#698).
 */
@Composable
fun PrefillConsentCard(app: AppState, eyebrow: String = "While you wait") {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    val user by app.user.collectAsState()
    val model = org.loore.app.state.rememberKept("prefillConsent") { PrefillConsentModel(app) }
    val s by model.state.collectAsState()
    val u = user ?: return
    val point = u.startingPoint
    if (point != null && point.isUnderWay) {
        StartingPointCard(app, point.status, PrefillConsentModel.noted(u, PrefillConsent.YES))
        return
    }
    if (!model.shows(u)) return
    Card("prefillConsent") {
        Eyebrow(eyebrow)
        val answered = s.answered
        if (answered != null) {
            Text(PrefillConsentModel.noted(u, answered), style = LooreType.sans(15f).copy(lineHeight = 24.sp), color = c.textSecondary)
            return@Card
        }
        Text("Start from what you've already written?", style = LooreType.serif(22f), color = c.textPrimary, modifier = Modifier.padding(bottom = 12.dp))
        Text(
            buildAnnotatedString {
                val body = PrefillConsentModel.body(u.username)
                val mark = "public tweets"
                val at = body.indexOf(mark)
                append(body.substring(0, at))
                withStyle(SpanStyle(color = c.textPrimary)) { append(mark) }
                append(body.substring(at + mark.length))
            },
            style = LooreType.sans(14.4f).copy(lineHeight = 23.sp), color = c.textSecondary, modifier = Modifier.padding(bottom = 20.dp),
        )
        Row(horizontalArrangement = Arrangement.spacedBy(11.dp)) {
            LooreButton(if (s.busy == PrefillConsent.YES) "Saving…" else "Yes, seed from my tweets", {
                scope.launch { model.answer(PrefillConsent.YES) }
            }, enabled = s.busy == null, modifier = Modifier.weight(1f).testTag("prefillConsent.yes"))
            LooreButton(if (s.busy == PrefillConsent.NO) "Saving…" else "Not now", {
                scope.launch { model.answer(PrefillConsent.NO) }
            }, enabled = s.busy == null, modifier = Modifier.weight(1f).testTag("prefillConsent.no"))
        }
        s.error?.let { Text(it, style = LooreType.sans(13.6f), color = c.error, modifier = Modifier.padding(top = 10.dp)) }
        Text("You can change your mind later in Settings.", style = LooreType.sans(12.8f), color = c.textMuted, modifier = Modifier.padding(top = 14.dp))
    }
}

/** "Preparing your starting point…" (port of `StartingPointCard`, #698). */
@Composable
private fun StartingPointCard(app: AppState, initial: String, noted: String) {
    val c = Loore.colors
    val model = remember(app) { StartingPointModel(app, initial) }
    val status by model.status.collectAsState()
    // Checks only while the app is in front (review 3, finding 5); again at once on return.
    val lifecycle = androidx.lifecycle.compose.LocalLifecycleOwner.current.lifecycle
    LaunchedEffect(model, lifecycle) {
        lifecycle.repeatOnLifecycle(androidx.lifecycle.Lifecycle.State.STARTED) { model.run() }
    }
    if (status == "checking" || status == "none") {
        Card("startingPoint") { Text(noted, style = LooreType.sans(15f).copy(lineHeight = 24.sp), color = c.textSecondary) }
    } else {
        Card("startingPoint") {
            Text(StartingPointModel.title(status), style = LooreType.serif(22f), color = c.textPrimary, modifier = Modifier.padding(bottom = 12.dp))
            Text(StartingPointModel.text(status), style = LooreType.sans(14.4f).copy(lineHeight = 23.sp), color = c.textSecondary)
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
                Text("What brought you to Loore — and what are you hoping to find here?", style = LooreType.serif(21f), color = c.textPrimary,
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
