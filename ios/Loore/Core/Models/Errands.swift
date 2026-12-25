import Foundation

// Errands (ERRANDS_V1, A.240; docs/ERRANDS.md): one piece of work outside, for one
// of the person's intentions. Whoever goes has only the note the person has read and
// sent. The server's side: backend/routes/errands.py, utils/errands.py (`view`).
// The texts below are a port of `frontend/src/utils/errands.js`.

/// One errand, as `GET /api/errands/<id>` tells it.
struct Errand: Decodable, Equatable, Sendable, Identifiable {
    enum State: String, Decodable, Sendable {
        case writing, questions, note, away, back, stopped, failed
    }

    struct Question: Decodable, Equatable, Sendable {
        var q: String
    }

    /// A search or a page, with what was said before it.
    struct Step: Decodable, Equatable, Sendable {
        var kind: String
        var line: String
        var words: String
        var url: String?
        /// The page's site, sometimes with more ("law.example, part 1 of 3"): shown as it comes.
        var host: String

        init(kind: String, line: String = "", words: String = "", url: String? = nil, host: String = "") {
            self.kind = kind
            self.line = line
            self.words = words
            self.url = url
            self.host = host
        }

        enum CodingKeys: String, CodingKey { case kind, line, words, url, host }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            kind = c.tolerant(.kind, default: "")
            line = c.tolerant(.line, default: "")
            words = c.tolerant(.words, default: "")
            url = (c.tolerant(.url) as String?).flatMap { $0.isEmpty ? nil : $0 }
            host = c.tolerant(.host, default: "")
        }
    }

    /// What came back, while the entry that shows it is there.
    struct Result: Decodable, Equatable, Sendable {
        var answer: String
        /// Ready sentences for directly under the answer, mostly none. In the session
        /// they stand in the entry's text already.
        var remarks: [String]
        var draft: String

        enum CodingKeys: String, CodingKey { case answer, remarks, draft }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            answer = c.tolerant(.answer, default: "")
            remarks = c.tolerant(.remarks, default: [])
            draft = c.tolerant(.draft, default: "")
        }
    }

    var id: Int
    var state: State
    /// While it is away: searching, writing_up, rereading, checking, meaning.
    var step: String?
    /// The entry under which it was agreed.
    var nodeId: Int
    var nextId: Int?
    var intention: String
    var questions: [Question]
    var text: String
    /// What stays with the person.
    var hers: String
    var leftOut: [String]
    /// The text that went out.
    var sent: String
    var provider: String?
    var waiting: Bool
    var trail: [Step]
    var result: Result?
    var resultNodeId: Int?
    /// Loore's own words on it, or the server's sentence in their place.
    var meaning: String
    var message: String?
    var fine: Bool
    var wasSent: Bool

    enum CodingKeys: String, CodingKey {
        case id, state, step, intention, questions, text, hers, sent, provider, waiting, trail, result, meaning,
             message, fine
        case nodeId = "node_id"
        case nextId = "next_id"
        case leftOut = "left_out"
        case resultNodeId = "result_node_id"
        case sentAt = "sent_at"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        state = try c.decode(State.self, forKey: .state)
        step = c.tolerant(.step)
        nodeId = try c.decode(Int.self, forKey: .nodeId)
        nextId = c.tolerant(.nextId)
        intention = c.tolerant(.intention, default: "")
        questions = c.tolerant(.questions, default: [])
        text = c.tolerant(.text, default: "")
        hers = c.tolerant(.hers, default: "")
        leftOut = c.tolerant(.leftOut, default: [])
        sent = c.tolerant(.sent, default: "")
        provider = c.tolerant(.provider)
        waiting = c.tolerant(.waiting, default: false)
        trail = c.tolerant(.trail, default: [])
        result = c.tolerant(.result)
        resultNodeId = c.tolerant(.resultNodeId)
        meaning = c.tolerant(.meaning, default: "")
        message = c.tolerant(.message)
        fine = c.tolerant(.fine, default: false)
        wasSent = (c.tolerant(.sentAt) as String?) != nil
    }

    /// Loore is at it: the note is being written, or it is on its way.
    var works: Bool { state == .writing || state == .away }
    /// The entry its links to the session lead to.
    var sessionId: Int { resultNodeId ?? nodeId }
}

/// The answer to `POST /api/errands/<id>/stop`: the errand as it is now, or nothing
/// more of it when its note was still being written.
struct ErrandStopAnswer: Decodable, Sendable {
    var errand: Errand?

    init(from decoder: Decoder) throws {
        errand = try? Errand(from: decoder)
    }
}

/// The words that depend on an errand, and what an entry's record says of one.
enum ErrandText {
    // MARK: The offer under a reply

    static let offerTool = "propose_errand"
    static let applyTool = "apply_errand"
    static let resultMark = "_errand"

    struct Offer: Equatable {
        /// The reply without its offer.
        var rest: String
        /// The offer's sentence; empty when there is none.
        var line: String
    }

    /// The line under a "### Errand" heading in a reply of Loore's.
    static func splitOffer(_ text: String?) -> Offer {
        let text = text ?? ""
        let ns = text as NSString
        let regex = JSRegex.make(#"^#{2,4}[ \t]*Errand[ \t]*$\s*(\S.*)$"#, [.caseInsensitive, .anchorsMatchLines])
        guard let match = regex.firstMatch(in: text, range: NSRange(location: 0, length: ns.length)) else {
            return Offer(rest: text, line: "")
        }
        let line = ns.substring(with: match.range(at: 1))
        guard !line.hasPrefix("#") else { return Offer(rest: text, line: "") }
        let rest = ns.replacingCharacters(in: match.range, with: "")
        return Offer(rest: JSRegex.replaceFirst(rest, #"\s+$"#, ""), line: line.jsTrimmed)
    }

    /// The offer's entry in a reply's record. The server writes it where errands
    /// are on for the person; without it the reply is plain text.
    static func offer(_ meta: [ToolCallMeta]?) -> ToolCallMeta? {
        meta?.first { $0.name == offerTool }
    }

    /// The errand whose note a yes in the session had written (its reply's record).
    static func writtenAfterYes(_ meta: [ToolCallMeta]?) -> Int? {
        meta?.first { $0.name == applyTool && $0.status == "success" }?["errand_id"]?.intValue
    }

    /// The errand this entry came back from (the result, or Loore's words below it).
    static func errandOfResult(_ meta: [ToolCallMeta]?) -> Int? {
        meta?.first { $0.name == resultMark }?["errand_id"]?.intValue
    }

    // MARK: What came back, in its entry

    struct Section: Equatable, Identifiable {
        /// The heading of a long part, folded under it; empty for a sentence or two.
        var title: String
        var text: String
        var id: String { title + "\n" + text }
    }

    struct ResultParts: Equatable {
        /// The answer.
        var lead: String
        var sections: [Section]
    }

    /// The parts of the entry that shows what came back, nil for any other. A
    /// section with its heading on a line of its own ("**A draft**") is long and gets
    /// a title to fold it under; one that begins with it ("**How sure this is.** ...")
    /// is a sentence or two. In the server's text only Loore's own headings begin a
    /// paragraph with "**": what the web said is escaped.
    static func resultParts(_ meta: [ToolCallMeta]?, content: String) -> ResultParts? {
        guard let entry = meta?.first(where: { $0.name == resultMark }),
              entry["part"]?.stringValue == "result", !content.isEmpty else { return nil }
        let pieces = JSRegex.split(content, #"\n\n(?=\*\*)"#)
        let sections = pieces.dropFirst().map { text -> Section in
            guard let heading = JSRegex.firstMatch(text, #"^\*\*([^*]+)\*\*\n\n"#),
                  let whole = heading[0], var title = heading[1] else { return Section(title: "", text: text) }
            let body = text.jsSubstring(whole.jsLength)
            let count = JSRegex.allMatches(body, #"^\d+\. "#, options: [.anchorsMatchLines]).count
            if title == "What it rests on", count > 0 {
                title = count == 1 ? "1 finding with its source" : "\(count) findings with their sources"
            }
            return Section(title: title, text: body)
        }
        return ResultParts(lead: pieces[0], sections: Array(sections))
    }

    /// A reply's text on a card: the heading over an offer goes (its sentence stays),
    /// the one over what came back loses its marks.
    static func cardText(_ text: String) -> String {
        JSRegex.replaceFirst(text, #"^### (Errand\s+|(?=What came back\n))"#, "", options: [.anchorsMatchLines])
    }

    // MARK: The note

    /// A note as the server keeps it and sends it (`errand_text.seen_text`): every kind
    /// of line end a line break, every kind of space a plain one, no spaces at the ends of
    /// lines, nothing around the whole, and nothing that can't be seen. Two texts that are
    /// the same here are the same there. Where the server's rule is finer (the joiners in
    /// some scripts, the sign that makes a picture of a letter) they stay in: such a text
    /// may count as another one, never the other way round (`withoutSigns`, where a sentence
    /// depends on it).
    static func seen(_ text: String) -> String {
        var lines = [String.UnicodeScalarView()]
        var before: Unicode.Scalar?
        for char in text.unicodeScalars {
            defer { before = char }
            switch char.value {
            case 0x0A where before == "\r": break
            case 0x0A...0x0D, 0x85, 0x2028, 0x2029: lines.append(.init())
            case 0x09, 0x20...0x7E, 0x200C, 0x200D, 0xFE0F: lines[lines.count - 1].append(char)
            case 0x2800: lines[lines.count - 1].append(" ")
            default:
                let kind = char.properties
                if kind.generalCategory == .spaceSeparator {
                    lines[lines.count - 1].append(" ")
                } else if kind.generalCategory != .control, kind.generalCategory != .format,
                          !kind.isDefaultIgnorableCodePoint {
                    lines[lines.count - 1].append(char)
                }
            }
        }
        let clean = lines.map { line -> String in
            var line = line
            while let last = line.last, last == " " || last == "\t" { line.removeLast() }
            return String(line)
        }
        return clean.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// The letters, digits and punctuation of a text: what the server keeps of it whatever its
    /// rule for signs, and its Unicode tables, are.
    static func withoutSigns(_ text: String) -> String {
        let signs: Set<Unicode.GeneralCategory> = [.otherSymbol, .modifierSymbol, .format, .unassigned]
        return seen(String(String.UnicodeScalarView(text.unicodeScalars.filter {
            !$0.properties.isDefaultIgnorableCodePoint && !signs.contains($0.properties.generalCategory)
        })))
    }

    /// The lines of `text` that `there` doesn't have; all of it where it only lacks some.
    static func words(of text: String, notIn there: String) -> String {
        let new = newLines(in: text, notIn: there)
        return new.isEmpty ? text : new.joined(separator: "\n")
    }

    static func newLines(in text: String, notIn there: String) -> [String] {
        let has = Set(seen(there).components(separatedBy: "\n"))
        return seen(text).components(separatedBy: "\n").filter { !$0.isEmpty && !has.contains($0) }
    }

    /// Words on the sheet that didn't go out, and why.
    static let alreadyOut = "The note had already gone out. What you wrote after that isn't in it."
    static let changedElsewhere = "The note was changed in another place. What you wrote here isn't in it."
    static let nowhere = "What you wrote last was not saved."

    /// As much of `text` as the server takes for an answer to a question of Loore's: it
    /// counts code points, and refuses a longer one.
    static func answer(_ text: String) -> String {
        var count = 0
        return String(text.prefix { char in
            count += char.unicodeScalars.count
            return count <= 1000
        })
    }

    // MARK: The page

    /// The sentence that says where the text goes.
    static func whereItGoes(_ provider: String?) -> String {
        let who = provider.map { "\($0), the provider of your model," } ?? "the provider of your model"
        return "The text on the sheet is all that goes out. It goes to \(who) which searches the web with "
            + "words from it and passes them to a search company."
    }

    /// What it did at once stands under the one line it said before.
    struct TrailGroup: Equatable {
        var line: String
        var steps: [Errand.Step] = []
    }

    static func together(_ steps: [Errand.Step]) -> [TrailGroup] {
        var groups: [TrailGroup] = []
        for step in steps {
            if !step.line.isEmpty || groups.isEmpty { groups.append(TrailGroup(line: step.line)) }
            if step.url != nil || !step.words.isEmpty { groups[groups.count - 1].steps.append(step) }
        }
        return groups
    }

    /// The trail while it is away. The line for the second reading stands last while
    /// that runs (`now`), so it isn't said twice.
    static func trail(_ errand: Errand) -> [Errand.Step] {
        errand.state == .away && errand.step == "rereading" ? errand.trail.filter { $0.kind != "reread" } : errand.trail
    }

    /// What is happening now, as the trail's last line.
    static func now(_ errand: Errand) -> String {
        if errand.waiting { return "Waiting for its turn" }
        switch errand.step {
        case "writing_up": return "Writing down what it found"
        case "rereading": return "Reading its answer again against the pages"
        case "checking": return "Opening the pages again, to see whether every quoted sentence stands there"
        case "meaning": return "Loore is writing what it means for you"
        default: return errand.trail.isEmpty ? "Looking for a start" : "Looking further"
        }
    }

    static func canStop(_ errand: Errand) -> Bool {
        ["searching", "writing_up", "rereading"].contains(errand.step ?? "")
    }

    /// The heading and the first sentence once it has ended.
    static func ending(_ errand: Errand) -> (title: String, said: String) {
        var title = "It came back without a result"
        if errand.state == .back { title = "It is back" }
        if errand.state == .stopped { title = "Stopped" }
        if !errand.wasSent { title = "The note was not written" }
        var said = errand.message ?? ""
        if errand.state == .back { said = errand.result?.answer ?? "You deleted what came back." }
        if errand.state == .stopped && said.isEmpty {
            said = "You stopped it. What it had looked at until then stands here."
        }
        return (title, said)
    }

    static let noAnswer = "Loore did not answer. Try again in a moment."

    /// What to say when a press did not work: the server's sentence, if it said one.
    static func problem(_ error: Error) -> String {
        guard let error = error as? APIError else { return noAnswer }
        if case .transport = error { return noAnswer }
        return error.serverMessage ?? "That did not work. Try again."
    }
}
