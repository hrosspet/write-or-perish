package org.loore.app.navigation

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreSpacing
import org.loore.app.designsystem.LooreType
import org.loore.app.designsystem.PageHeader
import org.loore.app.designsystem.readableWidth
import org.loore.core.nav.AppRoute

/**
 * A screen whose native version arrives in a later milestone
 * (`PlaceholderScreen.swift`): it says so calmly.
 */
@Composable
fun PlaceholderScreen(route: AppRoute, commonsAvailable: Boolean, openWeb: ((String) -> Unit)? = null) {
    val c = Loore.colors
    Column(
        Modifier.fillMaxSize().background(c.bgDeep).verticalScroll(rememberScrollState()).testTag("placeholder.${route.screenTitle}"),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Column(
            Modifier.readableWidth().padding(horizontal = LooreSpacing.gutter, vertical = 24.dp),
            verticalArrangement = Arrangement.spacedBy(20.dp),
        ) {
            PageHeader(route.screenTitle)
            if (route == AppRoute.Commons && !commonsAvailable) {
                Text("Not available.", style = LooreType.body, color = c.textMuted)
            } else {
                Text(
                    "This part of Loore isn't in the app yet. It works on the web in the meantime.",
                    style = LooreType.body,
                    color = c.textSecondary,
                )
                val path = route.webPath
                if (path != null && openWeb != null) {
                    org.loore.app.designsystem.LooreButton(
                        "Open on the web",
                        onClick = { openWeb(path) },
                        kind = org.loore.app.designsystem.ButtonKind.PRIMARY,
                    )
                }
            }
        }
    }
}
