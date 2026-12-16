@file:OptIn(ExperimentalTextApi::class)

package org.loore.app.designsystem

import androidx.compose.ui.text.ExperimentalTextApi
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontVariation
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import org.loore.app.R

/**
 * The bundled typefaces (SIL OFL; the licences ship as assets), the same files
 * as the iPhone's (`DesignSystem/Typography.swift`):
 * - Cormorant Garamond, a variable font: headings, page titles, dialog titles;
 * - Outfit, static faces: interface text, with Compose's synthetic slant for
 *   italics (Outfit has no italic face, as on the web);
 * - the system serif for reading text (§3.33), a monospace font for code.
 * Sizes are the web's rem values at 16 per rem, in `sp`, so they follow the
 * person's font size.
 */
object LooreFonts {
    private fun cormorant(weight: Int, italic: Boolean) = Font(
        if (italic) R.font.cormorant_garamond_italic_vf else R.font.cormorant_garamond_vf,
        weight = FontWeight(weight),
        style = if (italic) FontStyle.Italic else FontStyle.Normal,
        variationSettings = FontVariation.Settings(FontVariation.weight(weight)),
    )

    val serif: FontFamily = FontFamily(
        listOf(300, 400, 500, 600, 700).map { cormorant(it, italic = false) } +
            listOf(300, 400, 500).map { cormorant(it, italic = true) },
    )

    val sans: FontFamily = FontFamily(
        Font(R.font.outfit_extra_light, FontWeight.ExtraLight),
        Font(R.font.outfit_light, FontWeight.Light),
        Font(R.font.outfit_regular, FontWeight.Normal),
        Font(R.font.outfit_medium, FontWeight.Medium),
        Font(R.font.outfit_semi_bold, FontWeight.SemiBold),
        Font(R.font.outfit_bold, FontWeight.Bold),
    )

    /** Long stored text: the system serif (the web's Newsreader is not bundled; the iPhone uses New York). */
    val reading: FontFamily = FontFamily.Serif
    val mono: FontFamily = FontFamily.Monospace
}

/** Text styles (map A §5.2). */
object LooreType {
    fun serif(size: Float, weight: FontWeight = FontWeight.Light, italic: Boolean = false) = TextStyle(
        fontFamily = LooreFonts.serif,
        fontSize = size.sp,
        fontWeight = weight,
        fontStyle = if (italic) FontStyle.Italic else FontStyle.Normal,
    )

    fun sans(size: Float, weight: FontWeight = FontWeight.Light, italic: Boolean = false) = TextStyle(
        fontFamily = LooreFonts.sans,
        fontSize = size.sp,
        fontWeight = weight,
        fontStyle = if (italic) FontStyle.Italic else FontStyle.Normal,
    )

    /** Letter spacing given in points at a size, as the iPhone's `tracking`. */
    fun tracking(points: Float, size: Float): TextUnit = (points / size).em

    /** Page titles: serif 300, 2rem. */
    val pageTitle = serif(32f)
    /** Home hero "What's on your mind?": serif 300, 1.8rem on a phone. */
    val hero = serif(28.8f)
    /** Dialog titles: serif 400, 1.4rem. */
    val dialogTitle = serif(22.4f, FontWeight.Normal)
    /** Card titles (Home cards): serif 1.5rem. */
    val cardTitle = serif(24f, FontWeight.Normal)
    /** Body: sans 300, .92rem. */
    val body = sans(14.7f)
    /** Larger reading text: sans 300, 1.05rem. */
    val bodyLarge = sans(16.8f)
    /** Menu rows and nav links: sans 300, .85rem. */
    val menu = sans(13.6f)
    /** Buttons: sans 400, .9rem. */
    val button = sans(14.4f, FontWeight.Normal)
    /** Meta, footers: sans 300, .75rem. */
    val meta = sans(12f)
    /** Eyebrow labels: sans, .7rem, upper case, wide tracking. */
    val eyebrow = sans(11.2f, FontWeight.Normal)
    /** Tags: .65rem upper case. */
    val tag = sans(10.4f, FontWeight.Normal)
    /** Wordmark "LOORE": serif 300, 1.1rem, tracking .35em. */
    val wordmark = serif(17.6f)
}
