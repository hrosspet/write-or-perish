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
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import kotlinx.coroutines.launch
import org.loore.app.designsystem.BottomNotices
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreColors
import org.loore.app.feature.gates.LaunchScreen
import org.loore.app.feature.gates.PlainGate
import org.loore.app.feature.gates.UnreachableScreen
import org.loore.app.feature.signin.SignInScreen
import org.loore.app.state.AppContainer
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
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    LaunchedEffect(web) {
        val presentation = web ?: return@LaunchedEffect
        openOutside(context, presentation, c)
        app.router.webShown()
    }

    val screen = Gates.rootScreen(phase, user)
    Box(Modifier.fillMaxSize().background(c.bgDeep)) {
        when (screen) {
            Screen.LAUNCH -> LaunchScreen()
            Screen.SIGN_IN -> SignInScreen(models.signIn, openRoute = app::open)
            Screen.UNREACHABLE -> UnreachableScreen(app, (phase as? Phase.Unreachable)?.message ?: "")
            Screen.RESTORE_OFFER -> PlainGate(
                title = "Restore your account?",
                body = "This account is deleted and can still be restored. Restoring it comes to the app with the account pages; on the web it works now.",
                actionTitle = "Sign out",
                onAction = { scope.launch { app.leaveAccountDeletionScreen() } },
            )
            Screen.ACCOUNT_DELETED -> PlainGate(
                title = "Your account is deleted",
                body = "It can be restored until the end of its grace period by signing in again.",
                actionTitle = "Back to sign in",
                onAction = { scope.launch { app.leaveAccountDeletionScreen() } },
            )
            Screen.NO_SUBSCRIPTION -> PlainGate(
                title = "No subscription",
                body = "Your account has no active subscription yet.",
                actionTitle = "Sign out",
                onAction = { scope.launch { app.signOut() } },
            )
            Screen.ACCOUNT_NOT_ACTIVE -> PlainGate(
                title = "Account not active",
                body = "This account is not active. Write to info@loore.org.",
                actionTitle = "Sign out",
                onAction = { scope.launch { app.signOut() } },
            )
            Screen.WAITLIST -> PlainGate(
                title = "You're part of this now.",
                body = "Thank you for signing up for the Loore Beta. We're letting people in gradually — to keep things intimate and to give each person the attention they deserve as they begin.",
                actionTitle = "Logout",
                onAction = { scope.launch { app.signOut() } },
            )
            Screen.TABS -> MainTabs(app, models)
        }
        if (Gates.needsTerms(phase, user)) {
            PlainGate(
                title = "Terms of Service",
                body = "Loore's terms have changed. The terms come to the app in the next build; until then, accept them on the web.",
                actionTitle = "Logout",
                onAction = { scope.launch { app.signOut() } },
            )
        }
        BottomNotices(
            toasts = toasts,
            onDismissToast = app.toasts::dismiss,
            spendCapMessage = spendCap,
            onDismissSpendCap = { app.spendCapBannerMessage.value = null },
            subscriptionMessage = subscription,
            onDismissSubscription = { app.subscriptionBannerMessage.value = null },
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .navigationBarsPadding()
                .padding(bottom = if (screen == Screen.TABS) 88.dp else 24.dp),
        )
    }
}

/**
 * Pages outside the app: public pages and outside links in Custom Tabs (no
 * cookies), `mailto:` with the mail app. A browser that cannot be found is
 * left alone.
 */
private fun openOutside(context: Context, presentation: WebPresentation, colors: LooreColors) {
    val uri = presentation.url.toUri()
    try {
        when (presentation.kind) {
            WebPresentation.Kind.SYSTEM -> context.startActivity(Intent(Intent.ACTION_VIEW, uri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            WebPresentation.Kind.BROWSER, WebPresentation.Kind.AUTHENTICATED -> {
                val params = CustomTabColorSchemeParams.Builder().setToolbarColor(colors.bgSurface.toArgb()).build()
                CustomTabsIntent.Builder().setDefaultColorSchemeParams(params).setShowTitle(true).build().launchUrl(context, uri)
            }
        }
    } catch (_: ActivityNotFoundException) {
        // No browser or mail app on this phone.
    }
}
