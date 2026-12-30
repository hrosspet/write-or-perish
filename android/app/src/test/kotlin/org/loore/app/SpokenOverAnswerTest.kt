package org.loore.app

import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.DarkLooreColors
import org.loore.app.designsystem.LightLooreColors
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.markdown.LocalTaskToggle
import org.loore.app.markdown.MarkdownStyle
import org.loore.app.markdown.QuotedContent
import org.loore.app.markdown.SpokenOverAnswer
import org.loore.core.model.QuoteData
import org.loore.core.model.QuotedNode
import org.loore.core.model.SpokenOver
import kotlin.math.pow

/** An answer the person spoke over: what was said, then the line, then the rest, whole and dimmer. */
@RunWith(AndroidJUnit4::class)
class SpokenOverAnswerTest {
    @get:Rule
    val compose = createComposeRule()

    private val line = "You spoke here. Loore didn't say the rest:"

    @Test
    fun whatWasSaidAndBelowItTheRest() {
        val ticked = mutableListOf<String>()
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                CompositionLocalProvider(LocalTaskToggle provides { label, _ -> ticked += label }) {
                    SpokenOverAnswer(SpokenOver("I hear **you**.", line, "Three ideas:\n\n- [ ] Sleep")) { text, isNeverSaid ->
                        QuotedContent(text, MarkdownStyle.focal.copy(neverSaid = isNeverSaid), onLink = {})
                    }
                }
            }
        }
        val said = compose.onNodeWithText("I hear you.").assertIsDisplayed().getUnclippedBoundsInRoot()
        val told = compose.onNodeWithText(line).assertIsDisplayed()
            .assert(SemanticsMatcher.keyIsDefined(SemanticsProperties.Heading)).getUnclippedBoundsInRoot()
        val rest = compose.onNodeWithText("Three ideas:").assertIsDisplayed().getUnclippedBoundsInRoot()
        assertTrue("below what was said", told.top > said.bottom && rest.top >= told.bottom)
        assertTrue("a little indented", rest.left > said.left)
        compose.onNodeWithText("☐").performClick()
        assertTrue("nothing is ticked in an answer that is shown in two parts", ticked.isEmpty())
    }

    @Test
    fun nothingWasSaid() {
        compose.setContent {
            LooreTheme(ThemeChoice.LIGHT) {
                SpokenOverAnswer(SpokenOver("", "You spoke before Loore did. It would have said:", "All of it.")) { text, isNeverSaid ->
                    QuotedContent(text, MarkdownStyle.focal.copy(neverSaid = isNeverSaid), onLink = {})
                }
            }
        }
        compose.onNodeWithText("You spoke before Loore did. It would have said:").assertIsDisplayed()
        compose.onNodeWithText("All of it.").assertIsDisplayed()
    }

    @Test
    fun aQuoteOfIt() {
        val quoted = QuotedNode(5, content = "Said. Rest.", username = "ada", spokenOver = SpokenOver("Said.", line, "Rest."))
        compose.setContent {
            LooreTheme(ThemeChoice.DARK) {
                QuotedContent("{quote:5}", MarkdownStyle.focal, onLink = {}, quotes = QuoteData(loaded = true, quotes = mapOf(5 to quoted)))
            }
        }
        compose.onNodeWithTag("quote.card").assertIsDisplayed()
        for (text in listOf("Said.", line, "Rest.")) {
            assertEquals(text, 1, compose.onAllNodesWithText(text, substring = true, useUnmergedTree = true).fetchSemanticsNodes().size)
        }
    }

    /** Dimmer than the answer, and still read with ease: 4.5:1 on the backgrounds it stands on. */
    @Test
    fun theRestCanBeRead() {
        fun light(channel: Float) = if (channel <= 0.03928f) channel / 12.92 else ((channel + 0.055) / 1.055).pow(2.4)
        fun luminance(c: androidx.compose.ui.graphics.Color) = 0.2126 * light(c.red) + 0.7152 * light(c.green) + 0.0722 * light(c.blue)
        for (c in listOf(DarkLooreColors, LightLooreColors)) {
            for (ground in listOf(c.bgDeep, c.bgCard)) {
                val (a, b) = listOf(luminance(c.textNeverSaid), luminance(ground)).sortedDescending()
                assertTrue("${(a + 0.05) / (b + 0.05)}", (a + 0.05) / (b + 0.05) >= 4.5)
            }
        }
    }
}
