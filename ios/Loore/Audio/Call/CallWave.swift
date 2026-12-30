import Foundation

/// The line on the call's screen is the sound itself: the samples of whoever
/// speaks, as they were spoken, newest at the right (the web's `call/wave.js`).
/// This keeps the last seconds of it, a point for each 20 ms: by turns the
/// highest and the lowest sample of that time, as sound swings. Nothing is drawn
/// here (`CallLine`).
@MainActor
final class CallWave {
    static let pointMs = 20.0
    /// Below this Loore's voice is silent.
    static let silent: Float = 0.002
    static let points = 1024 // 20 s: more than the widest screen shows

    // INTRODUCED HEURISTICS (the web's): the person's part of the line is drawn up
    // to this many times higher, so that both come to about the same height.
    static let highestGain: Float = 4
    nonisolated static let levelPoints: Float = 75
    static let usualLevel: Float = 0.19

    enum Who { case you, loore }

    struct Point: Equatable {
        var who: Who?
        var value: Float
    }

    /// The average height of a voice's points.
    private struct Level {
        private(set) var value: Float?
        private var count: Float = 0
        mutating func add(_ point: Float) {
            count = min(CallWave.levelPoints, count + 1)
            value = (value ?? 0) + (abs(point) - (value ?? 0)) / count
        }
    }

    private let time: CallTime
    private var you = [Float](repeating: 0, count: points)
    private var loore = [Float](repeating: 0, count: points)
    private var speaks = [Bool](repeating: false, count: points) // the person's voice, not their room
    private var youAt = [Int](repeating: -1, count: points) // which moment a point is of
    private var looreAt = [Int](repeating: -1, count: points)
    private var youTime: Double? // the microphone's own time: frames come in bursts
    private var isVoice = false
    private var drawn: Int? // up to where Loore's sound was looked at
    private var yourLevel = Level()
    private var looresLevel = Level()
    /// Loore's voice as it left the phone: its last samples, at 24 kHz.
    var latest: ((Int) -> [Float])?
    /// The same where the usual player says it (`ReplyLine`): the highest or the lowest
    /// sample of the 20 ms until so many ms ago.
    var said: ((_ before: Double, _ highest: Bool) -> Float)?

    init(time: CallTime) { self.time = time }

    var now: Double { time.now }

    /// The highest sample of a stretch, or the lowest, between -1 and 1.
    static func peak<T: BinaryInteger>(of samples: [T], _ from: Int, _ to: Int, highest: Bool) -> Float {
        peak(from: from, to: to, count: samples.count, highest: highest) { Float(samples[$0]) } / 32768
    }

    static func peak(of samples: [Float], _ from: Int, _ to: Int, highest: Bool) -> Float {
        peak(from: from, to: to, count: samples.count, highest: highest) { samples[$0] }
    }

    private static func peak(from: Int, to: Int, count: Int, highest: Bool, _ at: (Int) -> Float) -> Float {
        var peak: Float = 0
        for i in stride(from: max(0, from), to: min(to, count), by: 1) {
            let value = at(i)
            if highest ? value > peak : value < peak { peak = value }
        }
        return peak
    }

    private func moment(_ time: Double) -> Int { Int((time / Self.pointMs).rounded(.down)) }
    private func slot(_ at: Int) -> Int { ((at % Self.points) + Self.points) % Self.points }

    private var gain: Float {
        let yours = yourLevel.value.flatMap { $0 == 0 ? nil : $0 } ?? Self.usualLevel
        return min(Self.highestGain, max(1, (looresLevel.value ?? Self.usualLevel) / yours))
    }

    /// A frame of the microphone, `ms` long.
    func frame(_ samples: [Int16], _ ms: Double) {
        let now = time.now
        let at = youTime.map { abs(now - $0 - ms) > 80 ? now : $0 + ms } ?? now
        youTime = at
        let count = max(1, Int((ms / Self.pointMs).rounded()))
        let each = Double(samples.count) / Double(count)
        for i in 0..<count {
            let when = moment(at) - count + 1 + i
            let slot = slot(when)
            let peak = Self.peak(of: samples, Int(Double(i) * each), Int(Double(i + 1) * each),
                                 highest: when % 2 == 0)
            if isVoice { yourLevel.add(peak) }
            you[slot] = max(-1, min(1, peak * gain))
            speaks[slot] = isVoice
            youAt[slot] = when
        }
    }

    /// The person's voice began or ended `since` ms ago.
    func voice(_ on: Bool, since: Double = 0) {
        isVoice = on
        let now = moment(youTime ?? time.now)
        var at = now
        while Double(at) > Double(now) - since / Self.pointMs {
            if youAt[slot(at)] == at { speaks[slot(at)] = on }
            at -= 1
        }
    }

    /// What Loore's voice did since the last look, from the player.
    @discardableResult
    func look() -> Int {
        let now = moment(time.now)
        if let latest {
            let samples = latest(4096)
            let each = Double(CallVoice.rate) * Self.pointMs / 1000
            let from = max(drawn.map { $0 + 1 } ?? now, now - Int(Double(samples.count) / each) + 1)
            for at in stride(from: from, through: now, by: 1) {
                let end = Double(samples.count) - Double(now - at) * each
                let value = Self.peak(of: samples, Int((end - each).rounded(.down)), Int(end),
                                      highest: at % 2 == 0)
                loore[slot(at)] = value
                looreAt[slot(at)] = at
                if abs(value) > Self.silent { looresLevel.add(value) }
            }
        }
        if let said {
            // After a gap in the drawing as much of it as above.
            for at in stride(from: max(drawn.map { $0 + 1 } ?? now, now - 7), through: now, by: 1) {
                loore[slot(at)] = said(Double(now - at) * Self.pointMs, at % 2 == 0)
                looreAt[slot(at)] = at
            }
        }
        drawn = now
        return now
    }

    /// The point of a moment.
    func point(_ when: Int) -> Point {
        let slot = slot(when)
        if youAt[slot] == when, speaks[slot] { return Point(who: .you, value: you[slot]) }
        if looreAt[slot] == when, abs(loore[slot]) > Self.silent { return Point(who: .loore, value: loore[slot]) }
        return Point(who: nil, value: 0)
    }
}
