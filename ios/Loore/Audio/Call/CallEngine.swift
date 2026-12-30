import Foundation

/// The rules of a live call (docs/LIVE-CALL.md) as a state machine: the web's
/// `call/engine.js`, function by function, with the same names. Events go in,
/// commands come out; nothing here knows a phone. `CallConformanceTests`
/// replays what the web's engine did. After a change to engine.js, port it here.
///
/// The usual recording runs along with every call. A call ends in one of three
/// ways: with an answer to Stop, silently, or the recording goes on without it.
///
/// Words used here:
/// - segment: a stretch of the person's sound between two pauses, numbered from 1
/// - entry: what the person says until Loore's voice begins, one entry in the thread
/// - reply: Loore's answer to the entry as it was at the last pause
/// - begun: Loore's voice has started on the reply. Until then the person can go
///   on with the same entry, and the reply is dropped.
final class CallEngine {
    // MARK: What it remembers

    /// The words of some segments, in their order.
    private struct SegmentWords {
        private(set) var numbers: [Int] = []
        private var texts: [Int: String] = [:]
        var joined: String { numbers.compactMap { texts[$0] }.filter { !$0.isEmpty }.joined(separator: " ") }
        var values: [String] { numbers.map { texts[$0] ?? "" } }
        subscript(_ number: Int) -> String? {
            get { texts[number] }
            set {
                if texts[number] == nil { numbers.append(number) }
                texts[number] = newValue ?? ""
            }
        }
    }

    private final class Segment {
        struct Known: Equatable {
            var olds: [String]
            var own: String
            var final: Bool
        }

        let number: Int
        let startedAt: Double
        var endedAt: Double?
        var committedAt: Double?
        var wordAt = 0.0
        var text = ""
        var final = false
        var lost = false
        var closed = false
        var aside = false
        var echo = false
        var unheard = false
        var settled = false
        var from: Reply?
        var fromCharacter = 0
        var spoken: String?
        var again: [Int]
        let skip: Double
        let inside: Bool
        var stopped = false
        var fixed: String?
        var resent = false
        /// Begun before the server had answered the start: with its pauses it is longer than
        /// its sound.
        var kept = false
        var sure: Bool
        /// Where Loore's voice was when this was said; more: how much further it came.
        var place: (at: CallPosition?, more: Double)?
        var known: Known?
        var shares: [String] = []

        init(number: Int, startedAt: Double, again: Again, sure: Bool) {
            self.number = number
            self.sure = sure
            self.startedAt = startedAt
            self.again = again.numbers
            skip = again.skip
            inside = again.inside
        }
    }

    /// The segments whose sound is sent again before the next one.
    private struct Again {
        var numbers: [Int] = []
        var skip = 0.0
        var inside = false // the sentence began before that
    }

    private final class Posting {
        let key: String
        let segments: [Int]
        let words: SegmentWords
        let missing: Bool
        var trouble = false

        init(key: String, segments: [Int], words: SegmentWords, missing: Bool) {
            self.key = key
            self.segments = segments
            self.words = words
            self.missing = missing
        }
    }

    private struct Entry {
        var segments: [Int] = [] // in the order they were said
        var id: Int? // in the thread
        var saved: [Int] = [] // the segments the thread has
        /// The words of each segment that the last turn had, and the thread has.
        var sentWords = SegmentWords()
        var savedWords = SegmentWords()
        var nothing = 0 // sounds in a row that brought no new word
        var owed = false // its reply was dropped, so it has to be sent again
        var unused = 0 // replies nobody heard: dropped, or "[listening]"
        var listening = false // the model waits for the rest
        var silentSent = false
        var posting: Posting? // the turn on its way
        var kept = false // closed: its recording was handed over
    }

    private struct Part {
        var url: String
        var seconds: Double?
        var text: String
    }

    private final class Reply {
        let key: String
        let askedAt: Double
        var id: Int?
        var text = ""
        var parts: [Part?] = []
        var loaded = 0
        var played = 0
        var begun = false
        var soundAt: Double?
        var done = false
        var error: String?
        var finishedAt: Double?
        var heard: Int?
        var atStop = false // it says that it prepares a change at Stop
        var then: CallThen? // live is over with it

        init(key: String, askedAt: Double) {
            self.key = key
            self.askedAt = askedAt
        }

        var partTexts: [String?] { parts.map { $0?.text } }
        var length: Int { (text as NSString).length }

        func slice(_ from: Int, _ to: Int? = nil) -> String {
            let ns = text as NSString
            let start = min(max(0, from), ns.length)
            let end = min(max(start, to ?? ns.length), ns.length)
            return ns.substring(with: NSRange(location: start, length: end - start))
        }
    }

    private struct Ending {
        var reason: CallEndReason
        var message: String?
        var code: String?
        var at: Double
        var stop = false // the server is asked for the reply to Stop
        var key: String? // of the turn that asked for it
        var sentAt = 0.0
        var isEmpty = false // it holds no words of theirs, and nothing was promised
    }

    private let clock: () -> Double
    private let position: () -> CallPosition?
    private let keyPrefix: String

    private var now: Double
    private var out: [CallCommand] = []

    private var muted = false
    private var microphone = true
    private var blocked: String? // the microphone is refused: what to do
    private var wordless = 0 // sounds without a word while Loore spoke
    private var alarmAt: Double? // the last time Loore's voice, or a noise, was taken for the person's
    private var stops: [Bool] = [] // Loore held by the voice alone: whether each was right
    private var noEcho = false // Loore's voice doesn't come back through the microphone
    private var offlineSince: Double?
    private var starting = false // the server has not answered the start yet
    private var keptSentAt = 0.0 // since when the sound kept until then is being sent
    private var lastOffline: (since: Double, until: Double)? // the break before
    private var isQuieter = false
    private var isHeld = false

    private var voice = false
    private var voiceSince: Double
    private var sure = false // that it is a voice
    private var sureSince: Double
    private var voiceEndedAt: Double
    private var dip = 0.0 // the voice may be over already (see tick)
    private var lastWordAt = 0.0
    private var lastActivity: Double

    private var current = 1
    private var segments: [Int: Segment] = [:]

    private var parentId: Int?
    private var entry = Entry()
    private var reply: Reply?
    private var lastReply: Reply?
    private var turns = 0
    private var passedAt: Double // the last answer was heard, or stopped
    private var heldSince: Double // and was asked for: the running recording has all since

    private var promised = false // Loore said it will prepare a change at Stop
    private var plain: CallPlainReason? // why the recording is to go on alone

    private var stopAt: Double? // Stop was pressed then; the answer is said to its end

    private var note: String? // what went wrong with the last reply
    private var ending: Ending?
    private var over: CallPicture.Over?

    /// - Parameters:
    ///   - clock: the time in ms
    ///   - position: how far Loore's voice has come
    init(clock: @escaping () -> Double, position: @escaping () -> CallPosition? = { nil },
         keyPrefix: String = "", parentId: Int? = nil) {
        self.clock = clock
        self.position = position
        self.keyPrefix = keyPrefix
        self.parentId = parentId
        now = clock()
        voiceSince = now
        sureSince = now
        voiceEndedAt = now
        lastActivity = now
        passedAt = now
        heldSince = now
    }

    // Only on the phones, not in the web's: the microphone is on before the recording is
    // open. What it heard is gone through with the clock of then.

    /// What was said since then counts as said in this conversation.
    func heard(since: Double) {
        passedAt = min(passedAt, since)
        heldSince = min(heldSince, since)
    }

    /// That sound goes out only now: none of its words is late yet. As after a break
    /// (`online`), the first of them may be the ones that a segment repeats, and only the
    /// service can say which was the last.
    func nothingIsLate() {
        now = clock()
        for s in loose where !s.final && s.committedAt != nil {
            s.committedAt = now
            s.resent = true
        }
    }

    private func command(_ command: CallCommand) { out.append(command) }

    private var allSegments: [Segment] { segments.values.sorted { $0.number < $1.number } }
    private var loose: [Segment] { allSegments.filter { !$0.closed } }

    // MARK: The entry's words

    /// A segment's own words: without what Loore was saying at its start.
    private func ownWords(_ segment: Segment) -> String {
        if let spoken = segment.spoken, !spoken.isEmpty { return CallWords.withoutEcho(segment.text, spoken) }
        return CallWords.trimmed(segment.text)
    }

    /// The words each of these segments has. The sound of some was sent again
    /// with the segment after them: then its words take the place of theirs.
    private func wordsBySegment(_ numbers: [Int]) -> SegmentWords {
        var words = SegmentWords()
        for n in numbers {
            guard let segment = segments[n] else { continue }
            if segment.closed, !segment.settled, let fixed = segment.fixed {
                words[n] = fixed
                continue
            }
            let own = ownWords(segment)
            // One before it may stand in the entry before this one, or have its
            // words from the recording by now: then they are as they were.
            let before = segment.again.compactMap { m in
                (segments[m]?.fixed ?? words[m]).map { (number: m, words: $0) }
            }
            if before.isEmpty {
                words[n] = own
                continue
            }
            let known = Segment.Known(olds: before.map(\.words), own: own, final: segment.final && !segment.lost)
            if segment.known != known {
                segment.known = known
                segment.shares = CallWords.heardAgain(known.olds, own, final: known.final,
                                                      skip: segment.skip, inside: segment.inside)
            }
            for (i, old) in before.enumerated() where words[old.number] != nil
                && segments[old.number]?.fixed == nil {
                words[old.number] = segment.shares[i]
            }
            words[n] = segment.shares[before.count]
        }
        return words
    }

    private func text(of numbers: [Int]) -> String { wordsBySegment(numbers).joined }

    /// What this segment says that was not said before it.
    private func newWords(of segment: Segment) -> String {
        if segment.again.isEmpty { return ownWords(segment) }
        let number = segment.number
        return wordsBySegment(entry.segments.filter { $0 < number } + [number])[number] ?? ""
    }

    /// The entry's words that are not among the `known` ones. The same words,
    /// understood better since, say nothing new; a segment's last word may come late.
    private func unknownWords(_ known: SegmentWords) -> String {
        let words = wordsBySegment(entry.segments)
        func count(_ text: String) -> Int { CallWords.words(text).count }
        func after(_ old: String, _ text: String) -> String {
            count(text) > count(old) ? CallWords.heardAgain([old], text)[1] : ""
        }
        let all = words.joined
        let before = known.joined
        let last = after(before, all)
        if count(all) - count(before) <= count(last) { return last }
        // Some of the new ones stand between the known ones.
        return words.numbers.map { n in
            let text = words[n] ?? ""
            return known[n].map { after($0, text) } ?? text
        }.filter { !$0.isEmpty }.joined(separator: " ")
    }

    /// Sounds of thinking are written down but don't ask for a reply.
    private var hasNewWords: Bool { !CallWords.onlyHesitation(unknownWords(entry.sentWords)) }

    // MARK: Time

    /// Sound that holds no words: a fan that was switched on, a street. A voice that
    /// begins while it goes on counts from there.
    private var isNoise: Bool {
        guard voice, offlineSince == nil else { return false }
        let known = max(voiceSince, lastWordAt, sure ? sureSince : 0, keptSentAt)
        return now - known > CallRules.noise && now - keptWordAt(current) > CallRules.noise
    }

    /// When the last word came of what was kept until the start was answered, up to this
    /// segment: much sound at once is understood for some seconds, and what is said
    /// meanwhile waits behind it.
    private func keptWordAt(_ number: Int) -> Double {
        segments.values.lazy.filter { $0.kept && !$0.closed && $0.number <= number }.map(\.wordAt).max() ?? 0
    }

    /// Since when the person has said nothing.
    private var quietSince: Double {
        if !voice { return voiceEndedAt }
        return isNoise ? max(voiceSince, lastWordAt) : now
    }
    private var quietFor: Double { now - quietSince }

    /// The segment's words may still come.
    private func isWaiting(_ segment: Segment, patience: Double? = nil) -> Bool {
        if segment.closed || segment.final { return false }
        guard let committedAt = segment.committedAt else { return !isNoise }
        if ending == nil, !segment.resent, segment.wordAt > committedAt,
           now - segment.wordAt >= (CallWords.endsSentence(segment.text)
                                    ? CallRules.sentenceEnd : CallRules.lastWord),
           // Of the sound that was sent again only the old words may be there.
           CallWords.hasWords(newWords(of: segment)) {
            return false
        }
        if let patience { return now - committedAt < patience }
        guard let offlineSince else {
            return now - waitsSince(segment, committedAt) < CallRules.lastWords
        }
        return starting || now - offlineSince < CallRules.offline || now - committedAt < CallRules.pause
    }

    /// Sent once more after a break: its words come one after another again, and
    /// the connection may stop in the middle of them. Only the service can say
    /// which was the last one.
    private func waitsSince(_ segment: Segment, _ committedAt: Double) -> Double {
        max(committedAt, segment.resent ? segment.wordAt : 0, keptWordAt(segment.number))
    }

    private func isLongEnough(_ segment: Segment) -> Bool {
        CallWords.hasWords(newWords(of: segment))
            || (segment.endedAt ?? now) - segment.startedAt >= CallRules.unheardSound
    }

    /// Not one word since the commit, and that for so long: the connection has
    /// stopped, though nothing says so yet.
    private func isLate(_ segment: Segment) -> Bool {
        guard let committedAt = segment.committedAt else { return false }
        return (segment.resent || segment.wordAt <= committedAt)
            && now - waitsSince(segment, committedAt) >= CallRules.lastWords
    }

    /// Words of this segment were lost, most likely with the connection; only
    /// its recording has them.
    private func isMissing(_ segment: Segment) -> Bool {
        (segment.lost || segment.unheard
            || (!segment.final && (offlineSince != nil || isLate(segment)))) && isLongEnough(segment)
    }

    // MARK: Loore's voice

    private var speaking: Reply? { reply.flatMap { $0.begun ? $0 : nil } }

    private func beQuieter() {
        guard !isQuieter else { return }
        isQuieter = true
        command(.quieter)
    }

    private func hold() {
        guard !isHeld else { return }
        isHeld = true
        isQuieter = true
        command(.hold)
    }

    private func beLouder() {
        guard isQuieter else { return }
        isQuieter = false
        isHeld = false
        command(.louder)
    }

    private func heardNow(_ reply: Reply) -> Int {
        CallWords.charactersHeard(reply.text, reply.partTexts, position())
    }

    /// What Loore says around this moment: from a little before the segment
    /// began until a little ahead of its voice.
    private func listenAlong(_ segment: Segment) {
        guard let reply = speaking, segment.from == nil || segment.from === reply else { return }
        // Said before this reply was asked for.
        if entry.segments.contains(segment.number) { return }
        let at = heardNow(reply)
        if segment.from == nil {
            segment.from = reply
            segment.fromCharacter = max(0, at - CallRules.saidBefore)
        }
        segment.spoken = reply.slice(segment.fromCharacter, at + CallRules.saidAfter)
    }

    // MARK: The entry's end

    /// Nothing joins this entry any more: its recording can go.
    private func keepRecording() {
        guard !entry.kept, let id = entry.id else { return }
        entry.kept = true
        let numbers = entry.segments.filter(entry.saved.contains)
        let words = wordsBySegment(entry.segments)
        for n in entry.segments {
            guard let segment = segments[n] else { continue }
            segment.closed = true
            segment.fixed = segment.fixed ?? words[n]
        }
        if !numbers.isEmpty { command(.recording(entryId: id, segments: numbers)) }
    }

    private func startNextEntry() {
        guard let reply else { return }
        keepRecording()
        // "Yes" over Loore's last words may still become the next entry's.
        let clean = reply.finishedAt != nil && !voice && !loose.contains { !$0.final || $0.aside }
        command(.passed(entryId: entry.id, parentId: reply.id, clean: clean))
        promised = promised || reply.atStop
        passedAt = now
        heldSince = reply.askedAt
        parentId = reply.id
        lastReply = reply
        self.reply = nil
        isQuieter = false
        isHeld = false
        entry = Entry()
        lastActivity = now
    }

    private func join(_ segment: Segment) {
        segment.aside = false
        if !entry.segments.contains(segment.number) { entry.segments.append(segment.number) }
        entry.segments.sort()
    }

    // MARK: Going on, and speaking over

    /// The person went on before Loore's voice began (or as it began): the reply
    /// is not used, and the entry stays open.
    private func dropReply() {
        if let reply {
            if reply.loaded > 0 { command(.silence) }
            if let id = reply.id {
                command(.unfollow(replyId: id))
                command(.stop(replyId: id, heard: 0))
            }
        }
        reply = nil
        isQuieter = false
        isHeld = false
        entry.unused += 1
        entry.owed = true
    }

    /// Loore is silent in the middle; the server learns how far it was heard.
    private func hush(ended: Bool = false) {
        guard let reply else { return }
        let heard = heardNow(reply)
        command(.silence)
        if let id = reply.id {
            command(.unfollow(replyId: id))
            command(.stop(replyId: id, heard: heard, ended: ended))
        }
        reply.heard = heard
        startNextEntry()
    }

    private func interrupt(_ segment: Segment) {
        let agreed = loose.filter { s in
            guard s.aside, s.number < segment.number, let endedAt = s.endedAt else { return false }
            return segment.startedAt - endedAt < 2 * CallRules.answer
        }
        hush()
        agreed.forEach(join)
        join(segment)
    }

    /// Whether the person's sound went on when Loore's was over.
    private func outlastsLoore(_ segment: Segment) -> Bool {
        guard let over = segment.from?.finishedAt else { return false }
        let until = segment.endedAt ?? (segment.number == current && voice ? now : voiceEndedAt)
        return until - over > CallRules.echoLasts
    }

    /// The person speaks while Loore does.
    private func stopLoore(_ segment: Segment) {
        guard let reply else { return }
        // Both began at the same moment: they go on with the same entry.
        let together = !entry.kept && segment.startedAt < (reply.soundAt ?? now) + CallRules.sameMoment
        if together {
            join(segment)
            dropReply()
        } else {
            interrupt(segment)
        }
    }

    private func falseAlarm() {
        alarmAt = now
        command(.lessSensitive)
    }

    /// Loore was held by the voice alone: whether it was a voice.
    private func judgeStop(_ segment: Segment, _ wasRight: Bool, isLoore: Bool = false) {
        guard segment.stopped else { return }
        segment.stopped = false
        // Its own voice from the loudspeaker would stop it each time.
        stops += isLoore ? [Bool](repeating: false, count: CallRules.wrongStops) : [wasRight]
    }

    private var mayHold: Bool {
        let last = stops.suffix(CallRules.wrongStops)
        return noEcho && (last.count < CallRules.wrongStops || last.contains(true))
    }

    /// What a segment's words change.
    private func judge(_ segment: Segment) {
        if segment.closed { return }
        guard CallWords.hasWords(segment.again.isEmpty ? segment.text : newWords(of: segment)) else {
            if segment.final, !segment.lost { judgeStop(segment, false) }
            return
        }
        listenAlong(segment)
        let isEcho = segment.spoken.map {
            !$0.isEmpty && CallWords.isEcho(segment.text, $0, final: segment.final)
        } ?? false
        if isEcho, outlastsLoore(segment) {
            segment.spoken = nil
        } else if isEcho {
            segment.echo = true
            if segment.final {
                // One that was not sure did not make Loore quieter: there is nothing to
                // learn from it.
                if segment.sure { falseAlarm() }
                judgeStop(segment, false, isLoore: true)
                entry.segments.removeAll { $0 == segment.number }
            }
            return
        }
        segment.echo = false
        judgeStop(segment, true)
        entry.nothing = 0
        lastActivity = now
        note = nil
        if ending != nil || reply == nil {
            join(segment)
        } else if speaking == nil || entry.segments.contains(segment.number) {
            // Its last words may also come (or only be confirmed) when Loore's
            // voice has begun: only more words than were sent change anything.
            join(segment)
            if hasNewWords { dropReply() }
        } else {
            segment.aside = CallWords.letsLooreGoOn(ownWords(segment), final: segment.final)
            if !segment.aside { stopLoore(segment) }
        }
    }

    // MARK: The turn

    private func sendTurn(silent: Bool = false, final: Bool = false) {
        let earlier = entry.posting
        turns += 1
        let key = "\(keyPrefix)\(turns)"
        var numbers = entry.segments
        for s in loose where s.committedAt != nil && isMissing(s) && !numbers.contains(s.number) {
            numbers.append(s.number)
        }
        numbers.sort()
        entry.segments = numbers
        let missing = numbers.contains { segments[$0].map(isMissing) ?? false }
        // The recording of these is used; their words are not waited for. Until
        // the thread has them, only the recording does (see isMissing).
        if missing {
            for s in numbers.compactMap({ segments[$0] }) {
                s.unheard = isMissing(s)
                s.final = true
                s.lost = false
            }
        }
        entry.sentWords = wordsBySegment(numbers)
        entry.owed = false
        entry.listening = false
        entry.silentSent = silent
        entry.posting = Posting(key: key, segments: numbers, words: entry.sentWords, missing: missing)
        if final {
            ending?.key = key
            ending?.sentAt = now
        } else {
            reply = Reply(key: key, askedAt: now)
        }
        note = nil
        command(.turn(CallTurn(key: key, text: text(of: numbers), parentId: parentId, replaces: entry.id,
                               silent: silent, segments: numbers, missing: missing, pausedAt: quietSince,
                               final: final ? .init(promised: promised, after: earlier?.key) : nil)))
    }

    // MARK: The end

    private func isWorth(_ text: String) -> Bool { CallWords.hasWords(text) && !CallWords.onlyHesitation(text) }

    /// Also what was said last, when its words have not come in time.
    private func isLost(_ s: Segment) -> Bool { isMissing(s) || (!s.final && isLongEnough(s)) }

    private func joinLost() { loose.filter { isLost($0) && !$0.aside && !$0.echo }.forEach(join) }

    /// There was a voice since the last answer, and no word of it came.
    private var isUnwritten: Bool {
        loose.filter { !$0.aside && !$0.echo && !$0.settled && $0.startedAt >= passedAt
                       && !CallWords.hasWords($0.text) }
            .reduce(0) { $0 + ($1.endedAt ?? now) - $1.startedAt } >= CallRules.unwritten
    }

    /// Something may have been said that only the recording has: that, or not one turn
    /// was sent in all this time (a voice that hardly stands out from the room). It is
    /// never deleted: the recording is used as any other is.
    private var isUnheard: Bool { turns == 0 || isUnwritten }

    private func isOver(_ how: CallPicture.Over) {
        over = how
        ending = nil
        voice = false
    }

    private func finish() {
        guard let ending else { return }
        joinLost()
        // The app closes while a turn is on its way: it arrives all the same, unless
        // it is in trouble.
        let posting = entry.posting
        let known = posting.flatMap { $0.trouble ? nil : $0 }
        let has = Set(entry.saved + (known?.segments ?? []))
        let text = unknownWords(known?.words ?? entry.savedWords)
        if entry.id != nil, posting == nil { keepRecording() }
        command(.finish(CallFinish(
            reason: ending.reason, message: ending.message, code: ending.code,
            text: isWorth(text) ? text : nil, parentId: entry.id ?? parentId,
            missing: entry.segments.contains { !has.contains($0) && (segments[$0].map(isLost) ?? false) },
            unheard: isUnheard)))
        isOver(.finished(ending.reason, message: ending.message, code: ending.code))
    }

    /// The recording that runs along goes on alone: it holds everything since the
    /// last answer that was heard.
    private func goOnRecording(_ why: CallPlainReason) {
        if speaking != nil { hush(ended: true) } else if reply != nil { dropReply() }
        command(.over(.recording(why: why, parentId: parentId)))
        isOver(.recording(why))
    }

    private func endCall(_ reason: CallEndReason, message: String? = nil, code: String? = nil) {
        if over != nil || ending != nil { return }
        if speaking != nil {
            hush(ended: true)
        } else if let reply, reason == .leave {
            // It is written all the same, and stands in the thread.
            command(.silence)
            if let id = reply.id { command(.unfollow(replyId: id)) }
        } else if reply != nil {
            dropReply()
        }
        ending = Ending(reason: reason, message: message, code: code, at: now)
        stopVoice()
    }

    /// Stop: all that was not answered yet gets the usual reply, in one request.
    /// Without the words, or where some may be missing, the recording does it, as it
    /// always did. Only when all that was said is answered, there is nothing to do.
    /// Stop, and nothing is unanswered: Loore's closing turn is asked for.
    private func sendStop() {
        turns += 1
        let key = "\(keyPrefix)\(turns)"
        entry.posting = Posting(key: key, segments: [], words: SegmentWords(), missing: false)
        ending?.key = key
        ending?.sentAt = now
        // What Loore promised is asked for as words are: without an answer the recording does it.
        ending?.isEmpty = !promised
        command(.turn(CallTurn(key: key, text: "", parentId: parentId, replaces: nil, silent: false, segments: [],
                               missing: false, pausedAt: quietSince,
                               final: .init(promised: promised, after: nil))))
    }

    private func answerStop() {
        joinLost()
        let isOpen = entry.id != nil || entry.posting != nil
        let isSaid = isWorth(text(of: entry.segments))
        // The transcription never said what it was: a short "yes", or nothing. Also
        // over Loore's voice, which Stop may just have ended.
        let isUnknown = loose.contains { !$0.final && !$0.aside && !$0.echo && $0.startedAt >= heldSince }
        if isUnknown || entry.segments.contains(where: { segments[$0].map(isLost) ?? false })
            || entry.posting?.missing == true || (isOpen && !isSaid)
            || isUnwritten || (turns == 0 && !isSaid) {
            goOnRecording(.finalize)
        } else if isSaid {
            sendTurn(final: true)
        } else {
            sendStop()
        }
    }

    private func stopCall(_ reason: CallEndReason) {
        if over != nil || ending != nil { return }
        endCall(reason)
        ending?.stop = true
    }

    /// Whether Stop is pressed just as Loore begins to speak (or a second time right after
    /// that).
    private var isForThisAnswer: Bool {
        guard let speaking else { return false }
        return now - (stopAt ?? speaking.soundAt ?? now) < CallRules.stopHeard
    }

    /// Loore has given an answer in this conversation that was heard, in part at least.
    var hasAnswered: Bool { lastReply != nil || speaking != nil }

    /// Before Stop is told: whether this answer will be said to its end.
    var letsAnswerEnd: Bool {
        now = clock()
        return over == nil && ending == nil && isForThisAnswer
    }

    private func stopVoice() {
        guard voice else { return }
        voice = false
        voiceEndedAt = now
    }

    // MARK: What time decides

    private func commitSegment(_ segment: Segment) {
        segment.committedAt = now
        segment.endedAt = min(now, quietSince)
        command(.commit(segment: segment.number))
        current = segment.number + 1
        // The sound goes on (a noise): the next segment has begun.
        if voice { openSegment() }
    }

    /// Whether the sentence that ends before segment `next` was still at its end
    /// when both were heard as one.
    private func isSentenceEnd(_ number: Int, _ next: Int, _ words: SegmentWords) -> Bool {
        CallWords.endsSentence(words[number] ?? "") && segments.values.contains { s in
            s.final && !s.lost && s.again.contains(number) && (s.number == next || s.again.contains(next))
        }
    }

    private func soundAgain() -> Again {
        if speaking != nil || offlineSince != nil || entry.nothing >= CallRules.againForNothing
            || entry.posting?.missing == true { return Again() }
        let words = wordsBySegment(entry.segments)
        var again = Again()
        var length = 0.0
        var n = current - 1
        while let s = segments[n] {
            if s.closed || s.aside || s.echo || s.lost || s.unheard || s.settled { break }
            // Nobody knows which words the last seconds of its sound hold.
            if s.kept { break }
            // Loore's own words were cut off its beginning.
            if s.from != nil, ownWords(s) != CallWords.trimmed(s.text) { break }
            if entry.segments.contains(n) || !s.final {
                let ms = (s.endedAt ?? now) - s.startedAt + CallRules.around
                if let first = again.numbers.first, isSentenceEnd(n, first, words) { break }
                again.inside = length + ms > CallRules.again
                // Two or three words alone would not be recognised again: before
                // them comes the end of the longer piece, too.
                if again.inside, length >= CallRules.again / 2 { break }
                again.numbers.insert(n, at: 0)
                length += ms
                if again.inside { break }
            } // else: a sound without words
            n -= 1
        }
        // Of a piece that makes it too long only the end is sent.
        guard !again.numbers.isEmpty else { return Again() }
        again.skip = max(0, 1 - CallRules.again / length)
        return again
    }

    private func openSegment() {
        let again = soundAgain()
        let segment = Segment(number: current, startedAt: voiceSince, again: again, sure: sure)
        segment.kept = starting
        segments[current] = segment
        if !again.numbers.isEmpty {
            command(.again(segment: current, segments: again.numbers,
                           seconds: again.skip > 0 ? CallRules.again / 1000 : nil))
        }
        if speaking != nil {
            listenAlong(segment)
        } else if let lastReply, (lastReply.heard ?? 0) == 0, let finishedAt = lastReply.finishedAt,
                  segment.startedAt - finishedAt < CallRules.echoBegins {
            segment.from = lastReply
            segment.fromCharacter = max(0, lastReply.length - 90)
            segment.spoken = lastReply.slice(segment.fromCharacter)
        }
    }

    /// How much of Loore's answer was left when this was said, in ms.
    private func left(after segment: Segment) -> Double {
        guard let place = segment.place, let at = place.at else { return now - (segment.endedAt ?? now) }
        let lengths = (lastReply?.parts ?? []).dropFirst(at.part).map { ($0?.seconds ?? 0) * 1000 }
        return lengths.reduce(0, +) - at.share * (lengths.first ?? 0) + place.more
    }

    private func finishReply() {
        guard let reply, reply.done, reply.played >= reply.loaded else { return }
        if !reply.begun, reply.loaded > 0 { return } // waits for the person's sound
        reply.finishedAt = now
        if let error = reply.error { note = error }
        if let id = reply.id { command(.unfollow(replyId: id)) }
        startNextEntry()
        // "Yes", said over Loore's last words, is an answer; earlier it only
        // showed that the person was listening.
        for s in loose where s.aside {
            if left(after: s) < CallRules.answer {
                join(s)
            } else if s.final {
                s.closed = true
            }
        }
    }

    private func loadParts(_ reply: Reply) {
        guard let id = reply.id else { return }
        while reply.loaded < reply.parts.count, let part = reply.parts[reply.loaded] {
            command(.load(replyId: id, index: reply.loaded, url: part.url, seconds: part.seconds))
            reply.loaded += 1
        }
    }

    /// Loore's voice begins unless the person may be going on.
    private var mayBegin: Bool {
        if voice, !isNoise { return false }
        if loose.contains(where: { !entry.saved.contains($0.number)
            && isWaiting($0, patience: CallRules.noWord) }) { return false }
        let words = entry.segments.last.flatMap { segments[$0] }.map(newWords) ?? ""
        return !(CallWords.hasWords(words) && CallWords.onlyHesitation(words) && quietFor < CallRules.hesitation)
    }

    private func settle() {
        if over != nil { return }

        // The answer that Stop let go on was heard, or what the person had said before Stop
        // has ended it: now it is as after any Stop.
        if stopAt != nil, speaking == nil { stopCall(.stopped) }

        // The live time is used up with the answer that was just heard.
        if ending == nil, reply == nil, let then = lastReply?.then {
            lastReply?.then = nil
            if then == .close { endCall(.close) } else { goOnRecording(.limit) }
            if over != nil { return }
        }

        if let open = segments[current], open.committedAt == nil {
            // What is said before the server has answered stays in one piece: it is
            // understood better as a whole, and nothing waits for it.
            let quiet = !starting && quietFor >= CallRules.commit
                && (!voice || CallWords.hasWords(newWords(of: open)))
            if quiet || ending != nil { commitSegment(open) }
        }

        if let ending, ending.isEmpty {
            // Nothing of theirs is on its way: they don't wait for a slow line.
            if now - ending.sentAt >= CallRules.ending { finish() }
            return
        }
        if let ending, ending.key != nil {
            if entry.posting?.trouble == true, now - ending.sentAt >= CallRules.stopTrouble {
                goOnRecording(.finalize)
            }
            return
        }
        if let ending {
            let waiting = loose.contains { s in
                offlineSince == nil ? !s.final : isWaiting(s, patience: CallRules.ending)
            } || (!ending.stop && entry.posting.map { !$0.trouble } ?? false)
            if waiting, now - ending.at < CallRules.ending { return }
            if ending.stop { answerStop() } else { finish() }
            return
        }

        if let offlineSince, !starting, now - offlineSince >= CallRules.plainAfter { plain = plain ?? .lost }
        if let plain, reply == nil, entry.posting.map(\.trouble) ?? true {
            goOnRecording(plain)
            return
        }

        if let reply, let id = reply.id, !reply.begun, reply.loaded > 0, mayBegin {
            reply.begun = true
            command(.begin(replyId: id))
        }

        if speaking != nil { loose.filter { !$0.final }.forEach(listenAlong) }
        if reply != nil, offlineSince != nil, voice, sure || speaking == nil,
           now - (speaking != nil ? sureSince : voiceSince) >= CallRules.unheardSpeech,
           let segment = segments[current] {
            if speaking != nil {
                interrupt(segment)
            } else {
                join(segment)
                dropReply()
            }
        }
        if let soundAt = speaking?.soundAt, !voice,
           now - max(soundAt, voiceEndedAt) >= CallRules.noEcho { noEcho = true }
        if speaking?.soundAt != nil, offlineSince == nil, voice, sure, let speech = segments[current],
           now - sureSince >= CallRules.hold, dip == 0, !CallWords.hasWords(speech.text), !isNoise,
           isHeld || mayHold {
            speech.stopped = true
            hold()
        }
        if isQuieter, speaking != nil {
            let undecided = loose.contains {
                $0.sure && !$0.aside && !$0.echo && isWaiting($0, patience: CallRules.noWord)
            }
            if voice && sure ? isNoise : !undecided { beLouder() }
        }
        if let reply = speaking, now - (reply.soundAt ?? now) >= CallRules.keep { keepRecording() }
        if let at = alarmAt, now - at >= CallRules.sensitiveAgain {
            alarmAt = nil
            wordless = 0
            command(.asSensitive)
        }

        let heardAll = !loose.contains { !$0.aside && !$0.echo && isWaiting($0) }
        if reply == nil, entry.posting == nil, heardAll, !starting {
            let lost = loose.contains { isMissing($0) && !$0.unheard && $0.committedAt != nil }
            let text = text(of: entry.segments)
            let usual = CallWords.endsSentence(text) ? CallRules.sentencePause : CallRules.pause
            let pause = entry.unused >= CallRules.maxDropped ? CallRules.longPause : usual
            let said = !CallWords.onlyHesitation(text)
            if (entry.owed && said) || hasNewWords || lost, quietFor >= pause {
                sendTurn()
            } else if entry.listening, !entry.silentSent, !muted, microphone, quietFor >= CallRules.silent {
                sendTurn(silent: true)
            }
        }

        // Without the transcription there are no words, but somebody speaks.
        if voice, offlineSince != nil { lastActivity = now }
        let busy = entry.posting.map { !$0.trouble } ?? (reply != nil)
        if !busy, now - lastActivity >= CallRules.nobodySpoke {
            stopCall(.quiet)
            settle()
        }
    }

    // MARK: Events

    /// The thread has the entry as it was sent.
    private func entrySaved(_ entryId: Int, _ text: String?) {
        guard let posting = entry.posting else { return }
        let numbers = posting.segments
        entry.id = entryId
        entry.saved = numbers
        entry.savedWords = posting.words
        entry.posting = nil
        numbers.forEach { segments[$0]?.unheard = false }
        guard let text, !text.isEmpty else { return }
        // Its words from the recording, for all of its segments: what the
        // transcription still says of them would double them. So would the segment
        // after them, when their sound was sent again with it: `fixed` is what
        // each of them says, and what was not known before is the last one's.
        var words = [text]
        if numbers.count > 1 {
            let known = wordsBySegment(numbers).values
            var heard = CallWords.heardAgain(known, text)
            let added = heard.removeLast()
            let last = heard.removeLast()
            let isOther = added == CallWords.trimmed(text) && CallWords.hasWords(known.joined(separator: " "))
            words = isOther ? known
                : heard + [[last, added].filter { !$0.isEmpty }.joined(separator: " ")]
        }
        for (i, n) in numbers.enumerated() {
            guard let segment = segments[n] else { continue }
            segment.text = i == 0 ? text : ""
            segment.spoken = nil
            segment.from = nil
            segment.settled = true
            segment.again = []
            segment.fixed = words[i]
        }
        entry.sentWords = wordsBySegment(numbers)
        entry.savedWords = entry.sentWords
    }

    private func reply(_ replyId: Int) -> Reply? { reply?.id == replyId ? reply : nil }

    private func heardWords(_ number: Int, _ text: String, final: Bool, lost: Bool) {
        guard let segment = segments[number], !segment.closed, !segment.settled,
              !segment.final || final else { return }
        let before = CallWords.words(newWords(of: segment)).count
        let said = CallWords.asSaid(text)
        if said != segment.text { segment.wordAt = now }
        segment.text = said
        if final { segment.final = true }
        let gained = CallWords.words(newWords(of: segment)).count
        // Words of the sound that goes on now show that it is speech.
        if number == current, gained > before { lastWordAt = now }
        if final, !lost, gained == 0, !segment.again.isEmpty { entry.nothing += 1 }
        if final, !lost { segment.unheard = false }
        if lost { segment.lost = true }
        if final, !lost, segment.from != nil, segment.sure, !CallWords.hasWords(segment.text) {
            wordless += 1
            if wordless >= CallRules.wordless { falseAlarm() }
        }
        // Its recording is on its way to be transcribed: that brings them.
        if let posting = entry.posting, posting.missing, posting.segments.contains(number) { return }
        judge(segment)
    }

    private func take(_ event: CallEvent) {
        switch event {
        case .sound(let since, let isSure):
            if muted || !microphone || ending != nil || (voice && (sure || !isSure)) { return }
            if !voice {
                voice = true
                voiceSince = now - since
            }
            sure = isSure
            if sure { sureSince = now - since }
            if segments[current] == nil { openSegment() }
            if sure { segments[current]?.sure = true }
            if sure, speaking != nil { beQuieter() }
        case .silence(let since):
            guard voice else { return }
            voice = false
            voiceEndedAt = max(voiceSince, now - since)
            if speaking != nil { segments[current]?.place = (position(), isHeld ? 0 : since) }
        case .words(let segment, let text, let final, let lost):
            heardWords(segment, text, final: final, lost: lost)
        case .offline(let isStarting):
            guard offlineSince == nil || starting else { return }
            starting = isStarting
            offlineSince = lastOffline.flatMap { now - $0.until < CallRules.back ? $0.since : nil } ?? now
        case .online:
            guard let since = offlineSince else { return }
            lastOffline = (since, now)
            offlineSince = nil
            starting = false
            // The kept sound is on its way: its words may take as long as ever.
            for s in loose where !s.final && s.committedAt != nil {
                s.committedAt = now
                s.resent = true
            }
            if let open = segments[current], open.kept {
                open.resent = true
                keptSentAt = now
            }
        case .microphone(let ok, let refused):
            microphone = ok
            blocked = ok ? nil : refused
            if ok { voiceEndedAt = now } else { stopVoice(); beLouder() }
        case .mute:
            guard !muted else { return }
            muted = true
            stopVoice()
            beLouder()
        case .unmute:
            guard muted else { return }
            muted = false
            // The eight seconds of silence count from here.
            voiceEndedAt = now
        case .answered(let key, let entryId, let replyId, let text, let then, let closing, let aloud, let code):
            guard entry.posting?.key == key else { return }
            if let ending, ending.key == key {
                if let entryId { entrySaved(entryId, nil) }
                keepRecording()
                if let replyId {
                    let closing = closing ? CallClosing(aloud: aloud, why: ending.reason) : nil
                    command(.over(.answered(replyId: replyId, entryId: entryId, closing: closing)))
                    isOver(.answered(replyId: replyId, entryId: entryId, closing: closing))
                } else {
                    command(.over(.ended(ending.reason, entryId: entryId, code: code)))
                    isOver(.ended(ending.reason, entryId: entryId, code: code))
                }
                return
            }
            if let entryId { entrySaved(entryId, text) } else { entry.posting = nil }
            if let reply, reply.key == key {
                reply.id = replyId
                reply.then = then
                if let replyId { command(.follow(replyId: replyId)) }
            } else if let replyId {
                // Dropped while the turn was on its way.
                command(.stop(replyId: replyId, heard: 0))
            }
        case .trouble(let key):
            if entry.posting?.key == key { entry.posting?.trouble = true }
        case .taken(let key):
            if entry.posting?.key == key { entry.posting?.trouble = false }
        case .refused(let key, let message, let code, let ends, let entryId):
            guard entry.posting?.key == key else { return }
            if let entryId { entrySaved(entryId, nil) } else { entry.posting = nil }
            if reply?.key == key { reply = nil }
            if ending?.isEmpty == true { return finish() }
            if ending?.key == key {
                if entryId == nil, !entry.segments.isEmpty { return goOnRecording(.finalize) }
                keepRecording()
                command(.over(.refused(message: message, code: code, entryId: entryId)))
                isOver(.refused(message: message, code: code, entryId: entryId))
            } else if !ends {
                note = message
            } else if entryId == nil {
                // Nothing of it is saved but in the recording, and with that the
                // usual Stop asks again.
                goOnRecording(code == "live_over" ? .limit : .lost)
            } else {
                endCall(.refused, message: message, code: code)
            }
        case .text(let replyId, let text, let atStop):
            guard let reply = reply(replyId) else { return }
            reply.text = text
            reply.atStop = reply.atStop || atStop
        case .part(let replyId, let index, let url, let seconds, let text):
            guard let reply = reply(replyId), index >= 0 else { return }
            while reply.parts.count <= index { reply.parts.append(nil) }
            guard reply.parts[index] == nil else { return }
            reply.parts[index] = Part(url: url, seconds: seconds, text: text)
            loadParts(reply)
        case .listening(let replyId, let untilStop):
            guard let reply = reply(replyId), !reply.begun else { return }
            command(.unfollow(replyId: replyId))
            self.reply = nil
            entry.unused += 1
            entry.listening = true
            if untilStop { goOnRecording(.untilStop) }
        case .done(let replyId, let text, let speech, let atStop):
            guard let reply = reply(replyId) else { return }
            reply.atStop = reply.atStop || atStop
            if let text, !text.isEmpty { reply.text = text }
            reply.done = true
            if !speech { reply.error = CallRules.silentReplyText }
            finishReply()
        case .failed(let replyId, let error):
            guard let reply = reply(replyId) else { return }
            if reply.loaded > 0 {
                reply.done = true
                reply.error = error
                finishReply()
                return
            }
            // The entry stays open: it had no answer, so what the person says
            // next belongs to it.
            command(.unfollow(replyId: replyId))
            self.reply = nil
            note = error
            lastActivity = now
        case .sounding(let replyId):
            if let reply = reply(replyId), reply.soundAt == nil { reply.soundAt = now }
        case .heard(let replyId, let index):
            guard let reply = reply(replyId) else { return }
            reply.played = max(reply.played, index + 1)
            finishReply()
        case .stop(let atOnce):
            guard ending == nil else { return }
            if atOnce || !isForThisAnswer {
                stopCall(.stopped)
            } else if stopAt == nil {
                stopAt = now
                take(.silence(since: 0))
                command(.deaf)
            }
        case .plain(let why, let atOnce):
            plain = why
            guard atOnce, ending == nil else { return }
            // Nothing is recorded any more: the answer can't be heard to its end.
            if stopAt != nil { stopCall(.stopped) } else { goOnRecording(why) }
        case .leave:
            // The request that answers Stop outlives the screen.
            if ending?.key != nil {
                isOver(.leave)
                command(.over(.leave))
                return
            }
            endCall(.leave)
            ending?.reason = .leave
            finish()
        case .tick(let quiet):
            dip = quiet
        }
    }

    private func answeredLate(_ over: CallPicture.Over, _ entryId: Int?, _ replyId: Int?, _ text: String?) {
        if case .recording = over {
            // The recording goes on with its entry, so nobody hears it.
            entry.posting = nil
            if let replyId { command(.stop(replyId: replyId, heard: 0)) }
        } else if let entryId {
            // Its own recording can go, and the thread is known.
            entrySaved(entryId, text)
            reply?.id = replyId
            keepRecording()
        }
    }

    func handle(_ event: CallEvent) -> [CallCommand] {
        out = []
        now = clock()
        if let over {
            // The answer to a turn that was on its way.
            switch event {
            case .answered(let key, let entryId, let replyId, let text, _, _, _, _) where entry.posting?.key == key:
                answeredLate(over, entryId, replyId, text)
            case .refused(let key, _, _, _, let entryId) where entry.posting?.key == key:
                answeredLate(over, entryId, nil, nil)
            case .trouble(let key) where entry.posting?.key == key,
                 .taken(let key) where entry.posting?.key == key:
                answeredLate(over, nil, nil, nil)
            default: break
            }
            return out
        }
        take(event)
        settle()
        return out
    }

    // MARK: What the screen shows

    /// "Thinking" says that the person's turn is over. A pause is not the end of it,
    /// though a reply is already asked for: they may go on until Loore's voice begins,
    /// and with an unfinished sentence Loore waits for them. So it is over when the
    /// model has begun to answer (it could have waited), when the sentence was closed
    /// and stayed so, or after a long silence.
    private var isThinking: Bool {
        if reply == nil, entry.posting == nil { return false }
        if !mayBegin { return false } // they speak, or may be going on
        if entry.silentSent || reply?.text.isEmpty == false { return true }
        let isClosed = entry.posting?.missing == true || CallWords.endsSentence(text(of: entry.segments))
        return quietFor >= (isClosed ? CallRules.turnOver : CallRules.silent)
    }

    private var state: CallPicture.State {
        if over != nil { return .ended }
        if ending != nil { return .ending }
        if stopAt != nil { return .speaking }
        if !microphone { return .noMicrophone }
        if let offlineSince, !starting, now - offlineSince >= CallRules.reconnectingAfter { return .reconnecting }
        if entry.posting?.trouble == true { return .reconnecting }
        if muted { return .muted }
        if speaking != nil { return .speaking }
        return isThinking ? .thinking : .listening
    }

    /// The sentence being said, or the last one that was.
    private func sentence(of source: Reply, at: Int) -> String {
        guard !source.parts.isEmpty else { return source.text }
        let places = CallWords.places(of: source.partTexts.compactMap { $0 }, in: source.text)
        return CallWords.sentence(of: source.slice(0, places.last?.end), at: at)
    }

    func view() -> CallPicture {
        let words = text(of: entry.segments)
        var loore: String?
        if let reply = speaking {
            loore = sentence(of: reply, at: heardNow(reply))
        } else if let lastReply, words.isEmpty {
            loore = sentence(of: lastReply, at: lastReply.heard ?? lastReply.length)
        }
        return CallPicture(state: state, muted: muted, blocked: blocked,
                           words: speaking != nil || words.isEmpty ? nil : words, loore: loore,
                           note: note, over: over, node: reply?.id ?? entry.id ?? lastReply?.id,
                           last: stopAt != nil && speaking != nil)
    }
}
