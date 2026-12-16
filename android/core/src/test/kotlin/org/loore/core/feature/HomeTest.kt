package org.loore.core.feature

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import org.loore.core.nav.AppRoute
import org.loore.core.state.InMemoryPrefs
import org.loore.core.state.PrefKey

/** Port of `HomeCardModeTests`: each card remembers its own mode, Voice until Text is picked. */
class HomeCardModeTest {
    private val prefs = InMemoryPrefs()

    @Test
    fun eachCardStartsOnVoice() {
        assertEquals(HomePurpose.Mode.VOICE, HomePurpose.REFLECT.mode(prefs))
        assertEquals(HomePurpose.Mode.VOICE, HomePurpose.GLEAN.mode(prefs))
        assertNull("reading the default stores nothing", prefs.string(PrefKey.HOME_REFLECT_MODE))
    }

    @Test
    fun eachCardRemembersItsOwnMode() {
        HomePurpose.REFLECT.setMode(prefs, HomePurpose.Mode.TEXT)
        assertEquals(HomePurpose.Mode.TEXT, HomePurpose.REFLECT.mode(prefs))
        assertEquals("Glean keeps its own choice", HomePurpose.Mode.VOICE, HomePurpose.GLEAN.mode(prefs))
        HomePurpose.GLEAN.setMode(prefs, HomePurpose.Mode.TEXT)
        HomePurpose.REFLECT.setMode(prefs, HomePurpose.Mode.VOICE)
        assertEquals(HomePurpose.Mode.VOICE, HomePurpose.REFLECT.mode(prefs))
        assertEquals(HomePurpose.Mode.TEXT, HomePurpose.GLEAN.mode(prefs))
    }

    @Test
    fun theKeysAndStoredValues() {
        assertEquals("home.reflectMode", HomePurpose.REFLECT.modeKey)
        assertEquals("home.gleanMode", HomePurpose.GLEAN.modeKey)
        HomePurpose.GLEAN.setMode(prefs, HomePurpose.Mode.TEXT)
        assertEquals("text", prefs.string("home.gleanMode"))
        assertNull(prefs.string("home.reflectMode"))
    }

    @Test
    fun anUnknownStoredValueMeansVoice() {
        prefs.setString(PrefKey.HOME_GLEAN_MODE, "Video")
        assertEquals(HomePurpose.Mode.VOICE, HomePurpose.GLEAN.mode(prefs))
    }

    @Test
    fun theCardOpensItsRememberedMode() {
        assertEquals(AppRoute.Voice(glean = false), HomePurpose.REFLECT.route(HomePurpose.REFLECT.mode(prefs)))
        assertEquals(AppRoute.Voice(glean = true), HomePurpose.GLEAN.route(HomePurpose.GLEAN.mode(prefs)))
        HomePurpose.REFLECT.setMode(prefs, HomePurpose.Mode.TEXT)
        HomePurpose.GLEAN.setMode(prefs, HomePurpose.Mode.TEXT)
        assertEquals(AppRoute.TextMode(glean = false), HomePurpose.REFLECT.route(HomePurpose.REFLECT.mode(prefs)))
        assertEquals(AppRoute.TextMode(glean = true), HomePurpose.GLEAN.route(HomePurpose.GLEAN.mode(prefs)))
    }

    @Test
    fun screenReadersHearWhatTheCardOpens() {
        assertEquals("Reflect by voice", HomePurpose.REFLECT.openLabel(HomePurpose.Mode.VOICE))
        assertEquals("Reflect in text", HomePurpose.REFLECT.openLabel(HomePurpose.Mode.TEXT))
        assertEquals("Glean by voice", HomePurpose.GLEAN.openLabel(HomePurpose.Mode.VOICE))
        assertEquals("Glean in text", HomePurpose.GLEAN.openLabel(HomePurpose.Mode.TEXT))
        assertEquals(listOf("Voice", "Text"), HomePurpose.Mode.entries.map { it.title })
    }
}
