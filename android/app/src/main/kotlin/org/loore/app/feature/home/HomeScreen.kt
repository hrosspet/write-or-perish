package org.loore.app.feature.home

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ChoiceButton
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreDialog
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.core.feature.EmptyAccountNotice
import org.loore.core.feature.FirstQuestionModel
import org.loore.core.feature.HomePurpose
import org.loore.core.feature.PrefillText
import org.loore.core.feature.PreparedAccountNotice
import org.loore.core.model.CurrentUser
import org.loore.core.model.PreparedNotice
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState
import org.loore.core.text.LooreDateFormat

/**
 * Home (port of `HomeView.swift`, the web's `HomePage`): the greeting, "What's
 * on your mind?", and the cards. With Glean: Reflect and Glean, each with a
 * Voice / Text switch remembered per card, then Share; without: Voice, Text,
 * Share.
 *
 * A person who signed up without an invitation and has written nothing yet:
 * the heading is their first question's first sentence, and Voice and Text, or
 * the Reflect card, open the thread that holds it ([FirstQuestionModel]).
 */
@Composable
fun HomeScreen(app: AppState) {
    val c = Loore.colors
    val caps = app.capabilities
    val greeting = remember { LooreDateFormat.greeting() }
    val user by app.user.collectAsState()
    val question = remember { FirstQuestionModel(app) }
    val asked by question.state.collectAsState()
    val session = org.loore.app.state.rememberSessionScope()
    val reflect: (Boolean, AppRoute) -> Unit = { byVoice, route -> session.launch { question.reflect(byVoice, route) } }
    Box(Modifier.fillMaxSize().background(c.bgDeep), contentAlignment = Alignment.TopCenter) {
        Column(
            Modifier.widthIn(max = 900.dp).fillMaxWidth().verticalScroll(rememberScrollState())
                .padding(start = LooreSpacing.gutter, end = LooreSpacing.gutter, top = 48.dp, bottom = 40.dp)
                .testTag("home"),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            // An account Loore prepared ahead of its owner, whose owner got no
            // letter: Loore started it from their tweets, once (Peter,
            // 2026-12-15). Never together with the empty-account dialog
            // (below): this one needs entries, that one none.
            PreparedAccountNoticeCard(app)
            FirstQuestionModel.afterWait(user)?.let { line ->
                Text(
                    line, style = LooreType.meta, color = c.textMuted, textAlign = TextAlign.Center,
                    modifier = Modifier.widthIn(max = 520.dp).padding(bottom = 16.dp).testTag("home.afterWait"),
                )
            }
            Text(greeting, style = LooreType.serif(20f), color = c.textMuted)
            Text(
                user?.homeQuestion ?: CurrentUser.EVERYDAY_QUESTION, style = LooreType.hero, color = c.textPrimary, textAlign = TextAlign.Center,
                modifier = Modifier.padding(bottom = if (caps.gleanEnabled) 12.dp else 24.dp).semantics { heading() }
                    .testTag("home.question"),
            )
            if (caps.gleanEnabled) {
                PurposeCard(app, HomePurpose.REFLECT) { mode -> reflect(mode == HomePurpose.Mode.VOICE, HomePurpose.REFLECT.route(mode)) }
                PurposeCard(app, HomePurpose.GLEAN) { mode -> app.open(HomePurpose.GLEAN.route(mode)) }
            } else {
                WorkflowCard("Voice", "Speak what's present.", "home.voice") { reflect(true, AppRoute.Voice()) }
                WorkflowCard("Text", "Type what's on your mind.", "home.text") { reflect(false, AppRoute.TextMode()) }
            }
            if (caps.shareEnabled) WorkflowCard("Share", "Give something outward.", "home.share") { app.open(AppRoute.Share) }
            asked.error?.let {
                Text(
                    it, style = LooreType.meta, color = c.error, textAlign = TextAlign.Center,
                    modifier = Modifier.padding(top = 8.dp).testTag("home.questionError"),
                )
            }
        }
        // A new account with no entries at all, once (A.202): a dialog over
        // Home, after any other modal of the app.
        EmptyAccountNoticeDialog(app)
    }
}

/**
 * "Your Loore is new and empty." (port of the iPhone's `EmptyAccountNotice`,
 * web `EmptyAccountNotice`, A.202): shown to an account the server says has no
 * entries at all, once (the server is told, and this phone keeps the mark).
 * A dialog since 17 December 2026 (Peter: "the card's text is good, but it
 * should be a modal, instead"), the app's dialog card ([LooreDialog], as the
 * free period's dialog): the card's first sentence as its title, the rest as
 * its text, "Import" (More → Import data) and "Not now"; Back and a tap
 * outside are "Not now". It waits while another modal of the app is on screen
 * ([EmptyAccountNotice.waits]). Nothing about prices or buying.
 */
@Composable
private fun EmptyAccountNoticeDialog(app: AppState) {
    val c = Loore.colors
    // Decided when Home first shows (after the start, at the next visit): the server stops saying so once it is shown.
    var open by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf<Boolean?>(null) }
    androidx.compose.runtime.LaunchedEffect(Unit) {
        if (open == null) {
            open = EmptyAccountNotice.decide(app)
        }
    }
    val phase by app.phase.collectAsState()
    val user by app.user.collectAsState()
    val updates by app.pendingUpdates.collectAsState()
    val web by app.router.presentedWeb.collectAsState()
    val shown = open == true && !EmptyAccountNotice.waits(phase, user, updates, web)
    // Marked and told only once the dialog is on screen, not while the Terms wait.
    androidx.compose.runtime.LaunchedEffect(shown) { if (shown) EmptyAccountNotice.present(app) }
    if (!shown) return
    LooreDialog(PrefillText.EMPTY_NOTICE_TITLE, onDismiss = { open = false }, tag = "home.emptyNotice") {
        Text(
            PrefillText.EMPTY_NOTICE_BODY, style = LooreType.sans(14.4f), color = c.textSecondary,
            modifier = Modifier.testTag("home.emptyNotice.text"),
        )
        Column(Modifier.padding(top = 4.dp).testTag("home.emptyNotice.import")) {
            ChoiceButton(PrefillText.EMPTY_NOTICE_LINK, accent = true) {
                open = false
                app.open(AppRoute.ImportData())
            }
        }
        Column(Modifier.testTag("home.emptyNotice.notNow")) {
            ChoiceButton(PrefillText.EMPTY_NOTICE_NOT_NOW) { open = false }
        }
    }
}

/**
 * "Loore started your account from your public tweets…" (port of the
 * iPhone's `PreparedAccountNotice`, web `PreparedAccountNotice`; Peter, 15
 * December 2026): shown to an account Loore prepared ahead of its owner,
 * whose owner got no letter, once (the server is told, and this phone keeps
 * the mark), with "Account" (where "Delete all my content" is) and "Got it".
 */
@Composable
private fun PreparedAccountNoticeCard(app: AppState) {
    val c = Loore.colors
    // Decided when Home first shows: the server stops saying so once it is shown.
    var decided by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    var profile by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf<Boolean?>(null) }
    var intentions by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    androidx.compose.runtime.LaunchedEffect(Unit) {
        if (!decided) {
            decided = true
            val shown = PreparedAccountNotice.decide(app)
            if (shown != null) {
                profile = shown.profile
                intentions = shown.intentions
                PreparedAccountNotice.tellServer(app)
            }
        }
    }
    val drafted = profile ?: return
    val shape = RoundedCornerShape(LooreRadius.card)
    Column(
        Modifier.widthIn(max = 560.dp).fillMaxWidth().background(c.bgCard, shape).border(1.dp, c.border, shape)
            .padding(16.dp).testTag("home.preparedNotice"),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text(
            PrefillText.preparedNotice(PreparedNotice(drafted, intentions)), style = LooreType.body, color = c.textSecondary,
            modifier = Modifier.testTag("home.preparedNotice.text"),
        )
        Row(horizontalArrangement = Arrangement.spacedBy(24.dp)) {
            Text(
                PrefillText.PREPARED_LINK, style = LooreType.sans(14.4f), color = c.accent,
                modifier = Modifier.clickable(role = Role.Button) { app.open(AppRoute.Account()) }
                    .padding(vertical = 6.dp).testTag("home.preparedNotice.account"),
            )
            Text(
                PrefillText.PREPARED_DISMISS, style = LooreType.sans(14.4f), color = c.textMuted,
                modifier = Modifier.clickable(role = Role.Button) { profile = null }
                    .padding(vertical = 6.dp).testTag("home.preparedNotice.dismiss"),
            )
        }
    }
}

@Composable
private fun cardModifier(tag: String, label: String, onClick: () -> Unit): Modifier {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.card)
    return Modifier.fillMaxWidth()
        .background(c.bgCard, shape)
        .border(1.dp, c.border, shape)
        .clickable(role = Role.Button, onClick = onClick)
        .semantics { contentDescription = label }
        .padding(horizontal = 24.dp, vertical = 28.dp)
        .testTag(tag)
}

@Composable
private fun WorkflowCard(title: String, description: String, tag: String, onClick: () -> Unit) {
    val c = Loore.colors
    Column(cardModifier(tag, title, onClick), horizontalAlignment = Alignment.CenterHorizontally) {
        Text(title, style = LooreType.cardTitle, color = c.textPrimary)
        Spacer(Modifier.height(6.dp))
        Text(description, style = LooreType.sans(14.4f), color = c.textMuted, textAlign = TextAlign.Center)
    }
}

/** A card by purpose: a tap opens the mode its switch remembers. */
@Composable
private fun PurposeCard(app: AppState, purpose: HomePurpose, onOpen: (HomePurpose.Mode) -> Unit) {
    val c = Loore.colors
    var mode by remember { mutableStateOf(purpose.mode(app.prefs)) }
    val tag = "home.${purpose.name.lowercase()}"
    Column(cardModifier(tag, purpose.openLabel(mode)) { onOpen(mode) }, horizontalAlignment = Alignment.CenterHorizontally) {
        Text(purpose.title, style = LooreType.cardTitle, color = c.textPrimary)
        Spacer(Modifier.height(6.dp))
        Text(purpose.description, style = LooreType.sans(14.4f), color = c.textMuted, textAlign = TextAlign.Center)
        // The Glean card's sources, only with two or more: a tap chooses the source
        // (remembered for the account); the card still opens Voice or Text.
        if (purpose == HomePurpose.GLEAN) {
            val user by app.user.collectAsState()
            val caps = user?.let { org.loore.core.model.UserCapabilities.of(it) }
            if (caps != null && caps.choosesGleanSource) {
                androidx.compose.foundation.layout.FlowRow(
                    Modifier.padding(top = 10.dp).testTag("$tag.sources"),
                    horizontalArrangement = Arrangement.spacedBy(2.dp, Alignment.CenterHorizontally),
                ) {
                    caps.gleanSources.forEach { source ->
                        val chosen = source.key == caps.gleanSource
                        Text(
                            source.name,
                            style = LooreType.sans(13.6f, FontWeight.Normal),
                            color = if (chosen) c.accent else c.textMuted,
                            maxLines = 1,
                            modifier = Modifier
                                .clickable(role = Role.Tab) { if (!chosen) app.setGleanSource(source.key) }
                                .semantics { selected = chosen }
                                .padding(horizontal = 10.dp, vertical = 8.dp),
                        )
                    }
                }
            }
        }
        Spacer(Modifier.height(16.dp))
        Row(
            Modifier.border(1.dp, c.border, RoundedCornerShape(LooreRadius.control)).padding(4.dp).testTag("$tag.mode"),
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            HomePurpose.Mode.entries.forEach { option ->
                val on = option == mode
                Text(
                    option.title,
                    style = LooreType.sans(13.6f, FontWeight.Normal),
                    color = if (on) c.bgDeep else c.textSecondary,
                    modifier = Modifier
                        .background(if (on) c.accent else c.bgCard, RoundedCornerShape(LooreRadius.control))
                        .clickable(role = Role.Tab) {
                            mode = option
                            purpose.setMode(app.prefs, option)
                        }
                        .semantics { selected = on }
                        .padding(horizontal = 16.dp, vertical = 6.dp),
                )
            }
        }
    }
}
