import XCTest
@testable import Loore

/// The Beta walk of 2026-12-12: in Write New Entry and a thread's reply form
/// the keyboard covered Send, Discard, Record and Upload. While the text has
/// focus the row is now pinned above the keyboard by the scroll view that
/// holds the form (PinnedFormActions.swift); the app never scrolls the form
/// itself. Checked in the simulator (iPhone 17, iOS 26.3, software keyboard):
/// Write New Entry, a thread's reply, Edit Text and Text mode, craft mode on
/// and off, portrait and landscape.
@MainActor
final class PinnedFormActionsTests: StubbedAppTestCase {
    func testTheRowIsPinnedOnlyWhileTheTextHasFocusWhereTheScrollViewOffersIt() {
        XCTAssertTrue(NodeFormActionPlacement.pinned(focused: true, hostAvailable: true))
        XCTAssertFalse(NodeFormActionPlacement.pinned(focused: false, hostAvailable: true), "in the form otherwise")
        XCTAssertFalse(NodeFormActionPlacement.pinned(focused: true, hostAvailable: false),
                       "a form in a container without the pinned row keeps its row")
    }

    typealias Placement = NodeFormActionPlacement

    /// The review of PR 899: in a tall form the text being typed went off the
    /// top. While it has focus the text is never taller than the visible part
    /// of its scroll view, so its own scrolling keeps the caret in view (the
    /// scroll view around it does not follow a caret below its frame). Line
    /// height 26.5 points, as in the simulator at the default text size.
    func testAFocusedTextFitsInTheVisiblePart() {
        XCTAssertEqual(Placement.usualLines(compact: false), 6...18)
        XCTAssertEqual(Placement.usualLines(compact: true), 3...12)
        // No scroll view to measure: the usual lines.
        XCTAssertEqual(Placement.focusedLines(compact: false, viewportHeight: nil, lineHeight: 26.5), 6...18)
        // Write New Entry in portrait, keyboard up: (425 - 16 - 28) / 26.5 = 14 lines.
        XCTAssertEqual(Placement.focusedLines(compact: false, viewportHeight: 425, lineHeight: 26.5), 6...14)
        // A tall visible part keeps the usual most.
        XCTAssertEqual(Placement.focusedLines(compact: false, viewportHeight: 900, lineHeight: 26.5), 6...18)
        // Landscape: (110 - 16 - 28) / 26.5 = 2 lines, fewer than the usual least.
        XCTAssertEqual(Placement.focusedLines(compact: false, viewportHeight: 110, lineHeight: 26.5), 2...2)
        XCTAssertEqual(Placement.focusedLines(compact: true, viewportHeight: 40, lineHeight: 26.5), 1...1, "never none")
        // The least height shrinks with it.
        XCTAssertEqual(Placement.focusedMinHeight(usual: 350, viewportHeight: nil), 350)
        XCTAssertEqual(Placement.focusedMinHeight(usual: 350, viewportHeight: 425), 350)
        XCTAssertEqual(Placement.focusedMinHeight(usual: 161, viewportHeight: 110), 94)
    }

    /// The text is brought wholly into view, bottom or top, and left where it
    /// is when it is in view (a scroll of the person's own is never undone:
    /// this is asked only when the keyboard, the focus or the text's height
    /// changes).
    func testTheTextIsBroughtIntoViewOnlyWhenItIsOutOfIt() {
        let viewport = CGRect(x: 0, y: 60, width: 402, height: 425)
        XCTAssertNil(Placement.editorScroll(editor: CGRect(x: 24, y: 140, width: 354, height: 340), viewport: viewport))
        XCTAssertEqual(Placement.editorScroll(editor: CGRect(x: 24, y: 300, width: 354, height: 350), viewport: viewport),
                       .bottom, "under the pinned row and the keyboard")
        XCTAssertEqual(Placement.editorScroll(editor: CGRect(x: 24, y: -100, width: 354, height: 350), viewport: viewport),
                       .top, "above the visible part")
        XCTAssertEqual(Placement.editorScroll(editor: CGRect(x: 24, y: 0, width: 354, height: 600), viewport: viewport),
                       .top, "taller than the visible part: its top")
        XCTAssertNil(Placement.editorScroll(editor: CGRect(x: 24, y: 60.5, width: 354, height: 425), viewport: viewport),
                     "within a point")
        XCTAssertNil(Placement.editorScroll(editor: .zero, viewport: viewport), "not measured")
    }

    private func row(_ model: NodeFormModel) -> PinnedFormRow {
        PinnedFormRow(owner: ObjectIdentifier(model), model: model, slot: DictationSlot(), idSuffix: "new",
                      send: {}, upload: {})
    }

    /// A form clears only its own row: a form that goes away after another
    /// one was pinned (a thread's reply form replaced after a send) leaves the
    /// new one's row alone.
    func testAFormClearsOnlyItsOwnRow() {
        let host = PinnedFormActions()
        let first = NodeFormModel(config: NodeFormConfig(parentId: nil), app: app, defaults: defaults)
        let second = NodeFormModel(config: NodeFormConfig(parentId: nil), app: app, defaults: defaults)
        XCTAssertNil(host.row)
        host.pin(row(first))
        XCTAssertTrue(host.row?.model === first)
        host.pin(row(second))
        host.unpin(owner: ObjectIdentifier(first))
        XCTAssertTrue(host.row?.model === second, "the other form's row stays")
        host.unpin(owner: ObjectIdentifier(second))
        XCTAssertNil(host.row)
    }

    /// The dictation is the form's, not its Record button's: the button moves
    /// between the form and the pinned row without ending a recording, and
    /// the dictation still ends when the form goes away for good (#753).
    func testTheDictationLivesWithTheFormAndEndsWithIt() async throws {
        final class Ended { var value = false }
        let ended = Ended()
        weak var released: DictationSlot?
        var form: DictationSlot? = DictationSlot()
        form?.lifetime = DictationLifetime { ended.value = true }
        released = form
        // The Record button drawn again in the pinned row reads the form's slot:
        // nothing is made anew and nothing ends.
        do {
            let pinnedButtonsSlot = PinnedFormRow(owner: ObjectIdentifier(app), model: NodeFormModel(
                config: NodeFormConfig(parentId: nil), app: app, defaults: defaults), slot: form!, idSuffix: "new",
                send: {}, upload: {}).slot
            XCTAssertTrue(pinnedButtonsSlot === form)
        }
        try await Task.sleep(nanoseconds: 50_000_000)
        XCTAssertFalse(ended.value)
        // The form goes away for good: its slot is released, and the dictation leaves.
        form = nil
        for _ in 0..<50 where !ended.value { try await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertNil(released)
        XCTAssertTrue(ended.value, "a released slot ends its dictation")
    }

    /// "Save audio" lives on the slot too, so its sheet survives the move.
    func testSaveAudioIsTheSlots() {
        let slot = DictationSlot()
        XCTAssertFalse(slot.sharing)
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("slot-test-\(UUID().uuidString).m4a")
        FileManager.default.createFile(atPath: file.path, contents: Data([1, 2, 3]))
        slot.sharedFile = file
        slot.sharing = true
        slot.removeSharedFile()
        XCTAssertNil(slot.sharedFile)
        XCTAssertFalse(FileManager.default.fileExists(atPath: file.path), "the copy is deleted when the sheet closes")
    }
}
