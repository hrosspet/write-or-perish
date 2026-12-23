import SwiftUI

/// The live sound of a call, drawn where the Voice page draws its pulse (the
/// web's `CallLine`): newest at the right, coloured by who is heard. With
/// Reduce Motion: a still bar of the level now, no scrolling.
struct CallLine: View {
    var wave: CallWave?

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    // INTRODUCED HEURISTICS (roughly the web's CallLine constants).
    private static let secondsShown = 6.0
    private static let height: CGFloat = 168
    private static let maxWidth: CGFloat = 440

    var body: some View {
        TimelineView(.animation(minimumInterval: reduceMotion ? 0.5 : 1.0 / 30, paused: wave == nil)) { _ in
            Canvas { context, size in draw(context, size) }
        }
        .frame(maxWidth: Self.maxWidth, minHeight: Self.height, maxHeight: Self.height)
        .mask(LinearGradient(colors: [.clear, .black, .black], startPoint: .leading,
                             endPoint: UnitPoint(x: 0.3, y: 0)))
        .accessibilityHidden(true)
    }

    private func color(_ who: CallWave.Who?) -> Color {
        switch who {
        case .you: return LooreColor.accent
        case .loore: return LooreColor.textPrimary
        case nil: return LooreColor.borderHover
        }
    }

    private func draw(_ context: GraphicsContext, _ size: CGSize) {
        guard let wave else { return }
        let now = wave.look()
        let midY = size.height / 2
        if reduceMotion {
            let point = wave.point(now)
            let height = max(4, CGFloat(abs(point.value)) * 30)
            let rect = CGRect(x: size.width / 2 - 2, y: midY - height / 2, width: 4, height: height)
            context.fill(Path(roundedRect: rect, cornerRadius: 2), with: .color(color(point.who)))
            return
        }
        let pointMs = CallWave.pointMs
        let moments = Int(Self.secondsShown * 1000 / pointMs)
        let pxPerMs = size.width / (Self.secondsShown * 1000)
        let scale = midY * 0.92
        var index = -moments
        while index < 0 {
            let who = wave.point(now + index).who
            var path = Path()
            var first = true
            while index < 0, wave.point(now + index).who == who {
                let value = wave.point(now + index).value
                let x = size.width + CGFloat(index) * pointMs * pxPerMs
                let y = midY - CGFloat(value) * scale
                if first { path.move(to: CGPoint(x: x, y: y)); first = false } else { path.addLine(to: CGPoint(x: x, y: y)) }
                index += 1
            }
            guard !first else { continue }
            context.stroke(path, with: .color(color(who).opacity(who == nil ? 0.5 : 0.9)),
                          style: StrokeStyle(lineWidth: who == nil ? 1.5 : 2.25, lineCap: .round, lineJoin: .round))
        }
        // A small dot at the live edge, breathing gently, never overlapping the mask's fade.
        let live = wave.point(now)
        let dotY = midY - CGFloat(live.value) * scale
        context.fill(Path(ellipseIn: CGRect(x: size.width - 4, y: dotY - 4, width: 8, height: 8)),
                     with: .color(color(live.who)))
    }
}
