import XCTest
@testable import Loore

/// Several checklist lines with the same text (Peter, 2026-12-08: of four
/// "- [ ] Done." under different headings, a tick on one ticked all four).
/// A tick names its line by key, occurrence and count (`MarkdownEdits.LineRef`).
/// Port of the equal-label cases in `utils/markdown.test.js` and
/// `components/MarkdownBody.checklist.test.js`.
final class ChecklistLineTests: XCTestCase {
    private typealias Ref = MarkdownEdits.LineRef

    private let day = [
        "## Morning",
        "- [ ] Stretch",
        "- [ ] Done.",
        "## Work",
        "- [ ] Done.",
        "## Evening",
        "- [ ] Read",
        "- [ ] Done.",
        "## Night",
        "- [ ] Done.",
    ].joined(separator: "\n")

    private func changedLines(_ before: String, _ after: String) -> [Int] {
        let a = before.jsLines
        let b = after.jsLines
        XCTAssertEqual(a.count, b.count)
        return a.indices.filter { $0 >= b.count || a[$0] != b[$0] }
    }

    private func done(_ occurrence: Int, of count: Int) -> Ref { Ref(key: "Done.", occurrence: occurrence, count: count) }

    // MARK: The edits

    func testChecklistLinesNumberTheLinesWithTheSameKeyAndCountThem() {
        let lines = MarkdownEdits.checklistLines(day).filter { $0.key == "Done." }
        XCTAssertEqual(lines.map(\.index), [2, 4, 7, 9])
        XCTAssertEqual(lines.map(\.occurrence), [0, 1, 2, 3])
        XCTAssertEqual(lines.map(\.count), [4, 4, 4, 4])
    }

    func testTickingThe2ndOfFourEqualLinesTicksOnlyThatLine() {
        let out = MarkdownEdits.toggleCheckbox(day, done(1, of: 4), currentChecked: false)
        XCTAssertEqual(changedLines(day, out), [4])
        XCTAssertEqual(out.jsLines[4], "- [x] Done.")
    }

    func testUntickingThe3rdWhenAllAreTickedUnticksOnlyThatLine() {
        let all = day.replacingOccurrences(of: "- [ ] Done.", with: "- [x] Done.")
        let out = MarkdownEdits.toggleCheckbox(all, done(2, of: 4), currentChecked: true)
        XCTAssertEqual(changedLines(all, out), [7])
        XCTAssertEqual(out.jsLines[7], "- [ ] Done.")
    }

    func testTheTappedLineGetsTheOppositeOfWhatItShowedTheOthersKeepTheirs() {
        var lines = day.jsLines
        lines[2] = "- [x] Done."
        let mixed = lines.joined(separator: "\n")
        let tickWork = MarkdownEdits.toggleCheckbox(mixed, done(1, of: 4), currentChecked: false)
        XCTAssertEqual(changedLines(mixed, tickWork), [4])
        XCTAssertEqual(tickWork.jsLines[2], "- [x] Done.")
        XCTAssertEqual(MarkdownEdits.toggleCheckbox(mixed, done(0, of: 4), currentChecked: true), day)
        // Already as the tap asked (ticked elsewhere): no change.
        XCTAssertEqual(MarkdownEdits.toggleCheckbox(mixed, done(0, of: 4), currentChecked: false), mixed)
    }

    func testEqualLabelsAtDifferentIndentsAndUnderDifferentHeadings() {
        let nested = "## A\n- [ ] Parent\n  - [ ] Done.\n- [ ] Done.\n## B\n- [ ] Other\n    - [x] Done."
        XCTAssertEqual(MarkdownEdits.checklistLines(nested).filter { $0.key == "Done." }.map(\.index), [2, 3, 6])
        XCTAssertEqual(MarkdownEdits.toggleCheckbox(nested, done(0, of: 3), currentChecked: false).jsLines[2],
                       "  - [x] Done.")
        let untick = MarkdownEdits.toggleCheckbox(nested, done(2, of: 3), currentChecked: true)
        XCTAssertEqual(changedLines(nested, untick), [6])
        XCTAssertEqual(untick.jsLines[6], "    - [ ] Done.")
    }

    func testLabelsThatDifferOnlyInInlineMarkdownShareAKeyAndAreToldApart() {
        let styled = "- [ ] **Done.**\n- [ ] Done.\n- [ ] [Done.](https://example.com/x)"
        XCTAssertEqual(MarkdownEdits.checklistLines(styled).map(\.key), ["Done.", "Done.", "Done."])
        XCTAssertEqual(MarkdownEdits.toggleCheckbox(styled, done(2, of: 3), currentChecked: false),
                       "- [ ] **Done.**\n- [ ] Done.\n- [x] [Done.](https://example.com/x)")
    }

    func testALineWithOtherTextAddedAboveTheSameLineIsTicked() {
        let newer = day.replacingOccurrences(of: "## Work", with: "## Work\n- [ ] Call the bank")
        let out = MarkdownEdits.toggleCheckbox(newer, done(1, of: 4), currentChecked: false)
        XCTAssertEqual(changedLines(newer, out), [5])
        XCTAssertEqual(out.jsLines[5], "- [x] Done.")
    }

    func testALineWithTheSameTextAddedAboveNothingIsTicked() {
        // Occurrence 1 would now be Morning's old line; the count is 5, not 4.
        let newer = day.replacingOccurrences(of: "## Morning", with: "## Morning\n- [ ] Done.")
        XCTAssertEqual(MarkdownEdits.toggleCheckbox(newer, done(1, of: 4), currentChecked: false), newer)
        XCTAssertFalse(MarkdownEdits.hasCheckboxItem(newer, done(1, of: 4)))
        XCTAssertTrue(MarkdownEdits.hasCheckboxItem(day, done(3, of: 4)))
        // An occurrence the text does not have, or a label that is gone.
        XCTAssertEqual(MarkdownEdits.toggleCheckbox(day, Ref(key: "Done.", occurrence: 4), currentChecked: false), day)
        XCTAssertEqual(MarkdownEdits.toggleCheckbox(day, Ref(key: "Done!", occurrence: 0), currentChecked: false), day)
    }

    func testWithoutAnOccurrenceEveryLineWithTheLabelChanges() {
        let out = MarkdownEdits.toggleCheckbox(day, Ref(key: "Done."), currentChecked: false)
        XCTAssertEqual(changedLines(day, out), [2, 4, 7, 9])
    }

    func testALineInACodeFenceIsCountedButNotChangedByATickOnAnotherLine() {
        let fenced = "How to write a checklist:\n```\n- [ ] Done.\n```\n- [ ] Done."
        XCTAssertEqual(MarkdownEdits.checklistLines(fenced).map(\.index), [2, 4])
        let out = MarkdownEdits.toggleCheckbox(fenced, done(1, of: 2), currentChecked: false)
        XCTAssertEqual(changedLines(fenced, out), [4])
        // The old rule also rewrote the line in the code block.
        XCTAssertEqual(changedLines(fenced, MarkdownEdits.toggleCheckbox(fenced, itemText: "Done.", currentChecked: false)),
                       [2, 4])
    }

    func testThePlusUnderOneOfSeveralEqualRowsAddsBelowThatRow() {
        let rows = "- [ ] Done.\n- [ ] Done.\n  - [ ] child\n- [ ] Done."
        XCTAssertEqual(MarkdownEdits.insertItemAfter(rows, afterItemText: "Done.", newText: "Next", occurrence: 1, count: 3),
                       "- [ ] Done.\n- [ ] Done.\n  - [ ] child\n- [ ] Next\n- [ ] Done.")
        XCTAssertEqual(MarkdownEdits.insertItemAfter(rows, afterItemText: "Done.", newText: "Next", occurrence: 1, count: 2),
                       rows)
        XCTAssertEqual(MarkdownEdits.insertItemAfter(rows, afterItemText: "Done.", newText: "Next"),
                       "- [ ] Done.\n- [ ] Next\n- [ ] Done.\n  - [ ] child\n- [ ] Done.")
    }

    // MARK: Which line a tap names (the renderer)

    /// Task items in document order, as the views render them.
    private func taskItems(_ blocks: [MDBlock]) -> [MDListItem] {
        blocks.flatMap { block -> [MDListItem] in
            switch block.kind {
            case .list(let list):
                return list.items.flatMap { ($0.checked != nil ? [$0] : []) + taskItems($0.blocks) }
            case .blockquote(let inner):
                return taskItems(inner)
            default:
                return []
            }
        }
    }

    /// What a tap on each task item of `text` names, as `TaskItemView` finds it.
    private func tapped(_ text: String, whole: String? = nil, offset: Int = 0) -> [Ref?] {
        let lines = MarkdownEdits.checklistRefs(rendered: MarkdownLinkedImages.normalize(text), text: text,
                                                whole: whole ?? text, offset: offset)
        return taskItems(MarkdownParser.parse(text).blocks).map { $0.checklistLine(in: lines)?.ref }
    }

    func testEachOfFourEqualItemsUnderHeadingsNamesItsOwnLine() {
        let spaced = day.replacingOccurrences(of: "## ", with: "\n## ")
        XCTAssertEqual(tapped(spaced), [Ref(key: "Stretch", occurrence: 0, count: 1), done(0, of: 4), done(1, of: 4),
                                        Ref(key: "Read", occurrence: 0, count: 1), done(2, of: 4), done(3, of: 4)])
        let out = MarkdownEdits.toggleCheckbox(spaced, tapped(spaced)[2]!, currentChecked: false)
        XCTAssertEqual(changedLines(spaced, out), [spaced.jsLines.firstIndex(of: "## Work")! + 1])
    }

    func testALooseListAndNestedLists() {
        XCTAssertEqual(tapped("- [ ] Done.\n\n- [ ] Other\n\n- [ ] Done.\n\n- [ ] Done."),
                       [done(0, of: 3), Ref(key: "Other", occurrence: 0, count: 1), done(1, of: 3), done(2, of: 3)])
        XCTAssertEqual(tapped("- [ ] Trip\n  - [ ] Done.\n  - [ ] Pack\n    - [ ] Done.\n- [ ] Done.").map { $0?.occurrence },
                       [0, 0, 0, 1, 2])
    }

    func testAChecklistAfterACodeFenceHoldingALikeLine() {
        let fenced = "An example:\n\n```\n- [ ] Done.\n```\n\n- [ ] Done.\n- [ ] Done."
        // Two task items; the fenced line counts as the 1st.
        XCTAssertEqual(tapped(fenced), [done(1, of: 3), done(2, of: 3)])
        let out = MarkdownEdits.toggleCheckbox(fenced, done(1, of: 3), currentChecked: false)
        XCTAssertEqual(changedLines(fenced, out), [6])
    }

    func testAnItemThatIsNotADashCheckboxLineIsNotTickable() {
        XCTAssertEqual(tapped("- [ ] Done.\n\n* [ ] Done."), [done(0, of: 1), nil])
        // swift-markdown shows a "- [ ]" item inside a quote block without a
        // checkbox (the web shows one, not tickable); either way only the
        // first line is named.
        let quoted = tapped("- [ ] Done.\n\n> - [ ] Done.")
        XCTAssertEqual(quoted.first, done(0, of: 1))
        XCTAssertTrue(quoted.dropFirst().allSatisfy { $0 == nil })
    }

    func testARepairedImageLinkDoesNotShiftTheLine() {
        let stored = "[\n\n![a](https://example.com/a.png)\n\n](https://example.com)\n\n- [ ] Done.\n- [ ] Done."
        XCTAssertNotEqual(MarkdownLinkedImages.normalize(stored), stored)
        XCTAssertEqual(tapped(stored), [done(0, of: 2), done(1, of: 2)])
    }

    func testPiecesBetweenQuotesCountTheLinesOfTheWholeText() {
        let whole = "- [ ] Done.\n{quote:7}\n- [ ] Done.\n- [ ] Done. {quote:8}\n- [ ] Done."
        let pieces = ContentSegmenter.placedSegments(whole).compactMap { placed -> (String, Int)? in
            if case .text(let piece) = placed.segment { return (piece, placed.start) }
            return nil
        }
        let named = pieces.flatMap { tapped($0.0, whole: whole, offset: $0.1) }
        XCTAssertEqual(named, [done(0, of: 3), done(1, of: 3),
                               // Cut by a quote: named by its whole line.
                               Ref(key: "Done. {quote:8}", occurrence: 0, count: 1),
                               done(2, of: 3)])
        // A piece that starts after a quote on the same line leaves it out.
        XCTAssertEqual(tapped("- [ ] Done.", whole: "{quote:1}- [ ] Done.", offset: 9), [nil])
    }

    // MARK: Text above a proposal card (PR #854 review)

    /// What a tap on each task item above the card names, as `ThreadView`
    /// renders it: the trimmed text above the card, counted over the entry.
    private func tappedAboveCard(_ entry: String) -> [Ref?] {
        let before = ProposalParser.splitProposalText(entry, shareOnly: true).before
        guard let offset = ProposalParser.beforeOffset(before, in: entry) else { return [] }
        return tapped(before, whole: entry, offset: offset)
    }

    private let split = [
        "## Morning", "- [ ] Stretch", "- [ ] Done.", "",
        ":::share", "A post for later", ":::", "",
        "## Evening", "- [ ] Done.",
    ].joined(separator: "\n")

    func testATickAboveTheCardCountsTheLinesBelowIt() {
        XCTAssertEqual(tappedAboveCard(split), [Ref(key: "Stretch", occurrence: 0, count: 1), done(0, of: 2)])
        let out = MarkdownEdits.toggleCheckbox(split, done(0, of: 2), currentChecked: false)
        XCTAssertEqual(changedLines(split, out), [2])
    }

    func testThePlusAboveTheCardAddsBelowThatRow() {
        guard let ref = tappedAboveCard(split)[1] else { return XCTFail("not named") }
        let out = MarkdownEdits.insertItemAfter(split, afterItemText: ref.key, newText: "Coffee",
                                                occurrence: ref.occurrence, count: ref.count)
        XCTAssertEqual(out, split.replacingOccurrences(of: "- [ ] Done.\n\n:::share", with: "- [ ] Done.\n- [ ] Coffee\n\n:::share"))
    }

    func testALabelInsideTheShareBlockCountsToo() {
        let inBlock = split.replacingOccurrences(of: "A post for later", with: "A post for later\n- [ ] Done.")
        XCTAssertEqual(tappedAboveCard(inBlock)[1], done(0, of: 3))
        let out = MarkdownEdits.toggleCheckbox(inBlock, done(0, of: 3), currentChecked: false)
        XCTAssertEqual(changedLines(inBlock, out), [2])
    }

    func testAnIndentedFirstLineLostToTheTrimIsStillNamed() {
        let indented = "\n  - [ ] Done.\n- [ ] Done.\n\n:::share\nA post\n:::\n\n- [ ] Done."
        XCTAssertEqual(tappedAboveCard(indented), [done(0, of: 3), done(1, of: 3)])
        XCTAssertEqual(MarkdownEdits.toggleCheckbox(indented, done(0, of: 3), currentChecked: false),
                       indented.replacingOccurrences(of: "  - [ ] Done.", with: "  - [x] Done."))
    }

    // MARK: Todo page

    func testTodoItemsCarryTheirLine() {
        let sections = TodoSections.parse("## Today\n- [ ] Done.\n- Area\n## Tomorrow\n- [ ] Done.\n- [ ] Done.")
        XCTAssertEqual(sections[0].items.map(\.line), [done(0, of: 3), nil])
        XCTAssertEqual(sections[1].items.map(\.line), [done(1, of: 3), done(2, of: 3)])
    }
}
