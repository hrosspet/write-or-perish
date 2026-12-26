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

    /// Below the last line the caret goes to the text's end (issue 1059). A tap on the text is the text view's own.
    func testATapBelowTheLastLinePutsTheCaretAtTheEnd() {
        let field = UITextView(frame: CGRect(x: 0, y: 0, width: 300, height: 200))
        func caret(after y: CGFloat, in text: String, scrolledToTheEnd: Bool = false) -> Int {
            field.text = text
            field.layoutIfNeeded()
            field.contentOffset.y = scrolledToTheEnd ? field.contentSize.height - field.bounds.height : 0
            field.selectedRange = NSRange(location: min(3, text.utf16.count), length: 0)
            field.looreCaretToEnd(tappedAt: y)
            return field.selectedRange.location
        }
        XCTAssertEqual(caret(after: 150, in: "One line.\nAnother 🙂"), 20)
        XCTAssertEqual(caret(after: 10, in: "One line.\nAnother 🙂"), 3)
        XCTAssertEqual(caret(after: 150, in: ""), 0)
        let long = String(repeating: "A line of a long text.\n", count: 60) + "Its end."
        XCTAssertEqual(caret(after: 199, in: long), 3, "the last line isn't in view")
        XCTAssertEqual(caret(after: 199, in: long, scrolledToTheEnd: true), long.utf16.count)
        XCTAssertEqual(caret(after: 100, in: long, scrolledToTheEnd: true), 3)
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

    /// The report of 2026-12-17, as the simulator measured Text mode on an
    /// iPhone 11's screen (896 points) with the keyboard up: the scroll view is
    /// laid out from 102, under the 102-point top bar, to the pinned row at 497,
    /// yet reports the bar's 102 points as its top inset. Adding them made the
    /// visible part 204 to 497 (293 points): the box was sized for 102 points
    /// less than the screen shows, and scrolled as if its top were hidden.
    func testTheVisiblePartStartsUnderTheTopBarOnce() {
        let textMode = MeasuredFrame(frame: CGRect(x: 0, y: 102, width: 414, height: 395), topInset: 102, bottomInset: 0)
        XCTAssertEqual(textMode.visible(screenHeight: 896), CGRect(x: 0, y: 102, width: 414, height: 395))
        // The scroll view and the pinned row together, above the 345-point keyboard.
        let container = MeasuredFrame(frame: CGRect(x: 0, y: 102, width: 414, height: 449), topInset: 102,
                                      bottomInset: 345)
        XCTAssertEqual(container.visible(screenHeight: 896).height, 449)
        // Without the keyboard: above the 83-point tab bar.
        let unfocused = MeasuredFrame(frame: CGRect(x: 0, y: 102, width: 414, height: 711), topInset: 102,
                                      bottomInset: 83)
        XCTAssertEqual(unfocused.visible(screenHeight: 896), CGRect(x: 0, y: 102, width: 414, height: 711))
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
    /// top. While it has focus the box is never taller than the visible part
    /// of its scroll view less its margins, so the text's own scrolling keeps
    /// the caret in view (the scroll view around it does not follow a caret
    /// below its frame). Line height 26.5 points, as in the simulator at the
    /// default text size.
    func testAFocusedTextFitsInTheVisiblePart() {
        XCTAssertEqual(Placement.usualLines(compact: false), 6...18)
        XCTAssertEqual(Placement.usualLines(compact: true), 3...12)
        XCTAssertEqual(Placement.usualMinHeight(compact: false, screenHeight: 896), 358.4, accuracy: 0.01)
        XCTAssertEqual(Placement.usualMinHeight(compact: false, screenHeight: 1200), 400)
        XCTAssertEqual(Placement.usualMinHeight(compact: true, screenHeight: 896), 90)
        // Not focused: the usual least lines, and the usual most lines as a
        // height: 18 × 26.5 - 5 = 472 points.
        XCTAssertEqual(Placement.leastLines(compact: false, focusedMax: nil, lineHeight: 26.5), 6)
        XCTAssertEqual(Placement.textMaxHeight(compact: false, focusedMax: nil, lineHeight: 26.5,
                                               boxMinHeight: 350), 472)
        XCTAssertEqual(Placement.textMaxHeight(compact: true, focusedMax: nil, lineHeight: 26.5,
                                               boxMinHeight: 90), 313)
        // Write New Entry in portrait, keyboard up, where the box was not
        // measured: the visible part less its margins, 425 - 16 = 409 points;
        // the text 409 - 28 = 381.
        let portrait = CGRect(x: 0, y: 60, width: 402, height: 425)
        let focused = Placement.focusedBoxMaxHeight(compact: false, viewport: portrait, boxTop: nil, lineHeight: 26.5)
        XCTAssertEqual(focused, 409)
        XCTAssertEqual(Placement.leastLines(compact: false, focusedMax: focused, lineHeight: 26.5), 6)
        XCTAssertEqual(Placement.textMaxHeight(compact: false, focusedMax: focused, lineHeight: 26.5,
                                               boxMinHeight: 350), 381)
        // A tall visible part keeps the usual most.
        XCTAssertEqual(Placement.textMaxHeight(compact: false, focusedMax: 884, lineHeight: 26.5,
                                               boxMinHeight: 350), 472)
        // Landscape: (94 - 28) / 26.5 = 2 lines, fewer than the usual least.
        let landscape = Placement.focusedBoxMaxHeight(compact: false, viewport: CGRect(x: 0, y: 20, width: 874, height: 110),
                                                      boxTop: 40, lineHeight: 26.5)
        XCTAssertEqual(landscape, 94)
        XCTAssertEqual(Placement.leastLines(compact: false, focusedMax: landscape, lineHeight: 26.5), 2)
        XCTAssertEqual(Placement.textMaxHeight(compact: false, focusedMax: landscape, lineHeight: 26.5,
                                               boxMinHeight: 94), 66)
        XCTAssertEqual(Placement.leastLines(compact: true, focusedMax: 24, lineHeight: 26.5), 1, "never none")
        XCTAssertEqual(Placement.textMaxHeight(compact: true, focusedMax: 24, lineHeight: 26.5,
                                               boxMinHeight: 24), 21.5, "never less than a line")
        // The least height shrinks with it.
        XCTAssertEqual(Placement.boxMinHeight(usual: 350, focusedMax: nil), 350)
        XCTAssertEqual(Placement.boxMinHeight(usual: 350, focusedMax: 409), 350)
        XCTAssertEqual(Placement.boxMinHeight(usual: 161, focusedMax: 94), 94)
    }

    /// The report of 2026-12-17 (Text mode on an iPhone 11's screen, keyboard
    /// up): the box ran under the pinned row. Where its usual least lines fit
    /// (6 × 26.5 - 5 + 28 = 182 points), the box ends a margin above the
    /// pinned row from where it stands, so the question above it stays in
    /// view; otherwise, and always in a thread's reply form, it takes the
    /// visible part, as PR 899 had it, and is scrolled into view.
    func testTheBoxEndsAboveThePinnedRowWhereItStands() {
        // The visible part from under the top bar (102) to the pinned row (497).
        let textMode = CGRect(x: 0, y: 102, width: 414, height: 395)
        XCTAssertEqual(Placement.focusedBoxMaxHeight(compact: false, viewport: textMode, boxTop: 220, lineHeight: 26.5),
                       269, "497 - 8 - 220: under the question, above the pinned row")
        XCTAssertEqual(Placement.boxMinHeight(usual: 358.4, focusedMax: 269), 269)
        XCTAssertEqual(Placement.textMaxHeight(compact: false, focusedMax: 269, lineHeight: 26.5, boxMinHeight: 269),
                       241, "the text fills the box: 269 - 28")
        // An iPhone SE: 152 points under the question, fewer than 182.
        let small = CGRect(x: 0, y: 74, width: 375, height: 278)
        XCTAssertEqual(Placement.focusedBoxMaxHeight(compact: false, viewport: small, boxTop: 192, lineHeight: 26.5),
                       262, "the visible part less its margins")
        // A box scrolled up past the top bar: the visible part.
        XCTAssertEqual(Placement.focusedBoxMaxHeight(compact: false, viewport: textMode, boxTop: -150, lineHeight: 26.5),
                       379)
        // A thread's reply form, low on the screen or with room under it: the
        // thread above makes room for the reply.
        XCTAssertEqual(Placement.focusedBoxMaxHeight(compact: true, viewport: textMode, boxTop: 450, lineHeight: 26.5),
                       379)
        XCTAssertEqual(Placement.focusedBoxMaxHeight(compact: true, viewport: textMode, boxTop: 220, lineHeight: 26.5),
                       379)
        XCTAssertEqual(Placement.focusedBoxMaxHeight(compact: false, viewport: textMode, boxTop: nil, lineHeight: 26.5),
                       379, "not measured: the visible part")
    }

    /// CI's run of PR 947 on an iPhone SE (3rd generation): in Text mode the
    /// box takes the visible part and is scrolled to its top, but it ended at
    /// a different place on each run (its text's top at 96, 114 or 168
    /// points), because its top was read again while that scroll was still
    /// moving it. Now the box is measured from where the scroll puts it,
    /// which gives the same height as before the scroll: the result no longer
    /// depends on when it is read. Frames measured in the simulator, line
    /// height 26.42.
    func testTheFormsOwnScrollPutsTheBoxWhereItIsMeasuredFrom() {
        // Text mode on the SE, keyboard up: the visible part from under the
        // top bar (74) to the pinned row (353); the box under the question at
        // 197.5. 353 - 8 - 197.5 = 147.5 points, fewer than 6 lines (181.5).
        let textMode = CGRect(x: 0, y: 74, width: 375, height: 279)
        XCTAssertFalse(Placement.keepsItsPlace(compact: false, viewport: textMode, boxTop: 197.5, lineHeight: 26.42))
        let whole = Placement.focusedBoxMaxHeight(compact: false, viewport: textMode, boxTop: 197.5, lineHeight: 26.42)
        XCTAssertEqual(whole, 263, "the visible part less its margins")
        let box = CGRect(x: 24, y: 197.5, width: 327, height: whole)
        XCTAssertEqual(Placement.editorScroll(editor: box, viewport: textMode), .bottom)
        let top = Placement.boxTopAfterScroll(editor: box, viewport: textMode, anchor: .bottom)
        XCTAssertEqual(top, 82, "a margin under the top bar")
        XCTAssertEqual(Placement.focusedBoxMaxHeight(compact: false, viewport: textMode, boxTop: top, lineHeight: 26.42),
                       whole, "the same height from where the scroll put it")
        XCTAssertNil(Placement.editorScroll(editor: CGRect(x: 24, y: top, width: 327, height: whole), viewport: textMode))
        // The sheets on the SE: 353 - 8 - 110 = 235 points under the title, so
        // the box keeps its place there.
        let sheet = CGRect(x: 0, y: 30, width: 375, height: 323)
        XCTAssertTrue(Placement.keepsItsPlace(compact: false, viewport: sheet, boxTop: 110, lineHeight: 26.42))
        XCTAssertEqual(Placement.focusedBoxMaxHeight(compact: false, viewport: sheet, boxTop: 110, lineHeight: 26.42), 235)
        // Never in a thread's reply form, nor before the box was measured.
        XCTAssertFalse(Placement.keepsItsPlace(compact: true, viewport: sheet, boxTop: 110, lineHeight: 26.42))
        XCTAssertFalse(Placement.keepsItsPlace(compact: false, viewport: sheet, boxTop: nil, lineHeight: 26.42))
        // A box scrolled to the top of the visible part.
        XCTAssertEqual(Placement.boxTopAfterScroll(editor: CGRect(x: 24, y: -40, width: 327, height: 200),
                                                   viewport: sheet, anchor: .top), 38)

        // The review of PR 947 (finding 4), Text mode on an iPhone 11: the box
        // was measured from 126 after the person scrolled the page up, then
        // scrolled back down by the person to 226, its bottom 100 points under
        // the pinned row. When the keyboard changes, the form scrolls it up
        // again and measures it from 126, where it ends a margin above the
        // row, not from 226 (which left 100 points between the box and the row).
        let iPhone11 = CGRect(x: 0, y: 102, width: 414, height: 395)
        let height = Placement.focusedBoxMaxHeight(compact: false, viewport: iPhone11, boxTop: 126, lineHeight: 26.5)
        XCTAssertEqual(height, 363)
        let scrolledDown = CGRect(x: 24, y: 226, width: 366, height: height)
        XCTAssertEqual(Placement.editorScroll(editor: scrolledDown, viewport: iPhone11), .bottom)
        let after = Placement.boxTopAfterScroll(editor: scrolledDown, viewport: iPhone11, anchor: .bottom)
        XCTAssertEqual(after, 126)
        XCTAssertEqual(Placement.focusedBoxMaxHeight(compact: false, viewport: iPhone11, boxTop: after, lineHeight: 26.5),
                       height, "the box keeps its height and ends a margin above the row")
    }

    /// The report of 2026-12-17: the text was cut through a line with empty
    /// box below it. A text longer than its box fills the box down to its
    /// padding, focused or not, in every form, at any text size: its greatest
    /// height is never less than the box's least height inside the padding.
    /// While it has focus the box still fits in the visible part.
    func testATextLongerThanItsBoxFillsIt() {
        let padding = Placement.editorVerticalPadding
        let margin = Placement.viewportMargin
        let viewports: [CGRect?] = [nil, CGRect(x: 0, y: 20, width: 874, height: 40),
                                    CGRect(x: 0, y: 20, width: 874, height: 110), CGRect(x: 0, y: 74, width: 375, height: 278),
                                    CGRect(x: 0, y: 102, width: 414, height: 395), CGRect(x: 0, y: 60, width: 402, height: 425),
                                    CGRect(x: 0, y: 60, width: 402, height: 900)]
        for compact in [false, true] {
            for screen: CGFloat in [568, 667, 874, 896, 956] {
                for lineHeight: CGFloat in [22, 26.5, 40, 70] {
                    for viewport in viewports {
                        for boxTop: CGFloat? in [nil, -150, 0, 150, 220, 300, 450] {
                            let usual = Placement.usualMinHeight(compact: compact, screenHeight: screen)
                            let focusedMax = viewport.map {
                                Placement.focusedBoxMaxHeight(compact: compact, viewport: $0, boxTop: boxTop,
                                                              lineHeight: lineHeight)
                            }
                            let boxLeast = Placement.boxMinHeight(usual: usual, focusedMax: focusedMax)
                            let most = Placement.textMaxHeight(compact: compact, focusedMax: focusedMax,
                                                               lineHeight: lineHeight, boxMinHeight: boxLeast)
                            let label = "compact \(compact), screen \(screen), line \(lineHeight), "
                                + "viewport \(String(describing: viewport)), box at \(String(describing: boxTop))"
                            XCTAssertGreaterThanOrEqual(most + padding, boxLeast - 0.001, label)
                            if let viewport, let focusedMax {
                                XCTAssertLessThanOrEqual(focusedMax, max(0, viewport.height - 2 * margin) + 0.001, label)
                                if focusedMax - padding >= lineHeight {
                                    XCTAssertLessThanOrEqual(most + padding, focusedMax + 0.001, label)
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    /// The box and the margin above and below it are brought wholly into view,
    /// bottom or top, and left where they are when they are in view (a scroll
    /// of the person's own is never undone: this is asked only when the
    /// keyboard, the focus or the text's height changes). The margin keeps the
    /// box's border clear of the pinned row and the top bar (the report of
    /// 2026-12-17: the box's bottom ran under the pinned row).
    func testTheTextIsBroughtIntoViewOnlyWhenItIsOutOfIt() {
        let viewport = CGRect(x: 0, y: 60, width: 402, height: 425)
        XCTAssertNil(Placement.editorScroll(editor: CGRect(x: 24, y: 140, width: 354, height: 330), viewport: viewport))
        XCTAssertEqual(Placement.editorScroll(editor: CGRect(x: 24, y: 140, width: 354, height: 340), viewport: viewport),
                       .bottom, "the box's bottom 5 points above the pinned row: less than its margin")
        XCTAssertEqual(Placement.editorScroll(editor: CGRect(x: 24, y: 300, width: 354, height: 350), viewport: viewport),
                       .bottom, "under the pinned row and the keyboard")
        XCTAssertEqual(Placement.editorScroll(editor: CGRect(x: 24, y: -100, width: 354, height: 350), viewport: viewport),
                       .top, "above the visible part")
        XCTAssertEqual(Placement.editorScroll(editor: CGRect(x: 24, y: 64, width: 354, height: 300), viewport: viewport),
                       .top, "the box's top 4 points under the top bar: less than its margin")
        XCTAssertEqual(Placement.editorScroll(editor: CGRect(x: 24, y: 0, width: 354, height: 600), viewport: viewport),
                       .top, "taller than the visible part: its top")
        XCTAssertNil(Placement.editorScroll(editor: CGRect(x: 24, y: 68.5, width: 354, height: 409), viewport: viewport),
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
