import Accelerate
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
    static let overLooreStep = 5.0 // so much louder it is known to be, each time it was taken for theirs
    // INTRODUCED HEURISTICS (measured on an iPhone 11, 29 December 2026): iOS turns the
    // microphone far below the quiet room while
    // Loore speaks (from -75 to -96 dB), and what leaks of its voice comes in bursts
    // between (up to -40 over a second; the person's voice -22 to -33).
    /// The loudest part of what leaks from the phone's own loudspeaker, until it is known.
    static let leakAtFirst = -35.0
    /// More is not believed: a person must still be able to be louder.
    static let leakMost = -30.0
    static let overLeak = 7.0 // a voice that is sure is this far above the leak,
    static let overLeakFrames = 3 // for this many of the frames with its tone
    static let stillOverLeak = 3.0 // and lasts while it is this far above it
    static let learnLeak = 5.0 // dB per second of Loore's voice, up
    static let forgetLeak = 0.3 // and down
    /// After Loore's voice the microphone needs so long to be itself again.
    static let recoverMs = 500.0
    /// A level that stays the same is a machine, not a voice.
    static let steadyMs = 1200.0
    static let steady = 4.0
    static let windowMs = 3000.0
    static let learnUp = 12.0 // per second
    /// A voice has a tone, a key, a knock or a step has none: of the last
    /// toneWithin frames this many must have had one before a voice begins. Three
    /// are enough for the short vowel of "Stop.".
    static let tone = 0.7
    static let toneFrames = 3
    static let toneWithin = 12
    /// What rings after a knock fades away, a voice's tone is its loudest part: a
    /// tone counts while it is at most this far below the loudest of them.
    static let toneBelow = 15.0
    /// Over Loore's voice any tone and any whisper is sent, because a word that is
    /// missed there can't stop it. Only a voice that is sure, with this many tones
    /// that count, makes it quieter, or wait.
    static let sureFrames = 5
    /// Without a tone for this long it has ended, however loud it is.
    static let tonelessMs = 600.0
    /// Somebody who whispers has no tone either: loud for this many of the last
    /// whisperWithin frames, they count all the same (over Loore's voice as one that
    /// is not sure).
    static let whisperFrames = 42
    static let whisperWithin = 60
    /// A whisper that is known is sent from its first sound, a few words that were too
    /// short to be known included, but at most from so long ago.
    static let whisperKeptMs = 4000.0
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
/// period later, for the periods of voices. Speech has 0.9 and more in its vowels;
/// keys, knocks, breath and water stay below 0.6 but for moments. A rumble is like
/// itself a moment later, too: only what became unlike itself in between has a
/// period. Voices from 75 to 400 Hz are looked for in the last 40 ms, so that a
/// short vowel is enough, deeper ones down to 45 Hz in 60 ms.
struct CallToneMeter {
    private struct Range { let within: Int, from: Int, to: Int }

    private static let step = 3 // compared at 8 kHz
    private static let ranges = [
        Range(within: 2 * CallVoice.frame / step, from: 20, to: 107),
        Range(within: 3 * CallVoice.frame / step, from: 107, to: 178),
    ]
    private static let unlike = 0.3

    private var kept = [Double](repeating: 0, count: 3 * CallVoice.frame / step)

    mutating func tone(_ samples: [Int16]) -> Double {
        let added = samples.count / Self.step
        kept.removeFirst(added)
        for i in 0..<added {
            let at = i * Self.step
            // Kept as the web keeps it, in 32 bits.
            kept.append(Double(Float((Double(samples[at]) + Double(samples[at + 1]) + Double(samples[at + 2])) / 3)))
        }
        return kept.withUnsafeBufferPointer { kept in
            Self.ranges.map { Self.tone(in: UnsafeBufferPointer(rebasing: kept.suffix($0.within)), $0) }.max() ?? 0
        }
    }

    private static func tone(in sound: UnsafeBufferPointer<Double>, _ range: Range) -> Double {
        let even = vDSP.add(-vDSP.mean(sound), sound)
        let n = sound.count - range.to
        let own = vDSP.sumOfSquares(even[0..<n])
        var best = 0.0
        var isUnlike = false
        for later in 2..<range.to {
            let moved = even[later..<later + n]
            let like = vDSP.dot(even[0..<n], moved) / (own * vDSP.sumOfSquares(moved) + 1).squareRoot()
            isUnlike = isUnlike || like < unlike
            if isUnlike, later >= range.from { best = max(best, like) }
        }
        return best
    }
}

final class CallVoiceDetector {
    struct Change: Equatable {
        var voice: Bool
        /// How long ago it began or ended, in ms.
        var since: Double
        /// When it began: how long ago the sound did that it began with, for what is
        /// sent (an "s", or the keys before it).
        var from = 0.0
        /// That it is a voice. One that becomes sure later is said once more.
        var sure = false
    }

    private(set) var room: Double?
    /// The loudest part of Loore's own voice in the microphone, slowly forgotten.
    private(set) var leak = CallVoiceDetector.noLeak
    private static let noLeak = -100.0
    /// The loudest of the last voice that was sure over Loore's.
    private(set) var loudest = -100.0
    private var silent: [Double] = [] // as `recent`, but nothing of Loore's time
    private var sinceLoore = Int.max
    private var strong: [Bool] = [] // for each of `tones`: above the leak
    private(set) var voice = false
    private var recent: [Double] = [] // the levels of the last windowMs, smoothed
    private var raw: [Double] = []
    private var above: [Bool] = []
    private var quiet = 0
    private var louds: [Bool] = [] // whether each frame since the last voice was loud
    private enum Tone { case none, faded, clear } // faded: what may ring after a knock
    private var levels: [Double] = [] // the level of each of the last toneWithin frames
    private var tones: [Tone] = []
    private var toneless = 0 // frames since the last tone
    private var whispers = false
    private var isSure = false
    private var isLoore = false

    /// What a voice has to stand out from now. While Loore speaks the learned room can't
    /// come down, though a fan may have stopped or the microphone may be turned down: the
    /// quietest of the last seconds counts then, or words would not be sent before Loore has
    /// finished. (That a leak stands out from it, too, is what the leak is learned for.)
    private var floor: Double? {
        guard let room else { return nil }
        if sinceLoore > CallVoice.frames(CallVoice.recoverMs) { return room }
        return min(room, (recent.min() ?? room) + CallVoice.lowest)
    }

    /// What makes Loore quieter has to be this loud.
    var needed: Double? {
        guard isLoore, let floor else { return nil }
        return max(floor + CallVoice.aboveRoom + CallVoice.overLoore, leak + CallVoice.overLeak)
    }

    /// Where Loore's voice comes from: the phone's own loudspeaker leaks from the first
    /// sentence on; what leaks from another place is learned.
    func leaks(fromTheLoudspeaker isLoud: Bool) {
        leak = isLoud ? CallVoice.leakAtFirst : Self.noLeak
        loudest = -100 // it belongs to the other place
    }

    private func learnLeak(_ level: Double) {
        guard let needed else { return }
        // Louder than that is somebody else, or `lessSensitive` says that it was nobody.
        if level > leak {
            // Slowly: a person's syllables pass here, too, on their way up.
            let step = CallVoice.learnLeak * CallVoice.frameMs / 1000
            if level < needed { leak = min(CallVoice.leakMost, leak + min(level - leak, step)) }
        } else {
            leak = max(Self.noLeak, leak - CallVoice.forgetLeak * CallVoice.frameMs / 1000)
        }
    }

    private func learn(_ level: Double) {
        guard let room else {
            room = min(-45, max(-75, level))
            silent = [level]
            return
        }
        // The room is not to be heard while Loore speaks.
        sinceLoore = isLoore ? 0 : min(sinceLoore, Int.max - 1) + 1
        guard sinceLoore > CallVoice.frames(CallVoice.recoverMs) else { return }
        silent = Array((silent + [level]).suffix(CallVoice.frames(CallVoice.windowMs)))
        let goal = (silent.min() ?? level) + CallVoice.lowest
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

    private func takeTone(_ level: Double, _ isTone: Bool, isStrong: Bool) {
        strong = Array((strong + [isStrong]).suffix(CallVoice.toneWithin))
        levels = Array((levels + [level]).suffix(CallVoice.toneWithin))
        let isClear = level >= (levels.max() ?? level) - CallVoice.toneBelow
        tones = Array((tones + [isTone ? (isClear ? .clear : .faded) : .none]).suffix(CallVoice.toneWithin))
    }
    private var clearTones: Int { tones.filter { $0 == .clear }.count }
    private var strongTones: Int { zip(tones, strong).filter { $0 == .clear && $1 }.count }
    private var anyTones: Int { tones.filter { $0 != .none }.count }
    private var framesSinceTone: Int { tones.count - (tones.firstIndex { $0 != .none } ?? -1) }

    private func end() {
        voice = false
        above = []
        levels = []
        tones = []
        strong = []
    }

    /// Since the first loud frame before which nothing was for 0.1 s; a whisper has
    /// longer gaps.
    private func framesSinceFirstLoud(isWhisper: Bool) -> Int {
        var from = 0
        var gap = 0
        while from + gap < louds.count, gap < 5 || isWhisper {
            if louds[louds.count - 1 - from - gap] {
                from += gap + 1
                gap = 0
            } else {
                gap += 1
            }
        }
        return from
    }

    /// One frame's level and tone. Answers nil, or that the voice began, became sure,
    /// or ended.
    func push(_ level: Double, _ tone: Double = 1) -> Change? {
        raw = Array((raw + [level]).suffix(3))
        let smooth = raw.reduce(0, +) / Double(raw.count)
        recent.append(smooth)
        if recent.count > CallVoice.frames(CallVoice.windowMs) { recent.removeFirst() }
        learn(smooth)
        let floor = floor ?? smooth
        let needed = needed
        // What is sent for its words stays as easy as it is: only a voice that is sure has
        // to be louder than the leak.
        let more = isLoore ? CallVoice.overLoore : 0
        takeTone(level, tone >= CallVoice.tone && smooth > floor + CallVoice.stillAbove + more,
                 isStrong: smooth >= needed ?? -.infinity)
        let hasSureTones = clearTones >= CallVoice.sureFrames && strongTones >= CallVoice.overLeakFrames
        learnLeak(smooth)
        if voice, isSure, isLoore { loudest = max(loudest, smooth) }

        if !voice {
            let least = recent.suffix(CallVoice.frames(CallVoice.riseMs)).min() ?? smooth
            let risen = smooth - least >= CallVoice.rise
            func isOver(_ x: Double) -> Bool { x > floor + CallVoice.aboveRoom + more && x > CallVoice.faintest }
            let loud = isOver(smooth)
            above = Array((above + [loud && (risen || above.contains(true))]).suffix(5))
            let isLoud = above.filter { $0 }.count >= CallVoice.beginFrames
            louds.append(isOver(level)) // not smoothed: that would make a key longer
            if louds.count > CallVoice.frames(CallVoice.whisperKeptMs) { louds.removeFirst() }
            let hasTone = (isLoore ? anyTones : clearTones) >= CallVoice.toneFrames
            let lately = Array(louds.suffix(CallVoice.whisperWithin))
            let isWhisper = !hasTone && lately.filter { $0 }.count >= CallVoice.whisperFrames
            guard isLoud, hasTone || isWhisper else { return nil }
            voice = true
            whispers = isWhisper
            isSure = !isLoore || hasSureTones
            if isSure, isLoore { loudest = smooth }
            quiet = 0
            toneless = 0
            func long(_ count: Int) -> Double { Double(max(CallVoice.beginFrames + 1, count)) * CallVoice.frameMs }
            let from = framesSinceFirstLoud(isWhisper: isWhisper)
            louds = []
            let since = isWhisper ? lately.count - (lately.firstIndex(of: true) ?? -1) : framesSinceTone
            return Change(voice: true, since: long(since), from: long(from), sure: isSure)
        }
        if !isSure, hasSureTones {
            isSure = true
            if isLoore { loudest = smooth }
            return Change(voice: true, since: Double(framesSinceTone) * CallVoice.frameMs, sure: true)
        }
        if isSteady {
            self.room = smooth
            end()
            return Change(voice: false, since: CallVoice.steadyMs)
        }
        // One that was sure ends with what was above the leak, or the leak would keep it on.
        let least = isSure && isLoore ? leak + CallVoice.stillOverLeak : -.infinity
        quiet = smooth < max(floor + CallVoice.stillAbove + more, least) ? quiet + 1 : 0
        toneless = tone >= CallVoice.tone || whispers ? 0 : toneless + 1
        let isOver = quiet >= CallVoice.frames(CallVoice.endMs)
        guard isOver || toneless >= CallVoice.frames(CallVoice.tonelessMs) else { return nil }
        end()
        return Change(voice: false, since: isOver ? CallVoice.endMs : CallVoice.tonelessMs)
    }

    /// Loore's voice is heard in the room now.
    func loore(_ on: Bool) { isLoore = on }
    /// What was taken for somebody was Loore's own voice.
    func lessSensitive() {
        if loudest > leak { leak = min(CallVoice.leakMost, loudest, leak + CallVoice.overLooreStep) }
        loudest = -100
    }
    /// The leak is forgotten by itself.
    func asSensitive() {}

    /// Muted: what comes after has nothing to do with what was before. The room
    /// stays as it was learned, and it counts as quiet until now.
    func reset() {
        end()
        raw = []
        quiet = 0
        louds = []
        recent = room.map { [$0 - CallVoice.lowest] } ?? []
        silent = recent
    }

    var sure: Bool { voice && isSure }

    /// For how long (ms) it has been quiet though the voice has not ended yet.
    var dip: Double { voice ? Double(quiet) * CallVoice.frameMs : 0 }
}

/// Which frames are sent: from 0.4 s before the voice began until 0.5 s after it,
/// or until the segment is closed. No silence is sent, and no frame twice. A voice
/// is known only a while after it began (the detector's `from`; a whisper more than
/// a second), so that much more is kept.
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
        longest = CallVoice.frames(before + CallVoice.whisperKeptMs)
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
