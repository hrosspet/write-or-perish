package org.loore.app.navigation

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreGlyphs
import org.loore.app.designsystem.LooreLogo
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.feature.account.AccountScreen
import org.loore.app.feature.account.EnvironmentSwitcher
import org.loore.app.feature.log.LogScreen
import org.loore.app.feature.more.MoreScreen
import org.loore.app.feature.thread.ThreadScreen
import org.loore.app.state.AppContainer
import org.loore.app.state.SessionModels
import org.loore.core.model.FreePeriodNotice
import org.loore.core.model.FreePeriodText
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.state.AppState
import org.loore.core.state.PrefKey

/**
 * The tab shell (`MainTabView.swift`): Home, Artifacts, Log, Commons (with
 * `share_v1_enabled`), More; one back stack per tab, kept while switching.
 * No badges or counts. System Back pops the current tab, at another tab's
 * root selects Home, at Home's root leaves the app (§3.1).
 */
@Composable
fun MainTabs(container: AppContainer, models: SessionModels) {
    val app = container.app
    val router = app.router
    val c = Loore.colors
    val selected by router.selectedTab.collectAsState()
    val paths by router.paths.collectAsState()
    val user by app.user.collectAsState()
    val showsCommons = app.capabilities.showsCommons
    val tabs = AppTab.entries.filter { it != AppTab.COMMONS || showsCommons }
    val stateHolder = rememberSaveableStateHolder()

    LaunchedEffect(showsCommons, user) {
        if (!showsCommons && selected == AppTab.COMMONS) router.select(AppTab.REFLECT)
    }
    val stack = paths[selected].orEmpty()
    BackHandler(enabled = stack.isNotEmpty() || selected != AppTab.REFLECT) { router.back() }

    Scaffold(
        containerColor = c.bgDeep,
        bottomBar = {
          // A call has the screen to itself.
          if (stack.lastOrNull() !is AppRoute.Call) Column {
            // The global player, above the tab bar on every screen except Voice (§3.20).
            val audio = container.audio
            val voiceVisible by audio.voiceScreenVisible.collectAsState()
            if (!voiceVisible) org.loore.app.feature.listen.MiniPlayer(audio.player)
            NavigationBar(containerColor = c.bgSurface, tonalElevation = 0.dp) {
                tabs.forEach { tab ->
                    NavigationBarItem(
                        selected = tab == selected,
                        onClick = {
                            // A second tap on the selected tab returns to its root.
                            if (tab == selected) router.popToRoot(tab) else router.select(tab)
                        },
                        icon = { TabIcon(tab) },
                        label = { TabLabel(tab.title) },
                        colors = NavigationBarItemDefaults.colors(
                            selectedIconColor = c.accent,
                            selectedTextColor = c.accent,
                            unselectedIconColor = c.textMuted,
                            unselectedTextColor = c.textMuted,
                            indicatorColor = c.accentSubtle,
                        ),
                        modifier = Modifier.testTag("tab.${tab.name.lowercase()}"),
                    )
                }
            }
          }
        },
    ) { padding ->
        // Markdown's links to nodes show their titles, and Loore's images load, for this session.
        val context = androidx.compose.ui.platform.LocalContext.current
        val markdownEnv = androidx.compose.runtime.remember(models) {
            org.loore.app.markdown.MarkdownEnvironment(
                app.environment, models.nodeTitles,
                org.loore.app.markdown.looreImageLoader(context, app.api.clientFor(org.loore.core.net.ApiRequest("GET", "/media"))),
            )
        }
        androidx.compose.runtime.CompositionLocalProvider(org.loore.app.markdown.LocalMarkdownEnvironment provides markdownEnv) {
        // The tab bar's space is consumed here, so a screen's imePadding (the writing forms') adds only
        // the part of the keyboard above the tab bar.
        Box(Modifier.fillMaxSize().padding(padding).consumeWindowInsets(padding)) {
            val top = stack.lastOrNull()
            // Each tab root and each pushed screen keeps its own saved state.
            stateHolder.SaveableStateProvider("${selected.name}/${stack.size}/$top") {
                // The free days end soon (#849): a line at the top of each page, under its
                // back arrow; not on Voice or a thread (FreePeriodNotice).
                if (top == null) {
                    Column(Modifier.fillMaxSize()) {
                        // In the web's order (`App.js`): the content deletion's status bar, then the free period's line.
                        org.loore.app.feature.account.DataDeletionNoticeBar(app, null)
                        FreePeriodNoticeBar(app, null)
                        Box(Modifier.weight(1f)) { TabRoot(selected, container, models) }
                    }
                } else {
                    Column(Modifier.fillMaxSize().background(c.bgDeep)) {
                        if (top !is AppRoute.Call) {
                            BackRow(onBack = { router.pop() })
                            org.loore.app.feature.account.DataDeletionNoticeBar(app, top)
                            FreePeriodNoticeBar(app, top)
                        }
                        Box(Modifier.weight(1f)) { RouteScreen(top, selected, stack.size - 1, container, models) }
                    }
                }
            }
            NodeOpeningSpinner(models, Modifier.align(Alignment.Center))
        }
        }
    }
    LaunchedEffect(paths) { models.prune(paths) }
}

/**
 * A node is loading while the current screen stays (NodePrefetch): a small
 * ring on a dark disc in the middle; taps go through to the screen below.
 */
@Composable
private fun NodeOpeningSpinner(models: SessionModels, modifier: Modifier) {
    val c = Loore.colors
    val pending by models.prefetch.isPending.collectAsState()
    if (pending) {
        Box(
            modifier
                .size(40.dp)
                .background(c.bgCard, androidx.compose.foundation.shape.CircleShape)
                .border(1.dp, c.border, androidx.compose.foundation.shape.CircleShape)
                .semantics { contentDescription = "Loading node" },
            contentAlignment = Alignment.Center,
        ) {
            androidx.compose.material3.CircularProgressIndicator(Modifier.size(18.dp), color = c.accent, strokeWidth = 2.dp)
        }
    }
}

/** Opens a link from a body: node links without a loading page, the rest through the router. */
private fun openLink(app: AppState, models: SessionModels, link: String) {
    val route = AppRoute.parse(link, app.environment) ?: return
    if (route is AppRoute.Thread) models.openThread(route.id) else app.open(route)
}

@Composable
private fun TabIcon(tab: AppTab) {
    val glyph: ImageVector? = when (tab) {
        AppTab.REFLECT -> null
        AppTab.ARTIFACTS -> LooreGlyphs.document
        AppTab.LOG -> LooreGlyphs.book
        AppTab.COMMONS -> LooreGlyphs.people
        AppTab.MORE -> LooreGlyphs.more
    }
    if (glyph == null) {
        // The Loore mark, tinted like the other icons.
        LooreLogo(size = 24.dp, color = androidx.compose.material3.LocalContentColor.current)
    } else {
        Icon(glyph, contentDescription = null, modifier = Modifier.size(24.dp))
    }
}

/**
 * Found on the first emulator run: at the largest font size the labels broke
 * inside words ("Artifac / ts", "Comm / ons"). They now grow with the font
 * size up to [TAB_LABEL_MAX_FONT_SCALE] and stay on one line; the iPhone's
 * tab bar labels do not grow at all. Every other text grows as before.
 */
@Composable
internal fun TabLabel(title: String) {
    val density = androidx.compose.ui.platform.LocalDensity.current
    val capped = androidx.compose.ui.unit.Density(density.density, tabLabelFontScale(density.fontScale))
    androidx.compose.runtime.CompositionLocalProvider(androidx.compose.ui.platform.LocalDensity provides capped) {
        Text(
            title,
            style = LooreType.sans(11f, androidx.compose.ui.text.font.FontWeight.Normal),
            maxLines = 1,
            softWrap = false,
            overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
        )
    }
}

/** The largest font scale a tab label follows: "Artifacts" still fits a fifth of a 360 dp wide phone. */
internal const val TAB_LABEL_MAX_FONT_SCALE = 1.3f

internal fun tabLabelFontScale(system: Float): Float = system.coerceAtMost(TAB_LABEL_MAX_FONT_SCALE)

/**
 * The free days end soon (first letters, #849; web `FreePeriodNotice`, the
 * iPhone's `FreePeriodNoticeBar`): one quiet line with the end date, a link
 * to Account (where the Subscription row says where the days stand) and ×,
 * which keeps it away for that end date on this phone. [route] is the page's,
 * null for a tab's first page. No price and no way to buy. Before the payment
 * provider is live it says that Loore stays open, in the last days and after
 * the end (`kept_open`), without the link (PR 916).
 */
@Composable
internal fun FreePeriodNoticeBar(app: AppState, route: AppRoute?) {
    val c = Loore.colors
    val user by app.user.collectAsState()
    var dismissedFor by androidx.compose.runtime.remember {
        androidx.compose.runtime.mutableStateOf(app.prefs.string(PrefKey.FREE_PERIOD_NOTICE_DISMISSED))
    }
    val freePeriod = user?.freePeriod
    // Before the payment provider is live (`payments_open` false): the line says Loore stays open, with no link.
    val paymentsOpen = user?.paymentsOpen ?: true
    val text = FreePeriodNotice.text(freePeriod, dismissedFor, route, paymentsOpen = paymentsOpen) ?: return
    val border = c.border
    Row(
        Modifier.fillMaxWidth().background(c.bgSurface)
            .drawBehind { drawLine(border, Offset(0f, size.height - 0.5f), Offset(size.width, size.height - 0.5f), 1.dp.toPx()) }
            .padding(start = LooreSpacing.gutter, end = 4.dp, top = 4.dp, bottom = 4.dp)
            .testTag("freePeriod.notice"),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        // The link and × keep their size; the sentence wraps beside them.
        Text(text, style = LooreType.sans(14f), color = c.textSecondary, modifier = Modifier.weight(1f))
        // No link while no payment can be taken: Account has nothing to choose then.
        if (paymentsOpen) {
            Text(
                FreePeriodText.NOTICE_LINK, style = LooreType.sans(14f), color = c.accent, maxLines = 1,
                modifier = Modifier.clickable(role = Role.Button) { app.open(AppRoute.Account("subscription")) }
                    .padding(vertical = 12.dp).testTag("freePeriod.notice.subscription"),
            )
        }
        Box(
            Modifier.size(48.dp)
                .clickable(role = Role.Button) {
                    val token = FreePeriodNotice.dismissToken(freePeriod) ?: ""
                    app.prefs.setString(PrefKey.FREE_PERIOD_NOTICE_DISMISSED, token)
                    dismissedFor = token
                }
                .semantics { contentDescription = "Dismiss" }
                .testTag("freePeriod.notice.dismiss"),
            contentAlignment = Alignment.Center,
        ) {
            Text("×", style = LooreType.sans(18f), color = c.textMuted)
        }
    }
}

/** The back arrow above a pushed screen (system Back does the same). */
@Composable
internal fun BackRow(onBack: () -> Unit) {
    val c = Loore.colors
    Row(Modifier.fillMaxWidth().padding(start = 8.dp, top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(
            Modifier
                .size(48.dp)
                .clickable(role = Role.Button, onClick = onBack)
                .semantics { contentDescription = "Back" }
                .testTag("nav.back"),
            contentAlignment = Alignment.Center,
        ) {
            Icon(LooreGlyphs.back, contentDescription = null, tint = c.accent, modifier = Modifier.size(22.dp))
        }
    }
}

/** A tab's root screen. */
@Composable
private fun TabRoot(tab: AppTab, container: AppContainer, models: SessionModels) {
    val app = container.app
    when (tab) {
        AppTab.REFLECT -> org.loore.app.feature.home.HomeScreen(app)
        AppTab.ARTIFACTS -> org.loore.app.feature.workspace.WorkspaceScreen(app, models, onLink = { openLink(app, models, it) })
        AppTab.LOG -> LogScreen(app, models.log, models, onOpenNode = models::openThread)
        AppTab.COMMONS -> org.loore.app.feature.share.CommonsScreen(app, models::openThread, onLink = { openLink(app, models, it) })
        AppTab.MORE -> MoreScreen(app, container.theme)
    }
}

/** Maps a pushed route to its screen; routes without a native screen yet get the placeholder. */
@Composable
private fun RouteScreen(route: AppRoute, tab: AppTab, index: Int, container: AppContainer, models: SessionModels) {
    val app = container.app
    when (route) {
        is AppRoute.Account -> AccountRoute(container)
        AppRoute.Log -> LogScreen(app, models.log, models, onOpenNode = models::openThread)
        is AppRoute.Thread -> ThreadScreen(
            models.thread(tab, index, route),
            app = app,
            models = models,
            page = org.loore.app.feature.thread.ThreadPage(tab, index),
            openNode = models::openThread,
            onLink = { openLink(app, models, it) },
            severalGleanSources = app.capabilities.choosesGleanSource,
        )
        is AppRoute.Errand -> org.loore.app.feature.errand.ErrandScreen(models.errand(route.id), app, onLink = { openLink(app, models, it) })
        is AppRoute.TextMode -> org.loore.app.feature.write.TextModeScreen(app, models, route.glean)
        is AppRoute.Voice -> org.loore.app.feature.voice.VoiceRoute(route, tab, index, container, models)
        is AppRoute.Call -> org.loore.app.feature.call.CallRoute(route, container)
        is AppRoute.ImportData -> org.loore.app.feature.importdata.ImportScreen(app, route.anchor)
        is AppRoute.References -> org.loore.app.feature.references.ReferencesScreen(app, route.anchor)
        is AppRoute.Reference -> org.loore.app.feature.references.ReferenceScreen(app, route.id, route.fromNode)
        AppRoute.Welcome -> org.loore.app.feature.gates.WelcomeScreen(app, models)
        AppRoute.Share -> org.loore.app.feature.share.ShareScreen(app, models::openThread, onLink = { openLink(app, models, it) })
        AppRoute.Commons -> org.loore.app.feature.share.CommonsScreen(app, models::openThread, onLink = { openLink(app, models, it) })
        is AppRoute.ConfirmEmail -> org.loore.app.feature.account.ConfirmEmailScreen(app, route.token)
        AppRoute.Prompts -> org.loore.app.feature.workspace.PromptsScreen(app)
        is AppRoute.Prompt -> org.loore.app.feature.workspace.PromptDetailScreen(app, route.key, onLink = { openLink(app, models, it) })
        is AppRoute.ConfirmAccountDeletion -> org.loore.app.feature.account.ConfirmAccountDeletionScreen(app, route.token)
        AppRoute.Profile, AppRoute.Todo, is AppRoute.Artifacts, AppRoute.NewArtifact ->
            org.loore.app.feature.workspace.WorkspaceScreen(app, models, onLink = { openLink(app, models, it) }, pinned = route.workspaceDocument)
        else -> PlaceholderScreen(route, app.capabilities.showsCommons)
    }
}

/** Account, with the debug builds' environment switcher on its version line. */
@Composable
private fun AccountRoute(container: AppContainer) {
    val app = container.app
    val context = androidx.compose.ui.platform.LocalContext.current
    var switching by androidx.compose.runtime.saveable.rememberSaveable { androidx.compose.runtime.mutableStateOf(false) }
    AccountScreen(app, onSwitchEnvironment = if (org.loore.app.BuildConfig.DEBUG) ({ switching = true }) else null)
    if (switching) {
        EnvironmentSwitcher(
            current = app.environment,
            localBackend = org.loore.core.state.AppEnvironment.localBackendOverride ?: org.loore.core.state.AppEnvironment.DEFAULT_LOCAL_BACKEND,
            localFrontend = org.loore.core.state.AppEnvironment.localFrontendOverride ?: org.loore.core.state.AppEnvironment.DEFAULT_LOCAL_FRONTEND,
            onSwitch = { env, backend, frontend ->
                switching = false
                container.switchEnvironment(context, env, backend, frontend)
            },
            onClose = { switching = false },
        )
    }
}
