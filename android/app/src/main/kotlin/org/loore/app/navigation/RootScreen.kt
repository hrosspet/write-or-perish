package org.loore.app.navigation

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import androidx.browser.customtabs.CustomTabColorSchemeParams
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import org.loore.app.designsystem.BottomNotices
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreColors
import org.loore.app.feature.gates.AccountDeletedScreen
import org.loore.app.feature.gates.AccountNotActiveScreen
import org.loore.app.feature.gates.AccountRestoreScreen
import org.loore.app.feature.gates.LaunchScreen
import org.loore.app.feature.gates.NoSubscriptionScreen
import org.loore.app.feature.gates.TermsScreen
import org.loore.app.feature.gates.UnreachableScreen
import org.loore.app.feature.gates.WaitlistScreen
import org.loore.app.feature.updates.UpdatesSheet
import org.loore.core.feature.UpdatesModel
import org.loore.app.feature.signin.SignInScreen
import org.loore.app.feature.web.WebFlowSheet
import org.loore.app.state.AppContainer
import org.loore.core.auth.WebFlow
import org.loore.core.nav.WebPresentation
import org.loore.core.state.Gates
import org.loore.core.state.Phase
import org.loore.core.state.RootScreen as Screen

/**
 * Chooses the top-level screen from the phase and the user (`RootView.swift`):
 * signed out → sign-in; not approved → waitlist; then the tabs. The Terms
 * screen covers everything while the terms are out of date.
 */
@Composable
fun RootScreen(container: AppContainer) {
    val app = container.app
    val c = Loore.colors
    val phase by app.phase.collectAsState()
    val user by app.user.collectAsState()
    val models by container.session.collectAsState()
    val toasts by app.toasts.toasts.collectAsState()
    val spendCap by app.spendCapBannerMessage.collectAsState()
    val subscription by app.subscriptionBannerMessage.collectAsState()
    val web by app.router.presentedWeb.collectAsState()
    val pendingUpdates by app.pendingUpdates.collectAsState()
    val beforeTerms by app.updatesBeforeTerms.collectAsState()
    val context = LocalContext.current

    LaunchedEffect(web) {
        val presentation = web ?: return@LaunchedEffect
        // A signed-in page stays presented (a rotation shows it again) until Done.
        if (presentation.kind == WebPresentation.Kind.AUTHENTICATED) return@LaunchedEffect
        openOutside(context, presentation, c)
        app.router.webShown()
    }

    // A recording in progress keeps its screen when the account stops being let in (the iPhone's RootView, #438).
    val recording by container.audio.recordingInProgress.collectAsState()
    val screen = Gates.rootScreen(phase, user, recording)
    // Screens keep their models (typed text, open questions) for the session: see `rememberKept`.
    androidx.compose.runtime.CompositionLocalProvider(org.loore.app.state.LocalSessionModels provides models, org.loore.app.feature.listen.LocalAudioCenter provides container.audio) {
    Box(Modifier.fillMaxSize().background(c.bgDeep)) {
        when (screen) {
            Screen.LAUNCH -> LaunchScreen()
            Screen.SIGN_IN -> SignInScreen(models.signIn, openRoute = app::open)
            Screen.UNREACHABLE -> UnreachableScreen(app, (phase as? Phase.Unreachable)?.message ?: "")
            Screen.RESTORE_OFFER -> AccountRestoreScreen(app)
            Screen.ACCOUNT_DELETED -> AccountDeletedScreen(app, (phase as? Phase.AccountDeleted)?.deleteOn)
            Screen.FREE_PERIOD_START -> org.loore.app.feature.gates.FreePeriodStartScreen(app)
            Screen.NO_SUBSCRIPTION -> NoSubscriptionScreen(app)
            // Without an invitation, the period running: the question Loore asks first (PR 883, PR 918).
            Screen.FIRST_QUESTION -> org.loore.app.feature.gates.FirstQuestionScreen(app, container.audio)
            Screen.ACCOUNT_NOT_ACTIVE -> AccountNotActiveScreen(app)
            Screen.WAITLIST -> WaitlistScreen(app)
            Screen.TABS -> MainTabs(container, models)
        }
        val terms = Gates.needsTerms(phase, user)
        if (terms) TermsScreen(app, onLink = { app.openLink(it) })
        // The Updates sheet: once per launch. Over the Terms only with the changelog asked for
        // before them (A.226): the announcement first, then the Terms screen, still underneath.
        val updates = pendingUpdates
        if (updates != null && (!terms || beforeTerms) && screen == Screen.TABS) {
            val model = models.keep("updates/${System.identityHashCode(updates)}") { UpdatesModel(updates, app.api, models.scope) }
            UpdatesSheet(app, model, onClose = app::updatesClosed)
        }
        // A call's page says itself why it stops: the banner would lie over its buttons, and waits.
        val tab by app.router.selectedTab.collectAsState()
        val paths by app.router.paths.collectAsState()
        val isOnCall = screen == Screen.TABS && paths[tab]?.lastOrNull() is org.loore.core.nav.AppRoute.Call
        BottomNotices(
            toasts = toasts,
            onDismissToast = app.toasts::dismiss,
            spendCapMessage = spendCap.takeUnless { isOnCall },
            onDismissSpendCap = { app.spendCapBannerMessage.value = null },
            subscriptionMessage = subscription.takeUnless { isOnCall },
            onDismissSubscription = { app.subscriptionBannerMessage.value = null },
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .navigationBarsPadding()
                .padding(bottom = if (screen == Screen.TABS) 88.dp else 24.dp),
        )
        // Admin: the web page with the app's sign-in, in the cookie web view (§3.5).
        val page = web?.takeIf { it.kind == WebPresentation.Kind.AUTHENTICATED }
        if (page != null && screen == Screen.TABS) {
            val flow = remember(page) { WebFlow.sessionPage(page.url, page.title) }
            WebFlowSheet(app, flow, onLanding = { _, _ -> }, onClose = app.router::webShown)
        }
    }
    }
}

/**
 * Pages outside the app: public pages and outside links in Custom Tabs (no
 * cookies), `mailto:` with the mail app. A browser that cannot be found is
 * left alone.
 */
internal fun openOutside(context: Context, presentation: WebPresentation, colors: LooreColors) {
    val uri = presentation.url.toUri()
    try {
        when (presentation.kind) {
            WebPresentation.Kind.SYSTEM -> context.startActivity(Intent(Intent.ACTION_VIEW, uri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            // AUTHENTICATED shows in the cookie web view (RootScreen); never here with the sign-in.
            WebPresentation.Kind.BROWSER, WebPresentation.Kind.AUTHENTICATED -> {
                val params = CustomTabColorSchemeParams.Builder().setToolbarColor(colors.bgSurface.toArgb()).build()
                CustomTabsIntent.Builder().setDefaultColorSchemeParams(params).setShowTitle(true).build().launchUrl(context, uri)
            }
        }
    } catch (_: ActivityNotFoundException) {
        // No browser or mail app on this phone.
    }
}
