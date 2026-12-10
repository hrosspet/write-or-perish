package org.loore.app.feature.more

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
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
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import org.loore.app.BuildConfig
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreGlyphs
import org.loore.app.designsystem.LooreRadius
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.designsystem.PageHeader
import org.loore.app.designsystem.readableWidth
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState
import org.loore.core.state.ThemeManager

/** "Loore 0.1.0 (1)", with the environment in debug builds. */
fun versionLine(app: AppState): String {
    val base = "Loore ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})"
    return if (BuildConfig.DEBUG) "$base · ${app.environment.displayName}" else base
}

/**
 * More (`MoreView.swift`), in the web's order: Import data · Admin · Account ·
 * My public page · References · Light mode · Craft mode (+ Write new entry,
 * Export data, Prompts) · About ·
 * Logout. Turning craft mode on asks first.
 */
@Composable
fun MoreScreen(app: AppState, theme: ThemeManager, models: org.loore.app.state.SessionModels) {
    val c = Loore.colors
    val scope = rememberCoroutineScope()
    val user by app.user.collectAsState()
    val themeChoice by theme.choice.collectAsState()
    val systemLight = !isSystemInDarkTheme()
    val caps = app.capabilities
    var confirmLogout by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    var craftDialog by remember { mutableStateOf(false) }
    var writing by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    val export = rememberExport(app)
    if (writing) org.loore.app.feature.write.WriteNewEntrySheet(app, models) { writing = false }
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).verticalScroll(rememberScrollState()),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(Modifier.readableWidth(560.dp).padding(start = LooreSpacing.gutter, end = LooreSpacing.gutter, top = 24.dp, bottom = 40.dp)) {
            PageHeader("More", Modifier.padding(bottom = 20.dp))
            MenuGroup {
                MenuRow("Import data", "more.import") { app.open(AppRoute.ImportData()) }
            }
            MenuGroup {
                if (caps.isAdmin) MenuRow("Admin", "more.admin") { app.open(AppRoute.Admin) }
                MenuRow("Account", "more.account") { app.open(AppRoute.Account()) }
                val username = user?.username.orEmpty()
                if (caps.shareEnabled && username.isNotEmpty()) {
                    MenuRow("My public page", "more.publicPage") { app.open(AppRoute.WebPage("/@$username")) }
                }
                MenuRow("References", "more.references") { app.open(AppRoute.References) }
            }
            MenuGroup {
                val isLight = when (themeChoice) {
                    ThemeManager.Choice.LIGHT -> true
                    ThemeManager.Choice.DARK -> false
                    null -> systemLight
                }
                SwitchRow("Light mode", isLight, "more.lightMode") { theme.toggle(systemLight) }
                SwitchRow("Craft mode", caps.craftMode, "more.craftMode") {
                    if (caps.craftMode) {
                        scope.launch { app.setCraftMode(false) }
                        app.toasts.show("Craft mode off.")
                    } else {
                        craftDialog = true
                    }
                }
                if (caps.craftMode) {
                    MenuRow("Write new entry", "more.writeNewEntry") { writing = true }
                    MenuRow(if (export.running) "Exporting…" else "Export data", "more.export") { export.start() }
                    MenuRow("Prompts", "more.prompts") { app.open(AppRoute.Prompts) }
                }
            }
            MenuGroup("About") {
                MenuRow("Why Loore") { app.open(AppRoute.WebPage("/why-loore")) }
                MenuRow("Vision") { app.open(AppRoute.WebPage("/vision")) }
                MenuRow("How To") { app.open(AppRoute.WebPage("/how-to")) }
            }
            MenuGroup {
                MenuRow("Logout", "more.logout", chevron = false) { confirmLogout = true }
            }
        }
    }
    if (confirmLogout) {
        AlertDialog(
            onDismissRequest = { confirmLogout = false },
            title = { Text("Log out of Loore?", style = LooreType.dialogTitle, color = c.textPrimary) },
            confirmButton = {
                TextButton(onClick = {
                    confirmLogout = false
                    scope.launch { app.signOut() }
                }) { Text("Logout", style = LooreType.button, color = c.error) }
            },
            dismissButton = {
                TextButton(onClick = { confirmLogout = false }) { Text("Cancel", style = LooreType.button, color = c.textSecondary) }
            },
            containerColor = c.bgCard,
        )
    }
    if (craftDialog) {
        CraftModeDialog(
            onConfirm = {
                craftDialog = false
                scope.launch { app.setCraftMode(true) }
                app.toasts.show("Craft mode on. Its controls carry the sliders icon.", 5.0)
            },
            onCancel = { craftDialog = false },
        )
    }
}

/** Asked before craft mode turns on (web `CraftModeDialog`); off is a plain flip. */
@Composable
fun CraftModeDialog(onConfirm: () -> Unit, onCancel: () -> Unit) {
    val c = Loore.colors
    AlertDialog(
        onDismissRequest = onCancel,
        title = { Text("Turn on craft mode?", style = LooreType.dialogTitle, color = c.textPrimary) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("It shows extra controls for steering the details:", style = LooreType.body, color = c.textSecondary)
                Column(Modifier.padding(start = 4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    listOf(
                        "privacy and AI usage on each entry",
                        "a switch for auto-generating responses, model picker and voice upload on threads",
                        "prompt editing and data export in More",
                    ).forEach { Text("• $it", style = LooreType.body, color = c.textSecondary) }
                }
                Text(
                    "Everything it adds carries the sliders icon. Turn it off any time in More or under Account.",
                    style = LooreType.body, color = c.textSecondary,
                )
            }
        },
        confirmButton = { TextButton(onClick = onConfirm, modifier = Modifier.testTag("craft.turnOn")) { Text("Turn on", style = LooreType.button, color = c.accent) } },
        dismissButton = { TextButton(onClick = onCancel, modifier = Modifier.testTag("craft.notNow")) { Text("Not now", style = LooreType.button, color = c.textSecondary) } },
        containerColor = c.bgCard,
    )
}

/** A group of menu rows on a card, with an optional small upper-case label. */
@Composable
fun MenuGroup(label: String? = null, content: @Composable () -> Unit) {
    val c = Loore.colors
    val shape = RoundedCornerShape(LooreRadius.small)
    Column(Modifier.padding(bottom = 14.dp).fillMaxWidth().background(c.bgCard, shape).border(1.dp, c.border, shape).padding(vertical = 6.dp)) {
        if (label != null) {
            Text(
                label.uppercase(),
                style = LooreType.sans(11.2f).copy(letterSpacing = LooreType.tracking(0.9f, 11.2f)),
                color = c.textMuted.copy(alpha = 0.6f),
                modifier = Modifier.padding(start = 16.dp, end = 16.dp, top = 6.dp, bottom = 4.dp),
            )
        }
        content()
    }
}

/** One menu item: sans 300, muted, a chevron for rows that open a page. */
@Composable
fun MenuRow(title: String, testTag: String? = null, chevron: Boolean = true, onClick: () -> Unit) {
    val c = Loore.colors
    var m = Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onClick)
    if (testTag != null) m = m.testTag(testTag)
    Row(m.padding(vertical = 12.dp, horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(title, style = LooreType.sans(15f), color = c.textSecondary, modifier = Modifier.weight(1f))
        if (chevron) Icon(LooreGlyphs.chevronRight, contentDescription = null, tint = c.textSecondary, modifier = Modifier.size(14.dp).alpha(0.5f))
    }
}

/** A row with the pill switch (Light mode, Craft mode). */
@Composable
fun SwitchRow(title: String, on: Boolean, testTag: String? = null, onClick: () -> Unit) {
    val c = Loore.colors
    var m = Modifier
        .fillMaxWidth()
        .clickable(role = Role.Switch, onClick = onClick)
        .semantics {
            contentDescription = title
            stateDescription = if (on) "On" else "Off"
        }
    if (testTag != null) m = m.testTag(testTag)
    Row(m.padding(vertical = 12.dp, horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(title, style = LooreType.sans(15f), color = c.textSecondary, modifier = Modifier.weight(1f))
        PillSwitch(on)
    }
}

/** The design system's pill switch (`LoorePillSwitch`): accent when on. */
@Composable
fun PillSwitch(on: Boolean) {
    val c = Loore.colors
    Box(
        Modifier
            .width(38.dp)
            .size(width = 38.dp, height = 22.dp)
            .background(if (on) c.accent else c.bgDeep, RoundedCornerShape(11.dp))
            .border(1.dp, if (on) c.accent else c.border, RoundedCornerShape(11.dp))
            .padding(3.dp),
        contentAlignment = if (on) Alignment.CenterEnd else Alignment.CenterStart,
    ) {
        Box(Modifier.size(16.dp).background(if (on) c.bgDeep else c.textMuted, CircleShape))
    }
}
