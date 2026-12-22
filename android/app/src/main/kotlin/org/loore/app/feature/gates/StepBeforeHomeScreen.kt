package org.loore.app.feature.gates

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.account.AccountScreen
import org.loore.app.navigation.BackRow
import org.loore.core.feature.LookingForTweets
import org.loore.core.feature.PrefillText
import org.loore.core.model.CurrentUser
import org.loore.core.state.AppState

/**
 * What comes between the start of the free days and Home, for a person who
 * signed up without an invitation (A.202, PR 918; port of the iPhone's
 * `StepBeforeHomeView`): the question about their public tweets when Loore
 * knows it has them, "Looking for your public tweets…" while it looks, and
 * after a Yes the wait until the material is in. Then Home, which asks their
 * first question. The root screen shows it in place of the app while
 * [CurrentUser.stepBeforeHome]; Account and Sign out stay on it.
 */
@Composable
fun StepBeforeHomeScreen(app: AppState) {
    val c = Loore.colors
    val user by app.user.collectAsState()
    var showsAccount by rememberSaveable { mutableStateOf(false) }
    if (showsAccount) {
        // Account over the step, as the iPhone pushes it; Back returns here.
        BackHandler { showsAccount = false }
        Column(Modifier.fillMaxSize().background(c.bgDeep).safeDrawingPadding()) {
            BackRow(onBack = { showsAccount = false })
            androidx.compose.foundation.layout.Box(Modifier.weight(1f)) { AccountScreen(app, onSwitchEnvironment = null) }
        }
        return
    }
    // Home comes next: the one after the start, without the empty-account notice over it.
    LaunchedEffect(Unit) { app.landsOnHomeAfterStart() }
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).safeDrawingPadding().verticalScroll(rememberScrollState()).testTag("stepBeforeHome"),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(
            Modifier.widthIn(max = 520.dp).fillMaxWidth().padding(horizontal = LooreSpacing.lg, vertical = 72.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            if (user?.asksOrFillsFromTweets == true) {
                PrefillConsentCard(app, inFlow = true, onDone = {})
            } else {
                Text(
                    PrefillText.LOOKING, style = LooreType.body, color = c.textSecondary, textAlign = TextAlign.Center,
                    modifier = Modifier.testTag("prefill.looking"),
                )
                LaunchedEffect(Unit) { LookingForTweets.run(app) }
            }
            WayOut(app, onAccount = { showsAccount = true })
        }
    }
}

/** The way out of the question about the tweets and of the wait (the web's Account page and Sign out stay open there too). */
@Composable
private fun WayOut(app: AppState, onAccount: () -> Unit) {
    Column(Modifier.padding(top = 48.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(20.dp)) {
        LooreButton("Account", onAccount, kind = ButtonKind.LINK, modifier = Modifier.testTag("prefill.account"))
        val signOut = org.loore.app.feature.account.rememberSignOutRequest(app)
        LooreButton("Sign out", kind = ButtonKind.LINK, onClick = { signOut.request() }, modifier = Modifier.testTag("prefill.signOut"))
        org.loore.app.feature.account.SignOutDialog(signOut)
    }
}
