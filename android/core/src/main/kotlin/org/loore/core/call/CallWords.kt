package org.loore.core.call

import org.loore.core.text.JsText
import kotlin.math.abs
import kotlin.math.floor

/**
 * What heard words mean for a live call: the web's `call/words.js`, function
 * by function (docs/LIVE-CALL.md, "Android"). Positions are UTF-16 offsets, as
 * in JavaScript, so both count the same characters of a reply as heard. The
 * tests replay a recording of the web's functions (`CallConformanceTest`).
 */
object CallWords {
    /**
     * INTRODUCED HEURISTIC (as all numbers and lists here, the web's): words
     * that show the person is listening and, on their own, don't stop Loore.
     * "No jo" is not here: a "no" would have to wait for the next word.
     */
    private val AGREEING = listOf(
        "mhm", "mhmm", "mmhm", "mmhmm", "mmmhmm", "mm", "mmm", "m h m", "uhhuh", "aha", "ah", "oh", "yeah", "yea", "yep",
        "yup", "yes", "right", "ok", "okay", "sure", "exactly", "true", "indeed",
        "i see", "i know", "got it", "of course", "makes sense", "go on",
        "thats right", "thats true",
        "jo", "jojo", "to jo", "jasně", "přesně", "přesně tak", "dobře", "ano", "to je pravda",
        "ja", "genau", "klar", "stimmt", "sí", "claro", "vale", "oui", "daccord", "voilà",
    )

    /** Sounds of thinking: they stop nothing and are no answer on their own. */
    private val HESITATING = setOf(
        "um", "umm", "uh", "uhh", "uhm", "er", "erm", "eh", "hm", "hmm", "hmmm", "ehm", "äh", "ähm",
    )
    private val QUIET_WORDS = AGREEING.filter { ' ' !in it }.toSet() + HESITATING
    private val QUIET_PHRASES = AGREEING.filter { ' ' in it }.map { it.split(" ") }

    /** Scripts that put no spaces between words: each character counts as one. */
    private const val UNSPACED = "\\p{Script=Han}\\p{Script=Hiragana}\\p{Script=Katakana}\\p{Script=Thai}" +
        "\\p{Script=Lao}\\p{Script=Khmer}\\p{Script=Myanmar}"
    private const val LETTERS = "(?:(?![$UNSPACED])[\\p{L}\\p{N}\\p{M}])+"

    /** Hyphens and apostrophes join ("uh-huh" and "d'accord" are one word each). */
    private const val JOINS = "’'`´-‐‑"
    private const val JOINING = "[’'`´\\-‐‑]"

    /** JavaScript's `\s`, and what is not. `\z`: its `$`, which stands only at the very end. */
    private const val SPACE = JsText.WS
    private val NOT_SPACE = "[^" + SPACE.drop(1)

    private val word = Regex("[$UNSPACED]\\p{M}*|$LETTERS(?:$JOINING+$LETTERS)*")
    private val sentenceEnd = Regex("[.?!。！？｡؟۔।॥።፧]+[\"'”’»›)\\]」』）]*$SPACE*\\z")
    private val sentenceEnds = Regex("[.!?…]+[\"'”’)\\]]*(?=$SPACE)|\\n+")
    private val anySpace = Regex(SPACE)
    private val anySpaces = Regex("$SPACE+")
    private val anyOther = Regex("$NOT_SPACE|\\z")
    private val lastSpace = Regex("$SPACE$NOT_SPACE*\\z")

    private val spelledMhm = Regex("(^|[^\\p{L}\\p{N}])M H M(?![\\p{L}\\p{N}])")
    private val sentenceBegins = Regex("(?:^|[.?!])$SPACE*\\z")

    /**
     * How a text is written down: where the transcription spells mhm in letters
     * ("M H M"), as the word it was. Everything else stays as it was understood.
     */
    fun asSaid(text: String): String = spelledMhm.replace(text) { match ->
        val before = match.groupValues[1]
        before + if (sentenceBegins.containsMatchIn(text.substring(0, match.range.first) + before)) "Mhm" else "mhm"
    }

    data class Token(val word: String, val start: Int, val end: Int)

    // Words

    /** The words of a text, lower case, without punctuation, and where each begins and ends in it. */
    fun tokens(text: String): List<Token> = word.findAll(text).map { match ->
        val plain = match.value
        Token(
            word = (if (plain.any { it in JOINS }) plain.filterNot { it in JOINS } else plain).lowercase(),
            start = match.range.first,
            end = match.range.last + 1,
        )
    }.toList()

    fun words(text: String): List<String> = tokens(text).map { it.word }

    /** JavaScript's white space. */
    private fun isSpace(c: Char): Boolean = when (c) {
        '\t', '\n', '\u000B', '\u000C', '\r', ' ', '\u00A0', '\u1680', '\u2028', '\u2029', '\u202F', '\u205F',
        '\u3000', '\uFEFF',
        -> true
        else -> c in '\u2000'..'\u200A'
    }

    /** JS `trim()`. */
    fun trimmed(text: String): String = text.trim(::isSpace)

    /** JS `slice(from, to)` for places that may lie outside of the text. */
    private fun slice(text: String, from: Int, to: Int = text.length): String {
        val start = from.coerceIn(0, text.length)
        return text.substring(start, to.coerceIn(start, text.length))
    }

    /** `text` without its first `count` words. */
    fun textFrom(text: String, count: Int): String {
        if (count <= 0) return trimmed(text)
        val tokens = tokens(text)
        return if (count < tokens.size) trimmed(slice(text, tokens[count].start)) else ""
    }

    /** `text` up to there. */
    fun textUntil(text: String, count: Int): String {
        val tokens = tokens(text)
        return trimmed(if (count < tokens.size) slice(text, 0, tokens[maxOf(0, count)].start) else text)
    }

    fun hasWords(text: String): Boolean = word.containsMatchIn(text)

    /** Only sounds of thinking ("um", "hmm"), or nothing. */
    fun onlyHesitation(text: String): Boolean = words(text).all { it in HESITATING }

    private fun List<String>.startsWith(phrase: List<String>) =
        size >= phrase.size && phrase.indices.all { this[it] == phrase[it] }

    /** How many of the first `words` (at least one) are a quiet word or phrase. */
    private fun quietWords(words: List<String>): Int {
        QUIET_PHRASES.firstOrNull { words.startsWith(it) }?.let { return it.size }
        return if (words.first() in QUIET_WORDS) 1 else 0
    }

    /** Whether `words`, the last one perhaps cut, are the beginning of one. */
    private fun mayBecomeQuiet(words: List<String>): Boolean {
        val last = words.size - 1
        fun begins(phrase: List<String>) = words.size <= phrase.size &&
            words.withIndex().all { (k, w) -> if (k == last) phrase[k].startsWith(w) else phrase[k] == w }
        return QUIET_PHRASES.any(::begins) || QUIET_WORDS.any { begins(listOf(it)) }
    }

    /**
     * Whether `text` lets Loore go on speaking: nothing but words that show the
     * person is listening. While the text is still coming (`final` false) its
     * last word may be cut: "ye" waits for "yeah".
     */
    fun letsLooreGoOn(text: String, final: Boolean = true): Boolean {
        var rest = words(text)
        while (rest.isNotEmpty()) {
            val taken = quietWords(rest)
            if (taken == 0) return !final && mayBecomeQuiet(rest)
            rest = rest.drop(taken)
        }
        return true
    }

    // Loore's own voice

    /** How many of `heard`, in order, are found in `spoken` (longest common subsequence). */
    private fun inOrder(heard: List<String>, spoken: List<String>): Int {
        var previous = IntArray(spoken.size + 1)
        for (word in heard) {
            val row = IntArray(spoken.size + 1)
            for (j in 1..spoken.size) {
                row[j] = if (spoken[j - 1] == word) previous[j - 1] + 1 else maxOf(previous[j], row[j - 1])
            }
            previous = row
        }
        return previous[spoken.size]
    }

    /**
     * INTRODUCED HEURISTIC: this share of the heard words, in order, must be
     * what Loore says at that moment for them to be its own voice.
     */
    const val ECHO_SHARE = 0.75

    /**
     * Whether `heard` is Loore's own voice: the words it is saying (`spoken`,
     * the text around the place its voice has reached).
     */
    fun isEcho(heard: String, spoken: String, final: Boolean = true): Boolean {
        var words = words(heard)
        val said = words(spoken)
        val last = words.lastOrNull() ?: return false
        if (said.isEmpty()) return false
        if (!final) {
            // The last word may be cut in the middle.
            if (last !in said && said.any { it.startsWith(last) }) words = words.dropLast(1)
            if (words.isEmpty()) return true
        }
        return inOrder(words, said).toDouble() / words.size >= ECHO_SHARE
    }

    /**
     * `heard` without Loore's own words at its start: a person who begins to
     * speak over the loudspeaker is heard after a piece of the reply. Only a
     * run of at least two words that stands in `spoken` just like that.
     */
    fun withoutEcho(heard: String, spoken: String): String {
        val said = words(spoken)
        val words = words(heard)
        var longest = 0
        for (start in said.indices) {
            var n = 0
            while (n < words.size && start + n < said.size && said[start + n] == words[n]) n += 1
            longest = maxOf(longest, n)
        }
        return if (longest < 2) trimmed(heard) else textFrom(heard, longest)
    }

    /**
     * Whether `text` ends with a sentence's end, in whatever script. Not "…":
     * that is how an unfinished sentence is written.
     */
    fun endsSentence(text: String): Boolean = sentenceEnd.find(text)?.value?.startsWith("..") == false

    // The same sound heard twice

    /**
     * INTRODUCED HEURISTIC: what it costs to take one word for another. A word
     * that begins like it is probably the same one, heard better.
     */
    private fun difference(a: String, b: String): Double {
        if (a == b) return 0.0
        var same = 0
        while (same < a.length && same < b.length && a[same] == b[same]) same += 1
        return if (same >= 2 && same * 2 >= maxOf(a.length, b.length)) 0.5 else 1.0
    }

    private class Found(val skipped: Int, val places: IntArray, val end: Int, val holds: Boolean, val whole: Boolean)

    private const val BOTH: Byte = 1
    private const val OLD_ONE: Byte = 2 // an old word more
    private const val NEW_ONE: Byte = 3 // a new one more

    /**
     * Finds the words `old` at the beginning of `words` (fewest differences).
     * About `skip` of the old ones, the first, were not sent again. Answers how
     * many first ones are not there (`skipped`), for each number of old words how
     * many of the new stand for them (`places`), the end of the last one that was
     * found (`end`), and whether `words` hold them: most of them, and at most one
     * in five, or one, left out.
     */
    private fun findAgain(old: List<String>, words: List<String>, skip: Int): Found {
        val size = minOf(words.size, 2 * old.size + 10)
        val width = size + 1
        fun notThere(count: Int) = if (skip != 0) 0.5 * abs(count - skip) else 0.9 * count
        // Single precision, as the web's Float32Array: ties fall the same way.
        val cost = FloatArray((old.size + 1) * width)
        val from = ByteArray((old.size + 1) * width)
        for (i in 0..old.size) {
            for (j in 0..size) {
                var best = if (j == 0) notThere(i) else Double.POSITIVE_INFINITY
                var way: Byte = 0
                fun take(value: Double, next: Byte) {
                    if (value < best) {
                        best = value
                        way = next
                    }
                }
                if (i > 0 && j > 0) {
                    take(cost[(i - 1) * width + j - 1].toDouble() + difference(old[i - 1], words[j - 1]), BOTH)
                }
                if (i > 0) take(cost[(i - 1) * width + j].toDouble() + 1, OLD_ONE)
                if (j > 0) take(cost[i * width + j - 1].toDouble() + 1, NEW_ONE)
                cost[i * width + j] = best.toFloat()
                from[i * width + j] = way
            }
        }
        val last = old.size * width
        var at = 0
        for (j in 1..size) if (cost[last + j] <= cost[last + at]) at = j
        val places = IntArray(old.size + 1)
        var end = 0
        var i = old.size
        var j = at
        var leftOut = 0
        var same = 0
        places[i] = j
        while (i > 0 && from[i * width + j] != 0.toByte()) {
            val way = from[i * width + j]
            if (way == BOTH && difference(old[i - 1], words[j - 1]) < 1) {
                same += 1
                if (end == 0) end = j
            }
            if (way == OLD_ONE && end != 0) leftOut += 1
            if (way != OLD_ONE) j -= 1
            if (way != NEW_ONE) {
                i -= 1
                places[i] = j
            }
        }
        val found = (old.size - i).toDouble()
        // *skip* comes from the time and may be wrong by a few words. That is no
        // reason to doubt when two or more of the old words were found.
        val isSure = skip == 0 || same >= 2
        return Found(
            skipped = i,
            places = places,
            end = end,
            holds = end > 0 && cost[last + at].toDouble() - (if (isSure) notThere(i) else 0.0) <= found / 2,
            whole = leftOut <= maxOf(1.0, found / 5),
        )
    }

    /**
     * A sentence with a breath in it is heard in pieces, and wrongly; so the
     * sound of its pieces is sent again together with what follows, as one.
     *
     * [olds]: the words of the pieces as they were understood alone. [text]: what
     * was understood of all of it, and of what follows. [final]: false while its
     * words are still coming: until there are more of them than the old ones, the
     * old ones stay, so that nothing that was shown disappears. [skip]: the share
     * of the old words whose sound was not sent again. [inside]: the sound begins
     * inside a sentence: its first two words were understood better before, and stay.
     *
     * Answers the words for each piece from now on, and last the new ones. When
     * `text` doesn't hold the old words, or some of them are missing in it, or it
     * is shorter than they are, they stay and only what is new is added: nothing
     * spoken is lost.
     */
    fun heardAgain(
        olds: List<String>,
        text: String,
        final: Boolean = true,
        skip: Double = 0.0,
        inside: Boolean = skip > 0,
    ): List<String> {
        val old = olds.flatMap(::words)
        val tokens = tokens(text)
        if (tokens.isEmpty()) return olds + ""
        if (old.isEmpty()) return olds + trimmed(text)
        val skipping = floor(skip * old.size + 0.5).toInt() // Math.round
        if (!final && tokens.size <= old.size - skipping) return olds + ""
        val found = findAgain(old, tokens.map { it.word }, skipping)
        if (!found.holds) return olds + trimmed(text)
        val skipped = found.skipped
        val end = found.end
        val added = textFrom(text, end)
        if (!found.whole || tokens.size < old.size - skipped) return olds + added
        fun cut(j: Int) = if (j < tokens.size) tokens[j].start else text.length
        val staying = if (inside) maxOf(skipped, minOf(skipped + 2, old.size - 1)) else skipped
        var count = 0
        val next = olds.map { piece ->
            val first = count
            count += words(piece).size
            if (count <= staying) return@map piece
            val stays = if (first < staying) textUntil(piece, staying - first) else ""
            // What was heard before the first old word belongs to the first piece.
            val place = if (first <= staying) (if (inside) found.places[staying] else 0) else found.places[first]
            val begin = minOf(end, place)
            val heard = trimmed(slice(text, if (begin != 0) cut(begin) else 0, cut(minOf(end, found.places[count]))))
            listOf(stays, heard).filter { it.isNotEmpty() }.joinToString(" ")
        }
        // A last old word that was not found again was understood wrongly, or
        // left out: what stands in its place counts as new.
        return next + added
    }

    // How far Loore's voice has come

    data class Place(val start: Int, val end: Int)

    /** JS `indexOf`: -1 when it isn't there. */
    private fun index(part: String, text: String, from: Int): Int =
        if (from > text.length) -1 else text.indexOf(part, from)

    /**
     * Where each part of the speech stands in the reply, in characters. The
     * parts are read aloud without markdown, so a part that is not found word
     * for word is placed after the one before it.
     */
    fun places(parts: List<String>, reply: String): List<Place> {
        val places = ArrayList<Place>(parts.size)
        var from = 0
        for (part in parts) {
            val text = trimmed(part)
            var start = if (text.isEmpty()) from else index(text, reply, from)
            var end = start + text.length
            if (start < 0) {
                // Found by its first and last words instead.
                val words = text.split(anySpaces)
                val first = index(words.take(2).joinToString(" "), reply, from)
                start = if (first >= 0) first else from + (anyOther.find(slice(reply, from))?.range?.first ?: 0)
                val ending = words.takeLast(2).joinToString(" ")
                val last = index(ending, reply, start)
                end = if (last >= 0 && last - start < text.length * 1.5) last + ending.length else start + text.length
            }
            if (reply.isNotEmpty()) end = minOf(end, reply.length)
            start = minOf(start, end)
            places += Place(start, end)
            from = end
        }
        return places
    }

    /**
     * The characters of the reply that were heard when its voice is at
     * `position` (which part, and how much of it was played): up to the end of
     * the last whole word. `parts`: their texts, null for one not here yet.
     */
    fun charactersHeard(reply: String, parts: List<String?>, position: CallPosition?): Int {
        if (position == null || position.part < 0 || parts.isEmpty()) return 0
        val places = places(parts.filterNotNull(), reply)
        if (places.isEmpty()) return 0
        val place = places[minOf(position.part, places.size - 1)]
        if (position.part >= places.size || position.share >= 1) return place.end
        val at = place.start + floor((place.end - place.start) * maxOf(0.0, position.share)).toInt()
        if (at >= reply.length || anySpace.matches(reply.substring(at, at + 1))) return at
        val space = lastSpace.find(slice(reply, place.start, at)) ?: return place.start
        return place.start + space.range.first
    }

    /**
     * The sentence of `text` that holds the character `at`. A point inside a
     * word or a number ("3.5") ends nothing: a space has to follow.
     */
    fun sentence(text: String, at: Int): String {
        var start = 0
        var sentence = ""
        for (match in sentenceEnds.findAll(text)) {
            val end = match.range.last + 1
            val found = trimmed(text.substring(start, end))
            if (found.isNotEmpty()) sentence = found
            if (at < end && found.isNotEmpty()) return found
            start = end
        }
        return trimmed(text.substring(start)).ifEmpty { sentence }
    }

    /** The last words of a long text, from a word's start. */
    fun tail(text: String, length: Int): String {
        if (text.length <= length) return text
        val cut = text.substring(text.length - length)
        return "… " + slice(cut, (anySpace.find(cut)?.range?.first ?: -1) + 1)
    }
}
