package org.loore.app.designsystem

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.addPathNodes
import androidx.compose.ui.unit.dp

/**
 * The app's line glyphs, drawn for Loore on a 24-unit grid (no icon library):
 * the counterparts of the iPhone's outline symbols in the tab bar, the Log's
 * footer and menus. Tinted by the `Icon` that shows them.
 */
object LooreGlyphs {
    private fun outline(name: String, vararg paths: String, width: Float = 1.5f): ImageVector {
        val b = ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f)
        for (d in paths) {
            b.addPath(
                pathData = addPathNodes(d),
                stroke = SolidColor(Color.Black),
                strokeLineWidth = width,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            )
        }
        return b.build()
    }

    private fun filled(name: String, vararg paths: String): ImageVector {
        val b = ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f)
        for (d in paths) b.addPath(pathData = addPathNodes(d), fill = SolidColor(Color.Black))
        return b.build()
    }

    private fun dot(cx: Float, cy: Float, r: Float) =
        "M${cx - r},${cy}a$r,$r 0 1,0 ${2 * r},0a$r,$r 0 1,0 ${-2 * r},0z"

    /** A page with lines (Artifacts). */
    val document: ImageVector = outline("document", "M6.5 3h7.5l4 4v14h-11.5z", "M14 3v4h4", "M9 12h6", "M9 15.5h6")

    /** A closed book (Log). */
    val book: ImageVector = outline(
        "book",
        "M6 4.5a1.5 1.5 0 0 1 1.5-1.5h10.5v15h-10.5a1.5 1.5 0 0 0-1.5 1.5z",
        "M6 19.5a1.5 1.5 0 0 0 1.5 1.5h10.5v-3",
    )

    /** Two people (Commons). */
    val people: ImageVector = outline(
        "people",
        "M9 11a3 3 0 1 0 0-6a3 3 0 1 0 0 6z",
        "M3.5 19.5c0-3.2 2.4-5.5 5.5-5.5s5.5 2.3 5.5 5.5",
        "M15.5 5.2a3 3 0 0 1 0 5.6",
        "M17 14.2c2.1.6 3.5 2.6 3.5 5.3",
    )

    /** Three dots in a row (More). */
    val more: ImageVector = filled("more", dot(5f, 12f, 1.6f), dot(12f, 12f, 1.6f), dot(19f, 12f, 1.6f))

    /** Three dots in a column (a card's actions). */
    val kebab: ImageVector = filled("kebab", dot(12f, 5f, 1.7f), dot(12f, 12f, 1.7f), dot(12f, 19f, 1.7f))

    /** A speech bubble with three dots (replies). */
    val replies: ImageVector = ImageVector.Builder("replies", 24.dp, 24.dp, 24f, 24f).apply {
        addPath(
            pathData = addPathNodes("M4 5.5h16v10.5h-9.5l-4.5 3.5v-3.5h-2z"),
            stroke = SolidColor(Color.Black), strokeLineWidth = 1.5f,
            strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
        )
        addPath(pathData = addPathNodes(dot(8.5f, 10.75f, 1f) + dot(12f, 10.75f, 1f) + dot(15.5f, 10.75f, 1f)), fill = SolidColor(Color.Black))
    }.build()

    /** A magnifier (Search). */
    val search: ImageVector = outline("search", "M10.5 17a6.5 6.5 0 1 0 0-13a6.5 6.5 0 1 0 0 13z", "M15.3 15.3l4.7 4.7")

    /** A plus (the Log's Write new entry): the shape of Material's `Add` icon, drawn here as the app has no icon library. */
    val plus: ImageVector = filled("plus", "M19 13h-6v6h-2v-6h-6v-2h6v-6h2v6h6z")

    /** A chevron pointing back. */
    val back: ImageVector = outline("back", "M15 5l-7 7l7 7", width = 1.8f)

    /** A chevron pointing right (rows that open a page). */
    val chevronRight: ImageVector = outline("chevronRight", "M9 5l7 7l-7 7", width = 1.6f)

    /** A clipboard (Paste). */
    /** "Discard draft" in the writing form. */
    val trash: ImageVector = outline(
        "trash", "M4.5 7h15", "M9.5 7V4.5h5V7", "M6.5 7l1 13h9l1-13", "M10 10.5v6", "M14 10.5v6",
    )

    val paste: ImageVector = outline(
        "paste",
        "M9 4.5h-2.5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h11a1 1 0 0 0 1-1v-14a1 1 0 0 0-1-1h-2.5",
        "M9 3h6v3h-6z",
    )

    /** X's logo (Sign in with X), the iPhone's `XLogo` path. */
    val xLogo: ImageVector = filled(
        "xLogo",
        "M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z",
    )

    /** An envelope (Sign in with Email). */
    val envelope: ImageVector = filled(
        "envelope",
        "M3 6.5a1.5 1.5 0 0 1 1.5-1.5h15a1.5 1.5 0 0 1 1.5 1.5v.4l-9 5.6l-9-5.6z",
        "M3 8.9l9 5.6l9-5.6v8.6a1.5 1.5 0 0 1-1.5 1.5h-15a1.5 1.5 0 0 1-1.5-1.5z",
    )
}
