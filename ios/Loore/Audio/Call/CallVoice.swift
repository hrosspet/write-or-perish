import Foundation

/// Whether the person is speaking, from the microphone's sound alone: the
/// web's `call/voice.js`. The level of each 20 ms frame (in the band of a
/// voice) is compared with the room's own level, which is learned all the time.
enum CallVoice {
    static let rate = 24000
    static let frameMs = 20.0
    static let frame = rate * 20 / 1000

    // INTRODUCED HEURISTICS (the web's; levels in dB).
    static let aboveRoom = 9.0 // a voice begins this far above the room
    static let stillAbove = 5.0 // and lasts while it is this far above it
    static let rise = 6.0 // it rises this much within riseMs; a car coming near doesn't
    static let riseMs = 300.0
    static let faintest = -62.0 // below this nothing counts
    static let beginFrames = 4 // of the last five
    static let endMs = 200.0 // quiet this long: it has ended
    /// Loore's own voice reaches the microphone in spite of the echo
    /// cancellation: while it speaks the person has to be louder.
    static let overLoore = 6.0
    static let overLooreStep = 5.0 // more, each time its voice was taken for theirs
    static let overLooreMost = 21.0
    /// A level that stays the same is a machine, not a voice.
    static let steadyMs = 1200.0
    static let steady = 4.0
    static let windowMs = 3000.0
    static let learnUp = 12.0 // per second
    /// A voice has a tone, a key, a knock or a step has none: of the last
    /// toneWithin frames this many must have had one before a voice begins.
    static let tone = 0.7
    static let toneFrames = 5
    static let toneWithin = 12
    /// Without a tone for this long it has ended, however loud it is.
    static let tonelessMs = 600.0
    /// Somebody who whispers has no tone either: loud for this many of the last
    /// whisperWithin frames, they count all the same, but not over Loore's voice.
    static let whisperFrames = 54
    static let whisperWithin = 60
    /// The lowest of a noise lies a little below its middle.
    static let lowest = 2.0

    static func frames(_ ms: Double) -> Int { Int((ms / frameMs).rounded()) }
}

/// The level of a frame of 16-bit samples between 200 and 3800 Hz, in dB of
/// full scale (0 = as loud as it gets, silence about -90).
struct CallLevelMeter {
    /// A second-order filter (RBJ's formulas), Q 0.707.
    private struct Filter {
        let edge: Double, middle: Double, twoCos: Double, back: Double, a0: Double
        var x1 = 0.0, x2 = 0.0, y1 = 0.0, y2 = 0.0

        init(above: Bool, frequency: Double) {
            let w = 2 * Double.pi * frequency / Double(CallVoice.rate)
            let alpha = sin(w) / (2 * 0.5.squareRoot())
            let c = cos(w)
            a0 = 1 + alpha
            edge = above ? (1 + c) / 2 : (1 - c) / 2
            middle = above ? -(1 + c) : 1 - c
            twoCos = 2 * c
            back = 1 - alpha
        }

        mutating func next(_ x: Double) -> Double {
            let y = (edge * x + middle * x1 + edge * x2 + twoCos * y1 - back * y2) / a0
            x2 = x1; x1 = x; y2 = y1; y1 = y
            return y
        }
    }

    private var above = Filter(above: true, frequency: 200)
    private var below = Filter(above: false, frequency: 3800)

    mutating func level(_ samples: [Int16]) -> Double {
        var sum = 0.0
        for sample in samples {
            let y = below.next(above.next(Double(sample) / 32768))
            sum += y * y
        }
        return 10 * log10(sum / Double(max(1, samples.count)) + 1e-9)
    }
}

/// How much of a tone the sound has, from 0 to 1: how like itself it is one
/// period later, for the periods of voices (75 to 400 Hz), over the last 40 ms.
/// Speech has 0.9 and more in its vowels; keys, knocks, breath and water stay
/// below 0.6 but for moments. A rumble is like itself a moment later, too: only
/// what became unlike itself in between has a period.
struct CallToneMeter {
    private static let step = 3 // compared at 8 kHz
    private static let longest = 107
    private static let shortest = 20
    private static let unlike = 0.3
    private static let span = 2 * CallVoice.frame / step

    private var kept = [Double](repeating: 0, count: span)

    mutating func tone(_ samples: [Int16]) -> Double {
        let added = samples.count / Self.step
        kept.removeFirst(added)
        for i in 0..<added {
            let at = i * Self.step
            // Kept as the web keeps it, in 32 bits.
            kept.append(Double(Float((Double(samples[at]) + Double(samples[at + 1]) + Double(samples[at + 2])) / 3)))
        }
        let middle = kept.reduce(0, +) / Double(Self.span)
        let n = Self.span - Self.longest
        return kept.withUnsafeBufferPointer { kept in
            var own = 0.0
            for i in 0..<n { own += (kept[i] - middle) * (kept[i] - middle) }
            var best = 0.0
            var isUnlike = false
            for later in 2..<Self.longest {
                var both = 0.0
                var other = 0.0
                for i in 0..<n {
                    let b = kept[i + later] - middle
                    both += (kept[i] - middle) * b
                    other += b * b
                }
                let like = both / (own * other + 1).squareRoot()
                isUnlike = isUnlike || like < Self.unlike
                if isUnlike, later >= Self.shortest { best = max(best, like) }
            }
            return best
        }
    }
}

final class CallVoiceDetector {
    struct Change: Equatable {
        var voice: Bool
        /// How long ago it began or ended, in ms.
        var since: Double
    }

    private(set) var room: Double?
    private(set) var voice = false
    private var recent: [Double] = [] // the levels of the last windowMs, smoothed
    private var raw: [Double] = []
    private var above: [Bool] = []
    private var quiet = 0
    private var louds: [Bool] = [] // whether each of the last whisperWithin frames was loud
    private var tones: [Bool] = [] // and had a tone
    private var toneless = 0 // frames since the last tone
    private var whispers = false
    private var isLoore = false
    private var extra = 0.0

    private func learn(_ level: Double) {
        guard let room else {
            room = min(-45, max(-75, level))
            return
        }
        let goal = (recent.min() ?? level) + CallVoice.lowest
        if goal < room {
            self.room = room + (goal - room) * 0.2
        } else {
            self.room = room + min(goal - room, CallVoice.learnUp * CallVoice.frameMs / 1000)
        }
    }

    /// The same level for more than a second, well above the room.
    private var isSteady: Bool {
        let count = CallVoice.frames(CallVoice.steadyMs)
        let levels = recent.suffix(count)
        guard levels.count == count, let most = levels.max(), let least = levels.min() else { return false }
        return most - least < CallVoice.steady
    }

    /// Since the first loud frame before which nothing was for 0.1 s.
    private var framesSinceFirstLoud: Int {
        var since = 0
        var gap = 0
        while since + gap < louds.count, gap < 5 {
            if louds[louds.count - 1 - since - gap] {
                since += gap + 1
                gap = 0
            } else {
                gap += 1
            }
        }
        return since
    }

    /// One frame's level and tone. Answers nil, or that the voice began or ended.
    func push(_ level: Double, _ tone: Double = 1) -> Change? {
        raw = Array((raw + [level]).suffix(3))
        let smooth = raw.reduce(0, +) / Double(raw.count)
        recent.append(smooth)
        if recent.count > CallVoice.frames(CallVoice.windowMs) { recent.removeFirst() }
        learn(smooth)
        let room = room ?? smooth
        let more = isLoore ? CallVoice.overLoore + extra : 0

        if !voice {
            let least = recent.suffix(CallVoice.frames(CallVoice.riseMs)).min() ?? smooth
            let risen = smooth - least >= CallVoice.rise
            let loud = smooth > room + CallVoice.aboveRoom + more && smooth > CallVoice.faintest
            above = Array((above + [loud && (risen || above.contains(true))]).suffix(5))
            let isLoud = above.filter { $0 }.count >= CallVoice.beginFrames
            louds = Array((louds + [loud]).suffix(CallVoice.whisperWithin))
            let isTone = tone >= CallVoice.tone && smooth > room + CallVoice.stillAbove + more
            tones = Array((tones + [isTone]).suffix(CallVoice.toneWithin))
            whispers = !isLoore && louds.filter { $0 }.count >= CallVoice.whisperFrames
            let hasTone = tones.filter { $0 }.count >= CallVoice.toneFrames
            guard isLoud, hasTone || whispers else { return nil }
            voice = true
            quiet = 0
            toneless = 0
            let since = max(CallVoice.beginFrames + 1, framesSinceFirstLoud)
            louds = []
            tones = []
            return Change(voice: true, since: Double(since) * CallVoice.frameMs)
        }
        if isSteady {
            self.room = smooth
            voice = false
            above = []
            return Change(voice: false, since: CallVoice.steadyMs)
        }
        quiet = smooth < room + CallVoice.stillAbove + more ? quiet + 1 : 0
        toneless = tone >= CallVoice.tone || whispers ? 0 : toneless + 1
        let isOver = quiet >= CallVoice.frames(CallVoice.endMs)
        guard isOver || toneless >= CallVoice.frames(CallVoice.tonelessMs) else { return nil }
        voice = false
        above = []
        return Change(voice: false, since: isOver ? CallVoice.endMs : CallVoice.tonelessMs)
    }

    /// Loore's voice is heard in the room now.
    func loore(_ on: Bool) { isLoore = on }
    func lessSensitive() { extra = min(CallVoice.overLooreMost, extra + CallVoice.overLooreStep) }
    func asSensitive() { extra = 0 }

    /// Muted: what comes after has nothing to do with what was before. The room
    /// stays as it was learned, and it counts as quiet until now.
    func reset() {
        voice = false
        above = []
        raw = []
        quiet = 0
        louds = []
        tones = []
        recent = room.map { [$0 - CallVoice.lowest] } ?? []
    }

    /// For how long (ms) it has been quiet though the voice has not ended yet.
    var dip: Double { voice ? Double(quiet) * CallVoice.frameMs : 0 }
}

/// Which frames are sent: from 0.4 s before the voice began until 0.5 s after it,
/// or until the segment is closed. No silence is sent, and no frame twice. A voice
/// is known only a while after it began (a whisper more than a second), so that
/// much more is kept.
struct CallGate<Frame> {
    let before: Double
    /// Counts from the detector's "ended", 200 ms after the voice.
    let after: Double
    private var kept: [Frame] = []
    private var left = 0
    private let longest: Int

    init(before: Double = 400, after: Double = 300) {
        self.before = before
        self.after = after
        longest = CallVoice.frames(before) + CallVoice.whisperWithin
    }

    /// `since`: how long ago the voice began, with the frame that made it known.
    mutating func push(_ frame: Frame, _ voice: Bool, since: Double = 0) -> [Frame] {
        if voice {
            let all = Array(kept.suffix(CallVoice.frames(before) + CallVoice.frames(since))) + [frame]
            kept = []
            left = CallVoice.frames(after)
            return all
        }
        if left > 0 {
            left -= 1
            return [frame]
        }
        kept.append(frame)
        if kept.count > longest { kept.removeFirst() }
        return []
    }

    mutating func close() { left = 0 }
    mutating func reset() { left = 0; kept = [] }
}
