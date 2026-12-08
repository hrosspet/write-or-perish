import Foundation

/// Ports of `frontend/src/utils/markdown.js`: the plain-text line matching
/// behind interactive checklists, the per-row "+" and section quick-adds.
///
/// A tick names its line by the label with inline markdown stripped and by
/// which of the lines with that label it is (`LineRef`, `checklistLines`).
/// The renderer takes both from the source line of the tapped item
/// (`checklistRefs`), so of several lines with the same text only the tapped
/// one changes (map D §3.5).
enum MarkdownEdits {
    /// Strips common inline markdown so a raw source line can be compared with
    /// the rendered plain text of a list item.
    static func stripInlineMarkdown(_ text: String) -> String {
        var s = text
        s = JSRegex.replaceAll(s, #"!\[([^\]]*)\]\([^)]*\)"#, "$1")     // ![alt](url) → alt
        s = JSRegex.replaceAll(s, #"\[([^\]]+)\]\([^)]*\)"#, "$1")      // [text](url) → text
        s = JSRegex.replaceAll(s, #"\*\*([^*]+?)\*\*"#, "$1")           // **bold**
        s = JSRegex.replaceAll(s, #"__([^_]+?)__"#, "$1")               // __bold__
        s = JSRegex.replaceAll(s, #"~~([^~]+?)~~"#, "$1")               // ~~strike~~
        s = JSRegex.replaceAll(s, #"`([^`]+?)`"#, "$1")                 // `code`
        s = JSRegex.replaceAll(s, #"(?<![*A-Za-z0-9_])\*([^*\n]+?)\*(?![A-Za-z0-9_])"#, "$1") // *italic*
        s = JSRegex.replaceAll(s, #"(?<![_A-Za-z0-9_])_([^_\n]+?)_(?![A-Za-z0-9_])"#, "$1")   // _italic_
        return s
    }

    // MARK: Which checklist line

    /// The line a tick or the row "+" names (web `checklistLines`): its key
    /// (the label with inline markdown stripped), which of the checklist
    /// lines with that key it is (0-based, in document order) and how many
    /// there are. Without an occurrence, every line with the key: the rule
    /// before 2026-12-08, for a row whose line is not known.
    struct LineRef: Equatable, Sendable {
        var key: String
        var occurrence: Int?
        var count: Int?
    }

    /// One `- [ ] label` / `- [x] label` line (web `checklistLines`).
    struct ChecklistLine: Equatable, Sendable {
        /// The line number, 0-based.
        var index: Int
        /// Where the line starts, in UTF-16 units (the web's string offsets).
        var start: Int
        var line: String
        var indent: String
        var key: String
        /// How many checklist lines above this one have the same key.
        var occurrence: Int
        /// How many checklist lines in all have the same key.
        var count: Int

        /// Where the line's "-" is, in UTF-16 units.
        var marker: Int { start + indent.jsLength }
        /// The line from its "-" on.
        var fromMarker: Substring.UTF16View { line.utf16.dropFirst(indent.utf16.count) }
    }

    /// `/^(\s*)- \[([ xX])\]\s+(.+)/` with JS `\s` and `.` (as `TodoSections`).
    private static let checklistLinePattern =
        "^(\(JSRegex.space)*)- \\[([ xX])\\]\(JSRegex.space)+(\(JSRegex.dot)+)"

    /// The checklist lines of `content`, in document order (web
    /// `checklistLines`). Peter, 2026-12-08: of four "- [ ] Done." under
    /// different headings, a tick on one ticked all four. A tick names its line
    /// by key, occurrence and count, so only the clicked line changes; when
    /// lines with the same text were added or removed since, the count differs
    /// and nothing changes. A `- [ ]` line inside a code fence counts too: it is
    /// never shown as a checkbox, and the renderer and the edit count with this
    /// one function, so they agree without knowing where a fence starts.
    static func checklistLines(_ content: String) -> [ChecklistLine] {
        var out: [ChecklistLine] = []
        var seen: [String: Int] = [:]
        var start = 0
        for (index, line) in content.jsLines.enumerated() {
            if let m = JSRegex.firstMatch(line, checklistLinePattern), let label = m[3] {
                let key = stripInlineMarkdown(label).jsTrimmed
                let occurrence = seen[key, default: 0]
                seen[key] = occurrence + 1
                out.append(ChecklistLine(index: index, start: start, line: line, indent: m[1] ?? "", key: key,
                                         occurrence: occurrence, count: 0))
            }
            start += line.jsLength + 1
        }
        for i in out.indices { out[i].count = seen[out[i].key] ?? 0 }
        return out
    }

    /// The line `ref` names in `content`, or nil when there is no such line or
    /// `content` has another number of lines with the key.
    private static func findChecklistLine(_ content: String, _ ref: LineRef) -> ChecklistLine? {
        guard let occurrence = ref.occurrence else { return nil }
        let same = checklistLines(content).filter { $0.key == ref.key }
        if let count = ref.count, same.count != count { return nil }
        return same.indices.contains(occurrence) ? same[occurrence] : nil
    }

    /// Whether `content` has the line a tick on `ref` changes (web
    /// `hasCheckboxItem` with an occurrence).
    static func hasCheckboxItem(_ content: String, _ ref: LineRef) -> Bool {
        findChecklistLine(content, ref) != nil
    }

    /// Sets the line `ref` names to the opposite of `currentChecked` (web
    /// `toggleCheckbox` with an occurrence). Nothing changes when the text
    /// has no such line or another number of lines with the key. Without an
    /// occurrence, every line with the key (`toggleCheckbox(_:itemText:…)`).
    static func toggleCheckbox(_ content: String, _ ref: LineRef, currentChecked: Bool) -> String {
        guard ref.occurrence != nil else {
            return toggleCheckbox(content, itemText: ref.key, currentChecked: currentChecked)
        }
        guard let target = findChecklistLine(content, ref),
              let m = JSRegex.firstMatch(target.line, checklistLinePattern), let label = m[3] else { return content }
        var lines = content.jsLines
        lines[target.index] = currentChecked ? "\(target.indent)- [ ] \(label)" : "\(target.indent)- [x] \(label)"
        return lines.joined(separator: "\n")
    }

    /// A checklist line of a rendered text placed in the text a tick edits.
    struct RenderedChecklistLine: Equatable, Sendable {
        var ref: LineRef
        /// The 1-based UTF-8 column of the line's "-", where swift-markdown's
        /// list item starts.
        var column: Int
    }

    /// Where each checklist line of a rendered markdown text sits in the text a
    /// tick edits (web `checklistRefs`), by its 1-based line number in
    /// `rendered` (as swift-markdown counts lines).
    ///
    /// - `rendered`: the string the parser read (after `MarkdownLinkedImages.normalize`)
    /// - `text`: the string the view was given
    /// - `whole`: the whole text a tick edits; `text` is the piece of it that
    ///   starts at UTF-16 offset `offset` (`QuotedContentView` renders the
    ///   pieces between quotes as separate documents, and a thread shows only
    ///   an entry's trimmed text above a proposal card with ticks)
    ///
    /// A line is placed only when a checklist line of `whole` has its "-" at
    /// the same place and goes on with the same text; its ref is then
    /// `whole`'s. The piece's line may lack indent the whole line has (a
    /// trimmed first line). A piece that begins in the middle of a line after
    /// other text leaves that line out; a piece that ends in the middle of a
    /// checklist line names the whole line. When the repair changed which
    /// checklist lines `rendered` has, or `rendered` has a lone "\r" (a line
    /// end for swift-markdown, not for these line lists), nothing is placed.
    static func checklistRefs(rendered: String, text: String, whole: String,
                              offset: Int = 0) -> [Int: RenderedChecklistLine] {
        var refs: [Int: RenderedChecklistLine] = [:]
        if rendered.replacingOccurrences(of: "\r\n", with: "\n").utf16.contains(13) { return refs }
        let shown = checklistLines(rendered)
        let own = rendered == text ? shown : checklistLines(text)
        guard own.count == shown.count, zip(own, shown).allSatisfy({ $0.key == $1.key }) else { return refs }
        let docLines = whole == text && offset == 0 ? own : checklistLines(whole)
        var byMarker: [Int: ChecklistLine] = [:]
        for line in docLines { byMarker[line.marker] = line }
        for (k, line) in own.enumerated() {
            guard let d = byMarker[offset + line.marker], d.fromMarker.starts(with: line.fromMarker) else { continue }
            refs[shown[k].index + 1] = RenderedChecklistLine(
                ref: LineRef(key: d.key, occurrence: d.occurrence, count: d.count),
                column: shown[k].indent.utf8.count + 1)
        }
        return refs
    }

    // MARK: Edits

    /// Flips `- [ ]` ↔ `- [x]` on every line whose stripped label equals
    /// `itemText` (only `-` bullets; the web's `toggleCheckbox` without an
    /// occurrence). For a row whose line is not known; otherwise
    /// `toggleCheckbox(_:_:currentChecked:)` changes only the clicked line.
    static func toggleCheckbox(_ content: String, itemText: String, currentChecked: Bool) -> String {
        let lines = content.jsLines.map { line -> String in
            guard let m = JSRegex.firstMatch(line, #"^(\s*)- \[([ xX])\]\s+(.+)"#),
                  let label = m[3], stripInlineMarkdown(label).jsTrimmed == itemText else {
                return line
            }
            let indent = m[1] ?? ""
            return currentChecked ? "\(indent)- [ ] \(label)" : "\(indent)- [x] \(label)"
        }
        return lines.joined(separator: "\n")
    }

    /// Inserts a sibling item right after the item whose stripped label equals
    /// `afterItemText` (and after its deeper-indented subtree), copying its
    /// indent, bullet and checkbox style. Unchanged when nothing matches.
    ///
    /// With `occurrence` (and `count`), the item is the checklist line a tick
    /// with the same ref changes, so "+" under one of several rows with the
    /// same text adds below that row. Without it (proposal rows), the first
    /// line with that text.
    static func insertItemAfter(_ content: String, afterItemText: String, newText: String,
                                occurrence: Int? = nil, count: Int? = nil) -> String {
        let text = newText.jsTrimmed
        guard !text.isEmpty else { return content }
        var lines = content.jsLines
        let lineRe = #"^(\s*)([-*])\s+(\[[ xX]\]\s+)?(.*)$"#

        var idx = -1
        var indent = ""
        var bullet = "-"
        var checkbox = ""
        if occurrence != nil {
            if let target = findChecklistLine(content, LineRef(key: afterItemText, occurrence: occurrence, count: count)) {
                idx = target.index
                indent = target.indent
                checkbox = "[ ] "
            }
        } else {
            for (i, line) in lines.enumerated() {
                if let m = JSRegex.firstMatch(line, lineRe),
                   stripInlineMarkdown(m[4] ?? "").jsTrimmed == afterItemText {
                    idx = i
                    indent = m[1] ?? ""
                    bullet = m[2] ?? "-"
                    checkbox = m[3] != nil ? "[ ] " : ""
                    break
                }
            }
        }
        guard idx >= 0 else { return content }

        var insertAt = idx + 1
        var i = idx + 1
        while i < lines.count {
            let lead = JSRegex.firstMatch(lines[i], #"^(\s*)"#)?[1] ?? ""
            if !lines[i].jsTrimmed.isEmpty && lead.jsLength > indent.jsLength {
                insertAt = i + 1
                i += 1
            } else {
                break
            }
        }
        lines.insert("\(indent)\(bullet) \(checkbox)\(text)", at: insertAt)
        return lines.joined(separator: "\n")
    }

    enum SectionMatch { case exact, includes }

    /// Appends an item to the end of a named section, creating the section when
    /// it is missing (web `appendItemToSection`; the Todo quick-add, M4).
    static func appendItemToSection(_ content: String?, sectionTitle: String, task: String,
                                    headingLevel: Int = 2, match: SectionMatch = .exact,
                                    itemPrefix: String = "- [ ] ", createTitle: String? = nil,
                                    createAtStart: Bool = false) -> String {
        let cleanTask = task.jsTrimmed
        let base = content ?? ""
        guard !cleanTask.isEmpty else { return base }
        let newItem = "\(itemPrefix)\(cleanTask)"
        var lines = base.jsLines
        let hashes = String(repeating: "#", count: headingLevel)
        let headingRe = "^#{\(headingLevel)}\\s+(.+)"
        let boundaryRe = "^#{1,\(headingLevel)}\\s+"
        let wanted = sectionTitle.jsTrimmed.lowercased()
        func headingMatches(_ h: String) -> Bool { match == .includes ? h.contains(wanted) : h == wanted }

        var headingIdx = -1
        for (i, line) in lines.enumerated() {
            if let m = JSRegex.firstMatch(line, headingRe), let h = m[1], headingMatches(h.jsTrimmed.lowercased()) {
                headingIdx = i
                break
            }
        }
        if headingIdx == -1 {
            let newSection = "\(hashes) \(createTitle ?? sectionTitle)\n\n\(newItem)\n"
            if createAtStart {
                let body = base.jsTrimmed
                return body.isEmpty ? newSection : "\(newSection)\n\(body)\n"
            }
            let sep = (!base.isEmpty && !base.hasSuffix("\n")) ? "\n\n" : (base.hasSuffix("\n\n") ? "" : "\n")
            return "\(base)\(sep)\(newSection)"
        }
        var sectionEnd = lines.count
        for i in (headingIdx + 1)..<lines.count where JSRegex.test(lines[i], boundaryRe) {
            sectionEnd = i
            break
        }
        var insertAt = headingIdx + 1
        for i in (headingIdx + 1)..<max(headingIdx + 1, sectionEnd) where !lines[i].jsTrimmed.isEmpty {
            insertAt = i + 1
        }
        lines.insert(newItem, at: insertAt)
        return lines.joined(separator: "\n")
    }
}
