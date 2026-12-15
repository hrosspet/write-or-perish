package org.loore.core.feature

import org.loore.core.nav.AppRoute
import org.loore.core.state.DevicePrefs
import org.loore.core.state.PrefKey

/**
 * The home cards by purpose (port of `HomePurpose`, #436): Reflect and
 * Glean, each with a Voice / Text switch that only chooses the mode,
 * remembered per card on this device (`home.reflectMode`,
 * `home.gleanMode`), Voice until the person picks Text.
 */
enum class HomePurpose(val title: String, val description: String, val modeKey: String) {
    REFLECT("Reflect", "Talk it through with Loore.", PrefKey.HOME_REFLECT_MODE),
    GLEAN("Glean", "Reflect, and Loore gleans for you.", PrefKey.HOME_GLEAN_MODE);

    enum class Mode(val raw: String, val title: String, val phrase: String) {
        VOICE("voice", "Voice", "by voice"),
        TEXT("text", "Text", "in text"),
    }

    /** The remembered mode; nothing stored, or a value this app does not know, is Voice. */
    fun mode(prefs: DevicePrefs): Mode = Mode.entries.firstOrNull { it.raw == prefs.string(modeKey) } ?: Mode.VOICE

    fun setMode(prefs: DevicePrefs, mode: Mode) = prefs.setString(modeKey, mode.raw)

    /** What the card opens in [mode]: Voice or Text mode, with `glean` for the Glean card. */
    fun route(mode: Mode): AppRoute = when (mode) {
        Mode.VOICE -> AppRoute.Voice(glean = this == GLEAN)
        Mode.TEXT -> AppRoute.TextMode(glean = this == GLEAN)
    }

    /** What a screen reader says the card opens. */
    fun openLabel(mode: Mode) = "$title ${mode.phrase}"

    companion object {
        const val HEADING = "What's on your mind?"
    }
}
