import SwiftUI

/// Holds the Voice screen's content in the middle of the page. Where it has the live
/// conversation's line, or the pulse in its place (`.liveLine`), the middle of that stands
/// where the conversation had it (`LiveScreen`): nothing jumps after Stop, what Loore says
/// grows upwards from it, and the player follows below. Longer content moves it up, so that
/// Record stays in view, and scrolls once it is longer than the page.
struct LinePlace: Layout {
    /// The page's height.
    let height: CGFloat

    /// `LiveScreen`: the sound stands in the middle between its margins, 44 above and 8 below.
    static let belowMiddle: CGFloat = 18
    /// So much of the content's margin below may lie outside the page.
    static let margin: CGFloat = 28

    /// Where the content begins; `line`: the middle of the line in it.
    static func top(page: CGFloat, content: CGFloat, line: CGFloat?) -> CGFloat {
        guard let line else { return max(0, (page - content) / 2) }
        return max(0, min(page / 2 + belowMiddle - line, page - content + margin))
    }

    private func place(_ content: LayoutSubview, _ width: CGFloat?) -> (top: CGFloat, size: CGSize) {
        let size = content.dimensions(in: .init(width: width, height: nil))
        let line = size[explicit: .liveLine]
        let top = Self.top(page: height, content: size.height, line: line)
        let end = top + size.height - (line == nil ? 0 : Self.margin)
        return (top, CGSize(width: width ?? size.width, height: max(height, end)))
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        subviews.first.map { place($0, proposal.width).size } ?? CGSize(width: proposal.width ?? 0, height: height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        guard let content = subviews.first else { return }
        content.place(at: CGPoint(x: bounds.minX, y: bounds.minY + place(content, bounds.width).top),
                      proposal: .init(width: bounds.width, height: nil))
    }
}

/// As high as its content, but no higher than this: then the content gets this much.
struct UpTo: Layout {
    let height: CGFloat

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let whole = subviews.first?.sizeThatFits(.init(width: proposal.width, height: nil)) ?? .zero
        return CGSize(width: whole.width, height: min(whole.height, height))
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        subviews.first?.place(at: bounds.origin, proposal: .init(bounds.size))
    }
}

/// Loore's closing words above the line: they stand at its upper edge and grow upwards. They
/// come before the line's place, so longer ones push it down as far as Record stays in view,
/// and scroll in their room only then. With the accessibility text sizes they stand there
/// whole, and the page scrolls.
struct WordsRoom<Words: View>: View {
    let above: ClosingWords.Below
    /// The page's height, and that of the line under the words that Loore notes this down.
    let page: CGFloat
    let note: CGFloat
    @ViewBuilder var words: () -> Words
    @Environment(\.dynamicTypeSize) private var textSize

    /// What Record and all between leave of the page, margins included.
    static func height(page: CGFloat, above: ClosingWords.Below) -> CGFloat {
        let below: CGFloat = above == .record ? 344 : page < 600 ? 373 : 433
        // INTRODUCED HEURISTIC: three lines at least; then the page scrolls.
        return max(82, page - below)
    }

    var body: some View {
        if textSize.isAccessibilitySize {
            words()
        } else {
            UpTo(height: Self.height(page: page, above: above) - note) {
                ViewThatFits(in: .vertical) {
                    words()
                    ScrollView { words().padding(.bottom, 14) }
                        // They end in a haze where more follows, as during the conversation.
                        .mask(VStack(spacing: 0) {
                            Color.black
                            LinearGradient(colors: [.black, .clear], startPoint: .top, endPoint: .bottom).frame(height: 14)
                        })
                }
            }
        }
    }
}

extension VerticalAlignment {
    private enum LiveLine: AlignmentID {
        static func defaultValue(in context: ViewDimensions) -> CGFloat { context[VerticalAlignment.center] }
    }

    static let liveLine = VerticalAlignment(LiveLine.self)
}

extension View {
    /// The live conversation's line stands so far below this view's top, or doesn't.
    @ViewBuilder func liveLine(at middle: CGFloat?) -> some View {
        if let middle { alignmentGuide(.liveLine) { _ in middle } } else { self }
    }
}

extension EnvironmentValues {
    private struct VoicePageHeight: EnvironmentKey { static let defaultValue: CGFloat? = nil }

    /// How high the Voice screen's page is.
    var voicePageHeight: CGFloat? {
        get { self[VoicePageHeight.self] }
        set { self[VoicePageHeight.self] = newValue }
    }
}
