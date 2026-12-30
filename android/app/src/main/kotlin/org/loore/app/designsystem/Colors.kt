package org.loore.app.designsystem

import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color

/**
 * Colour tokens, dark and light (`DesignSystem/Tokens.swift`, from the web's
 * `index.css`). Screens use these, never literal colours.
 */
@Immutable
data class LooreColors(
    val isLight: Boolean,
    /** Page background; also button and input fill inside dialogs. */
    val bgDeep: Color,
    /** Bars (the web's NavBar). */
    val bgSurface: Color,
    /** Cards, dialogs, toasts, menus. */
    val bgCard: Color,
    val bgCardHover: Color,
    /** Text fields and editors. */
    val bgInput: Color,
    val textPrimary: Color,
    val textSecondary: Color,
    val textMuted: Color,
    /** What Loore wrote and never said, because the person spoke (`--text-never-said`). */
    val textNeverSaid: Color,
    /** Amber: active items, primary outline buttons, links, error lines. */
    val accent: Color,
    val accentHover: Color,
    /** Tag text and hairlines. */
    val accentDim: Color,
    /** Glows, pressed buttons. */
    val accentGlow: Color,
    /** Tag background, button hover fill. */
    val accentSubtle: Color,
    val border: Color,
    val borderHover: Color,
    val success: Color,
    val error: Color,
    val warning: Color,
    val info: Color,
    /** Sign-in backdrop. */
    val gradientOverlay1: Color,
    val gradientOverlay2: Color,
) {
    /** The page glow is the dark accent in both themes. */
    val pageGlow: Color get() = Color(0xC4, 0x95, 0x6A).copy(alpha = 0.06f)

    /** An errand's sheet and what is written on it (web `errand.css`): the one lit thing on its page. */
    val sheet: Color get() = if (isLight) Color(0xFF, 0xFD, 0xF8) else Color(0xDD, 0xD6, 0xC8)
    val ink: Color get() = if (isLight) Color(0x1F, 0x1C, 0x17) else Color(0x1D, 0x1A, 0x15)

    /** Dialog backdrop `rgba(0,0,0,0.7)`. */
    val dialogBackdrop: Color get() = Color.Black.copy(alpha = 0.7f)
}

private fun hex(rgb: Long, alpha: Int = 0xFF): Color = Color((alpha.toLong() shl 24) or rgb)

val DarkLooreColors = LooreColors(
    isLight = false,
    bgDeep = hex(0x0E0D0B),
    bgSurface = hex(0x181714),
    bgCard = hex(0x211F1B),
    bgCardHover = hex(0x282520),
    bgInput = hex(0x151311),
    textPrimary = hex(0xEDE8DD),
    textSecondary = hex(0xA89F91),
    textMuted = hex(0x736B5F),
    textNeverSaid = hex(0x938A7C),
    accent = hex(0xC4956A),
    accentHover = hex(0xD4A574),
    accentDim = hex(0xA07A55),
    accentGlow = hex(0xC4956A, 0x40),
    accentSubtle = hex(0xC4956A, 0x15),
    border = hex(0x302C27),
    borderHover = hex(0x433E36),
    success = hex(0x4ADE80),
    error = hex(0xE74C3C),
    warning = hex(0xFFC107),
    info = hex(0x61DAFB),
    gradientOverlay1 = hex(0x1A150F),
    gradientOverlay2 = hex(0x1A130D, 0x08),
)

val LightLooreColors = LooreColors(
    isLight = true,
    bgDeep = hex(0xF5EFE4),
    bgSurface = hex(0xEBE4D6),
    bgCard = hex(0xE0D8C7),
    bgCardHover = hex(0xD6CDB9),
    bgInput = hex(0xFBF7EE),
    textPrimary = hex(0x1F1C17),
    textSecondary = hex(0x5D564A),
    textMuted = hex(0x857C6C),
    textNeverSaid = hex(0x655D50),
    accent = hex(0xA87547),
    accentHover = hex(0x8A5D36),
    accentDim = hex(0xBB8C66),
    accentGlow = hex(0xA87547, 0x40),
    accentSubtle = hex(0xA87547, 0x18),
    border = hex(0xCDC4B1),
    borderHover = hex(0xB3A98F),
    success = hex(0x1F8A4D),
    error = hex(0xC0392B),
    warning = hex(0xB88600),
    info = hex(0x0B6E9A),
    gradientOverlay1 = hex(0xE8DFCA),
    gradientOverlay2 = hex(0xD4C8AA, 0x20),
)

val LocalLooreColors = staticCompositionLocalOf { DarkLooreColors }
