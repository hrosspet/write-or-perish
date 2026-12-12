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
//   it covers none of the scroll view's frame.
// - While the text has focus it is never taller than the visible part of the
//   scroll view (`focusedLines`, `focusedMinHeight`): beyond that it scrolls
//   inside itself, and a text view keeps its own caret in view. (The scroll
//   view around it does not follow a caret that moves below its frame.)
// - When the keyboard appears or changes (the visible part changes), the text
//   gains focus, or the text changes height, and the text is not wholly in the
//   visible part, the scroll view brings it in (`editorScroll`). Nothing else
//   moves it, so a scroll of the person's own stays.
// - The Record button moves between the form and the pinned row in the middle
//   of a dictation: the dictation is the form's (`DictationSlot`), not the
//   button's, so it goes on.

/// The arithmetic and decisions, in screen points.
enum NodeFormActionPlacement {
    /// Pinned above the keyboard while the text has focus, where the scroll
    /// view holding the form offers it; in the form otherwise.
    static func pinned(focused: Bool, hostAvailable: Bool) -> Bool {
        focused && hostAvailable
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

    /// The text's lines while it has focus: the usual ones, at most as many as
    /// fit in the visible part of the scroll view (`viewportHeight`; nil
    /// without one: the usual).
    static func focusedLines(compact: Bool, viewportHeight: CGFloat?, lineHeight: CGFloat) -> ClosedRange<Int> {
        let usual = usualLines(compact: compact)
        guard let viewportHeight, lineHeight > 0 else { return usual }
        let room = viewportHeight - 2 * viewportMargin - editorVerticalPadding
        let fit = max(1, Int((room / lineHeight).rounded(.down)))
        let upper = min(usual.upperBound, fit)
        return min(usual.lowerBound, upper)...upper
    }

    /// The text's least height while it has focus: the usual one, at most the
    /// visible part less its margins.
    static func focusedMinHeight(usual: CGFloat, viewportHeight: CGFloat?) -> CGFloat {
        guard let viewportHeight else { return usual }
        return max(0, min(usual, viewportHeight - 2 * viewportMargin))
    }

    /// One line of the text at the current text size: Outfit light 16.8 for
    /// the body style, and its line spacing.
    @MainActor static var editorLineHeight: CGFloat {
        UIFontMetrics(forTextStyle: .body).scaledFont(for: LooreUIFont.sans(16.8, .light)).lineHeight
            + editorLineSpacing
    }

    /// Where to scroll a focused text so that it is wholly visible: its bottom
    /// to the visible part's bottom when it reaches below, its top to the top
    /// when it starts above (or is taller than the visible part); nil when it
    /// is in view. Frames in screen points.
    static func editorScroll(editor: CGRect, viewport: CGRect) -> UnitPoint? {
        guard editor.height > 0, viewport.height > 0 else { return nil }
        let tolerance: CGFloat = 1
        if editor.height > viewport.height { return editor.minY < viewport.minY - tolerance ? .top : nil }
        if editor.maxY > viewport.maxY + tolerance { return .bottom }
        if editor.minY < viewport.minY - tolerance { return .top }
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
    /// The scroll view's frame less its top and bottom safe areas, in screen
    /// points: it changes when the keyboard comes or goes and on rotation,
    /// never when the content scrolls.
    var viewport: CGRect?
    @ObservationIgnored var scroll: ((AnyHashable, UnitPoint) -> Void)?

    func pin(_ row: PinnedFormRow) {
        self.row = row
    }

    func unpin(owner: ObjectIdentifier) {
        if row?.owner == owner { row = nil }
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
                .onGeometryChange(for: CGRect.self) { geometry in
                    let frame = geometry.frame(in: .global)
                    let insets = geometry.safeAreaInsets
                    return CGRect(x: frame.minX, y: frame.minY + insets.top, width: frame.width,
                                  height: max(0, frame.height - insets.top - insets.bottom))
                } action: { visible in
                    host.viewport = visible
                }
            PinnedFormActionsBar(host: host, horizontalPadding: horizontalPadding, readableWidth: readableWidth,
                                 background: background)
        }
        .onAppear {
            let proxy = proxy
            let reduceMotion = reduceMotion
            host.scroll = { id, anchor in
                withAnimation(reduceMotion ? nil : .easeOut(duration: 0.2)) { proxy.scrollTo(id, anchor: anchor) }
            }
        }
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
            VStack(alignment: .leading, spacing: 8) {
                if let notice = row.model.hiddenPrivacyNotice {
                    NodeFormPrivacyNotice(text: notice)
                }
                NodeFormActionRow(model: row.model, slot: row.slot, idSuffix: row.idSuffix,
                                  send: row.send, upload: row.upload)
            }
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
