import Foundation

/// An answer of Loore's that the person spoke over in a live conversation
/// (docs/LIVE-CALL.md, "An answer that was spoken over"): what was said, and the
/// rest, which was never part of the conversation, each Markdown of its own. The
/// server makes the two parts; the entry's `content` stays the whole text, for
/// copying, editing and reading aloud.
struct InterruptedAnswer: Decodable, Hashable, Sendable {
    /// Empty when the person spoke before Loore did.
    var said: String
    /// "You spoke here. Loore didn't say the rest:"
    var line: String
    var rest: String

    /// What a card shows of it: only what was said, or that nothing was.
    var saidOnly: String {
        if !said.isEmpty { return said }
        let first = line.components(separatedBy: ". ")[0]
        return (first.hasSuffix(".") || first.hasSuffix(":") ? String(first.dropLast()) : first) + "."
    }

    /// The rest's name for VoiceOver.
    var name: String { line.hasSuffix(":") ? String(line.dropLast()) : line }

    /// For a preview: the rest cut short.
    func shortened(_ shorten: (String) -> String) -> InterruptedAnswer {
        InterruptedAnswer(said: said, line: line, rest: shorten(rest))
    }
}
