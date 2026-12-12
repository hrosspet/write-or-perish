package org.loore.app.feature.gates

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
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
 * free days of a letter (#849) it says they have ended, in the web's words.
 */
@Composable
fun NoSubscriptionScreen(app: AppState) {
    val scope = rememberCoroutineScope()
    val user by app.user.collectAsState()
    val (heading, line) = org.loore.core.model.NoSubscriptionText.texts(user)
    MessagePage(heading, line, "noSubscription") {
        // "Start from your tweets?" (#697): with payments on, a new account comes here.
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
 * The waiting page (`WaitlistView`, web `/beta-thank-you`): the waiting
 * text, the prefill consent card (and the starting point after a Yes), what
 * happens meanwhile, the vision, account deletion, About and Logout. The
 * "Get notified" email form is not built yet.
 */
@Composable
fun WaitlistScreen(app: AppState) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).safeDrawingPadding().verticalScroll(rememberScrollState()).testTag("waitlist"),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(
            Modifier.widthIn(max = 520.dp).fillMaxWidth().padding(horizontal = LooreSpacing.lg, vertical = 56.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            LooreLogo(size = 40.dp, modifier = Modifier.alpha(0.6f).padding(bottom = 32.dp))
            Text("You're part of this now.", style = LooreType.serif(36f), color = c.textPrimary, textAlign = TextAlign.Center,
                modifier = Modifier.padding(bottom = 24.dp).semantics { heading() })
            Text(WAITING_TEXT, style = LooreType.sans(16.8f).copy(lineHeight = 29.sp), color = c.textSecondary, textAlign = TextAlign.Center,
                modifier = Modifier.padding(bottom = 48.dp))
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
private fun DownloadYourData(app: AppState) {
    val export = rememberExport(app, failure = DataExport.DOWNLOAD_FAILED_MESSAGE)
    LooreButton(
        if (export.running) "Preparing your data…" else DataExport.DOWNLOAD_LABEL,
        export.start, kind = ButtonKind.LINK, enabled = !export.running,
        modifier = Modifier.testTag("export.download"),
    )
}

/** `BetaRelease.waitingText`. */
const val WAITING_TEXT =
    "Thank you for signing up for the Loore Beta. We're letting people in gradually — to keep things intimate and to give each person the attention they deserve as they begin."
