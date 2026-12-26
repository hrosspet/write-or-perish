import Foundation

/// A recording's text in a form's box. The person can change the box while they still speak, and after
/// Stop until all of the sound is text (A.247; web `utils/lateWords.js`, docs/DRAFTS.md). What they
/// changed stays, and nothing is taken out of the box. The server answers the recording's whole text
/// each time; the paragraphs that are new in it are added at their place in the recording, and at the
/// end where the person changed the text at that place.
struct SpokenText {
    static let atTheEnd = "Some of what you said became text later. "
        + "It is at the end, because you had changed the text where it belongs."

    private static let gap = "\n\n"
    /// INTRODUCED HEURISTIC (the web's): a place between two paragraphs is found again when so many
    /// characters before it, or after it, stand in the box as they came, once, with the empty line.
    private static let nextToIt = 40

    /// The box when the recording began.
    private let typed: String
    /// The box right before the recording's first words, and as the last ones left it.
    private var before: String
    private var after: String
    /// The recording's text as it came last.
    private var had = ""
    /// Some of it is at the end that belongs elsewhere.
    private(set) var isMoved = false
    /// What the last words added to the box: where, and how much (as UIKit counts).
    private var added: [(at: Int, length: Int)] = []

    /// - Parameter box: the form's text when the recording begins.
    init(after box: String) {
        typed = box
        before = box
        after = box
    }

    /// Nothing was in the box when the recording began.
    var beganEmpty: Bool { typed.jsTrimmed.isEmpty }

    /// Whether words of the recording have come.
    var hasWords: Bool { !had.isEmpty }

    /// Whether a paragraph of the recording stands in `box` as it came.
    func isIn(_ box: String) -> Bool {
        Self.paragraphs(had).contains { !$0.jsTrimmed.isEmpty && box.range(of: $0, options: .literal) != nil }
    }

    /// - Returns: the text for the box when the form doesn't get the recording after all.
    func without(in box: String) -> String { box == after ? before : box }

    /// Where the caret belongs that stood at `place` before the last words came.
    func caret(_ place: Int) -> Int {
        added.reduce(place) { $1.at < place ? $0 + $1.length : $0 }
    }

    /// - Parameter has: the recording's text as it is now.
    /// - Returns: the text for the box.
    mutating func put(_ has: String, into box: String) -> String {
        if had.isEmpty { before = box }
        let start = typed + Self.gap(after: typed)
        let asItCame = had.isEmpty ? typed : start + had
        let known = Self.paragraphs(had), now = Self.paragraphs(has)
        had = has
        added = []
        let new = Self.whatIsNew(in: now, over: known)
        if new == nil, box == asItCame {
            // The recording's text is another one, and nobody changed it here.
            after = has.isEmpty ? box : start + has
            return after
        }

        var inserts: [(at: String.Index, text: String)] = []
        var atEnd: [String] = []
        for (place, words) in new ?? [(-1, now.filter { !known.contains($0) })] {
            if place == known.count {
                atEnd += words
                continue
            }
            // Before the first words: right after what was in the box before.
            var at = place == 0 ? Self.end(of: start, in: box) : nil
            let isFirst = at != nil
            if !isFirst, place > 0 || (place == 0 && !typed.jsTrimmed.isEmpty) {
                let words = known[..<max(place, 0)].joined(separator: Self.gap)
                at = Self.samePlace(in: box, as: asItCame, at: start.unicodeScalars.count
                    + (place == 0 ? -Self.gap.count : words.unicodeScalars.count))
            }
            // Nobody said the heading: not without the words it stands above.
            let isBare = at.map { box[$0...].allSatisfy(\.isWhitespace) } ?? true
            let words = isBare && words.first.map(Self.isHeading) == true ? Array(words.dropFirst()) : words
            if words.isEmpty { continue }
            if let at {
                let text = words.joined(separator: Self.gap)
                inserts.append((at, isFirst ? text + Self.gap : Self.gap + text))
            } else {
                atEnd += words
                if !box.jsTrimmed.isEmpty { isMoved = true }
            }
        }
        if !atEnd.isEmpty {
            inserts.append((box.endIndex, Self.gap(after: box) + atEnd.joined(separator: Self.gap)))
        }
        inserts.sort { $0.at < $1.at }
        added = inserts.map { (box.utf16.distance(from: box.startIndex, to: $0.at), $0.text.utf16.count) }
        after = ""
        var rest = box.startIndex
        for (at, text) in inserts {
            after += box[rest..<at] + text
            rest = at
        }
        after += box[rest...]
        return after
    }

    /// Found by scalars (`.literal`): a "\r" and the line break after it are one character.
    private static func paragraphs(_ text: String) -> [String] {
        var paragraphs: [String] = [], rest = text[...]
        while let end = rest.range(of: gap, options: .literal) {
            paragraphs.append(String(rest[..<end.lowerBound]))
            rest = rest[end.upperBound...]
        }
        return text.isEmpty ? [] : paragraphs + [String(rest)]
    }

    /// What makes an empty line between `text` and what comes after it.
    private static func gap(after text: String) -> String {
        let end = text.unicodeScalars.suffix(2)
        if text.jsTrimmed.isEmpty || end.elementsEqual(gap.unicodeScalars) { return "" }
        return end.last == "\n" ? "\n" : gap
    }

    /// The paragraphs of `now` that aren't in `known`, each run of them with how many of `known` stand
    /// before it. nil: `now` isn't `known` with something added.
    private static func whatIsNew(in now: [String], over known: [String]) -> [(place: Int, words: [String])]? {
        var runs: [(place: Int, words: [String])] = []
        var place = 0
        for paragraph in now {
            if place < known.count, paragraph == known[place] {
                place += 1
            } else if let last = runs.indices.last, runs[last].place == place {
                runs[last].words.append(paragraph)
            } else {
                runs.append((place, [paragraph]))
            }
        }
        return place == known.count ? runs : nil
    }

    /// Where `box` has the empty line that `text` has at `at`; nil if it can't be said.
    private static func samePlace(in box: String, as text: String, at: Int) -> String.Index? {
        if box == text { return index(at, in: box) }
        let line = index(at, in: text), next = index(at + gap.count, in: text)
        if let found = once(text[index(at - nextToIt, in: text)..<next], in: box) {
            return box.unicodeScalars.index(found.upperBound, offsetBy: -gap.count)
        }
        return once(text[line..<index(at + gap.count + nextToIt, in: text)], in: box)?.lowerBound
    }

    /// Counted in scalars: their number is the sum when two texts are joined, that of characters
    /// may be less.
    private static func index(_ count: Int, in text: String) -> String.Index {
        let all = text.unicodeScalars
        return all.index(all.startIndex, offsetBy: min(max(count, 0), all.count))
    }

    /// Where `start`, which `box` begins with, ends in it.
    private static func end(of start: String, in box: String) -> String.Index? {
        start.isEmpty ? box.startIndex : box.range(of: start, options: [.anchored, .literal])?.upperBound
    }

    private static func once(_ words: Substring, in box: String) -> Range<String.Index>? {
        guard let found = box.range(of: words, options: .literal),
              box.range(of: words, options: .literal, range: box.index(after: found.lowerBound)..<box.endIndex) == nil
        else { return nil }
        return found
    }

    /// What the server puts above the text of a finished dictation that begins a thread.
    private static func isHeading(_ words: String) -> Bool {
        words.range(of: #"^# \d{4}-\d\d-\d\d \d\d:\d\d:\d\d "#, options: .regularExpression) != nil
    }
}
