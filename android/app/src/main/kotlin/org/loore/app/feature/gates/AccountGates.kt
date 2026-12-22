package org.loore.app.feature.gates

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.ui.text.withStyle
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreLogo
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.account.DeleteAccountSection
import org.loore.app.feature.more.rememberExport
import org.loore.core.feature.AccountRestoreModel
import org.loore.core.feature.DataExport
import org.loore.core.feature.FreePeriodStartModel
import org.loore.core.feature.WaitlistText
import org.loore.core.model.FreePeriodText
import org.loore.core.nav.WebPresentation
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState
import java.time.Instant

/** The account pages' frame (`AccountMessagePage`): logo, heading, message, actions. */
@Composable
private fun MessagePage(heading: String, message: String, tag: String, actions: @Composable () -> Unit) {
    val c = Loore.colors
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).safeDrawingPadding().verticalScroll(rememberScrollState()).testTag(tag),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(
            Modifier.widthIn(max = 520.dp).fillMaxWidth().padding(horizontal = LooreSpacing.lg, vertical = 56.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(20.dp),
        ) {
            LooreLogo(size = 40.dp, modifier = Modifier.alpha(0.6f))
            Text(heading, style = LooreType.serif(32f), color = c.textPrimary, textAlign = TextAlign.Center, modifier = Modifier.semantics { heading() })
            if (message.isNotEmpty()) {
                Text(message, style = LooreType.sans(16.8f).copy(lineHeight = 27.sp), color = c.textSecondary, textAlign = TextAlign.Center)
            }
            actions()
        }
    }
}

/** A full-width choice (`PageChoiceButton`). */
@Composable
private fun ChoiceButton(title: String, accent: Boolean = false, enabled: Boolean = true, tag: String? = null, onClick: () -> Unit) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.small)
    var m = Modifier.widthIn(max = 360.dp).fillMaxWidth().alpha(if (enabled) 1f else 0.5f)
        .border(1.dp, if (accent) c.accent else c.border, shape)
        .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
    if (tag != null) m = m.testTag(tag)
    Text(title, style = LooreType.sans(15f, FontWeight.Normal), color = if (accent) c.accent else c.textSecondary, textAlign = TextAlign.Center,
        modifier = m.padding(vertical = 13.dp, horizontal = 20.dp))
}

/** The restore question after a sign-in into a deleted account (#269). */
@Composable
fun AccountRestoreScreen(app: AppState) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    val model = remember(app) { AccountRestoreModel(app) }
    val state by model.state.collectAsState()
    LaunchedEffect(model) { model.load() }
    MessagePage(state.heading, state.message, "accountRestore") {
        when (val status = state.status) {
            AccountRestoreModel.Status.Loading -> Unit
            is AccountRestoreModel.Status.Offer -> if (status.offer.restorable) {
                Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    ChoiceButton("Restore my account", accent = true, enabled = !state.busy, tag = "accountRestore.restore") { scope.launch { model.restore() } }
                    ChoiceButton("Keep it deleted", enabled = !state.busy, tag = "accountRestore.keepDeleted") { scope.launch { model.keepDeleted() } }
                    state.error?.let { Text(it, style = LooreType.sans(14.4f), color = c.error, textAlign = TextAlign.Center) }
                }
            } else {
                LooreButton("Back to Loore →", kind = ButtonKind.LINK, onClick = { scope.launch { app.leaveAccountDeletionScreen() } })
            }
            AccountRestoreModel.Status.None ->
                LooreButton("Sign in →", kind = ButtonKind.LINK, onClick = { scope.launch { app.leaveAccountDeletionScreen() } })
            AccountRestoreModel.Status.Declined ->
                LooreButton("Back to Loore →", kind = ButtonKind.LINK, onClick = { scope.launch { app.leaveAccountDeletionScreen() } })
        }
    }
}

/** After the person's own deletion was scheduled. */
@Composable
fun AccountDeletedScreen(app: AppState, deleteOn: Instant?) {
    val scope = rememberCoroutineScope()
    MessagePage("Your account is deleted", AccountRestoreModel.deletedMessage(deleteOn), "accountDeleted") {
        LooreButton("Back to Loore →", kind = ButtonKind.LINK, onClick = { scope.launch { app.leaveAccountDeletionScreen() } })
    }
}

/**
 * Payments on, no subscription yet (`NoSubscriptionView`): no price, no
 * link, no way to buy; "Download your data" and account deletion. After the
 * free days of a letter (#849) it says they have ended, in the web's words,
 * and, for a person with a letter, that the letter and the first reflection
 * stay readable on the web: a sentence with no link, since the web's letter
 * shows Subscribe in this state.
 */
@Composable
fun NoSubscriptionScreen(app: AppState) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    val user by app.user.collectAsState()
    val (heading, line) = org.loore.core.model.NoSubscriptionText.texts(user)
    // After the free days: whether the person has a letter, known as on the start screen.
    val showsLetter = org.loore.core.model.NoSubscriptionText.showsLetter(user)
    val letter = remember(app) { FreePeriodStartModel(app) }
    val letterState by letter.state.collectAsState()
    LaunchedEffect(letter, showsLetter) { if (showsLetter) letter.load() }
    val hasLetter = showsLetter &&
        FreePeriodStartModel.letterUrl(user?.freePeriod?.letterPath ?: letterState.serverLetterPath, app.environment) != null
    MessagePage(heading, line, "noSubscription") {
        // No link: the web's letter shows Subscribe in this state.
        if (hasLetter) {
            Text(
                FreePeriodText.LETTER_STAYS_READABLE,
                style = LooreType.sans(16.8f).copy(lineHeight = 27.sp), color = c.textSecondary, textAlign = TextAlign.Center,
                modifier = Modifier.testTag("noSubscription.letter"),
            )
        }
        // The question about the tweets (#697, A.202): only when Loore knows it has them.
        Column(Modifier.widthIn(max = 420.dp).padding(bottom = 12.dp)) { PrefillConsentCard(app, eyebrow = "Already on X?") }
        val signOut = org.loore.app.feature.account.rememberSignOutRequest(app)
        LooreButton("Sign out", kind = ButtonKind.LINK, onClick = { signOut.request() })
        org.loore.app.feature.account.SignOutDialog(signOut)
        DownloadYourData(app)
        // Every account can delete itself.
        Column(Modifier.widthIn(max = 420.dp).padding(top = 28.dp)) { DeleteAccountSection(app) }
    }
}

/** Payments on: the admin blocked the account (`AccountNotActiveView`, #697). */
@Composable
fun AccountNotActiveScreen(app: AppState) {
    val scope = rememberCoroutineScope()
    MessagePage("This account is not active. Write to info@loore.org.", "", "accountNotActive") {
        val signOut = org.loore.app.feature.account.rememberSignOutRequest(app)
        LooreButton("Sign out", kind = ButtonKind.LINK, onClick = { signOut.request() })
        org.loore.app.feature.account.SignOutDialog(signOut)
        DownloadYourData(app)
        Column(Modifier.widthIn(max = 420.dp).padding(top = 28.dp)) { DeleteAccountSection(app) }
    }
}

/**
 * The waiting page (`WaitlistView`, web `/beta-thank-you`): "You are on the
 * waiting list" and its sentence (web PR 883's words, [WaitlistText]), the
 * prefill consent card (and the starting point after a Yes), what happens
 * meanwhile, the vision, account deletion, About and Logout. The "Get
 * notified" email form is not built yet.
 */
@Composable
fun WaitlistScreen(app: AppState) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    val user by app.user.collectAsState()
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).safeDrawingPadding().verticalScroll(rememberScrollState()).testTag("waitlist"),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(
            Modifier.widthIn(max = 520.dp).fillMaxWidth().padding(horizontal = LooreSpacing.lg, vertical = 56.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            LooreLogo(size = 40.dp, modifier = Modifier.alpha(0.6f).padding(bottom = 32.dp))
            Text(WaitlistText.TITLE, style = LooreType.serif(36f), color = c.textPrimary, textAlign = TextAlign.Center,
                modifier = Modifier.padding(bottom = 24.dp).semantics { heading() }.testTag("waitlist.title"))
            Text(WaitlistText.body(user), style = LooreType.sans(16.8f).copy(lineHeight = 29.sp), color = c.textSecondary,
                textAlign = TextAlign.Center, modifier = Modifier.padding(bottom = 48.dp).testTag("waitlist.body"))
            Column(Modifier.padding(bottom = 40.dp)) { PrefillConsentCard(app) }
            Text(
                "In the meantime — you might notice yourself already paying closer attention to the story you're living. That's the process beginning.",
                style = LooreType.serif(19.2f, italic = true).copy(lineHeight = 27.sp), color = c.textMuted, textAlign = TextAlign.Center,
                modifier = Modifier.widthIn(max = 420.dp).padding(bottom = 40.dp),
            )
            Text("You can learn more about where Loore is headed.", style = LooreType.body, color = c.textSecondary, textAlign = TextAlign.Center)
            LooreButton("Read the vision →", kind = ButtonKind.LINK, onClick = { app.open(AppRoute.WebPage("/vision")) })
            // The server lets a waiting account through to the deletion routes (#464).
            Column(Modifier.widthIn(max = 420.dp).padding(top = 28.dp)) { DeleteAccountSection(app) }
            Column(Modifier.padding(top = 40.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                LooreButton("Why Loore", kind = ButtonKind.QUIET, onClick = { app.open(AppRoute.WebPage("/why-loore")) })
                LooreButton("How To", kind = ButtonKind.QUIET, onClick = { app.open(AppRoute.WebPage("/how-to")) })
                val signOut = org.loore.app.feature.account.rememberSignOutRequest(app)
                LooreButton("Logout", kind = ButtonKind.QUIET, onClick = { signOut.request(org.loore.core.state.SignOutQuestion.LOG_OUT) })
                org.loore.app.feature.account.SignOutDialog(signOut)
            }
        }
    }
}

/** "Download your data" (#438): the export, then the share sheet. */
@Composable
internal fun DownloadYourData(app: AppState) {
    val export = rememberExport(app, failure = DataExport.DOWNLOAD_FAILED_MESSAGE)
    LooreButton(
        if (export.running) "Preparing your data…" else DataExport.DOWNLOAD_LABEL,
        export.start, kind = ButtonKind.LINK, enabled = !export.running,
        modifier = Modifier.testTag("export.download"),
    )
}

/**
 * First letters (#849): the screen that starts the free period (port of the
 * iPhone's `FreePeriodView`). The dialog shows at once; "Not now" or a tap
 * beside it leaves the plain screen: where the first reflection continues
 * (or that it is complete), "Start the N days" (which starts them, without the
 * dialog again), "Open your letter" (in the browser: the letter is on the web),
 * and what every account can always do (sign out, download its data, delete
 * itself). No price.
 */
@Composable
fun FreePeriodStartScreen(app: AppState) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    // Kept for the session: "Not now" and a start in flight survive a rotation (as the iPhone's view state).
    val model = org.loore.app.state.rememberKept("freePeriodStart") { FreePeriodStartModel(app) }
    val session = org.loore.app.state.rememberSessionScope()
    val s by model.state.collectAsState()
    val user by app.user.collectAsState()
    val days = user?.freePeriod?.days ?: 14
    // At first and back from the browser, where the reflection may have reached its limit.
    val lifecycle = androidx.lifecycle.compose.LocalLifecycleOwner.current.lifecycle
    androidx.compose.runtime.DisposableEffect(lifecycle) {
        val observer = androidx.lifecycle.LifecycleEventObserver { _, event ->
            if (event == androidx.lifecycle.Lifecycle.Event.ON_START) scope.launch { model.load() }
        }
        lifecycle.addObserver(observer)
        onDispose { lifecycle.removeObserver(observer) }
    }
    MessagePage(model.title, model.body, "freePeriod") {
        LooreButton(FreePeriodText.startButton(days, s.starting), { session.launch { model.start() } }, kind = ButtonKind.FILLED,
            enabled = !s.starting, modifier = Modifier.testTag("freePeriod.screenStart"))
        Text(FreePeriodText.startNote(days), style = LooreType.sans(12.8f), color = c.textMuted, textAlign = TextAlign.Center,
            modifier = Modifier.testTag("freePeriod.startNote"))
        model.letterUrl?.let { url ->
            LooreButton(FreePeriodText.OPEN_LETTER_LABEL, {
                app.router.presentedWeb.value = WebPresentation(url, WebPresentation.Kind.BROWSER)
            }, kind = ButtonKind.OUTLINE, modifier = Modifier.testTag("freePeriod.openLetter"))
        }
        val error = s.error
        if (error != null && !s.dialogShown) {
            Text(error, style = LooreType.sans(12.8f), color = c.error, modifier = Modifier.testTag("freePeriod.screenError"))
        }
        val signOut = org.loore.app.feature.account.rememberSignOutRequest(app)
        LooreButton("Sign out", kind = ButtonKind.LINK, onClick = { signOut.request() }, modifier = Modifier.testTag("freePeriod.signOut"))
        org.loore.app.feature.account.SignOutDialog(signOut)
        DownloadYourData(app)
        Column(Modifier.widthIn(max = 420.dp).padding(top = 28.dp)) { DeleteAccountSection(app) }
    }
    if (s.dialogShown) {
        FreePeriodDialog(
            days = days, starting = s.starting, error = s.error, note = model.note, uninvited = model.uninvited,
            onStart = { session.launch { model.start() } }, onNotNow = model::notNow,
        )
    }
}

/**
 * The dialog that starts the free period (the iPhone's `FreePeriodDialog`):
 * N free days, a row of N marks from today to the end date, what follows
 * them, Start and Not now. [uninvited]: a person without an invitation, the
 * words without a letter (PR 883).
 */
@Composable
fun FreePeriodDialog(
    days: Int,
    starting: Boolean,
    error: String?,
    note: String,
    onStart: () -> Unit,
    onNotNow: () -> Unit,
    uninvited: Boolean = false,
) {
    val c = Loore.colors
    org.loore.app.designsystem.LooreDialog(FreePeriodText.title(days), onDismiss = onNotNow, tag = "freePeriod.dialog") {
        Text(
            androidx.compose.ui.text.buildAnnotatedString {
                append(FreePeriodText.introLead(uninvited))
                withStyle(androidx.compose.ui.text.SpanStyle(fontWeight = FontWeight.Medium, color = c.textPrimary)) {
                    append(FreePeriodText.introStrong(days))
                }
            },
            style = LooreType.sans(14.4f), color = c.textSecondary,
        )
        Column(
            Modifier.fillMaxWidth().padding(vertical = 4.dp).semantics(mergeDescendants = true) {},
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            androidx.compose.foundation.layout.Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                repeat(maxOf(days, 1)) { index ->
                    androidx.compose.foundation.layout.Box(
                        Modifier.weight(1f).height(6.dp)
                            .background(if (index == 0) c.accent else c.borderHover, RoundedCornerShape(3.dp)),
                    )
                }
            }
            androidx.compose.foundation.layout.Row {
                Text(FreePeriodText.TODAY, style = LooreType.sans(12.8f), color = c.textMuted, modifier = Modifier.weight(1f))
                Text(FreePeriodText.endText(days), style = LooreType.sans(12.8f), color = c.textMuted)
            }
        }
        org.loore.app.designsystem.DialogBodyText(FreePeriodText.AFTERWARDS)
        Column(Modifier.padding(top = 4.dp).testTag("freePeriod.start"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            org.loore.app.designsystem.ChoiceButton(FreePeriodText.startButton(days, starting), accent = true,
                enabled = !starting, onClick = onStart)
        }
        Column(Modifier.testTag("freePeriod.notNow")) {
            org.loore.app.designsystem.ChoiceButton(FreePeriodText.NOT_NOW_LABEL, enabled = !starting, onClick = onNotNow)
        }
        if (error != null) Text(error, style = LooreType.sans(12.8f), color = c.error, modifier = Modifier.testTag("freePeriod.error"))
        Text(note, style = LooreType.sans(12.8f), color = c.textMuted)
    }
}
