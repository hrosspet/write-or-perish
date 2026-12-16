package org.loore.app.designsystem

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.ui.unit.dp

/** Spacing scale in dp (1rem = 16, as the web on a phone). */
object LooreSpacing {
    val xxs = 4.dp
    val xs = 8.dp
    val sm = 12.dp
    val md = 16.dp
    val lg = 24.dp
    val xl = 32.dp
    val xxl = 48.dp
    /** Page gutter (web: 24px). */
    val gutter = 24.dp
    /** Card padding (web Bubble: 1.6rem 1.8rem). */
    val cardVertical = 25.6.dp
    val cardHorizontal = 28.8.dp
    /** Dialog padding (web: 2rem). */
    val dialog = 32.dp
    /** Reading width cap for page content. */
    val maxContentWidth = 760.dp
}

object LooreRadius {
    /** Buttons and inputs. */
    val control = 6.dp
    /** Toasts, menus, text areas, spend banner. */
    val small = 8.dp
    /** Bubble cards and the focal node. */
    val card = 10.dp
    /** Dialogs and large cards. */
    val large = 12.dp
    val tag = 4.dp
    val pill = 16.dp
}

/** The light/dark choice (`Theme.swift`): `loore_theme`, absent = follow the system. */
enum class ThemeChoice { LIGHT, DARK }

/**
 * Loore's theme: its own colours in a Material 3 colour scheme (no dynamic
 * wallpaper colours), so Material components (dialogs, the navigation bar,
 * pull to refresh) wear the tokens.
 */
@Composable
fun LooreTheme(choice: ThemeChoice?, content: @Composable () -> Unit) {
    val light = when (choice) {
        ThemeChoice.LIGHT -> true
        ThemeChoice.DARK -> false
        null -> !isSystemInDarkTheme()
    }
    val colors = if (light) LightLooreColors else DarkLooreColors
    val base = if (light) lightColorScheme() else darkColorScheme()
    val scheme = base.copy(
        primary = colors.accent,
        onPrimary = colors.bgDeep,
        secondary = colors.accent,
        background = colors.bgDeep,
        onBackground = colors.textPrimary,
        surface = colors.bgCard,
        onSurface = colors.textPrimary,
        surfaceVariant = colors.bgSurface,
        onSurfaceVariant = colors.textSecondary,
        surfaceContainer = colors.bgSurface,
        surfaceContainerHigh = colors.bgCard,
        surfaceContainerHighest = colors.bgCard,
        surfaceContainerLow = colors.bgSurface,
        surfaceContainerLowest = colors.bgDeep,
        secondaryContainer = colors.accentSubtle,
        onSecondaryContainer = colors.accent,
        outline = colors.border,
        outlineVariant = colors.border,
        error = colors.error,
    )
    val type = Typography(
        bodyLarge = LooreType.body,
        bodyMedium = LooreType.body,
        labelLarge = LooreType.button,
        labelMedium = LooreType.meta,
        titleLarge = LooreType.dialogTitle,
        headlineSmall = LooreType.dialogTitle,
    )
    CompositionLocalProvider(LocalLooreColors provides colors) {
        MaterialTheme(colorScheme = scheme, typography = type, content = content)
    }
}

/** The current colours: `Loore.colors.accent`. */
object Loore {
    val colors: LooreColors
        @Composable @ReadOnlyComposable
        get() = LocalLooreColors.current
}
