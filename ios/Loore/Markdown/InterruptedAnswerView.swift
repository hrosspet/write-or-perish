import SwiftUI

/// An answer that was spoken over (web `InterruptedAnswer`): what was said stands as
/// any answer does. Below it a line that says where the person spoke, then the rest,
/// dimmer and a little indented, whole. VoiceOver meets it as a part with that line's
/// name.
struct InterruptedAnswerView<Part: View>: View {
    let parts: InterruptedAnswer
    var style: MarkdownStyle = .focal
    @ViewBuilder var text: (_ markdown: String, _ style: MarkdownStyle) -> Part

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if !parts.said.isEmpty { text(parts.said, style) }
            VStack(alignment: .leading, spacing: 0) {
                Text(parts.line)
                    .font(LooreFont.sansOblique(style.fontSize * 0.88, .regular))
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, style.fontSize * 0.6)
                    .accessibilityAddTraits(.isHeader)
                text(parts.rest, style.with { $0.color = LooreColor.textNeverSaid })
            }
            .foregroundStyle(LooreColor.textNeverSaid)
            .padding(.leading, style.fontSize * 1.25)
            .padding(.top, parts.said.isEmpty ? 0 : style.fontSize * 1.1)
            .accessibilityElement(children: .contain)
            .accessibilityLabel(parts.name)
            .accessibilityIdentifier("answer.neverSaid")
        }
    }
}
