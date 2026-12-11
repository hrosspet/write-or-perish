import SwiftUI
import UIKit

// The writing form's Send / discard / record / attach row stays above the
// keyboard (the Beta walk of 2026-12-12: in Write New Entry and a thread's
// reply form the keyboard covered it; only a few points of the row showed).
//
// The scroll view that holds a form (the form sheets, Text mode, a thread)
// hands the form a way to scroll its row into view
// (`.revealsNodeFormActions(proxy)`). While the form's text has the keyboard,
// the form compares the bottom of its row with the top of the keyboard
// whenever either moves (the keyboard comes up or changes, the text grows by a
// line, the "Draft saved" line appears) and, when the row is under the
// keyboard, scrolls it up to sit just above it. The row stays where it is in
// the form, so a running dictation (whose state lives in its button) is never
// rebuilt. The keyboard is closed by dragging the text down into it
// (`.scrollDismissesKeyboard(.interactively)` on the same scroll views).

/// The arithmetic, in screen points.
enum FormActionsReveal {
    /// The space wanted between a moved row and the keyboard. Heuristic.
    static let space: CGFloat = 10
    /// How close to the keyboard counts as covered. Heuristic.
    static let touching: CGFloat = 2
    /// The first room kept below the row while the keyboard is up; the row
    /// with it is scrolled to the bottom of what the scroll view counts as
    /// visible. Heuristic.
    static let firstStrip: CGFloat = 12
    /// The tallest strip (a scroll view that cannot go further stops growing it).
    static let maxStrip: CGFloat = 120
    /// Scrolls asked for in a row while the row stays covered, before giving up
    /// until the keyboard or the focus changes. Heuristic.
    static let maxAttempts = 3

    /// The row needs to move: its bottom reaches the keyboard's top. No
    /// keyboard (hidden, or a hardware keyboard) means nothing to do.
    static func needed(actionsBottom: CGFloat, keyboardTop: CGFloat?) -> Bool {
        guard let keyboardTop, actionsBottom > 0 else { return false }
        return actionsBottom > keyboardTop - touching
    }

    /// The strip for the next scroll after one that left the row covered. The
    /// scroll view's own idea of where the keyboard starts need not be the
    /// keyboard's drawn top (on iOS 26.3 in the simulator it lay 20 points
    /// lower), so the strip grows by what was missing.
    static func nextStrip(current: CGFloat, actionsBottom: CGFloat, keyboardTop: CGFloat) -> CGFloat {
        let missing = actionsBottom - (keyboardTop - space)
        return min(maxStrip, max(current, current + missing))
    }

    /// The keyboard's top from a keyboard notification, nil when it is off
    /// screen (hidden, or a hardware keyboard's bar below the screen).
    static func keyboardTop(_ note: Notification, screenHeight: CGFloat) -> CGFloat? {
        guard let frame = note.userInfo?[UIResponder.keyboardFrameEndUserInfoKey] as? CGRect,
              frame.height > 0, frame.minY < screenHeight else { return nil }
        return frame.minY
    }
}

/// What a scroll view gives the forms inside it: scroll this id into view, its
/// bottom at the bottom of what is visible above the keyboard.
struct RevealNodeFormActions {
    let reveal: (AnyHashable) -> Void
}

private struct RevealNodeFormActionsKey: EnvironmentKey {
    static let defaultValue: RevealNodeFormActions? = nil
}

extension EnvironmentValues {
    var revealNodeFormActions: RevealNodeFormActions? {
        get { self[RevealNodeFormActionsKey.self] }
        set { self[RevealNodeFormActionsKey.self] = newValue }
    }
}

extension View {
    /// On a scroll view holding a `NodeFormView`: the form's action row can be
    /// scrolled above the keyboard through `proxy`.
    func revealsNodeFormActions(_ proxy: ScrollViewProxy) -> some View {
        environment(\.revealNodeFormActions, RevealNodeFormActions { id in
            withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo(id, anchor: .bottom) }
        })
    }
}

/// The form's side: tracks the row's bottom and the keyboard's top while the
/// text is focused, and asks the scroll view to move the row when needed.
struct KeepsFormActionsAboveKeyboard: ViewModifier {
    let id: AnyHashable
    let focused: Bool
    @Environment(\.revealNodeFormActions) private var reveal
    @State private var actionsBottom: CGFloat = 0
    @State private var keyboardTop: CGFloat?
    @State private var strip = FormActionsReveal.firstStrip
    /// The next look at the row: changes come in bursts (the keyboard's
    /// animation, a line of text, the "Draft saved" line, the scroll itself),
    /// so each one asks for a look a moment later and the last one wins.
    @State private var check: Task<Void, Never>?
    /// Scrolls asked for in a row while the row stayed covered.
    @State private var attempts = 0

    /// Room kept below the row while the keyboard is up: the scroll target
    /// ends there, so the row stops above the keyboard, and the scroll view
    /// has the content to get there (a scroll to an id stops at the end of
    /// the content as the scroll view counts it).
    private var reserve: CGFloat { focused && keyboardTop != nil ? strip : 0 }

    func body(content: Content) -> some View {
        content
            .onGeometryChange(for: CGFloat.self) { $0.frame(in: .global).maxY } action: { bottom in
                actionsBottom = bottom
                lookAgain()
            }
            .padding(.bottom, reserve)
            .id(id)
            .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardDidShowNotification)) { note in
                keyboardChanged(note)
            }
            .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardDidChangeFrameNotification)) { note in
                keyboardChanged(note)
            }
            .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillHideNotification)) { _ in
                keyboardTop = nil
                check?.cancel()
            }
            .onChange(of: focused) { _, isFocused in
                attempts = 0
                if isFocused { lookAgain() } else { check?.cancel() }
            }
            .onDisappear { check?.cancel() }
    }

    private func keyboardChanged(_ note: Notification) {
        keyboardTop = FormActionsReveal.keyboardTop(note, screenHeight: UIScreen.main.bounds.height)
        attempts = 0
        lookAgain()
    }

    private func lookAgain(after seconds: Double = 0.15) {
        check?.cancel()
        check = Task { @MainActor in
            try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            guard !Task.isCancelled else { return }
            revealIfNeeded()
        }
    }

    private func revealIfNeeded() {
        guard focused, let reveal, let keyboardTop else { return }
        guard FormActionsReveal.needed(actionsBottom: actionsBottom, keyboardTop: keyboardTop) else {
            attempts = 0
            return
        }
        guard attempts < FormActionsReveal.maxAttempts else { return }
        if attempts > 0 {
            strip = FormActionsReveal.nextStrip(current: strip, actionsBottom: actionsBottom, keyboardTop: keyboardTop)
        }
        attempts += 1
        // The strip's new height is laid out before the scroll reads it.
        DispatchQueue.main.async { reveal.reveal(id) }
        // The scroll animates: look once more when it is done.
        lookAgain(after: 0.4)
    }
}

/// The id of one form's action row inside its scroll view.
struct NodeFormActionsID: Hashable {
    let form: ObjectIdentifier
}
