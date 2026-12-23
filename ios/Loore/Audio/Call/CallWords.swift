import Foundation

/// What heard words mean for a live call: the web's `call/words.js`, function
/// by function (docs/LIVE-CALL.md, "iPhone"). Positions are UTF-16 offsets, as
/// in JavaScript, so both count the same characters of a reply as heard. The
/// tests replay a recording of the web's functions (`CallConformanceTests`).
enum CallWords {
    /// INTRODUCED HEURISTIC (as all numbers and lists here, the web's): words
    /// that show the person is listening and, on their own, don't stop Loore.
    private static let agreeing = [
        "mhm", "mhmm", "mmhm", "mmhmm", "mmmhmm", "mm", "mmm", "m h m", "uhhuh", "aha", "ah", "oh", "yeah", "yea", "yep",
        "yup", "yes", "right", "ok", "okay", "sure", "exactly", "true", "indeed",
        "i see", "i know", "got it", "of course", "makes sense", "go on",
        "thats right", "thats true",
        "jo", "jojo", "to jo", "jasně", "přesně", "přesně tak", "dobře", "ano", "to je pravda",
        "ja", "genau", "klar", "stimmt", "sí", "claro", "vale", "oui", "daccord", "voilà",
    ]
    /// Sounds of thinking: they stop nothing and are no answer on their own.
    private static let hesitating: Set<String> = [
        "um", "umm", "uh", "uhh", "uhm", "er", "erm", "eh", "hm", "hmm", "hmmm", "ehm", "äh", "ähm",
    ]
    private static let quietWords = Set(agreeing.filter { !$0.contains(" ") }).union(hesitating)
    private static let quietPhrases = agreeing.filter { $0.contains(" ") }
        .map { $0.split(separator: " ").map(String.init) }

    /// Scripts that put no spaces between words: each character counts as one.
    private static let unspaced = "\\p{Script=Han}\\p{Script=Hiragana}\\p{Script=Katakana}\\p{Script=Thai}"
        + "\\p{Script=Lao}\\p{Script=Khmer}\\p{Script=Myanmar}"
    private static let letters = "(?:(?![\(unspaced)])[\\p{L}\\p{N}\\p{M}])+"
    /// Hyphens and apostrophes join ("uh-huh" and "d'accord" are one word each).
    private static let joining = "[’'`´\\-‐‑]"
    private static let word = try! NSRegularExpression(
        pattern: "[\(unspaced)]\\p{M}*|\(letters)(?:\(joining)+\(letters))*")
    private static let joins = Set("’'`´-‐‑".utf16)
    /// JavaScript's `\s`.
    private static let space = "[\\s\\u000B\\uFEFF]"
    private static let notSpace = "[^\\s\\u000B\\uFEFF]"
    private static let sentenceEnd = try! NSRegularExpression(
        pattern: "[.?!。！？｡؟۔।॥።፧]+[\"'”’»›)\\]」』）]*\(space)*$")
    private static let sentenceEnds = try! NSRegularExpression(
        pattern: "[.!?…]+[\"'”’)\\]]*(?=\(space))|\\n+")
    private static let anySpace = try! NSRegularExpression(pattern: space)
    private static let anySpaces = try! NSRegularExpression(pattern: "\(space)+")
    private static let anyOther = try! NSRegularExpression(pattern: "\(notSpace)|$")
    private static let lastSpace = try! NSRegularExpression(pattern: "\(space)\(notSpace)*$")

    struct Token: Equatable {
        var word: String
        var start: Int
        var end: Int
    }

    // MARK: Words

    /// The words of a text, lower case, without punctuation, and where each
    /// begins and ends in it.
    static func tokens(_ text: String) -> [Token] {
        guard !text.isEmpty else { return [] }
        let ns = text as NSString
        return word.matches(in: text, range: NSRange(location: 0, length: ns.length)).map { match in
            var plain = ns.substring(with: match.range)
            if plain.utf16.contains(where: joins.contains) {
                plain = String(decoding: plain.utf16.filter { !joins.contains($0) }, as: UTF16.self)
            }
            return Token(word: plain.lowercased(), start: match.range.location, end: NSMaxRange(match.range))
        }
    }

    static func words(_ text: String) -> [String] { tokens(text).map(\.word) }

    private static let spelled = try! NSRegularExpression(
        pattern: "(^|[^\\p{L}\\p{N}])M H M(?![\\p{L}\\p{N}])")
    private static let sentenceBegins = try! NSRegularExpression(pattern: "(^|[.?!])\(space)*$")

    /// How a text is written down: where the transcription spells mhm in letters
    /// ("M H M"), as the word it was. Everything else stays as it was understood.
    static func asSaid(_ text: String) -> String {
        let ns = text as NSString
        var said = text as NSString
        // From the end, so that the places before stay where they are.
        for match in spelled.matches(in: text, range: NSRange(location: 0, length: ns.length)).reversed() {
            let at = NSMaxRange(match.range(at: 1))
            let isFirst = sentenceBegins.firstMatch(in: text, range: NSRange(location: 0, length: at)) != nil
            let letters = NSRange(location: at, length: NSMaxRange(match.range) - at)
            said = said.replacingCharacters(in: letters, with: isFirst ? "Mhm" : "mhm") as NSString
        }
        return said as String
    }

    static func trimmed(_ text: String) -> String {
        text.trimmingCharacters(in: spaces)
    }
    private static let spaces = CharacterSet.whitespacesAndNewlines
        .union(CharacterSet(charactersIn: "\u{FEFF}")).subtracting(CharacterSet(charactersIn: "\u{85}\u{200B}"))

    private static func slice(_ text: String, _ from: Int, _ to: Int? = nil) -> String {
        let ns = text as NSString
        let start = min(max(0, from), ns.length)
        let end = min(max(start, to ?? ns.length), ns.length)
        return ns.substring(with: NSRange(location: start, length: end - start))
    }

    /// `text` without its first `count` words, and up to there.
    static func text(_ text: String, from count: Int) -> String {
        if count <= 0 { return trimmed(text) }
        let tokens = tokens(text)
        return count < tokens.count ? trimmed(slice(text, tokens[count].start)) : ""
    }

    static func text(_ text: String, until count: Int) -> String {
        let tokens = tokens(text)
        return trimmed(count < tokens.count ? slice(text, 0, tokens[max(0, count)].start) : text)
    }

    static func hasWords(_ text: String) -> Bool { !tokens(text).isEmpty }

    /// Only sounds of thinking ("um", "hmm"), or nothing.
    static func onlyHesitation(_ text: String) -> Bool {
        words(text).allSatisfy(hesitating.contains)
    }

    /// How many of the first `words` are a quiet word or phrase.
    private static func quietWords(at words: ArraySlice<String>) -> Int {
        if let phrase = quietPhrases.first(where: { words.starts(with: $0) }) { return phrase.count }
        return words.first.map(quietWords.contains) == true ? 1 : 0
    }

    /// Whether `words`, the last one perhaps cut, are the beginning of one.
    private static func mayBecomeQuiet(_ words: ArraySlice<String>) -> Bool {
        let list = Array(words)
        let last = list.count - 1
        func begins(_ phrase: [String]) -> Bool {
            list.count <= phrase.count && list.enumerated().allSatisfy { k, w in
                k == last ? phrase[k].hasPrefix(w) : phrase[k] == w
            }
        }
        return quietPhrases.contains(where: begins) || quietWords.contains { begins([$0]) }
    }

    /// Whether `text` lets Loore go on speaking: nothing but words that show
    /// the person is listening. While the text is still coming (`final` false)
    /// its last word may be cut: "ye" waits for "yeah".
    static func letsLooreGoOn(_ text: String, final: Bool = true) -> Bool {
        var rest = words(text)[...]
        while !rest.isEmpty {
            let taken = quietWords(at: rest)
            if taken == 0 { return !final && mayBecomeQuiet(rest) }
            rest = rest.dropFirst(taken)
        }
        return true
    }

    // MARK: Loore's own voice

    /// How many of `heard`, in order, are found in `spoken` (longest common
    /// subsequence).
    private static func inOrder(_ heard: [String], _ spoken: [String]) -> Int {
        var previous = [Int](repeating: 0, count: spoken.count + 1)
        for word in heard {
            var row = [0]
            for j in 1...spoken.count {
                row.append(spoken[j - 1] == word ? previous[j - 1] + 1 : max(previous[j], row[j - 1]))
            }
            previous = row
        }
        return previous[spoken.count]
    }

    /// INTRODUCED HEURISTIC: this share of the heard words, in order, must be
    /// what Loore says at that moment for them to be its own voice.
    static let echoShare = 0.75

    /// Whether `heard` is Loore's own voice: the words it is saying (`spoken`,
    /// the text around the place its voice has reached).
    static func isEcho(_ heard: String, _ spoken: String, final: Bool = true) -> Bool {
        var words = words(heard)
        let said = Self.words(spoken)
        guard let last = words.last, !said.isEmpty else { return false }
        if !final {
            // The last word may be cut in the middle.
            if !said.contains(last) && said.contains(where: { $0.hasPrefix(last) }) { words.removeLast() }
            if words.isEmpty { return true }
        }
        return Double(inOrder(words, said)) / Double(words.count) >= echoShare
    }

    /// `heard` without Loore's own words at its start: a person who begins to
    /// speak over the loudspeaker is heard after a piece of the reply. Only a
    /// run of at least two words that stands in `spoken` just like that.
    static func withoutEcho(_ heard: String, _ spoken: String) -> String {
        let said = words(spoken)
        let words = words(heard)
        var longest = 0
        for start in said.indices {
            var n = 0
            while n < words.count, start + n < said.count, said[start + n] == words[n] { n += 1 }
            longest = max(longest, n)
        }
        return longest < 2 ? trimmed(heard) : text(heard, from: longest)
    }

    /// Whether `text` ends with a sentence's end, in whatever script. Not "…":
    /// that is how an unfinished sentence is written.
    static func endsSentence(_ text: String) -> Bool {
        let ns = text as NSString
        guard let match = sentenceEnd.firstMatch(in: text, range: NSRange(location: 0, length: ns.length))
        else { return false }
        return !ns.substring(with: match.range).hasPrefix("..")
    }

    // MARK: The same sound heard twice

    /// INTRODUCED HEURISTIC: what it costs to take one word for another. A word
    /// that begins like it is probably the same one, heard better.
    private static func difference(_ a: [UInt16], _ b: [UInt16]) -> Double {
        if a == b { return 0 }
        var same = 0
        while same < a.count, same < b.count, a[same] == b[same] { same += 1 }
        return same >= 2 && same * 2 >= max(a.count, b.count) ? 0.5 : 1
    }

    private struct Found {
        var skipped: Int
        var places: [Int]
        var end: Int
        var holds: Bool
        var whole: Bool
    }

    /// Finds the words `old` at the beginning of `words` (fewest differences).
    /// About `skip` of the old ones, the first, were not sent again. Answers how
    /// many first ones are not there (`skipped`), for each number of old words how
    /// many of the new stand for them (`places`), the end of the last one that was
    /// found (`end`), and whether `words` hold them: most of them, and at most one
    /// in five, or one, left out.
    private static func findAgain(_ old: [String], _ words: [String], skip: Int) -> Found {
        let old = old.map { Array($0.utf16) }
        let words = words.map { Array($0.utf16) }
        let size = min(words.count, 2 * old.count + 10)
        let width = size + 1
        // Single precision, as the web's Float32Array: ties fall the same way.
        var cost = [Float](repeating: 0, count: (old.count + 1) * width)
        var from = [UInt8](repeating: 0, count: (old.count + 1) * width) // 1 both, 2 an old word more, 3 a new one more
        for i in 0...old.count {
            for j in 0...size {
                var best = Double.infinity
                if j == 0 { best = skip != 0 ? 0.5 * Double(abs(i - skip)) : 0.9 * Double(i) }
                var way: UInt8 = 0
                func take(_ value: Double, _ next: UInt8) {
                    if value < best { best = value; way = next }
                }
                if i > 0, j > 0 {
                    take(Double(cost[(i - 1) * width + j - 1]) + difference(old[i - 1], words[j - 1]), 1)
                }
                if i > 0 { take(Double(cost[(i - 1) * width + j]) + 1, 2) }
                if j > 0 { take(Double(cost[i * width + j - 1]) + 1, 3) }
                cost[i * width + j] = Float(best)
                from[i * width + j] = way
            }
        }
        let last = old.count * width
        var at = 0
        for j in 0...size where j > 0 && cost[last + j] <= cost[last + at] { at = j }
        var places = [Int](repeating: 0, count: old.count + 1)
        var end = 0
        var i = old.count
        var j = at
        var leftOut = 0
        var same = 0
        places[i] = j
        while i > 0, from[i * width + j] != 0 {
            let way = from[i * width + j]
            if way == 1, difference(old[i - 1], words[j - 1]) < 1 {
                same += 1
                if end == 0 { end = j }
            }
            if way == 2, end != 0 { leftOut += 1 }
            if way != 2 { j -= 1 }
            if way != 3 {
                i -= 1
                places[i] = j
            }
        }
        let found = Double(old.count - i)
        // *skip* comes from the time and may be wrong by a few words. That is no
        // reason to doubt when two or more of the old words were found.
        let isSure = skip == 0 || same >= 2
        let start = skip != 0 ? 0.5 * Double(abs(i - skip)) : 0.9 * Double(i)
        return Found(skipped: i, places: places, end: end,
                     holds: end > 0 && Double(cost[last + at]) - (isSure ? start : 0) <= found / 2,
                     whole: Double(leftOut) <= max(1, found / 5))
    }

    /// A sentence with a breath in it is heard in pieces, and wrongly; so the
    /// sound of its pieces is sent again together with what follows, as one.
    /// - Parameters:
    ///   - olds: the words of the pieces as they were understood alone
    ///   - text: what was understood of all of it, and of what follows
    ///   - final: false while its words are still coming: until there are more of
    ///     them than the old ones, the old ones stay, so that nothing that was
    ///     shown disappears
    ///   - skip: the share of the old words whose sound was not sent again
    ///   - inside: the sound begins inside a sentence: its first two words were
    ///     understood better before, and stay
    /// - Returns: the words for each piece from now on, and last the new ones. When
    ///   `text` doesn't hold the old words, or some of them are missing in it, or
    ///   it is shorter than they are, they stay and only what is new is added:
    ///   nothing spoken is lost.
    static func heardAgain(_ olds: [String], _ text: String, final: Bool = true, skip: Double = 0,
                           inside: Bool? = nil) -> [String] {
        let inside = inside ?? (skip > 0)
        let old = olds.flatMap(words)
        let tokens = tokens(text)
        if tokens.isEmpty { return olds + [""] }
        if old.isEmpty { return olds + [trimmed(text)] }
        let skipping = Int((skip * Double(old.count) + 0.5).rounded(.down)) // Math.round
        if !final, tokens.count <= old.count - skipping { return olds + [""] }
        let found = findAgain(old, tokens.map(\.word), skip: skipping)
        guard found.holds else { return olds + [trimmed(text)] }
        let (skipped, end) = (found.skipped, found.end)
        let added = Self.text(text, from: end)
        if !found.whole || tokens.count < old.count - skipped { return olds + [added] }
        let length = (text as NSString).length
        func cut(_ j: Int) -> Int { j < tokens.count ? tokens[j].start : length }
        let staying = inside ? max(skipped, min(skipped + 2, old.count - 1)) : skipped
        var count = 0
        let next = olds.map { piece -> String in
            let first = count
            count += words(piece).count
            if count <= staying { return piece }
            let stays = first < staying ? Self.text(piece, until: staying - first) : ""
            // What was heard before the first old word belongs to the first piece.
            let begin = min(end, first <= staying ? (inside ? found.places[staying] : 0) : found.places[first])
            let heard = trimmed(slice(text, begin != 0 ? cut(begin) : 0, cut(min(end, found.places[count]))))
            return [stays, heard].filter { !$0.isEmpty }.joined(separator: " ")
        }
        // A last old word that was not found again was understood wrongly, or
        // left out: what stands in its place counts as new.
        return next + [added]
    }

    // MARK: How far Loore's voice has come

    struct Place: Equatable {
        var start: Int
        var end: Int
    }

    private static func index(of part: String, in text: NSString, from: Int) -> Int? {
        guard from <= text.length else { return nil }
        let found = text.range(of: part, options: .literal,
                               range: NSRange(location: from, length: text.length - from))
        return found.location == NSNotFound ? nil : found.location
    }

    /// Where each part of the speech stands in the reply, in characters. The
    /// parts are read aloud without markdown, so a part that is not found word
    /// for word is placed after the one before it.
    static func places(of parts: [String], in reply: String) -> [Place] {
        let ns = reply as NSString
        var places: [Place] = []
        var from = 0
        for part in parts {
            let text = trimmed(part)
            let length = (text as NSString).length
            var start = text.isEmpty ? from : (index(of: text, in: ns, from: from) ?? -1)
            var end = start + length
            if start < 0 {
                // Found by its first and last words instead.
                let words = split(text)
                let first = index(of: words.prefix(2).joined(separator: " "), in: ns, from: from)
                start = first ?? from + (firstMatch(anyOther, slice(reply, from)) ?? 0)
                let ending = words.suffix(2).joined(separator: " ")
                let last = index(of: ending, in: ns, from: start)
                if let last, Double(last - start) < Double(length) * 1.5 {
                    end = last + (ending as NSString).length
                } else {
                    end = start + length
                }
            }
            if ns.length > 0 { end = min(end, ns.length) }
            start = min(start, end)
            places.append(Place(start: start, end: end))
            from = end
        }
        return places
    }

    private static func split(_ text: String) -> [String] {
        let ns = text as NSString
        var pieces: [String] = []
        var at = 0
        for match in anySpaces.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
            pieces.append(ns.substring(with: NSRange(location: at, length: match.range.location - at)))
            at = NSMaxRange(match.range)
        }
        pieces.append(ns.substring(from: at))
        return pieces
    }

    private static func firstMatch(_ regex: NSRegularExpression, _ text: String) -> Int? {
        regex.firstMatch(in: text, range: NSRange(location: 0, length: (text as NSString).length))?.range.location
    }

    /// The characters of the reply that were heard when its voice is at
    /// `position` (which part, and how much of it was played): up to the end of
    /// the last whole word. `parts`: their texts, nil for one not here yet.
    static func charactersHeard(_ reply: String, _ parts: [String?], _ position: CallPosition?) -> Int {
        guard let position, position.part >= 0, !parts.isEmpty else { return 0 }
        let places = places(of: parts.compactMap { $0 }, in: reply)
        guard !places.isEmpty else { return 0 }
        let place = places[min(position.part, places.count - 1)]
        if position.part >= places.count || position.share >= 1 { return place.end }
        let at = place.start + Int((Double(place.end - place.start) * max(0, position.share)).rounded(.down))
        let ns = reply as NSString
        let character = at < ns.length ? ns.substring(with: NSRange(location: at, length: 1)) : " "
        if firstMatch(anySpace, character) != nil { return at }
        guard let space = firstMatch(lastSpace, slice(reply, place.start, at)) else { return place.start }
        return place.start + space
    }

    /// The sentence of `text` that holds the character `at`. A point inside a
    /// word or a number ("3.5") ends nothing: a space has to follow.
    static func sentence(of text: String, at: Int) -> String {
        let ns = text as NSString
        var start = 0
        var sentence = ""
        for match in sentenceEnds.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
            let end = NSMaxRange(match.range)
            let found = trimmed(ns.substring(with: NSRange(location: start, length: end - start)))
            if !found.isEmpty { sentence = found }
            if at < end, !found.isEmpty { return found }
            start = end
        }
        let rest = trimmed(ns.substring(from: start))
        return rest.isEmpty ? sentence : rest
    }

    /// The last words of a long text, from a word's start.
    static func tail(of text: String, length: Int) -> String {
        let ns = text as NSString
        if ns.length <= length { return text }
        let cut = ns.substring(from: ns.length - length)
        return "… " + slice(cut, (firstMatch(anySpace, cut) ?? -1) + 1)
    }
}

/// How far Loore's voice has come: which part of the speech, and the share of
/// it that was heard.
struct CallPosition: Equatable, Sendable {
    var part: Int
    var share: Double
}
