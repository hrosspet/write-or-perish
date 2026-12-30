import Foundation
import Observation

/// Loore's spoken reply for the conversation's own line (`CallLine`; Peter, 30 December
/// 2026: the pulse "feels inconsistent when the animation is real for live voice call").
/// The app's usual player says it, and its sound is not led through here: each piece of the
/// speech is read a second time, and the line takes from it what the player says at this
/// moment. The rules are the web's.
@MainActor
@Observable
final class ReplyLine {
    /// Where the player is in which file, and how fast it goes on there.
    struct Place: Equatable {
        var url: URL
        var seconds: Double
        var rate: Double = 1
    }

    /// What the player holds and does, as far as the page needs it.
    struct Moment: Equatable {
        /// The pieces of the reply; more may come.
        var urls: [URL]
        var current: Int
        /// It sounds, or has.
        var hasBegun: Bool
        /// Its last word was said.
        var isOver: Bool
    }

    // INTRODUCED HEURISTICS (the web's). After the last word the line stays until what was
    // said has left the page.
    static let rests = 3000.0
    /// So long after the first sound the line rests though nothing could be read yet.
    static let firstWait = 700.0
    /// The player says that it plays, and its time stands still for this long: it loads.
    static let stuck = 200.0

    /// The line stands there; else the pulse and the bars.
    private(set) var isShown = true
    let wave: CallWave

    @ObservationIgnored private let time: CallTime
    /// What is heard now; nil: nothing.
    @ObservationIgnored private let place: () -> Place?
    /// A piece's points, nil when they can't be had.
    @ObservationIgnored private let read: (URL) async -> SpeechPoints?
    @ObservationIgnored private var pieces: [URL: SpeechPoints] = [:]
    @ObservationIgnored private var failed: Set<URL> = []
    @ObservationIgnored private var isReading = false
    @ObservationIgnored private var moment: Moment?
    @ObservationIgnored private var hasBegun = false
    @ObservationIgnored private var hasWaited = false
    @ObservationIgnored private var hasRested = false
    @ObservationIgnored private var resting: CallTimer?
    @ObservationIgnored private var last: (place: Place, at: Double)?

    init(time: CallTime? = nil, place: @escaping () -> Place?, read: @escaping (URL) async -> SpeechPoints?) {
        let time = time ?? RealCallTime()
        self.time = time
        self.place = place
        self.read = read
        wave = CallWave(time: time)
        wave.said = { [weak self] in self?.said(before: $0, highest: $1) ?? 0 }
    }

    func follow(_ moment: Moment) {
        self.moment = moment
        if moment.hasBegun, !hasBegun {
            hasBegun = true
            time.after(Self.firstWait) { [weak self] in
                self?.hasWaited = true
                self?.decide()
            }
        }
        if !moment.isOver {
            resting?.cancel()
            resting = nil
            hasRested = false
        } else if resting == nil {
            resting = time.after(Self.rests) { [weak self] in
                self?.hasRested = true
                self?.decide()
            }
        }
        readNext()
        decide()
    }

    /// A reply can be many minutes long: the piece that is said is read, then the one after
    /// it, and only their points are kept.
    private func readNext() {
        guard !isReading, let moment else { return }
        let needed = moment.urls.dropFirst(moment.current).prefix(2)
        guard let url = needed.first(where: { pieces[$0] == nil && !failed.contains($0) }) else { return }
        isReading = true
        Task { [weak self, read] in
            let points = await read(url)
            guard let self else { return }
            if let points { pieces[url] = points } else { failed.insert(url) }
            isReading = false
            decide()
            readNext()
        }
    }

    /// The line rests until its points are there. The pulse and the bars stand there while a
    /// piece is said that can't be read: a line that doesn't move while Loore speaks would be
    /// wrong. So they do when the first piece is still being read after a moment.
    private func decide() {
        guard let moment else { return }
        let cantBeRead = moment.urls.indices.contains(moment.current) && failed.contains(moment.urls[moment.current])
        let isLate = hasWaited && !moment.urls.contains { pieces[$0] != nil }
        let shows = !hasRested && !cantBeRead && !isLate
        if isShown != shows { isShown = shows }
    }

    /// The highest (or lowest) sample of the 20 ms that were heard until so many ms ago.
    private func said(before ms: Double, highest: Bool) -> Float {
        guard let place = place(), let piece = pieces[place.url] else { return 0 }
        if last?.place != place { last = (place, time.now) }
        if let last, time.now - last.at >= Self.stuck { return 0 }
        let end = (place.seconds * 1000 - ms * place.rate) / CallWave.pointMs
        // Said faster, a moment holds more of the file: the highest of it counts.
        let from = Int((end - place.rate + 0.5).rounded(.down))
        let to = max(from + 1, Int((end + 0.5).rounded(.down)))
        return piece.peak(from..<to, highest: highest)
    }
}

/// A piece of speech as the line draws it: the highest and the lowest sample of each 20 ms.
struct SpeechPoints: Equatable, Sendable {
    private static let each = CallVoice.frame // 20 ms
    private var highest: [Float] = []
    private var lowest: [Float] = []
    /// Samples of the last point so far.
    private var filled = SpeechPoints.each

    /// nil: this is no sound. Read bit by bit: the samples of a long piece would fill the memory.
    init?(_ file: Data) {
        guard CallSoundFile.read(file, { add($0) }), !highest.isEmpty else { return nil }
    }

    init(samples: [Float]) { add(samples[...]) }

    private mutating func add(_ samples: ArraySlice<Float>) {
        for sample in samples {
            if filled == Self.each {
                highest.append(0)
                lowest.append(0)
                filled = 0
            }
            filled += 1
            if sample > highest[highest.count - 1] { highest[highest.count - 1] = sample }
            if sample < lowest[lowest.count - 1] { lowest[lowest.count - 1] = sample }
        }
    }

    func peak(_ points: Range<Int>, highest isHighest: Bool) -> Float {
        let range = points.clamped(to: highest.indices)
        return isHighest ? highest[range].max() ?? 0 : lowest[range].min() ?? 0
    }
}
