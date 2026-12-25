import Foundation

/// A recording's text in a form's box, while it is dictated or recovered. The server answers the
/// whole text so far each time, and the person may write in the box meanwhile: what they write
/// stays, and what the recording adds goes after it.
struct SpokenText {
    /// The box as the person last left it, and what of the recording's text stood in it then.
    private var written: String
    private var inWritten = ""
    /// The recording's text and the whole box as they were last put together.
    private var spoken = ""
    private var shown: String

    /// - Parameter box: the form's text when the recording begins.
    init(after box: String) {
        written = box
        shown = box
    }

    /// - Returns: the text for the box, with the recording's text as it is now.
    mutating func put(_ text: String, into box: String) -> String {
        if box != shown {
            written = box
            inWritten = spoken
        }
        spoken = text
        shown = Self.join(written, had: inWritten, now: text)
        return shown
    }

    /// Whether words of the recording have come.
    var hasWords: Bool { !spoken.isEmpty }

    /// - Returns: the text for the box when the form doesn't get the recording after all: as the
    ///   person last left it.
    func without(in box: String) -> String { box == shown ? written : box }

    /// `written` (in which the recording's text `had` stands already, as the person left it) and
    /// what `text` has more. A blank line between them, unless the box ends where the recording
    /// goes on.
    private static func join(_ written: String, had: String, now text: String) -> String {
        let old = words(had), new = words(text)
        let same = zip(old, new).prefix { $0 == $1 }.count
        let added = more(than: old[same...], in: new[same...])
            .compactMap { words in words.first.map { String(text[$0.startIndex ..< words.last!.endIndex]) } }
            .joined(separator: " ")
        if added.isEmpty { return written }
        let before = written.trimmingEnd
        if before.isEmpty { return added }
        let goesOn = !old.isEmpty && same == old.count && words(before).suffix(3) == old.suffix(3)
        return before + (goesOn ? String(text[new[same - 1].endIndex ..< new[same].startIndex]) : "\n\n") + added
    }

    /// What of `new` isn't in `old`, both from the first word on that differs. Where a piece came
    /// late, all of `old` stands in `new` after it. Where words were put differently, everything up
    /// to the common end counts as new: a word twice, but none lost.
    private static func more(than old: ArraySlice<Substring>, in new: ArraySlice<Substring>) -> [ArraySlice<Substring>] {
        if old.isEmpty { return [new] }
        if new.count >= old.count,
           let place = (new.startIndex ... new.endIndex - old.count).first(where: { new[$0 ..< $0 + old.count] == old }) {
            return [new[..<place], new[(place + old.count)...]]
        }
        return [new.dropLast(zip(old.reversed(), new.reversed()).prefix { $0 == $1 }.count)]
    }

    private static func words(_ text: String) -> [Substring] { text.split(whereSeparator: \.isWhitespace) }
}

private extension String {
    var trimmingEnd: String {
        var text = self
        while text.last?.isWhitespace == true { text.removeLast() }
        return text
    }
}
