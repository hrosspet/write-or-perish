import SwiftUI

/// The Voice screen's pulse come alive (the web's `CallLine`): the same line in the
/// same place, written by the sound of whoever speaks, the person's in the accent
/// colour, Loore's in the text's, flat in silence. It is written at the dot and
/// moves to the left; the drawn pulse goes ahead of it when the call begins. The
/// dot has the colour of whose turn it is, breathes while Loore thinks, and is
/// hollow when it is nobody's. With Reduce Motion nothing moves: the line gets
/// thicker with the voice. The screen says all of this in words.
struct CallLine: View {
    var wave: CallWave?
    var state: CallPicture.State
    /// The height the sound keeps to (less than the pulse's on a small screen).
    var room: CGFloat = 168
    /// It begins as the drawn pulse, which goes ahead of it.
    var hasPulse = true

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var colorScheme
    @State private var pen = CallLinePen()

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 60, paused: wave == nil)) { _ in
            Canvas { context, size in
                guard let wave else { return }
                // On paper a glow is a shadow: less of it.
                pen.draw(context, size, wave: wave, state: state, room: room,
                         glow: colorScheme == .light ? 0.5 : 1, still: reduceMotion, hasPulse: hasPulse)
            }
        }
        .frame(maxWidth: .infinity)
        .frame(height: EcgView.box.height)
        .mask(LinearGradient(stops: [.init(color: .clear, location: 0), .init(color: .black, location: 0.3)],
                             startPoint: .leading, endPoint: .trailing))
        .accessibilityHidden(true)
    }
}

/// Draws the line; what it remembers from one picture to the next is here.
@MainActor
final class CallLinePen {
    // INTRODUCED HEURISTICS, the web's (`CallLine.js`). Sizes are in points.
    private static let speed = 0.14 // a millisecond: the line shows the last 3 s
    private static let delay = 80.0 // the newest points are drawn when they are all there
    private static let fromRight = 14.0 // the dot at the line's right end
    private static let ease = 30.0 // the sound rises to its height within this from the dot
    private static let leftEdge = 0.3 // the share of the width where old sound sinks back
    private static let keeps = 14 // points a voice keeps its colour in the gaps between words
    private static let dot = 4.0
    private static let breath = 1500.0
    private static let stillHeight = 30.0
    private static let glows = [16, 13, 10.5, 8, 6.0]
    private static let faint = 0.035
    private static let line = 2.25
    private static let pulseLine = 3.0

    private var level = 0.0
    private var levelWho: CallWave.Who?
    private var began: Double?

    /// A loud voice nearly fills the height, a quiet one is still seen.
    static func height(_ value: Float) -> Double {
        let size = 1 - exp(-3 * Double(abs(value)))
        return value < 0 ? -size : size
    }

    static func smooth(_ x: Double) -> Double {
        let t = max(0, min(1, x))
        return t * t * (3 - 2 * t)
    }

    static func turn(_ state: CallPicture.State) -> CallWave.Who? {
        switch state {
        case .listening: return .you
        case .thinking, .speaking: return .loore
        default: return nil
        }
    }

    private func color(_ who: CallWave.Who?) -> Color {
        switch who {
        case .you: return LooreColor.accent
        case .loore: return LooreColor.textPrimary
        case nil: return LooreColor.borderHover
        }
    }

    private struct Run {
        var who: CallWave.Who?
        var points: [CGPoint]
    }

    func draw(_ context: GraphicsContext, _ size: CGSize, wave: CallWave, state: CallPicture.State,
              room: Double, glow: Double, still: Bool, hasPulse: Bool = true) {
        let time = wave.now
        let y = size.height * EcgView.restAt
        let most = room * EcgView.restAt * 0.95
        let end = size.width - Self.fromRight
        listen(wave, wave.look())

        if still {
            rest(context, 0, end, y)
            if let levelWho {
                let thick = level * Self.stillHeight
                var shape = Path()
                shape.move(to: CGPoint(x: 0, y: y))
                shape.addQuadCurve(to: CGPoint(x: end, y: y), control: CGPoint(x: end / 2, y: y - thick))
                shape.addQuadCurve(to: CGPoint(x: 0, y: y), control: CGPoint(x: end / 2, y: y + thick))
                context.fill(shape, with: .color(color(levelWho)))
            }
            dot(context, CGPoint(x: end, y: y), state, time, glow, still: true)
            return
        }

        // The drawn pulse, on its way out: from `left` to `right`, as strong as `sign`.
        let start = began ?? (hasPulse ? time : -.infinity)
        began = start
        let gone = (time - start) * Self.speed
        let left = (size.width - EcgView.box.width) / 2 - gone
        let right = left + (EcgView.points.last?.x ?? 0)
        let sign = 1 - Self.smooth(gone / (size.width * 0.55))

        for run in runs(wave, time, width: size.width, end: end, y: y, most: most) {
            guard let first = run.points.first, let last = run.points.last else { continue }
            if let who = run.who {
                line(context, who, run.points, 1, Self.line, glow)
            } else {
                rest(context, first.x, min(last.x, right), y, 1 - sign)
                rest(context, max(first.x, right), last.x, y)
            }
        }
        if sign > 0 {
            line(context, .you, EcgView.points.map { CGPoint(x: left + $0.x, y: $0.y) }, sign, Self.pulseLine, glow)
        }
        dot(context, CGPoint(x: end, y: y), state, time, glow, still: false)
    }

    /// How loud it is now, and who.
    private func listen(_ wave: CallWave, _ now: Int) {
        var loudest: Float = 0
        var who: CallWave.Who?
        for i in 0..<10 {
            let point = wave.point(now - i)
            if point.who != nil, abs(point.value) >= loudest {
                loudest = abs(point.value)
                who = point.who
            }
        }
        level += (Self.height(loudest) - level) * 0.15
        if who != nil { levelWho = who }
        if level < 0.02 { levelWho = nil }
    }

    /// Stretches of one voice, and the rest between them. Between two points the
    /// line moves on evenly.
    private func runs(_ wave: CallWave, _ time: Double, width: Double, end: Double, y: Double, most: Double) -> [Run] {
        let exact = (time - Self.delay) / CallWave.pointMs
        let step = Self.speed * CallWave.pointMs
        let newest = Int(exact.rounded(.down))
        var runs: [Run] = []
        var run = Run(who: nil, points: [CGPoint(x: 0, y: y)])
        var silent = 0
        for i in stride(from: Int((end / step).rounded(.up)) + 2, through: 0, by: -1) {
            let x = end - (exact - Double(newest - i)) * step
            let point = wave.point(newest - i)
            let edge = Self.smooth(x / (width * Self.leftEdge)) * Self.smooth((end - x) / Self.ease)
            silent = point.who == nil ? silent + 1 : 0
            let speaker = point.who ?? (silent <= Self.keeps ? run.who : nil)
            if speaker != run.who {
                let last = run.points.last
                runs.append(run)
                run = Run(who: speaker, points: last.map { [$0] } ?? [])
            }
            run.points.append(CGPoint(x: x, y: y - Self.height(point.value) * edge * most))
        }
        run.points.append(CGPoint(x: end, y: y))
        return runs + [run]
    }

    /// The line, over wider and fainter ones: its glow.
    private func line(_ context: GraphicsContext, _ who: CallWave.Who, _ points: [CGPoint], _ strength: Double,
                      _ wide: Double, _ glow: Double) {
        var path = Path()
        path.addLines(points)
        for (width, alpha) in Self.glows.map({ ($0, Self.faint * glow) }) + [(wide, 1)] {
            context.stroke(path, with: .color(color(who).opacity(strength * alpha)),
                           style: StrokeStyle(lineWidth: width, lineCap: .round, lineJoin: .round))
        }
    }

    private func rest(_ context: GraphicsContext, _ from: Double, _ to: Double, _ y: Double, _ strength: Double = 1) {
        guard to > from, strength > 0 else { return }
        var path = Path()
        path.move(to: CGPoint(x: from, y: y))
        path.addLine(to: CGPoint(x: to, y: y))
        context.stroke(path, with: .color(color(nil).opacity(strength)),
                       style: StrokeStyle(lineWidth: 2, lineCap: .round))
    }

    private func dot(_ context: GraphicsContext, _ at: CGPoint, _ state: CallPicture.State, _ time: Double,
                     _ glow: Double, still: Bool) {
        func circle(_ radius: Double) -> Path {
            Path(ellipseIn: CGRect(x: at.x - radius, y: at.y - radius, width: 2 * radius, height: 2 * radius))
        }
        guard let turn = Self.turn(state) else {
            context.stroke(circle(Self.dot), with: .color(LooreColor.textMuted), lineWidth: 1.5)
            return
        }
        let breath = state == .thinking && !still ? 0.65 + 0.35 * cos(2 * .pi * time / Self.breath) : 1
        for wide in Self.glows {
            context.fill(circle(Self.dot + wide / 2 * (0.7 + level)),
                         with: .color(color(turn).opacity(1.5 * Self.faint * glow * breath)))
        }
        context.fill(circle(Self.dot), with: .color(color(turn).opacity(breath)))
    }
}
