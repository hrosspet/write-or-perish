import Foundation
import Observation

/// Loore's spoken reply for the conversation's own line (`CallLine`), so that Loore's voice
/// looks the same everywhere (Peter, 30 December 2026). The app's usual player says it, and
/// its sound is not led through here: a piece of the speech is read a second time once the
/// player has all of it, and the line takes from it what the player says at this moment.
/// The rules are the web's.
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
        /// The current piece may be read: the player has all of it and needs nothing more now,
        /// and somebody looks.
        var mayRead: Bool
        /// It sounds, or has.
        var hasBegun: Bool
        /// It sounds now: not paused, and not loading.
        var isHeard: Bool
        /// Its last word was said.
        var isOver: Bool
    }

    // INTRODUCED HEURISTICS (the web's). After the last word the line stays until what was
    // said has left the page.
    static let rests = 3000.0
    /// So long the line rests while the first piece is said and isn't read yet; and a later one,
    /// which on a slow line may never be here as a whole before it ends.
    static let firstWait = 700.0
    static let laterWait = 3000.0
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
    @ObservationIgnored private var reading: (url: URL, task: Task<Void, Never>)?
    @ObservationIgnored private var moment: Moment?
    /// The piece that is said and not read yet: so long the line still rests, since then.
    @ObservationIgnored private var awaited: (url: URL, left: Double, since: Double)?
    @ObservationIgnored private var waiting: CallTimer?
    /// One for which it took too long.
    @ObservationIgnored private var late: URL?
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
        countWait(moment)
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
        readCurrent()
        decide()
    }

    /// The page is gone, or something lies over it. `follow` goes on.
    func leave() {
        moment = nil
        reading?.task.cancel()
        waiting?.cancel()
        waiting = nil
        awaited = nil
    }

    private var current: URL? {
        moment.flatMap { $0.urls.indices.contains($0.current) ? $0.urls[$0.current] : nil }
    }

    /// Only the piece that is said, and only once the player has all of it: a second look at
    /// one that is still on its way would take the line from the player, and Loore would fall
    /// silent. For the same reason it is broken off when the player goes on to another. Only
    /// the points are kept, as a reply can be many minutes long.
    private func readCurrent() {
        let mayRead = moment?.mayRead == true
        if let reading {
            if reading.url != current || !mayRead { reading.task.cancel() }
            return
        }
        guard mayRead, let url = current, pieces[url] == nil, !failed.contains(url) else { return }
        reading = (url, Task { [weak self, read] in
            let points = await read(url)
            guard let self else { return }
            reading = nil
            if let points { pieces[url] = points } else if !Task.isCancelled { failed.insert(url) }
            decide()
            readCurrent()
        })
    }

    /// Counts how long the piece is heard without its points: not while it is paused or loads.
    private func countWait(_ moment: Moment) {
        let url = current.flatMap { moment.hasBegun && pieces[$0] == nil && late != $0 ? $0 : nil }
        if awaited?.url != url {
            waiting?.cancel()
            waiting = nil
            let isFirst = !moment.urls.contains { pieces[$0] != nil }
            awaited = url.map { ($0, isFirst ? Self.firstWait : Self.laterWait, time.now) }
        }
        guard let awaited, moment.isHeard == (waiting == nil) else { return }
        if moment.isHeard {
            self.awaited?.since = time.now
            waiting = time.after(awaited.left) { [weak self] in
                self?.late = awaited.url
                self?.decide()
            }
        } else {
            self.awaited?.left -= time.now - awaited.since
            waiting?.cancel()
            waiting = nil
        }
    }

    /// The line rests until its points are there. The pulse and the bars stand there while a
    /// piece is said that can't be read, or not in time: a line that doesn't move while Loore
    /// speaks would be wrong.
    private func decide() {
        guard moment != nil else { return }
        let isRead = current.map { pieces[$0] != nil } ?? false
        let cantBeRead = current.map(failed.contains) ?? false
        let shows = !hasRested && (isRead || !cantBeRead && late != current)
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
