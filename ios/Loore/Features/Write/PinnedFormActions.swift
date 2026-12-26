import SwiftUI
import UIKit

// The writing form while its text has the keyboard (the Beta walk of
// 2026-12-12: in Write New Entry and a thread's reply form the keyboard
// covered Send; the review of PR 899: a first version scrolled the row above
// the keyboard, which in a tall form pushed the line being typed off the top
// and scrolled back against the person's own scrolling).
//
// The rule: the caret's line stays visible; the form scrolls by itself only
// when the keyboard appears or changes, the text gains focus, or the text
// changes height; the person's own scrolling is never undone; Send is visible.
//
// - The action row (Send, discard, record, attach) is pinned under the scroll
//   view that holds the form (the form sheets, Text mode, a thread) while the
//   text has focus, so it sits just above the keyboard; the selects and
//   toggles stay in the scrolling content. When the text loses focus the row
//   goes back into the form. The row is below the scroll view, not over it, so
//   it covers none of the scroll view's frame. It is not pinned while VoiceOver
//   runs, nor when pinning it would leave fewer than two lines of the text in
//   view (large text sizes, a recording notice in landscape): then it stays in
//   the form, as before. When the scroll view goes away, so does its pinned
//   row (whose actions hold the form and its dictation).
// - While the text has focus its box is never taller than the visible part of
//   the scroll view less a margin above and below (`focusedBoxMaxHeight`):
//   beyond that the text scrolls inside itself, and a text view keeps its own
//   caret in view. (The scroll view around it does not follow a caret that
//   moves below its frame.) In Text mode and the form sheets, where its usual
//   least lines fit between where the box stands and the pinned row, the box
//   ends there, so the question or the title above it stays in view; a
//   thread's reply form takes the visible part. A text longer than
//   its box fills the box down to its padding (`textMaxHeight`; the report of
//   2026-12-17: the text stopped short of the box's end, cut through a line,
//   with empty box below, and the box's bottom ran under the pinned row).
// - When the keyboard appears or changes (the visible part changes), the text
//   gains focus, or the text changes height, and the box with its margins is
//   not wholly in the visible part, the scroll view brings it in
//   (`editorScroll`), its border clear of the top bar and the pinned row,
//   and the box is measured from where that scroll puts it.
//   Nothing else moves it, so a scroll of the person's own stays.
// - The Record button moves between the form and the pinned row in the middle
//   of a dictation: the dictation is the form's (`DictationSlot`), not the
//   button's, so it goes on.

/// The arithmetic and decisions, in screen points.
enum NodeFormActionPlacement {
    /// Lines of the text that must stay visible above a pinned row; with less
    /// room the row stays in the form, as before (second review of PR 899).
    /// Heuristic.
    static let minimumVisibleLines = 2
    /// The pinned row's padding above and below, and its hairline
    /// (`PinnedFormActionsBar`).
    static let barChrome: CGFloat = 17

    /// Pinned above the keyboard while the text has focus, where the scroll
    /// view holding the form offers it, VoiceOver is off (the row would come
    /// after everything else in the reading order and focus would jump when
    /// it moves), and pinning it leaves at least `minimumVisibleLines` of the
    /// text in view (`space`: the height above the keyboard for the scroll
    /// view and the row; `rowHeight`: the row's own, with its notices, at the
    /// current text size). In the form otherwise, also before either is
    /// measured.
    static func pinned(focused: Bool, hostAvailable: Bool, voiceOver: Bool = false, space: CGFloat?,
                       rowHeight: CGFloat, lineHeight: CGFloat) -> Bool {
        guard focused, hostAvailable, !voiceOver, let space, rowHeight > 0, lineHeight > 0 else { return false }
        let room = space - (rowHeight + barChrome) - 2 * viewportMargin - editorVerticalPadding
        return room >= CGFloat(minimumVisibleLines) * lineHeight
    }

    /// Room kept free in the visible part around a focused text, so its
    /// border shows (points). Heuristic.
    static let viewportMargin: CGFloat = 8
    /// The text's padding above and below its lines (`NodeFormBody.editor`).
    static let editorVerticalPadding: CGFloat = 28
    /// The text's line spacing (`NodeFormBody.editor`).
    static let editorLineSpacing: CGFloat = 5

    /// The usual lines: 3 to 12 in a thread's reply form, 6 to 18 elsewhere.
    static func usualLines(compact: Bool) -> ClosedRange<Int> {
        compact ? 3...12 : 6...18
    }

    /// The box's usual least height: 90 points in a thread's reply form,
    /// elsewhere 40 % of the screen's height, from 120 to 400 points.
    static func usualMinHeight(compact: Bool, screenHeight: CGFloat) -> CGFloat {
        compact ? 90 : min(400, max(120, screenHeight * 0.4))
    }

    /// The box's greatest height while the text has focus, with the padding.
    /// In Text mode and the form sheets, where the box keeps its place
    /// (`keepsItsPlace`): from where it stands (`boxTop`: its top when the
    /// text gained focus, or where the form's own scroll put it) to a margin
    /// above the visible part's bottom, so the question or the title above
    /// it stays in view. Otherwise, when it was not measured, and in a
    /// thread's reply form (`compact`; the thread above makes room for the
    /// reply, as PR 899 had it): the visible part less a margin above and
    /// below, and the scroll view brings it into view (`editorScroll`).
    /// Frames in screen points.
    ///
    /// The report of 2026-12-17: on a phone the size of an iPhone 11, Text
    /// mode's box ended under the pinned row. Its height came from a visible
    /// part that counted the top bar twice (`MeasuredFrame.visible`), which
    /// happened to leave about the room under the question; measured right,
    /// the whole visible part would have scrolled the question away.
    static func focusedBoxMaxHeight(compact: Bool, viewport: CGRect, boxTop: CGFloat?, lineHeight: CGFloat) -> CGFloat {
        let whole = max(0, viewport.height - 2 * viewportMargin)
        guard keepsItsPlace(compact: compact, viewport: viewport, boxTop: boxTop, lineHeight: lineHeight),
              let boxTop else { return whole }
        return min(roomBelow(viewport: viewport, boxTop: boxTop), whole)
    }

    /// Whether the focused box keeps its place (`boxTop`) and ends a margin
    /// above the visible part's bottom: in Text mode and the form sheets,
    /// when its usual least lines fit there. Not in Text mode on an iPhone
    /// SE's screen with the keyboard up (measured in the simulator): under
    /// "What's on your mind?" there are 147.5 points, fewer than the 181.5
    /// that 6 lines take with the padding.
    static func keepsItsPlace(compact: Bool, viewport: CGRect, boxTop: CGFloat?, lineHeight: CGFloat) -> Bool {
        guard !compact, let boxTop else { return false }
        let leastLines = CGFloat(usualLines(compact: compact).lowerBound)
        let least = leastLines * lineHeight - editorLineSpacing + editorVerticalPadding
        return roomBelow(viewport: viewport, boxTop: boxTop) >= least
    }

    /// From the box's top (never above the visible part's top less its
    /// margin) to a margin above the visible part's bottom.
    private static func roomBelow(viewport: CGRect, boxTop: CGFloat) -> CGFloat {
        viewport.maxY - viewportMargin - max(boxTop, viewport.minY + viewportMargin)
    }

    /// Where the box's top is once `editorScroll`'s scroll (`anchor`) has
    /// brought it and its margins into view: a margin under the visible
    /// part's top, or its height and a margin above the visible part's bottom.
    static func boxTopAfterScroll(editor: CGRect, viewport: CGRect, anchor: UnitPoint) -> CGFloat {
        anchor == .bottom ? viewport.maxY - viewportMargin - editor.height : viewport.minY + viewportMargin
    }

    /// The box's least height: the usual one; while the text has focus, at
    /// most the box's greatest (`focusedMax`).
    static func boxMinHeight(usual: CGFloat, focusedMax: CGFloat?) -> CGFloat {
        guard let focusedMax else { return usual }
        return max(0, min(usual, focusedMax))
    }

    /// The text's least lines: the usual least; while it has focus, at most as
    /// many as fit in the box's greatest height (`focusedMax`), and never none.
    static func leastLines(compact: Bool, focusedMax: CGFloat?, lineHeight: CGFloat) -> Int {
        let usual = usualLines(compact: compact).lowerBound
        guard let focusedMax, lineHeight > 0 else { return usual }
        let room = focusedMax - editorVerticalPadding
        return min(usual, max(1, Int((room / lineHeight).rounded(.down))))
    }

    /// The text's greatest height inside the box's padding, in points: its
    /// usual most lines; while it has focus, at most the box's greatest
    /// height (`focusedMax`) less the padding. Never less than the box's least
    /// height (`boxMinHeight`) less the padding, so a text longer than the box
    /// fills it and scrolls inside it, and never less than one line.
    ///
    /// A height and not a line limit (the report of 2026-12-17): SwiftUI gives
    /// a vertical TextField at its upper line limit the height of its lines
    /// without their line spacing (9 lines: 193 points, where the 9 lines with
    /// their spacing take 233), so the text stopped short of its box, cut
    /// through a line, with empty box below. Up to the height the field is as
    /// tall as its lines with their spacing.
    static func textMaxHeight(compact: Bool, focusedMax: CGFloat?, lineHeight: CGFloat,
                              boxMinHeight: CGFloat) -> CGFloat {
        var most = CGFloat(usualLines(compact: compact).upperBound) * lineHeight - editorLineSpacing
        if let focusedMax {
            most = min(most, focusedMax - editorVerticalPadding)
        }
        return max(most, boxMinHeight - editorVerticalPadding, lineHeight - editorLineSpacing)
    }

    /// One line of the text at the current text size: Outfit light 16.8 for
    /// the body style, and its line spacing.
    @MainActor static var editorLineHeight: CGFloat {
        UIFontMetrics(forTextStyle: .body).scaledFont(for: LooreUIFont.sans(16.8, .light)).lineHeight
            + editorLineSpacing
    }

    /// Where to scroll a focused text's box (`editor`) so that it and the
    /// margin above and below it are wholly visible: their bottom to the
    /// visible part's bottom when they reach below, their top to the top when
    /// they start above (or are taller than the visible part); nil when they
    /// are in view. The scroll target is the box with its margins
    /// (`NodeFormBody.editor`), so the box's border stays clear of the top bar
    /// and the pinned row. Frames in screen points.
    static func editorScroll(editor: CGRect, viewport: CGRect) -> UnitPoint? {
        guard editor.height > 0, viewport.height > 0 else { return nil }
        let tolerance: CGFloat = 1
        let target = editor.insetBy(dx: 0, dy: -viewportMargin)
        if target.height > viewport.height { return target.minY < viewport.minY - tolerance ? .top : nil }
        if target.maxY > viewport.maxY + tolerance { return .bottom }
        if target.minY < viewport.minY - tolerance { return .top }
        return nil
    }
}

/// What a focused form hands to its scroll view: the row's model and actions.
struct PinnedFormRow {
    let owner: ObjectIdentifier
    let model: NodeFormModel
    let slot: DictationSlot
    let idSuffix: String
    let send: () -> Void
    let upload: () -> Void
}

/// Held by a scroll view that holds a writing form: the row pinned above the
/// keyboard, if any (one form at a time; a form clears only its own row), the
/// visible part of the scroll view, and a way to scroll to a view in it.
@MainActor
@Observable
final class PinnedFormActions {
    private(set) var row: PinnedFormRow?
    /// The scroll view's frame, and the frame of the scroll view and the row
    /// together, with their safe areas, in screen points: they change when the
    /// keyboard comes or goes and on rotation, never when the content scrolls.
    var scrollFrame: MeasuredFrame?
    var containerFrame: MeasuredFrame?
    /// The form's row with its notices, measured where it is drawn (in the
    /// form or pinned): the same views at the same width.
    var rowHeight: CGFloat = 0
    @ObservationIgnored var screenHeight: CGFloat = UIScreen.main.bounds.height

    /// The visible part of the scroll view.
    var viewport: CGRect? { scrollFrame.map { $0.visible(screenHeight: screenHeight) } }
    /// The height for the scroll view and the pinned row together (above the
    /// keyboard while it is up), whether or not a row is pinned.
    var space: CGFloat? { containerFrame.map { $0.visible(screenHeight: screenHeight).height } }
    @ObservationIgnored var scroll: ((AnyHashable, UnitPoint) -> Void)?

    func pin(_ row: PinnedFormRow) {
        self.row = row
    }

    func unpin(owner: ObjectIdentifier) {
        if row?.owner == owner { row = nil }
    }

    /// The scroll view goes away: whatever row is pinned goes with it. The
    /// row's actions hold the form (and its dictation); without this a form
    /// that never unpinned would keep a dictation running with no control.
    func containerDisappeared() {
        row = nil
        scroll = nil
    }
}

private struct PinnedFormActionsKey: EnvironmentKey {
    static let defaultValue: PinnedFormActions? = nil
}

extension EnvironmentValues {
    var pinnedFormActions: PinnedFormActions? {
        get { self[PinnedFormActionsKey.self] }
        set { self[PinnedFormActionsKey.self] = newValue }
    }
}

extension View {
    /// On a scroll view holding a `NodeFormView` (inside the `ScrollViewReader`
    /// whose `proxy` is given): while the form's text has focus, its action row
    /// is drawn under the scroll view (above the keyboard), on `background`,
    /// lined up with the form (its side margin and the content's readable
    /// width, when the content has one).
    func pinsNodeFormActions(_ host: PinnedFormActions, proxy: ScrollViewProxy, horizontalPadding: CGFloat,
                             readableWidth: CGFloat? = nil, background: Color) -> some View {
        modifier(PinsNodeFormActions(host: host, proxy: proxy, horizontalPadding: horizontalPadding,
                                     readableWidth: readableWidth, background: background))
    }
}

private struct PinsNodeFormActions: ViewModifier {
    let host: PinnedFormActions
    let proxy: ScrollViewProxy
    let horizontalPadding: CGFloat
    let readableWidth: CGFloat?
    let background: Color
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    func body(content: Content) -> some View {
        VStack(spacing: 0) {
            content
                .environment(\.pinnedFormActions, host)
                .onGeometryChange(for: MeasuredFrame.self) { MeasuredFrame($0) } action: { measured in
                    host.scrollFrame = measured
                }
            PinnedFormActionsBar(host: host, horizontalPadding: horizontalPadding, readableWidth: readableWidth,
                                 background: background)
        }
        .onGeometryChange(for: MeasuredFrame.self) { MeasuredFrame($0) } action: { measured in
            // The screen's height turns with the phone (it is read with each frame).
            host.screenHeight = UIScreen.main.bounds.height
            host.containerFrame = measured
        }
        .onAppear {
            let proxy = proxy
            let reduceMotion = reduceMotion
            host.scroll = { id, anchor in
                withAnimation(reduceMotion ? nil : .easeOut(duration: 0.2)) { proxy.scrollTo(id, anchor: anchor) }
            }
        }
        .onDisappear { host.containerDisappeared() }
    }
}

/// The pinned row: the hidden-privacy line just above Send (as in the form),
/// then the row.
struct PinnedFormActionsBar: View {
    let host: PinnedFormActions
    let horizontalPadding: CGFloat
    var readableWidth: CGFloat?
    let background: Color

    var body: some View {
        if let row = host.row {
            NodeFormActionBlock(model: row.model, slot: row.slot, idSuffix: row.idSuffix,
                                send: row.send, upload: row.upload, host: host)
            .padding(.horizontal, horizontalPadding)
            .frame(maxWidth: readableWidth ?? .infinity, alignment: .leading)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 8)
            .background(background)
            .overlay(alignment: .top) {
                Rectangle().fill(LooreColor.border).frame(height: 1)
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("nodeForm.pinnedActions")
        }
    }
}

/// What became of the text sent before (A.246), the hidden-privacy line (just
/// above Send, as in the form) and the action row, in the form or pinned; it
/// reports its height to the scroll view's host, which decides whether pinning
/// leaves room for the text.
struct NodeFormActionBlock: View {
    let model: NodeFormModel
    let slot: DictationSlot
    let idSuffix: String
    let send: () -> Void
    let upload: () -> Void
    let host: PinnedFormActions?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let saved = model.savedMeanwhile {
                NodeFormSavedNotice(model: model, saved: saved)
            }
            if let notice = model.hiddenPrivacyNotice {
                NodeFormPrivacyNotice(text: notice)
            }
            NodeFormActionRow(model: model, slot: slot, idSuffix: idSuffix, send: send, upload: upload)
        }
        .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { height in
            host?.rowHeight = height
        }
    }
}

/// A view's frame in screen points and its top and bottom safe-area insets.
struct MeasuredFrame: Equatable {
    var frame: CGRect
    var topInset: CGFloat
    var bottomInset: CGFloat

    init(frame: CGRect, topInset: CGFloat, bottomInset: CGFloat) {
        self.frame = frame
        self.topInset = topInset
        self.bottomInset = bottomInset
    }

    init(_ geometry: GeometryProxy) {
        self.init(frame: geometry.frame(in: .global), topInset: geometry.safeAreaInsets.top,
                  bottomInset: geometry.safeAreaInsets.bottom)
    }

    /// The part not under the top bar, the keyboard or the bottom bars. Each
    /// inset is counted from the screen's edge, and only the part of it that
    /// overlaps the frame is taken off: a view already laid out above the
    /// keyboard still reports the keyboard's height as its bottom inset, and
    /// one laid out below the top bar still reports the bar's height as its
    /// top inset (both seen in the simulator; the second is the report of
    /// 2026-12-17: Text mode's scroll view laid out from 102 points, under a
    /// 102-point top bar, reported a top inset of 102). Taking all of an inset
    /// off counted the keyboard or the bar twice.
    func visible(screenHeight: CGFloat) -> CGRect {
        let top = max(frame.minY, topInset)
        let bottom = min(frame.maxY, screenHeight - bottomInset)
        return CGRect(x: frame.minX, y: top, width: frame.width, height: max(0, bottom - top))
    }
}

/// The id of a form's text inside its scroll view.
struct NodeFormEditorID: Hashable {
    let form: ObjectIdentifier
}

/// The text's frame in screen points, written while it has focus and read
/// only when deciding to scroll: kept out of SwiftUI's state, so a scroll of
/// the content redraws nothing.
final class EditorGeometry {
    var frame: CGRect = .zero
}
