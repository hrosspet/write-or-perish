package org.loore.app.feature.gates

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreLogo
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.designsystem.readableWidth
import org.loore.core.state.AppState

/** Shown while cookies are restored and the user loads. */
@Composable
fun LaunchScreen() {
    val c = Loore.colors
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).semantics(mergeDescendants = true) { contentDescription = "Loore is loading" },
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(18.dp, Alignment.CenterVertically),
    ) {
        LooreLogo(size = 40.dp, modifier = Modifier.alpha(0.7f))
        Text("LOORE", style = LooreType.wordmark.copy(letterSpacing = LooreType.tracking(6f, 17.6f)), color = c.textMuted)
    }
}

/** Cookies exist but the backend could not be reached. */
@Composable
fun UnreachableScreen(app: AppState, message: String) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    var retrying by remember { mutableStateOf(false) }
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).safeDrawingPadding().padding(LooreSpacing.xl),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(20.dp, Alignment.CenterVertically),
    ) {
        LooreLogo(size = 32.dp, modifier = Modifier.alpha(0.6f))
        Text(message, style = LooreType.bodyLarge, color = c.textSecondary, textAlign = TextAlign.Center)
        LooreButton(
            if (retrying) "Trying..." else "Try again",
            kind = ButtonKind.PRIMARY,
            enabled = !retrying,
            onClick = {
                scope.launch {
                    retrying = true
                    app.loadUser()
                    retrying = false
                }
            },
        )
        // #763: asks first when unsent recorded audio would go (every account's when no user is loaded).
        val signOut = org.loore.app.feature.account.rememberSignOutRequest(app)
        LooreButton("Sign out", kind = ButtonKind.QUIET, onClick = { signOut.request() })
        org.loore.app.feature.account.SignOutDialog(signOut)
    }
}

/**
 * A plain gate page: a title, its text and the way out. The full pages
 * (Terms with its text, Waitlist with the email form and the prefill consent,
 * No subscription and Not active with export and account deletion) are in
 * the screens that replace these.
 */
@Composable
fun PlainGate(
    title: String,
    body: String,
    actionTitle: String,
    onAction: () -> Unit,
    secondaryTitle: String? = null,
    onSecondary: (() -> Unit)? = null,
) {
    val c = Loore.colors
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).safeDrawingPadding().verticalScroll(rememberScrollState()),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(
            Modifier.readableWidth(560.dp).padding(horizontal = LooreSpacing.gutter, vertical = 48.dp),
            verticalArrangement = Arrangement.spacedBy(20.dp),
        ) {
            LooreLogo(size = 32.dp)
            Text(title, style = LooreType.serif(28.8f), color = c.textPrimary)
            Text(body, style = LooreType.bodyLarge, color = c.textSecondary)
            Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                LooreButton(actionTitle, onClick = onAction, kind = ButtonKind.PRIMARY)
                if (secondaryTitle != null && onSecondary != null) {
                    LooreButton(secondaryTitle, onClick = onSecondary, kind = ButtonKind.QUIET)
                }
            }
        }
    }
}
