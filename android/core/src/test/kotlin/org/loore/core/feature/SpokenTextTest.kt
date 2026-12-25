package org.loore.core.feature

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.random.Random

private const val HEADING = "# 2026-12-25 07:00:00 Voice note"

/** A recording's words come into a box that the person can already change (port of the web's `lateWords.test.js`). */
class SpokenTextTest {
    private data class Put(val text: String, val moved: Boolean = false)

    /** The recording was begun with [typed] in the box, and its text was [had] when the person left the [box] so. */
    private fun put(box: String, has: String, typed: String = "", had: String = ""): Put {
        val spoken = SpokenText(typed)
        if (had.isNotEmpty()) spoken.put(had, typed)
        return Put(spoken.put(has, box), spoken.moved)
    }

    @Test
    fun nothingWasChangedInTheBox() {
        fun becomes(what: String, typed: String, had: String, has: String, text: String) {
            val box = if (had.isEmpty()) typed else SpokenText(typed).put(had, typed)
            assertEquals(what, Put(text), put(box, has, typed, had))
        }
        becomes("the first words", "", "", "one", "one")
        becomes("the first words, after a typed text", "Typed.", "", "one", "Typed.\n\none")
        becomes("after a typed line that was ended", "Typed.\n", "", "one", "Typed.\n\none")
        becomes("after a typed text with an empty line", "Typed.\n\n", "", "one", "Typed.\n\none")
        becomes("the next words", "Typed.", "one", "one\n\ntwo", "Typed.\n\none\n\ntwo")
        becomes("words between two others", "Typed.", "one\n\nthree", "one\n\ntwo\n\nthree", "Typed.\n\none\n\ntwo\n\nthree")
        becomes("words before the first ones", "Typed.", "two", "one\n\ntwo", "Typed.\n\none\n\ntwo")
        becomes("the same words again", "Typed.", "one", "one", "Typed.\n\none")
        becomes("said twice", "", "Yes.\n\nYes.", "Yes.\n\nNo.\n\nYes.\n\nYes.", "Yes.\n\nNo.\n\nYes.\n\nYes.")
        becomes("the finished text with its heading", "Typed.", "one", "$HEADING\n\none\n\ntwo", "Typed.\n\n$HEADING\n\none\n\ntwo")
        becomes("nothing was said", "", "", "$HEADING\n\n", "$HEADING\n\n")
        becomes("another text than before", "Typed.", "one", "won\n\ntwo", "Typed.\n\nwon\n\ntwo")
        becomes("no text at all any more", "Typed.", "one", "", "Typed.\n\none")
    }

    private val first = "I walked to the river in the morning, before it rained."
    private val second = "Then I met an old friend, and we talked for an hour about the summer."
    private val had = "$first\n\n$second"
    private val late = "$first\n\nNobody else was there.\n\n$second"

    @Test
    fun aCorrectionStaysAndTheNextWordsComeAfterTheText() {
        val box = had.replace("river", "lake")
        assertEquals(Put("$box\n\nIt was good."), put(box, "$had\n\nIt was good.", had = had))
        assertEquals("typed on", Put("$had Typed on.\n\nNext."), put("$had Typed on.\n", "$had\n\nNext.", had = had))
    }

    @Test
    fun whatWasTypedBeforeTheFirstWordsCameStays() {
        assertEquals(Put("Typed while I spoke.\n\none"), put("Typed while I spoke.", "one"))
        assertEquals(Put("Typed. And on.\n\none"), put("Typed. And on.", "one", typed = "Typed."))
    }

    @Test
    fun wordsBetweenTwoOthersComeToTheirPlace() {
        val changes = mapOf<String, (String) -> String>(
            "changed elsewhere" to { "Before. ${it.replace("summer", "winter")} After." },
            "changed right before it" to { it.replace("before it rained", "before the rain") },
            "changed right after it" to { it.replace("Then I met", "I met") },
            "typed right after it" to { it.replace(second, "And this. $second") },
        )
        for ((what, change) in changes) assertEquals(what, Put(change(late)), put(change(had), late, had = had))
    }

    @Test
    fun theyComeToTheEndWhenThePlaceCannotBeTold() {
        val boxes = mapOf(
            "changed on both sides" to had.replace("it rained", "the rain").replace("Then I", "I"),
            "the empty line is gone" to had.replace("\n\n", " "),
            "a paragraph is gone" to second,
            "the place is there twice" to "$had\n\n$had",
        )
        for ((what, box) in boxes) {
            assertEquals(what, Put("$box\n\nNobody else was there.", moved = true), put(box, late, had = had))
        }
        assertEquals(
            "those for the end come after those that lost their place",
            "$second\n\nNobody else was there.\n\nLast.", put(second, "$late\n\nLast.", had = had).text,
        )
    }

    @Test
    fun wordsBeforeTheFirstOnesComeAfterWhatWasTypedBefore() {
        fun early(box: String) = put(box, "Early.\n\n$had", typed = "Typed.", had = had)
        val changed = had.replace("I walked", "We walked")
        assertEquals(Put("Typed.\n\nEarly.\n\n$changed"), early("Typed.\n\n$changed"))
        // Also when that was changed, or they were; not both.
        assertEquals(Put("Typed again.\n\nEarly.\n\n$had"), early("Typed again.\n\n$had"))
        assertEquals(Put("Typed again.\n\nSo $had\n\nEarly.", moved = true), early("Typed again.\n\nSo $had"))
    }

    @Test
    fun anEmptiedBoxGetsOnlyWhatComes() {
        assertEquals("nothing to explain", Put("Nobody else was there."), put("", late, typed = "Typed.", had = had))
        assertEquals(Put("Anew.\n\nNext."), put("Anew.", "$had\n\nNext.", typed = "Typed.", had = had))
    }

    @Test
    fun theHeadingOfTheFinishedTextStandsAboveItsWordsOrNowhere() {
        val has = "$HEADING\n\n$had"
        val corrected = had.replace("I walked", "We walked")
        assertEquals(Put("$HEADING\n\n$corrected"), put(corrected, has, had = had))
        assertEquals(Put("Typed!\n\n$corrected"), put("Typed!\n\n$corrected", has, typed = "Typed.", had = had))
        assertEquals(Put("Typed.\n\n"), put("Typed.\n\n", has, typed = "Typed.", had = had))
        assertEquals(Put(""), put("", has, had = had))
    }

    @Test
    fun aTextThatIsAnotherOneThanBeforeIsOnlyAddedTo() {
        assertEquals(
            Put("$first Typed.\n\nOther words.", moved = true), put("$first Typed.", "$second\n\nOther words.", had = had),
        )
    }

    /** "Discard draft" while it records: what was written goes, what was said so far stays. */
    @Test
    fun discardedIsOnlyWhatWasWritten() {
        val spoken = SpokenText("Typed.")
        spoken.put("One.\n\nThree.", "Typed.")
        spoken.put("One.\n\nTwo.\n\nThree.", "Typed. One. Three.")
        assertTrue(spoken.moved)
        assertEquals("One.\n\nTwo.\n\nThree.", spoken.discardWritten())
        assertEquals("One.\n\nTwo.\n\nThree.\n\nFour.", spoken.put("One.\n\nTwo.\n\nThree.\n\nFour.", "One.\n\nTwo.\n\nThree."))
        assertEquals("nothing is elsewhere any more", false, spoken.moved)
        assertEquals("", SpokenText("Typed.").discardWritten())
    }

    /** The recording goes on elsewhere after all: the box is as the person last left it. */
    @Test
    fun theBoxWithoutTheRecording() {
        val spoken = SpokenText("Typed.")
        assertEquals("Typed.", spoken.without("Typed."))
        spoken.put("One.", "Typed.")
        assertEquals("Typed.", spoken.without("Typed.\n\nOne."))
        // Written on in it: nothing of that goes.
        assertEquals("Typed.\n\nOne. Ask Jana.", spoken.without("Typed.\n\nOne. Ask Jana."))
        spoken.put("One.\n\nTwo.", "Typed.\n\nOne. Ask Jana.")
        assertEquals("Typed.\n\nOne. Ask Jana.", spoken.without("Typed.\n\nOne. Ask Jana.\n\nTwo."))
    }

    /** Paragraphs come in any order, and the person changes the box in between. */
    @Test
    fun whateverComesWhenNothingIsLostDoubledOrOutOfOrder() {
        var changedRuns = 0
        var placed = 0
        for (seed in 1..600) {
            val random = Random(seed)
            val typed = listOf("", "Typed before.", "Typed before.\n", "Typed\n\n").random(random)
            val said = List(random.nextInt(2, 8)) { "[$it] ${"some words said here ".repeat(random.nextInt(4))}$it." }
            val there = sortedSetOf<Int>()
            val spoken = SpokenText(typed)
            var box = typed
            var changes = 0
            while (there.size < said.size) {
                if (box.isNotEmpty() && random.nextBoolean()) {
                    // The person types something, or puts it over a piece of the text.
                    val from = random.nextInt(box.length + 1)
                    val to = if (random.nextInt(10) < 7) from else minOf(box.length, from + random.nextInt(60))
                    box = box.replaceRange(from, to, "<${changes++}>")
                    continue
                }
                val come = said.indices.filter { it !in there && random.nextInt(10) < 4 }
                there += come
                val whole = spoken.put(there.joinToString("\n\n") { said[it] }, box)
                assertTrue("seed $seed: each letter of the box, in its order", box.isIn(whole))
                for (n in come) assertEquals("seed $seed: [$n] once", 2, whole.split("[$n]").size)
                if (come.isNotEmpty() && come.first() < there.last() && changes > 0 && !spoken.moved) placed++
                box = whole
            }
            if (changes > 0) changedRuns++ else {
                val start = if (typed.isEmpty()) "" else typed.trimEnd() + "\n\n"
                assertEquals("seed $seed", start + said.joinToString("\n\n"), box)
            }
            if (!spoken.moved) {
                val order = Regex("""\[(\d+)]""").findAll(box).map { it.groupValues[1].toInt() }.toList()
                assertEquals("seed $seed", order.sorted(), order)
            }
        }
        // The runs were of the kind that is asked about.
        assertTrue("$changedRuns", changedRuns > 300)
        assertTrue("$placed", placed > 50)
    }

    private fun String.isIn(whole: String): Boolean {
        var at = 0
        for (letter in this) {
            at = whole.indexOf(letter, at) + 1
            if (at == 0) return false
        }
        return true
    }
}
