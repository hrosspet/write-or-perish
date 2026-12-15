package org.loore.core.state

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * Light/dark choice (port of `ThemeManager`): per device, stored under the
 * web's key `loore_theme`. Until the person chooses, the system setting wins;
 * once chosen there is no "system" option again, as on the web.
 */
class ThemeManager(private val prefs: DevicePrefs, forced: String? = null) {
    enum class Choice(val raw: String) { LIGHT("light"), DARK("dark") }

    private val forcedChoice = Choice.entries.firstOrNull { it.raw == forced }
    private val _choice = MutableStateFlow(forcedChoice ?: stored())
    /** Null follows the system. */
    val choice: StateFlow<Choice?> = _choice.asStateFlow()

    private fun stored() = Choice.entries.firstOrNull { it.raw == prefs.string(PrefKey.THEME) }

    fun isLight(systemIsLight: Boolean): Boolean = when (_choice.value) {
        Choice.LIGHT -> true
        Choice.DARK -> false
        null -> systemIsLight
    }

    /** The "Light mode" switch: flips whatever shows now and remembers it. */
    fun toggle(systemIsLight: Boolean) = set(if (isLight(systemIsLight)) Choice.DARK else Choice.LIGHT)

    fun set(choice: Choice) {
        _choice.value = choice
        prefs.setString(PrefKey.THEME, choice.raw)
    }

    fun forget() {
        _choice.value = forcedChoice
        prefs.remove(PrefKey.THEME)
    }
}
