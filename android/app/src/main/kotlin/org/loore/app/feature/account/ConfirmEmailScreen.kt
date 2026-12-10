package org.loore.app.feature.account

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.designsystem.readableWidth
import org.loore.core.feature.ConfirmEmailModel
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState

/**
 * The `/confirm-email?token=` page (port of `ConfirmEmailView`): posts the
 * token once, then says what happened; another account's link offers to
 * sign out.
 */
@Composable
fun ConfirmEmailScreen(app: AppState, token: String?) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    // Kept for the session: a rotation does not post the token a second time.
    val model = org.loore.app.state.rememberKept("confirmEmail/$token") { s -> ConfirmEmailModel(app, token, s) }
    val status by model.status.collectAsState()
    var signOutQuestion by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(model) { model.startOnce() }
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).verticalScroll(rememberScrollState()).testTag("confirmEmail"),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(
            Modifier.readableWidth(480.dp).padding(horizontal = LooreSpacing.gutter, vertical = 56.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(18.dp),
        ) {
            // The texts follow the status.
            key(status) {
                Text(model.heading, style = LooreType.serif(28f), color = c.textPrimary, textAlign = TextAlign.Center, modifier = Modifier.semantics { heading() })
                Text(model.body, style = LooreType.sans(15.2f).copy(lineHeight = 24.sp), color = c.textSecondary, textAlign = TextAlign.Center)
                when (model.action) {
                    ConfirmEmailModel.Action.NONE -> {}
                    ConfirmEmailModel.Action.BACK -> LooreButton("${model.backLabel} →", {
                        if (model.approved) app.open(AppRoute.Account("email")) else app.router.pop()
                    }, kind = ButtonKind.LINK)
                    ConfirmEmailModel.Action.RETRY -> LooreButton("Try again", model::confirm, kind = ButtonKind.LINK)
                    ConfirmEmailModel.Action.SIGN_OUT -> LooreButton("Sign out and use the other account →", { signOutQuestion = true }, kind = ButtonKind.LINK)
                }
            }
        }
    }
    if (signOutQuestion) {
        AlertDialog(
            onDismissRequest = { signOutQuestion = false },
            title = { Text("Log out of Loore?", style = LooreType.dialogTitle, color = c.textPrimary) },
            confirmButton = {
                TextButton(onClick = {
                    signOutQuestion = false
                    scope.launch { app.signOut() }
                }) { Text("Logout", style = LooreType.button, color = c.error) }
            },
            dismissButton = { TextButton(onClick = { signOutQuestion = false }) { Text("Cancel", style = LooreType.button, color = c.textSecondary) } },
            containerColor = c.bgCard,
        )
    }
}
