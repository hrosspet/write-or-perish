package org.loore.app

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.navigation.TAB_LABEL_MAX_FONT_SCALE
import org.loore.app.navigation.TabLabel
import org.loore.app.navigation.tabLabelFontScale

/**
 * Found on the first emulator run: at the largest font size (200 %) the tab
 * labels broke inside words ("Artifac / ts"). A label now follows the font
 * size up to a cap and stays on one line in a fifth of a 360 dp phone.
 */
@RunWith(AndroidJUnit4::class)
class TabLabelTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun theLongestLabelStaysOnOneLineAtTheLargestFontSize() {
        compose.setContent {
            val density = LocalDensity.current
            CompositionLocalProvider(LocalDensity provides Density(density.density, 2.0f)) {
                LooreTheme(ThemeChoice.DARK) {
                    Box(Modifier.width(72.dp)) { TabLabel("Artifacts") }
                }
            }
        }
        val layouts = mutableListOf<TextLayoutResult>()
        val node = compose.onNodeWithText("Artifacts").fetchSemanticsNode()
        node.config.getOrNull(SemanticsActions.GetTextLayoutResult)?.action?.invoke(layouts)
        val layout = layouts.single()
        // Robolectric does not measure glyphs, so whether the word fits is checked on the emulator
        // (README device checklist); here: one line, and the capped font size.
        assertEquals(1, layout.lineCount)
        assertEquals(11f * TAB_LABEL_MAX_FONT_SCALE, layout.layoutInput.density.fontScale * 11f, 0.01f)
    }

    @Test
    fun labelsFollowTheFontSizeUpToTheCap() {
        assertEquals(1.0f, tabLabelFontScale(1.0f))
        assertEquals(1.15f, tabLabelFontScale(1.15f))
        assertEquals(TAB_LABEL_MAX_FONT_SCALE, tabLabelFontScale(2.0f))
    }
}
