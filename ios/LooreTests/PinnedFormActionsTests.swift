import XCTest
import UIKit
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
    /// Portrait with the keyboard up: 479 points above it for the scroll view
    /// and the row, a 38-point row, 26.5-point lines.
    private func pinned(focused: Bool = true, host: Bool = true, voiceOver: Bool = false, space: CGFloat? = 479,
                        rowHeight: CGFloat = 38, lineHeight: CGFloat = 26.5) -> Bool {
        NodeFormActionPlacement.pinned(focused: focused, hostAvailable: host, voiceOver: voiceOver, space: space,
                                       rowHeight: rowHeight, lineHeight: lineHeight)
    }

    func testTheRowIsPinnedOnlyWhileTheTextHasFocusWhereTheScrollViewOffersIt() {
        XCTAssertTrue(pinned())
        XCTAssertFalse(pinned(focused: false), "in the form otherwise")
        XCTAssertFalse(pinned(host: false), "a form in a container without the pinned row keeps its row")
        XCTAssertFalse(pinned(space: nil), "not before the space is measured")
        XCTAssertFalse(pinned(rowHeight: 0), "not before the row is measured")
    }

    /// Second review of PR 899: a row taller than the space above the keyboard
    /// (large text, a recording notice in landscape) left no text, no × and
    /// Send under the keyboard. It is pinned only while two lines of the text
    /// stay in view: 2 × 26.5 = 53 points after the row (+ 17), the margins
    /// (16) and the text's padding (28).
    func testTheRowIsPinnedOnlyWhileTwoLinesOfTheTextStayInView() {
        XCTAssertEqual(NodeFormActionPlacement.minimumVisibleLines, 2)
        // Exactly two lines: 38 + 17 + 16 + 28 + 53 = 152.
        XCTAssertTrue(pinned(space: 152))
        XCTAssertFalse(pinned(space: 151))
        // Landscape with "Recording paused — another app took the microphone…" over the buttons.
        XCTAssertFalse(pinned(space: 160, rowHeight: 110), "the row stays in the form")
        // An accessibility text size: tall lines and a tall row.
        XCTAssertFalse(pinned(space: 400, rowHeight: 260, lineHeight: 70), "400 - 277 - 44 = 79 < 140")
        XCTAssertTrue(pinned(space: 700, rowHeight: 260, lineHeight: 70))
    }

    /// The visible part, from what the simulator reported (screen 874 points
    /// tall): the sheet's content laid out from 60 to the keyboard's top at 539,
    /// yet reporting the keyboard's 337 points as its bottom inset; only the 2
    /// points of that inset that overlap the frame are taken off, not all 337.
    /// Without the keyboard the inset under the frame (the home indicator, a
    /// tab bar) is taken off.
    func testTheVisiblePartEndsAtTheKeyboard() {
        let typing = MeasuredFrame(frame: CGRect(x: 0, y: 60, width: 402, height: 479), topInset: 0, bottomInset: 337)
        XCTAssertEqual(typing.visible(screenHeight: 874), CGRect(x: 0, y: 60, width: 402, height: 477))
        let sheet = MeasuredFrame(frame: CGRect(x: 0, y: 60, width: 402, height: 814), topInset: 0, bottomInset: 34)
        XCTAssertEqual(sheet.visible(screenHeight: 874).height, 780, "above the home indicator")
        let thread = MeasuredFrame(frame: CGRect(x: 0, y: 0, width: 402, height: 874), topInset: 100, bottomInset: 90)
        XCTAssertEqual(thread.visible(screenHeight: 874).height, 684, "under the top bar and above the tab bar")
        let pinnedScroll = MeasuredFrame(frame: CGRect(x: 0, y: 60, width: 402, height: 424), topInset: 0, bottomInset: 0)
        XCTAssertEqual(pinnedScroll.visible(screenHeight: 874).height, 424, "above the pinned row: nothing covers it")
        let landscape = MeasuredFrame(frame: CGRect(x: 0, y: 0, width: 874, height: 190), topInset: 20, bottomInset: 212)
        XCTAssertEqual(landscape.visible(screenHeight: 402).height, 170)
        let covered = MeasuredFrame(frame: CGRect(x: 0, y: 0, width: 402, height: 100), topInset: 120, bottomInset: 0)
        XCTAssertEqual(covered.visible(screenHeight: 874).height, 0, "never negative")
    }

    /// Second review of PR 899: with VoiceOver the pinned row would come after
    /// everything else in a thread's reading order, and focus would jump when
    /// it moves; the row stays in the form.
    func testTheRowIsNotPinnedWhileVoiceOverRuns() {
        XCTAssertFalse(pinned(voiceOver: true))
        XCTAssertFalse(pinned(voiceOver: true, space: 900))
    }

    /// Second review of PR 899: the pinned row's actions hold the form and its
    /// dictation. When the scroll view goes away its row goes with it, so a
    /// form that never unpinned cannot keep a dictation running with no control.
    func testTheRowGoesWithItsScrollView() {
        let host = PinnedFormActions()
        let model = NodeFormModel(config: NodeFormConfig(parentId: nil), app: app, defaults: defaults)
        host.pin(row(model))
        host.scroll = { _, _ in }
        host.containerDisappeared()
        XCTAssertNil(host.row)
        XCTAssertNil(host.scroll)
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
