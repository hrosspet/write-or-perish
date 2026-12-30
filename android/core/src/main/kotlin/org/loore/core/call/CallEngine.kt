package org.loore.core.call

/**
 * The rules of a live call (docs/LIVE-CALL.md) as a state machine: the web's
 * `call/engine.js`, function by function, with the same names. Events go in,
 * commands come out; nothing here knows a phone. `CallConformanceTest`
 * replays what the web's engine did. After a change to engine.js, port it here.
 *
 * Words used here:
 * - segment: a stretch of the person's sound between two pauses, numbered from 1
 * - entry: what the person says until Loore's voice begins, one entry in the thread
 * - reply: Loore's answer to the entry as it was at the last pause
 * - begun: Loore's voice has started on the reply. Until then the person can go
 *   on with the same entry, and the reply is dropped.
 *
 * [clock]: the time in ms. [position]: how far Loore's voice has come.
 */
class CallEngine(
    private val clock: () -> Double,
    private val position: () -> CallPosition? = { null },
    private val keyPrefix: String = "",
    parentId: Int? = null,
) {
    // What it remembers

    /** The words of some segments, in their order. */
    private class SegmentWords {
        private val texts = LinkedHashMap<Int, String>()
        val numbers: List<Int> get() = texts.keys.toList()
        val values: List<String> get() = texts.values.toList()
        val joined: String get() = texts.values.filter { it.isNotEmpty() }.joinToString(" ")
        operator fun get(number: Int): String? = texts[number]
        operator fun set(number: Int, text: String) {
            texts[number] = text
        }
    }

    private data class Known(val olds: List<String>, val own: String, val final: Boolean)

    /** Where Loore's voice was when a segment ended, and for how long (ms) it had gone on since then. */
    private class Place(val at: CallPosition?, val more: Double)

    private class Segment(val number: Int, val startedAt: Double, again: Again, var sure: Boolean) {
        var endedAt: Double? = null
        var committedAt: Double? = null
        var wordAt = 0.0
        var text = ""
        var final = false
        var lost = false
        var closed = false
        var aside = false
        var echo = false
        var unheard = false
        var settled = false
        var from: Reply? = null
        var fromCharacter = 0
        var spoken: String? = null
        var again: List<Int> = again.numbers.toList()
        val skip = again.skip
        val inside = again.inside
        var stopped = false
        var fixed: String? = null
        var resent = false
        var isKept = false // begun before the server had answered the start
        var place: Place? = null
        var known: Known? = null
        var shares: List<String> = emptyList()
    }

    /** The segments whose sound is sent again before the next one. */
    private class Again {
        val numbers = ArrayDeque<Int>()
        var skip = 0.0
        var inside = false // the sentence began before that
    }

    private class Posting(val key: String, val segments: List<Int>, val words: SegmentWords, val missing: Boolean) {
        var trouble = false
    }

    private class Entry {
        var segments: List<Int> = emptyList() // in the order they were said
        var id: Int? = null // in the thread
        var saved: List<Int> = emptyList() // the segments the thread has

        /** The words of each segment that the last turn had, and the thread has. */
        var sentWords = SegmentWords()
        var savedWords = SegmentWords()
        var nothing = 0 // sounds in a row that brought no new word
        var owed = false // its reply was dropped, so it has to be sent again
        var unused = 0 // replies nobody heard: dropped, or "[listening]"
        var listening = false // the model waits for the rest
        var silentSent = false
        var posting: Posting? = null // the turn on its way
        var kept = false // closed: its recording was handed over
    }

    private class Part(val url: String, val seconds: Double?, val text: String)

    private class Reply(val key: String, val askedAt: Double) {
        var id: Int? = null
        var text = ""
        var atStop = false // Loore says that it prepares a change at Stop
        var then: String? = null // after it live is over
        val parts = ArrayList<Part?>()
        var loaded = 0
        var played = 0
        var begun = false
        var soundAt: Double? = null
        var done = false
        var error: String? = null
        var finishedAt: Double? = null
        var heard: Int? = null

        val partTexts: List<String?> get() = parts.map { it?.text }

        fun slice(from: Int, to: Int = text.length): String {
            val start = from.coerceIn(0, text.length)
            return text.substring(start, to.coerceIn(start, text.length))
        }
    }

    private class Ending(var reason: CallEndReason, val message: String?, val code: String?, val at: Double) {
        /** The reply to Stop is asked for. */
        var stop = false

        /** Nothing is unanswered or promised: only Loore's closing turn is asked for. */
        var isEmpty = false

        /** The turn that asks for it. */
        var key: String? = null
        var sentAt = 0.0
    }

    private class Break(val since: Double, val until: Double)

    private var now = clock()
    private var out = ArrayList<CallCommand>()

    private var muted = false
    private var microphone = true
    private var blocked: String? = null // the microphone is refused: what to do
    private var wordless = 0 // sounds without a word while Loore spoke
    private var alarmAt: Double? = null // the last time Loore's voice, or a noise, was taken for the person's
    private val stops = ArrayList<Boolean>() // Loore held by the voice alone: whether each was right
    private var noEcho = false // Loore's voice doesn't come back through the microphone
    private var offlineSince: Double? = null
    private var starting = false // the server has not answered the start yet
    private var startedAt = 0.0 // since when the sound kept until then is being sent
    private var lastOffline: Break? = null // the break before
    private var isQuieter = false
    private var isHeld = false

    private var voice = false
    private var voiceSince = now
    private var isSure = false // that it is a voice
    private var sureSince = now
    private var voiceEndedAt = now
    private var dip = 0.0 // the voice may be over already (see tick)
    private var lastWordAt = 0.0
    private var lastActivity = now

    private var current = 1
    private val segments = java.util.TreeMap<Int, Segment>()

    private var parentId = parentId
    private var entry = Entry()
    private var reply: Reply? = null
    private var lastReply: Reply? = null
    private var turns = 0
    private var passedAt = now // the last answer was heard, or stopped
    private var heldSince = now // and was asked for: the running recording has all since

    private var promised = false // Loore said it will prepare a change at Stop
    private var plain: CallAlone? = null // why the recording is to go on alone
    private var stopAt: Double? = null // Stop was pressed then; the answer is said to its end

    private var note: String? = null // what went wrong with the last reply
    private var ending: Ending? = null
    private var over: CallOver? = null

    private fun command(command: CallCommand) {
        out += command
    }

    private val loose: List<Segment> get() = segments.values.filter { !it.closed }

    // The entry's words

    /** A segment's own words: without what Loore was saying at its start. */
    private fun ownWords(segment: Segment): String {
        val spoken = segment.spoken
        return if (spoken.isNullOrEmpty()) CallWords.trimmed(segment.text) else CallWords.withoutEcho(segment.text, spoken)
    }

    /**
     * The words each of these segments has. The sound of some was sent again
     * with the segment after them: then its words take the place of theirs.
     */
    private fun wordsBySegment(numbers: List<Int>): SegmentWords {
        val words = SegmentWords()
        for (n in numbers) {
            val segment = segments[n] ?: continue
            val fixed = segment.fixed
            if (segment.closed && !segment.settled && fixed != null) {
                words[n] = fixed
                continue
            }
            val own = ownWords(segment)
            // One before it may stand in the entry before this one, or have its
            // words from the recording by now: then they are as they were.
            val before = segment.again.mapNotNull { m -> (segments[m]?.fixed ?: words[m])?.let { m to it } }
            if (before.isEmpty()) {
                words[n] = own
                continue
            }
            val known = Known(before.map { it.second }, own, segment.final && !segment.lost)
            if (segment.known != known) {
                segment.known = known
                segment.shares = CallWords.heardAgain(
                    known.olds, own, final = known.final, skip = segment.skip, inside = segment.inside,
                )
            }
            before.forEachIndexed { i, (m, _) ->
                if (words[m] != null && segments[m]?.fixed == null) words[m] = segment.shares[i]
            }
            words[n] = segment.shares[before.size]
        }
        return words
    }

    private fun textOf(numbers: List<Int>): String = wordsBySegment(numbers).joined

    /** What this segment says that was not said before it. */
    private fun newWords(segment: Segment): String {
        if (segment.again.isEmpty()) return ownWords(segment)
        val number = segment.number
        return wordsBySegment(entry.segments.filter { it < number } + number)[number] ?: ""
    }

    /**
     * The entry's words that are not among the `known` ones. The same words,
     * understood better since, say nothing new; a segment's last word may come late.
     */
    private fun unknownWords(known: SegmentWords): String {
        val words = wordsBySegment(entry.segments)
        fun count(text: String) = CallWords.words(text).size
        fun after(old: String, text: String) =
            if (count(text) > count(old)) CallWords.heardAgain(listOf(old), text)[1] else ""
        val all = words.joined
        val before = known.joined
        val last = after(before, all)
        if (count(all) - count(before) <= count(last)) return last
        // Some of the new ones stand between the known ones.
        return words.numbers.map { n ->
            val text = words[n] ?: ""
            known[n]?.let { after(it, text) } ?: text
        }.filter { it.isNotEmpty() }.joinToString(" ")
    }

    /** Sounds of thinking are written down but don't ask for a reply. */
    private val hasNewWords: Boolean get() = !CallWords.onlyHesitation(unknownWords(entry.sentWords))

    // Time

    /**
     * Sound that holds no words: a fan that was switched on, a street. A voice
     * that begins while it goes on counts from there.
     */
    private val isNoise: Boolean
        get() = voice && offlineSince == null &&
            now - maxOf(maxOf(voiceSince, lastWordAt, if (isSure) sureSince else 0.0), startedAt, keptWordAt(current)) >
            CallRules.NOISE_MS

    /** Since when the person has said nothing. */
    private val quietSince: Double
        get() = when {
            !voice -> voiceEndedAt
            isNoise -> maxOf(voiceSince, lastWordAt)
            else -> now
        }
    private val quietFor: Double get() = now - quietSince

    /** The segment's words may still come. */
    private fun isWaiting(segment: Segment, patience: Double? = null): Boolean {
        if (segment.closed || segment.final) return false
        val committedAt = segment.committedAt ?: return !isNoise
        val enough = if (CallWords.endsSentence(segment.text)) CallRules.SENTENCE_END_MS else CallRules.LAST_WORD_MS
        if (ending == null && !segment.resent && segment.wordAt > committedAt && now - segment.wordAt >= enough &&
            // Of the sound that was sent again only the old words may be there.
            CallWords.hasWords(newWords(segment))
        ) {
            return false
        }
        if (patience != null) return now - committedAt < patience
        val offline = offlineSince ?: return now - waitsSince(segment, committedAt) < CallRules.LAST_WORDS_MS
        return starting || now - offline < CallRules.OFFLINE_MS || now - committedAt < CallRules.PAUSE_MS
    }

    /**
     * Sent once more after a break: its words come one after another again, and
     * the connection may stop in the middle of them. Only the service can say
     * which was the last one.
     */
    private fun waitsSince(segment: Segment, committedAt: Double): Double =
        maxOf(committedAt, if (segment.resent) segment.wordAt else 0.0, keptWordAt(segment.number))

    /**
     * When the last word came of what was kept until the start was answered, up to this
     * segment: much sound at once is understood for some seconds, and what is said meanwhile
     * waits behind it.
     */
    private fun keptWordAt(number: Int): Double =
        loose.filter { it.isKept && it.number <= number }.maxOfOrNull { it.wordAt } ?: 0.0

    private fun isLongEnough(segment: Segment): Boolean = CallWords.hasWords(newWords(segment)) ||
        (segment.endedAt ?: now) - segment.startedAt >= CallRules.UNHEARD_SOUND_MS

    /**
     * Not one word since the commit, and that for so long: the connection has
     * stopped, though nothing says so yet.
     */
    private fun isLate(segment: Segment): Boolean {
        val committedAt = segment.committedAt ?: return false
        return (segment.resent || segment.wordAt <= committedAt) &&
            now - waitsSince(segment, committedAt) >= CallRules.LAST_WORDS_MS
    }

    /**
     * Words of this segment were lost, most likely with the connection; only its
     * recording has them.
     */
    private fun isMissing(segment: Segment): Boolean = (
        segment.lost || segment.unheard || (!segment.final && (offlineSince != null || isLate(segment)))
        ) && isLongEnough(segment)

    private fun isMissing(number: Int): Boolean = segments[number]?.let(::isMissing) ?: false

    // Loore's voice

    private val speaking: Reply? get() = reply?.takeIf { it.begun }

    private fun beQuieter() {
        if (isQuieter) return
        isQuieter = true
        command(CallCommand.Quieter)
    }

    private fun hold() {
        if (isHeld) return
        isHeld = true
        isQuieter = true
        command(CallCommand.Hold)
    }

    private fun beLouder() {
        if (!isQuieter) return
        isQuieter = false
        isHeld = false
        command(CallCommand.Louder)
    }

    private fun heardNow(reply: Reply): Int = CallWords.charactersHeard(reply.text, reply.partTexts, position())

    /**
     * What Loore says around this moment: from a little before the segment
     * began until a little ahead of its voice.
     */
    private fun listenAlong(segment: Segment) {
        val reply = speaking ?: return
        if (segment.from != null && segment.from !== reply) return
        // Said before this reply was asked for.
        if (segment.number in entry.segments) return
        val at = heardNow(reply)
        if (segment.from == null) {
            segment.from = reply
            segment.fromCharacter = maxOf(0, at - CallRules.SAID_BEFORE)
        }
        segment.spoken = reply.slice(segment.fromCharacter, at + CallRules.SAID_AFTER)
    }

    // The entry's end

    /** Nothing joins this entry any more: its recording can go. */
    private fun keepRecording() {
        val id = entry.id
        if (entry.kept || id == null) return
        entry.kept = true
        val numbers = entry.segments.filter { it in entry.saved }
        val words = wordsBySegment(entry.segments)
        for (n in entry.segments) {
            val segment = segments[n] ?: continue
            segment.closed = true
            segment.fixed = segment.fixed ?: words[n]
        }
        if (numbers.isNotEmpty()) command(CallCommand.Recording(id, numbers))
    }

    private fun startNextEntry() {
        keepRecording()
        reply?.let { reply ->
            // "Yes" over Loore's last words may still become the next entry's.
            val clean = reply.finishedAt != null && !voice && loose.none { !it.final || it.aside }
            command(CallCommand.Passed(entry.id, reply.id, clean))
            promised = promised || reply.atStop
            heldSince = reply.askedAt
        }
        passedAt = now
        parentId = reply?.id
        lastReply = reply
        reply = null
        isQuieter = false
        isHeld = false
        entry = Entry()
        lastActivity = now
    }

    private fun join(segment: Segment) {
        segment.aside = false
        entry.segments = (entry.segments + segment.number).distinct().sorted()
    }

    // Going on, and speaking over

    /**
     * The person went on before Loore's voice began (or as it began): the reply
     * is not used, and the entry stays open.
     */
    private fun dropReply() {
        reply?.let { reply ->
            if (reply.loaded > 0) command(CallCommand.Silence)
            reply.id?.let { id ->
                command(CallCommand.Unfollow(id))
                command(CallCommand.Stop(id, 0))
            }
        }
        reply = null
        isQuieter = false
        isHeld = false
        entry.unused += 1
        entry.owed = true
    }

    /** Loore is silent in the middle; the server learns how far it was heard. */
    private fun hush(ended: Boolean = false) {
        val reply = reply ?: return
        val heard = heardNow(reply)
        command(CallCommand.Silence)
        reply.id?.let { id ->
            command(CallCommand.Unfollow(id))
            command(CallCommand.Stop(id, heard, ended))
        }
        reply.heard = heard
        startNextEntry()
    }

    private fun interrupt(segment: Segment) {
        val agreed = loose.filter { s ->
            val endedAt = s.endedAt
            s.aside && s.number < segment.number && endedAt != null &&
                segment.startedAt - endedAt < 2 * CallRules.ANSWER_MS
        }
        hush()
        agreed.forEach(::join)
        join(segment)
    }

    /** Whether the person's sound went on when Loore's was over. */
    private fun outlastsLoore(segment: Segment): Boolean {
        val over = segment.from?.finishedAt ?: return false
        val until = segment.endedAt ?: if (segment.number == current && voice) now else voiceEndedAt
        return until - over > CallRules.ECHO_LASTS_MS
    }

    /** The person speaks while Loore does. */
    private fun stopLoore(segment: Segment) {
        val reply = reply ?: return
        // Both began at the same moment: they go on with the same entry.
        val together = !entry.kept && segment.startedAt < (reply.soundAt ?: now) + CallRules.SAME_MOMENT_MS
        if (together) {
            join(segment)
            dropReply()
        } else {
            interrupt(segment)
        }
    }

    private fun falseAlarm() {
        alarmAt = now
        command(CallCommand.LessSensitive)
    }

    /** Loore was held by the voice alone: whether it was a voice. */
    private fun judgeStop(segment: Segment, wasRight: Boolean, isLoore: Boolean = false) {
        if (!segment.stopped) return
        segment.stopped = false
        // Its own voice from the loudspeaker would stop it each time.
        if (isLoore) repeat(CallRules.WRONG_STOPS) { stops += false } else stops += wasRight
    }

    private val mayHold: Boolean
        get() {
            val last = stops.takeLast(CallRules.WRONG_STOPS)
            return noEcho && (last.size < CallRules.WRONG_STOPS || last.any { it })
        }

    /** What a segment's words change. */
    private fun judge(segment: Segment) {
        if (segment.closed) return
        if (!CallWords.hasWords(if (segment.again.isEmpty()) segment.text else newWords(segment))) {
            if (segment.final && !segment.lost) judgeStop(segment, false)
            return
        }
        listenAlong(segment)
        val spoken = segment.spoken
        val isEcho = !spoken.isNullOrEmpty() && CallWords.isEcho(segment.text, spoken, segment.final)
        if (isEcho && outlastsLoore(segment)) {
            segment.spoken = null
        } else if (isEcho) {
            segment.echo = true
            if (segment.final) {
                // One that was not sure did not make Loore quieter: there is nothing to learn from it.
                if (segment.sure) falseAlarm()
                judgeStop(segment, false, isLoore = true)
                entry.segments = entry.segments.filter { it != segment.number }
            }
            return
        }
        segment.echo = false
        judgeStop(segment, true)
        entry.nothing = 0
        lastActivity = now
        note = null
        if (ending != null || reply == null) {
            join(segment)
        } else if (speaking == null || segment.number in entry.segments) {
            // Its last words may also come (or only be confirmed) when Loore's
            // voice has begun: only more words than were sent change anything.
            join(segment)
            if (hasNewWords) dropReply()
        } else {
            segment.aside = CallWords.letsLooreGoOn(ownWords(segment), segment.final)
            if (!segment.aside) stopLoore(segment)
        }
    }

    // The turn

    /** Stop, and nothing is unanswered: Loore's closing turn is asked for. */
    private fun sendStop() {
        turns += 1
        val key = "$keyPrefix$turns"
        entry.posting = Posting(key, emptyList(), SegmentWords(), missing = false)
        ending?.key = key
        ending?.sentAt = now
        // A promised change is waited for as words are.
        ending?.isEmpty = !promised
        command(
            CallCommand.Turn(
                CallTurn(
                    key = key, text = "", parentId = parentId, replaces = null, silent = false, segments = emptyList(),
                    missing = false, pausedAt = quietSince, final = true, promised = promised, after = null,
                ),
            ),
        )
    }

    private fun sendTurn(silent: Boolean = false, final: Boolean = false) {
        val earlier = entry.posting
        turns += 1
        val key = "$keyPrefix$turns"
        val lost = loose.filter { it.committedAt != null && isMissing(it) }.map { it.number }
        val numbers = (entry.segments + lost).distinct().sorted()
        entry.segments = numbers
        val missing = numbers.any(::isMissing)
        // The recording of these is used; their words are not waited for. Until
        // the thread has them, only the recording does (see isMissing).
        if (missing) {
            for (s in numbers.mapNotNull { segments[it] }) {
                s.unheard = isMissing(s)
                s.final = true
                s.lost = false
            }
        }
        entry.sentWords = wordsBySegment(numbers)
        entry.owed = false
        entry.listening = false
        entry.silentSent = silent
        entry.posting = Posting(key, numbers, entry.sentWords, missing)
        if (final) {
            ending?.key = key
            ending?.sentAt = now
        } else {
            reply = Reply(key, now)
        }
        note = null
        command(
            CallCommand.Turn(
                CallTurn(
                    key = key, text = textOf(numbers), parentId = parentId, replaces = entry.id,
                    silent = silent, segments = numbers, missing = missing, pausedAt = quietSince,
                    final = final, promised = final && promised, after = if (final) earlier?.key else null,
                ),
            ),
        )
    }

    // The end

    private fun isWorth(text: String): Boolean = CallWords.hasWords(text) && !CallWords.onlyHesitation(text)

    /** Also what was said last, when its words have not come in time. */
    private fun isLost(s: Segment): Boolean = isMissing(s) || (!s.final && isLongEnough(s))
    private fun isLost(number: Int): Boolean = segments[number]?.let(::isLost) ?: false
    private fun joinLost() = loose.filter { isLost(it) && !it.aside && !it.echo }.forEach(::join)

    /** There was a voice since the last answer, and no word of it came. */
    private val isUnwritten: Boolean
        get() = loose.filter { !it.aside && !it.echo && !it.settled && it.startedAt >= passedAt && !CallWords.hasWords(it.text) }
            .sumOf { (it.endedAt ?: now) - it.startedAt } >= CallRules.UNWRITTEN_MS

    /**
     * Something may have been said that only the recording has: that, or not one
     * turn was sent in all this time (a voice that hardly stands out from the
     * room). It is never deleted: the recording is used as any other is.
     */
    private val isUnheard: Boolean get() = turns == 0 || isUnwritten

    private fun isOver(how: CallOver) {
        over = how
        ending = null
        voice = false
    }

    private fun finish() {
        val ending = ending ?: return
        joinLost()
        // The app closes while a turn is on its way: it arrives all the same,
        // unless it is in trouble.
        val posting = entry.posting
        val known = posting?.takeUnless { it.trouble }
        val has = entry.saved.toSet() + (known?.segments ?: emptyList())
        val text = unknownWords(known?.words ?: entry.savedWords)
        if (entry.id != null && posting == null) keepRecording()
        command(
            CallCommand.Finish(
                CallFinish(
                    reason = ending.reason, message = ending.message, code = ending.code,
                    text = text.takeIf(::isWorth), parentId = entry.id ?: parentId,
                    missing = entry.segments.any { it !in has && isLost(it) }, unheard = isUnheard,
                ),
            ),
        )
        isOver(CallOver.Ended(ending.reason, ending.message, ending.code))
    }

    /**
     * The recording that runs along goes on alone: it holds everything since the
     * last answer that was heard.
     */
    private fun goOnRecording(why: CallAlone) {
        if (speaking != null) hush(ended = true) else if (reply != null) dropReply()
        command(CallCommand.Over(CallOver.Recording(why), parentId))
        isOver(CallOver.Recording(why))
    }

    private fun endCall(reason: CallEndReason, message: String? = null, code: String? = null) {
        if (over != null || ending != null) return
        val reply = reply
        if (speaking != null) {
            hush(ended = true)
        } else if (reply != null && reason == CallEndReason.LEAVE) {
            // It is written all the same, and stands in the thread.
            command(CallCommand.Silence)
            reply.id?.let { command(CallCommand.Unfollow(it)) }
        } else if (reply != null) {
            dropReply()
        }
        ending = Ending(reason, message, code, now)
        stopVoice()
    }

    /**
     * Stop: one request, with all that was not answered yet; the server says whether it
     * gets the usual reply, or Loore only closes the conversation. Without the words, or
     * where some may be missing, the recording does it.
     */
    private fun answerStop() {
        joinLost()
        val posting = entry.posting
        val isOpen = entry.id != null || posting != null
        val isSaid = isWorth(textOf(entry.segments))
        // The transcription never said what it was: a short "yes", or nothing.
        // Also over Loore's voice, which Stop may just have ended.
        val isUnknown = loose.any { !it.final && !it.aside && !it.echo && it.startedAt >= heldSince }
        if (isUnknown || entry.segments.any(::isLost) || posting?.missing == true || (isOpen && !isSaid) ||
            isUnwritten || (turns == 0 && !isSaid)
        ) {
            goOnRecording(CallAlone.FINALIZE)
        } else if (isSaid) {
            sendTurn(final = true)
        } else {
            sendStop()
        }
    }

    private fun stopCall(reason: CallEndReason) {
        if (over != null || ending != null) return
        endCall(reason)
        ending?.stop = true
    }

    private fun stopVoice() {
        if (!voice) return
        voice = false
        voiceEndedAt = now
    }

    /** Whether Stop was pressed just as Loore began to speak (or a second time right after that). */
    private val isForThisAnswer: Boolean
        get() = speaking?.let { now - (stopAt ?: it.soundAt ?: now) < CallRules.STOP_HEARD_MS } == true

    // What time decides

    private fun commitSegment(segment: Segment) {
        segment.committedAt = now
        segment.endedAt = minOf(now, quietSince)
        command(CallCommand.Commit(segment.number))
        current = segment.number + 1
        // The sound goes on (a noise): the next segment has begun.
        if (voice) openSegment()
    }

    /**
     * Whether the sentence that ends before segment `next` was still at its end
     * when both were heard as one.
     */
    private fun isSentenceEnd(number: Int, next: Int, words: SegmentWords): Boolean =
        CallWords.endsSentence(words[number] ?: "") && segments.values.any { s ->
            s.final && !s.lost && number in s.again && (s.number == next || next in s.again)
        }

    private fun soundAgain(): Again {
        if (speaking != null || offlineSince != null || entry.nothing >= CallRules.AGAIN_FOR_NOTHING ||
            entry.posting?.missing == true
        ) {
            return Again()
        }
        val words = wordsBySegment(entry.segments)
        val again = Again()
        var length = 0.0
        var n = current - 1
        while (true) {
            val s = segments[n] ?: break
            if (s.closed || s.aside || s.echo || s.lost || s.unheard || s.settled) break
            // Kept until the start was answered: with its pauses it is longer than its sound, so
            // nobody knows which words the last seconds of it hold.
            if (s.isKept) break
            // Loore's own words were cut off its beginning.
            if (s.from != null && ownWords(s) != CallWords.trimmed(s.text)) break
            if (n in entry.segments || !s.final) {
                val ms = (s.endedAt ?: now) - s.startedAt + CallRules.AROUND_MS
                val first = again.numbers.firstOrNull()
                if (first != null && isSentenceEnd(n, first, words)) break
                again.inside = length + ms > CallRules.AGAIN_MS
                // Two or three words alone would not be recognised again: before
                // them comes the end of the longer piece, too.
                if (again.inside && length >= CallRules.AGAIN_MS / 2) break
                again.numbers.addFirst(n)
                length += ms
                if (again.inside) break
            } // else: a sound without words
            n -= 1
        }
        // Of a piece that makes it too long only the end is sent.
        if (again.numbers.isEmpty()) return Again()
        again.skip = maxOf(0.0, 1 - CallRules.AGAIN_MS / length)
        return again
    }

    private fun openSegment(): Segment {
        val again = soundAgain()
        val segment = Segment(current, voiceSince, again, isSure)
        segment.isKept = starting
        segments[current] = segment
        if (again.numbers.isNotEmpty()) {
            val seconds = if (again.skip > 0) CallRules.AGAIN_MS / 1000 else null
            command(CallCommand.Again(current, again.numbers.toList(), seconds))
        }
        val last = lastReply
        val finishedAt = last?.finishedAt
        if (speaking != null) {
            listenAlong(segment)
        } else if (last != null && (last.heard ?: 0) == 0 && finishedAt != null &&
            segment.startedAt - finishedAt < CallRules.ECHO_BEGINS_MS
        ) {
            segment.from = last
            segment.fromCharacter = maxOf(0, last.text.length - CallRules.SAID_BEFORE)
            segment.spoken = last.slice(segment.fromCharacter)
        }
        return segment
    }

    /** How much of Loore's answer was left when this was said, in ms. */
    private fun leftAfter(segment: Segment): Double {
        val place = segment.place
        val at = place?.at ?: return now - (segment.endedAt ?: now)
        val lengths = lastReply?.parts.orEmpty().drop(at.part).map { (it?.seconds ?: 0.0) * 1000 }
        return lengths.sum() - at.share * (lengths.firstOrNull() ?: 0.0) + place.more
    }

    private fun finishReply() {
        val reply = reply ?: return
        if (!reply.done || reply.played < reply.loaded) return
        if (!reply.begun && reply.loaded > 0) return // waits for the person's sound
        reply.finishedAt = now
        reply.error?.let { note = it }
        reply.id?.let { command(CallCommand.Unfollow(it)) }
        startNextEntry()
        // "Yes", said over Loore's last words, is an answer; earlier it only
        // showed that the person was listening.
        for (s in loose.filter { it.aside }) {
            if (leftAfter(s) < CallRules.ANSWER_MS) join(s) else if (s.final) s.closed = true
        }
    }

    private fun loadParts(reply: Reply) {
        val id = reply.id ?: return
        while (reply.loaded < reply.parts.size) {
            val part = reply.parts[reply.loaded] ?: return
            command(CallCommand.Load(id, reply.loaded, part.url, part.seconds))
            reply.loaded += 1
        }
    }

    /** Loore's voice begins unless the person may be going on. */
    private val mayBegin: Boolean
        get() {
            if (voice && !isNoise) return false
            if (loose.any { it.number !in entry.saved && isWaiting(it, CallRules.NO_WORD_MS) }) return false
            val words = entry.segments.lastOrNull()?.let { segments[it] }?.let(::newWords) ?: ""
            return !(CallWords.hasWords(words) && CallWords.onlyHesitation(words) && quietFor < CallRules.HESITATION_MS)
        }

    private fun settle() {
        if (over != null) return

        // The answer that Stop let go on was heard, or what the person had said before Stop has
        // ended it: now it is as after any Stop.
        if (stopAt != null && speaking == null) stopCall(CallEndReason.STOPPED)

        // The live time is used up with the answer that was just heard.
        val then = lastReply?.then
        if (ending == null && reply == null && then != null) {
            lastReply?.then = null
            if (then == "close") endCall(CallEndReason.CLOSE) else goOnRecording(CallAlone.LIMIT)
            if (over != null) return
        }

        segments[current]?.takeIf { it.committedAt == null }?.let { open ->
            // What is said before the server has answered stays in one piece: it is understood
            // better as a whole, and nothing waits for it.
            val quiet = !starting && quietFor >= CallRules.COMMIT_MS && (!voice || CallWords.hasWords(newWords(open)))
            if (quiet || ending != null) commitSegment(open)
        }

        ending?.let { ending ->
            if (ending.isEmpty) {
                // Nothing of theirs is on its way: they don't wait for a slow line.
                if (now - ending.sentAt >= CallRules.ENDING_MS) finish()
                return
            }
            if (ending.key != null) {
                if (entry.posting?.trouble == true && now - ending.sentAt >= CallRules.STOP_TROUBLE_MS) {
                    goOnRecording(CallAlone.FINALIZE)
                }
                return
            }
            val waiting = loose.any { s ->
                if (offlineSince == null) !s.final else isWaiting(s, CallRules.ENDING_MS)
            } || (!ending.stop && entry.posting?.trouble == false)
            if (waiting && now - ending.at < CallRules.ENDING_MS) return
            if (ending.stop) answerStop() else finish()
            return
        }

        offlineSince?.let { if (!starting && now - it >= CallRules.PLAIN_AFTER_MS) plain = plain ?: CallAlone.LOST }
        plain?.let { why ->
            if (reply == null && entry.posting?.trouble != false) return goOnRecording(why)
        }

        reply?.let { reply ->
            val id = reply.id
            if (id != null && !reply.begun && reply.loaded > 0 && mayBegin) {
                reply.begun = true
                command(CallCommand.Begin(id))
            }
        }

        if (speaking != null) loose.filter { !it.final }.forEach(::listenAlong)
        if (reply != null && offlineSince != null && voice && (isSure || speaking == null) &&
            now - (if (speaking != null) sureSince else voiceSince) >= CallRules.UNHEARD_SPEECH_MS
        ) {
            segments[current]?.let { segment ->
                if (speaking != null) {
                    interrupt(segment)
                } else {
                    join(segment)
                    dropReply()
                }
            }
        }
        speaking?.soundAt?.let { soundAt ->
            if (!voice && now - maxOf(soundAt, voiceEndedAt) >= CallRules.NO_ECHO_MS) noEcho = true
        }
        if (speaking?.soundAt != null && offlineSince == null && voice && isSure) {
            val speech = segments[current]
            if (speech != null && now - sureSince >= CallRules.HOLD_MS && dip == 0.0 &&
                !CallWords.hasWords(speech.text) && !isNoise && (isHeld || mayHold)
            ) {
                speech.stopped = true
                hold()
            }
        }
        if (isQuieter && speaking != null) {
            val undecided = loose.any { it.sure && !it.aside && !it.echo && isWaiting(it, CallRules.NO_WORD_MS) }
            if (if (voice && isSure) isNoise else !undecided) beLouder()
        }
        speaking?.let { if (now - (it.soundAt ?: now) >= CallRules.KEEP_MS) keepRecording() }
        alarmAt?.let { at ->
            if (now - at >= CallRules.SENSITIVE_AGAIN_MS) {
                alarmAt = null
                wordless = 0
                command(CallCommand.AsSensitive)
            }
        }

        val heardAll = loose.none { !it.aside && !it.echo && isWaiting(it) }
        if (reply == null && entry.posting == null && heardAll && !starting) {
            val lost = loose.any { isMissing(it) && !it.unheard && it.committedAt != null }
            val text = textOf(entry.segments)
            val usual = if (CallWords.endsSentence(text)) CallRules.SENTENCE_PAUSE_MS else CallRules.PAUSE_MS
            val pause = if (entry.unused >= CallRules.MAX_DROPPED) CallRules.LONG_PAUSE_MS else usual
            val said = !CallWords.onlyHesitation(text)
            if (((entry.owed && said) || hasNewWords || lost) && quietFor >= pause) {
                sendTurn()
            } else if (entry.listening && !entry.silentSent && !muted && microphone && quietFor >= CallRules.SILENT_MS) {
                sendTurn(silent = true)
            }
        }

        // Without the transcription there are no words, but somebody speaks.
        if (voice && offlineSince != null) lastActivity = now
        val busy = entry.posting?.let { !it.trouble } ?: (reply != null)
        if (!busy && now - lastActivity >= CallRules.NOBODY_SPOKE_MS) {
            stopCall(CallEndReason.QUIET)
            settle()
        }
    }

    // Events

    /** The thread has the entry as it was sent. */
    private fun entrySaved(entryId: Int?, text: String?) {
        val posting = entry.posting ?: return
        val numbers = posting.segments
        entry.id = entryId
        entry.saved = numbers
        entry.savedWords = posting.words
        entry.posting = null
        numbers.forEach { segments[it]?.unheard = false }
        if (text.isNullOrEmpty()) return
        // Its words from the recording, for all of its segments: what the
        // transcription still says of them would double them. So would the segment
        // after them, when their sound was sent again with it: `fixed` is what
        // each of them says, and what was not known before is the last one's.
        var words = listOf(text)
        if (numbers.size > 1) {
            val known = wordsBySegment(numbers).values
            val heard = CallWords.heardAgain(known, text)
            val added = heard[heard.size - 1]
            val last = heard[heard.size - 2]
            val isOther = added == CallWords.trimmed(text) && CallWords.hasWords(known.joinToString(" "))
            words = if (isOther) {
                known
            } else {
                heard.dropLast(2) + listOf(last, added).filter { it.isNotEmpty() }.joinToString(" ")
            }
        }
        numbers.forEachIndexed { i, n ->
            val segment = segments[n] ?: return@forEachIndexed
            segment.text = if (i == 0) text else ""
            segment.spoken = null
            segment.from = null
            segment.settled = true
            segment.again = emptyList()
            segment.fixed = words[i]
        }
        entry.sentWords = wordsBySegment(numbers)
        entry.savedWords = entry.sentWords
    }

    private fun reply(replyId: Int): Reply? = reply?.takeIf { it.id == replyId }

    private fun heardWords(number: Int, text: String, final: Boolean, lost: Boolean) {
        val segment = segments[number] ?: return
        if (segment.closed || segment.settled || (segment.final && !final)) return
        val before = CallWords.words(newWords(segment)).size
        val said = CallWords.asSaid(text)
        if (said != segment.text) segment.wordAt = now
        segment.text = said
        if (final) segment.final = true
        val gained = CallWords.words(newWords(segment)).size
        // Words of the sound that goes on now show that it is speech.
        if (number == current && gained > before) lastWordAt = now
        if (final && !lost && gained == 0 && segment.again.isNotEmpty()) entry.nothing += 1
        if (final && !lost) segment.unheard = false
        if (lost) segment.lost = true
        if (final && !lost && segment.from != null && segment.sure && !CallWords.hasWords(segment.text)) {
            wordless += 1
            if (wordless >= CallRules.WORDLESS) falseAlarm()
        }
        // Its recording is on its way to be transcribed: that brings them.
        entry.posting?.let { if (it.missing && number in it.segments) return }
        judge(segment)
    }

    private fun take(event: CallEvent) {
        when (event) {
            is CallEvent.Sound -> {
                if (muted || !microphone || ending != null || (voice && (isSure || !event.sure))) return
                if (!voice) {
                    voice = true
                    voiceSince = now - event.since
                }
                isSure = event.sure
                if (isSure) sureSince = now - event.since
                val segment = segments[current] ?: openSegment()
                segment.sure = segment.sure || isSure
                if (isSure && speaking != null) beQuieter()
            }
            is CallEvent.Silence -> {
                if (!voice) return
                voice = false
                voiceEndedAt = maxOf(voiceSince, now - event.since)
                if (speaking != null) segments[current]?.place = Place(position(), if (isHeld) 0.0 else event.since)
            }
            is CallEvent.Words -> heardWords(event.segment, event.text, event.final, event.lost)
            is CallEvent.Offline -> {
                if (offlineSince != null && !starting) return
                starting = event.starting
                offlineSince = lastOffline?.takeIf { now - it.until < CallRules.BACK_MS }?.since ?: now
            }
            CallEvent.Online -> {
                val since = offlineSince ?: return
                lastOffline = Break(since, now)
                offlineSince = null
                starting = false
                // The kept sound is on its way: its words may take as long as ever.
                for (s in loose) {
                    if (s.final || s.committedAt == null) continue
                    s.committedAt = now
                    s.resent = true
                }
                segments[current]?.takeIf { it.isKept }?.let {
                    it.resent = true
                    startedAt = now
                }
            }
            is CallEvent.Microphone -> {
                microphone = event.ok
                blocked = if (event.ok) null else event.blocked
                if (event.ok) {
                    voiceEndedAt = now
                } else {
                    stopVoice()
                    beLouder()
                }
            }
            CallEvent.Mute -> {
                if (muted) return
                muted = true
                stopVoice()
                beLouder()
            }
            CallEvent.Unmute -> {
                if (!muted) return
                muted = false
                // The eight seconds of silence count from here.
                voiceEndedAt = now
            }
            is CallEvent.Answered -> {
                if (entry.posting?.key != event.key) return
                val ending = ending
                if (ending != null && ending.key == event.key) {
                    if (event.entryId != null) entrySaved(event.entryId, null)
                    keepRecording()
                    val how = when {
                        event.replyId == null -> CallOver.Done(ending.reason, event.entryId, event.code)
                        event.closing -> CallOver.Closing(event.replyId, event.entryId, event.aloud, ending.reason)
                        else -> CallOver.Answered(event.replyId, event.entryId)
                    }
                    command(CallCommand.Over(how))
                    isOver(how)
                    return
                }
                entrySaved(event.entryId, event.text)
                val reply = reply
                if (reply != null && reply.key == event.key) {
                    reply.id = event.replyId
                    reply.then = event.then
                    if (event.replyId != null) command(CallCommand.Follow(event.replyId))
                } else if (event.replyId != null) {
                    // Dropped while the turn was on its way.
                    command(CallCommand.Stop(event.replyId, 0))
                }
            }
            is CallEvent.Trouble -> entry.posting?.let { if (it.key == event.key) it.trouble = true }
            is CallEvent.Taken -> entry.posting?.let { if (it.key == event.key) it.trouble = false }
            is CallEvent.Refused -> {
                if (entry.posting?.key != event.key) return
                if (event.entryId != null) entrySaved(event.entryId, null) else entry.posting = null
                if (reply?.key == event.key) reply = null
                if (ending?.isEmpty == true) return finish()
                if (ending?.key == event.key) {
                    if (event.entryId == null && entry.segments.isNotEmpty()) return goOnRecording(CallAlone.FINALIZE)
                    keepRecording()
                    val how = CallOver.Refused(event.message, event.code, event.entryId)
                    command(CallCommand.Over(how))
                    isOver(how)
                } else if (!event.ends) {
                    note = event.message
                } else if (event.entryId == null) {
                    // Nothing of it is saved but in the recording, and with that the
                    // usual Stop asks again.
                    goOnRecording(if (event.code == LIVE_OVER) CallAlone.LIMIT else CallAlone.LOST)
                } else {
                    endCall(CallEndReason.REFUSED, event.message, event.code)
                }
            }
            is CallEvent.Text -> {
                val reply = reply(event.replyId) ?: return
                reply.text = event.text
                reply.atStop = reply.atStop || event.atStop
            }
            is CallEvent.Part -> {
                val reply = reply(event.replyId) ?: return
                if (event.index < 0) return
                while (reply.parts.size <= event.index) reply.parts += null
                if (reply.parts[event.index] != null) return
                reply.parts[event.index] = Part(event.url, event.seconds, event.text)
                loadParts(reply)
            }
            is CallEvent.Listening -> {
                val reply = reply(event.replyId) ?: return
                if (reply.begun) return
                command(CallCommand.Unfollow(event.replyId))
                this.reply = null
                entry.unused += 1
                entry.listening = true
                if (event.untilStop) goOnRecording(CallAlone.UNTIL_STOP)
            }
            is CallEvent.Done -> {
                val reply = reply(event.replyId) ?: return
                reply.atStop = reply.atStop || event.atStop
                if (!event.text.isNullOrEmpty()) reply.text = event.text
                reply.done = true
                if (!event.speech) reply.error = CallRules.SILENT_REPLY_TEXT
                finishReply()
            }
            is CallEvent.Failed -> {
                val reply = reply(event.replyId) ?: return
                if (reply.loaded > 0) {
                    reply.done = true
                    reply.error = event.error
                    finishReply()
                    return
                }
                // The entry stays open: it had no answer, so what the person says
                // next belongs to it.
                command(CallCommand.Unfollow(event.replyId))
                this.reply = null
                note = event.error
                lastActivity = now
            }
            is CallEvent.Sounding -> reply(event.replyId)?.let { if (it.soundAt == null) it.soundAt = now }
            is CallEvent.Heard -> {
                val reply = reply(event.replyId) ?: return
                reply.played = maxOf(reply.played, event.index + 1)
                finishReply()
            }
            is CallEvent.Stop -> when {
                over != null || ending != null -> Unit
                event.atOnce || !isForThisAnswer -> stopCall(CallEndReason.STOPPED)
                stopAt == null -> {
                    stopAt = now
                    take(CallEvent.Silence())
                    command(CallCommand.Deaf)
                }
            }
            is CallEvent.Plain -> {
                plain = event.why
                when {
                    !event.atOnce || ending != null -> Unit
                    // Nothing is recorded any more: the answer can't be heard to its end.
                    stopAt != null -> stopCall(CallEndReason.STOPPED)
                    else -> goOnRecording(event.why)
                }
            }
            CallEvent.Leave -> {
                // The request that answers Stop outlives the screen.
                if (ending?.key != null) {
                    isOver(CallOver.Left)
                    command(CallCommand.Over(CallOver.Left))
                    return
                }
                endCall(CallEndReason.LEAVE)
                ending?.reason = CallEndReason.LEAVE
                finish()
            }
            is CallEvent.Tick -> dip = event.dip
        }
    }

    /**
     * After the end: the answer to a turn that was on its way. The recording goes
     * on with its entry, so nobody hears it.
     */
    private fun afterwards(event: CallEvent, over: CallOver) {
        class News(val key: String, val entryId: Int? = null, val replyId: Int? = null, val text: String? = null)
        val news = when (event) {
            is CallEvent.Answered -> News(event.key, event.entryId, event.replyId, event.text)
            is CallEvent.Refused -> News(event.key, event.entryId)
            is CallEvent.Trouble -> News(event.key)
            is CallEvent.Taken -> News(event.key)
            else -> return
        }
        if (entry.posting?.key != news.key) return
        if (over is CallOver.Recording) {
            entry.posting = null
            news.replyId?.let { command(CallCommand.Stop(it, 0)) }
        } else if (news.entryId != null) {
            // Its own recording can go, and the thread is known.
            entrySaved(news.entryId, news.text)
            reply?.id = news.replyId
            keepRecording()
        }
    }

    // Only on the phones, not in the web's: the microphone is on before the recording is
    // open. What it heard is gone through with the clock of then.

    /** What was said since then counts as said in this conversation. */
    fun heard(since: Double) {
        passedAt = minOf(passedAt, since)
        heldSince = minOf(heldSince, since)
    }

    /** That sound goes out only when all is gone through: until then no words are late. */
    fun notSentYet() {
        now = clock()
        for (s in loose) {
            if (s.final || s.committedAt == null) continue
            s.committedAt = now
            // As after a break: the transcription may fall silent in the middle of them.
            s.resent = true
        }
    }

    /** What happened; answers what has to be done. */
    fun handle(event: CallEvent): List<CallCommand> {
        out = ArrayList()
        now = clock()
        val over = over
        if (over != null) {
            afterwards(event, over)
            return out
        }
        take(event)
        settle()
        return out
    }

    // What the screen shows

    /**
     * "Thinking" says that the person's turn is over. A pause is not the end of
     * it, though a reply is already asked for: they may go on until Loore's voice
     * begins, and with an unfinished sentence Loore waits for them. So it is over
     * when the model has begun to answer (it could have waited), when the sentence
     * was closed and stayed so, or after a long silence.
     */
    private val isThinking: Boolean
        get() {
            val posting = entry.posting
            if (reply == null && posting == null) return false
            if (!mayBegin) return false // they speak, or may be going on
            if (entry.silentSent || !reply?.text.isNullOrEmpty()) return true
            val isClosed = posting?.missing == true || CallWords.endsSentence(textOf(entry.segments))
            return quietFor >= if (isClosed) CallRules.TURN_OVER_MS else CallRules.SILENT_MS
        }

    private val state: CallPicture.State
        get() {
            val offline = offlineSince
            return when {
                over != null -> CallPicture.State.ENDED
                ending != null -> CallPicture.State.ENDING
                stopAt != null -> CallPicture.State.SPEAKING
                !microphone -> CallPicture.State.NO_MICROPHONE
                offline != null && !starting && now - offline >= CallRules.RECONNECTING_AFTER_MS -> CallPicture.State.RECONNECTING
                entry.posting?.trouble == true -> CallPicture.State.RECONNECTING
                muted -> CallPicture.State.MUTED
                speaking != null -> CallPicture.State.SPEAKING
                isThinking -> CallPicture.State.THINKING
                else -> CallPicture.State.LISTENING
            }
        }

    /** The sentence being said, or the last one that was. */
    private fun sentence(source: Reply, at: Int): String {
        if (source.parts.isEmpty()) return source.text
        val places = CallWords.places(source.partTexts.filterNotNull(), source.text)
        return CallWords.sentence(source.slice(0, places.lastOrNull()?.end ?: source.text.length), at)
    }

    fun view(): CallPicture {
        val words = textOf(entry.segments)
        val speaking = speaking
        val last = lastReply
        val loore = when {
            speaking != null -> sentence(speaking, heardNow(speaking))
            last != null && words.isEmpty() -> sentence(last, last.heard ?: last.text.length)
            else -> null
        }
        return CallPicture(
            state = state, muted = muted, blocked = blocked,
            words = words.takeUnless { speaking != null || it.isEmpty() }, loore = loore,
            note = note, over = over, node = reply?.id ?: entry.id ?: last?.id,
            isLast = stopAt != null && speaking != null,
            hasAnswered = last != null || speaking != null,
        )
    }

    private companion object {
        /** The server's word for a turn after the live time was used up. */
        const val LIVE_OVER = "live_over"
    }
}
