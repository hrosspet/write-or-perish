import SwiftUI
import UIKit

/// The note as it lies on the sheet: the whole text, as tall as it is, never scrolling
/// inside itself, so nothing that goes out is out of sight. While it is changed the
/// line with the cursor stays in the visible part of the page. Without `onChange` it
/// is for reading (the note that went out), and can be selected.
struct SheetText: UIViewRepresentable {
    let text: String
    var label: String
    var identifier: String
    var editable = false
    var onFocus: (Bool) -> Void = { _ in }
    var onChange: ((String) -> Void)?

    static let ink = UIColor.looreDynamic(dark: 0x1D1A15, light: 0x1F1C17)
    /// The web's reading serif, 1.12rem, line-height 1.6.
    static let size: CGFloat = 17.9
    static let lineHeight: CGFloat = 1.6

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> UITextView {
        let view = UITextView(usingTextLayoutManager: true)
        view.isScrollEnabled = false
        view.backgroundColor = .clear
        view.textContainerInset = .zero
        view.textContainer.lineFragmentPadding = 0
        view.adjustsFontForContentSizeCategory = false // `attributes` scales it
        view.dataDetectorTypes = []
        view.tintColor = Self.ink
        view.delegate = context.coordinator
        view.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        view.setContentHuggingPriority(.defaultHigh, for: .vertical)
        return view
    }

    func updateUIView(_ view: UITextView, context: Context) {
        context.coordinator.parent = self
        view.accessibilityLabel = label
        view.accessibilityIdentifier = identifier
        if view.isEditable != editable { view.isEditable = editable }
        show(in: view)
    }

    func sizeThatFits(_ proposal: ProposedViewSize, uiView view: UITextView, context: Context) -> CGSize? {
        show(in: view)
        let width = proposal.width.flatMap { $0.isFinite && $0 > 0 ? $0 : nil } ?? 320
        let size = view.sizeThatFits(CGSize(width: width, height: .greatestFiniteMagnitude))
        return CGSize(width: width, height: ceil(size.height))
    }

    /// Sets the text only when it is another one (setting it moves the cursor), and the
    /// look when the text size has changed.
    private func show(in view: UITextView) {
        let look = Self.attributes(for: view.traitCollection)
        let font = look[.font] as? UIFont
        guard view.text != text || view.font != font else { return }
        if view.text != text {
            view.attributedText = NSAttributedString(string: text, attributes: look)
        } else {
            view.textStorage.setAttributes(look, range: NSRange(location: 0, length: view.textStorage.length))
        }
        view.typingAttributes = look
    }

    static func attributes(for traits: UITraitCollection) -> [NSAttributedString.Key: Any] {
        let font = LooreUIFont.scaled(LooreFont.readingUIFont(size), relativeTo: .body, traits: traits)
        let paragraph = NSMutableParagraphStyle()
        let height = font.pointSize * lineHeight
        paragraph.minimumLineHeight = height
        paragraph.maximumLineHeight = height
        return [.font: font, .foregroundColor: ink, .paragraphStyle: paragraph,
                // The line is taller than the letters: they stand in its middle.
                .baselineOffset: (height - font.lineHeight) / 2]
    }

    @MainActor
    final class Coordinator: NSObject, UITextViewDelegate {
        var parent: SheetText

        init(_ parent: SheetText) { self.parent = parent }

        func textViewDidChange(_ view: UITextView) {
            parent.onChange?(view.text)
            follow(view)
        }

        func textViewDidChangeSelection(_ view: UITextView) {
            view.typingAttributes = SheetText.attributes(for: view.traitCollection)
            follow(view)
        }

        func textViewDidBeginEditing(_ view: UITextView) { parent.onFocus(true) }
        func textViewDidEndEditing(_ view: UITextView) { parent.onFocus(false) }

        /// The page scrolls so far that the cursor's line can be read, once the sheet has
        /// its new height.
        private func follow(_ view: UITextView) {
            guard view.isFirstResponder else { return }
            Task { @MainActor [weak view] in
                guard let view, view.isFirstResponder, let end = view.selectedTextRange?.end else { return }
                var next: UIView? = view.superview
                while let current = next, !(current is UIScrollView) { next = current.superview }
                guard let page = next as? UIScrollView else { return }
                let line = view.convert(view.caretRect(for: end), to: page)
                guard line.origin.y.isFinite else { return }
                page.scrollRectToVisible(line.insetBy(dx: 0, dy: -24), animated: false)
            }
        }
    }
}
