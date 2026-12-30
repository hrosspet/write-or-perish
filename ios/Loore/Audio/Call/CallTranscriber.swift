import Foundation

/// The live transcription of a call: a connection from the phone straight to the
/// service, opened with a short-lived secret Loore's server made (the web's
/// `call/transcriber.js`). Sound goes in, words come out, per segment
/// (`CallEngine`). The sound of a segment is kept until its final words are in:
/// when the connection breaks, a new one is opened with a fresh secret and gets
/// it again, so nothing spoken is lost.
@MainActor
final class CallTranscriber {
    private static let rate = CallVoice.rate
    /// Between a sound that is sent again and the new one.
    private static let pause = rate / 10
    /// The service takes no less than 0.1 s.
    private static let shortest = rate / 10

    // INTRODUCED HEURISTICS (the web's, explained there).
    static let noAnswer = 6000.0
    static let unanswered = 2
    static let openTimeout = 10000.0
    static let renewAfter = 50.0 * 60 * 1000
    static let secretLasts = 4.0 * 60 * 1000
    static let secretTries = 3
    static let retryWaits = [0.0, 500, 1000, 2000, 4000, 8000, 15000, 30000, 60000]
    static let goodAfter = 30.0 * 1000

    private final class Segment {
        let number: Int
        var sound: [[Int16]] = []
        var samples = 0
        var itemId: String?
        var text = ""
        var shown = ""
        var committed = false
        var committedAt: Double?
        var unanswered = 0
        /// When it was complete, for the log.
        var completeAt: Double?
        init(_ number: Int) { self.number = number }
    }

    private final class Secret {
        let value: CallSecret
        let since: Double
        var failed = 0
        init(_ value: CallSecret, since: Double) {
            self.value = value
            self.since = since
        }
    }

    private final class Attempt {
        var isCancelled = false
        var timer: CallTimer?
        var socket: CallSocket?
        var secret: Secret?
    }

    private let time: CallTime
    private let getSecret: (@escaping @MainActor (CallSecret?) -> Void) -> Void
    private let openSocket: (CallSecret) -> CallSocket
    private let dispatch: (CallEvent) -> Void

    private var socket: CallSocket? // the one in use
    private var opening: Attempt?
    private var openedAt = 0.0
    private var isReady = false
    private var isFirst = true
    private var isOffline = false
    private var failures = 0
    private var timer: CallTimer?
    private var isClosed = false
    private var kept: Secret?

    private var current = 1
    private var segments: [Segment] = [] // those without their final words, in order
    private var sent = 0 // samples, for the bill

    /// For the recording's log: how long the last words of a segment took, in ms, and
    /// whether any came.
    var onDelay: ((_ ms: Double, _ came: Bool) -> Void)?
    /// For the log: how long the service took to say that it has a segment's sound, in ms.
    var onConfirmed: ((Double) -> Void)?
    /// Ms of sound that still wait in the app (base64: four characters for three bytes).
    var unsent: Double { Double(socket?.unsent ?? 0) * 3 / 4 / 2 / Double(Self.rate) * 1000 }

    /// - Parameters:
    ///   - getSecret: the one that came with the call's start, then fresh ones
    ///   - whenReady: calls back when the server has begun the conversation; before that
    ///     nothing is opened, and the sound is kept
    ///   - dispatch: takes `.words`, `.offline` and `.online`; that also when the first
    ///     connection is there
    init(time: CallTime, whenReady: (@escaping @MainActor () -> Void) -> Void,
         getSecret: @escaping (@escaping @MainActor (CallSecret?) -> Void) -> Void,
         openSocket: @escaping (CallSecret) -> CallSocket, dispatch: @escaping (CallEvent) -> Void) {
        self.time = time
        self.getSecret = getSecret
        self.openSocket = openSocket
        self.dispatch = dispatch
        whenReady { [weak self] in
            self?.isReady = true
            self?.connect()
        }
    }

    // MARK: Sending

    private func send(_ message: [String: JSONValue]) {
        guard let data = try? JSONEncoder().encode(JSONValue.object(message)) else { return }
        socket?.send(String(decoding: data, as: UTF8.self))
    }

    private func sendSound(_ samples: [Int16]) {
        // Pieces of at most a second: a kept sentence is several.
        for start in stride(from: 0, to: samples.count, by: Self.rate) {
            let piece = samples[start..<min(start + Self.rate, samples.count)]
            sent += piece.count
            send(["type": "input_audio_buffer.append", "audio": .string(CallPCM.base64(piece))])
        }
    }

    private func sendCommit(_ segment: Segment) {
        if segment.samples < Self.shortest {
            sendSound([Int16](repeating: 0, count: Self.shortest - segment.samples))
        }
        send(["type": "input_audio_buffer.commit"])
        segment.committedAt = time.now
    }

    // MARK: What comes back

    private func finished(_ segment: Segment, _ text: String, lost: Bool = false) {
        segments.removeAll { $0 === segment }
        if let completeAt = segment.completeAt { onDelay?(time.now - completeAt, !lost) }
        dispatch(.words(segment: segment.number, text: text, final: true, lost: lost))
    }

    /// What was kept is sent at once, and understood one after another, about four times as
    /// fast as it was spoken: those that wait for their turn, and the rest of this one, are
    /// not late while words come.
    private func goesOn(_ segment: Segment) {
        for s in segments where s.number >= segment.number && s.committedAt != nil { s.committedAt = time.now }
    }

    /// The service names a segment by its own id, in the order they were sent.
    private func segment(of itemId: String?) -> Segment? {
        if let known = segments.first(where: { $0.itemId == itemId && itemId != nil }) { return known }
        let next = segments.first { $0.itemId == nil }
        next?.itemId = itemId
        return next
    }

    private func take(_ message: String) {
        guard let json = try? JSONDecoder().decode(JSONValue.self, from: Data(message.utf8)) else { return }
        let type = json["type"]?.stringValue ?? ""
        let item = json["item_id"]?.stringValue
        if type == "input_audio_buffer.committed" {
            if let completeAt = segment(of: item)?.completeAt { onConfirmed?(time.now - completeAt) }
        } else if type.hasSuffix("input_audio_transcription.delta") {
            guard let segment = segment(of: item) else { return }
            goesOn(segment)
            segment.text += json["delta"]?.stringValue ?? ""
            // Sent again after a break, a segment's words begin anew: what was
            // understood before stays until there is more.
            if segment.text.utf16.count > segment.shown.utf16.count {
                segment.shown = segment.text
                dispatch(.words(segment: segment.number, text: CallWords.trimmed(segment.text)))
            }
        } else if type.hasSuffix("input_audio_transcription.completed") {
            guard let segment = segment(of: item) else { return }
            goesOn(segment)
            finished(segment, CallWords.trimmed(json["transcript"]?.stringValue ?? ""))
        } else if type.hasSuffix("input_audio_transcription.failed") {
            guard let segment = segment(of: item) else { return }
            finished(segment, CallWords.trimmed(segment.shown), lost: true)
        } else if type == "error", json["error"]?["code"]?.stringValue == "input_audio_buffer_commit_empty" {
            guard let segment = segments.first(where: { $0.committed && $0.itemId == nil }) else { return }
            finished(segment, "")
        }
    }

    // MARK: The connection

    private func drop(_ which: CallSocket?) {
        which?.onMessage = nil
        which?.onClose = nil
        which?.close()
    }

    private func goOffline() {
        if isOffline || isClosed { return }
        isOffline = true
        dispatch(.offline())
    }

    private func change(to next: CallSocket) {
        drop(socket)
        socket = next
        opening = nil
        openedAt = time.now
        for segment in segments {
            segment.itemId = nil
            segment.text = ""
            sendSound(Array(segment.sound.joined()))
            if segment.committed { sendCommit(segment) }
        }
        let isNews = isFirst || isOffline
        (isFirst, isOffline) = (false, false)
        if isNews { dispatch(.online) }
    }

    private func retry() {
        if isClosed || timer != nil || opening != nil { return }
        let wait = Self.retryWaits[min(failures, Self.retryWaits.count - 1)]
        failures += 1
        timer = time.after(wait) { [weak self] in
            self?.timer = nil
            self?.connect()
        }
    }

    private func broken() {
        if time.now - openedAt > Self.goodAfter { failures = 0 }
        drop(socket)
        socket = nil
        goOffline()
        retry()
    }

    private func giveUp(_ attempt: Attempt) {
        guard opening === attempt else { return }
        attempt.isCancelled = true
        attempt.timer?.cancel()
        drop(attempt.socket)
        attempt.secret?.failed += 1
        opening = nil
        if socket == nil {
            goOffline()
            retry()
        } else {
            // The new one for the old: tried again in a minute.
            openedAt = time.now - Self.renewAfter + 60000
        }
    }

    private func connect() {
        if isClosed || !isReady || opening != nil { return }
        let attempt = Attempt()
        opening = attempt
        attempt.timer = time.after(Self.openTimeout) { [weak self] in self?.giveUp(attempt) }
        if let kept, kept.failed < Self.secretTries, time.now - kept.since <= Self.secretLasts {
            open(attempt, kept)
            return
        }
        let since = time.now
        getSecret { [weak self] value in
            guard let self else { return }
            guard let value else { return self.giveUp(attempt) }
            let fresh = Secret(value, since: value.since ?? since)
            self.kept = fresh
            self.open(attempt, fresh)
        }
    }

    private func open(_ attempt: Attempt, _ secret: Secret) {
        if attempt.isCancelled || isClosed { return }
        attempt.secret = secret
        let next = openSocket(secret.value)
        attempt.socket = next
        // The service greets a connection it takes (session.created). One that
        // opens and is closed without a word was refused.
        next.onMessage = { [weak self, weak next] data in
            guard let self, let next else { return }
            if attempt.isCancelled || self.isClosed { return self.drop(next) }
            let type = (try? JSONDecoder().decode(JSONValue.self, from: Data(data.utf8)))?["type"]?.stringValue
            if type == "error" { return self.giveUp(attempt) }
            attempt.timer?.cancel()
            secret.failed = 0
            next.onMessage = { [weak self] in self?.take($0) }
            next.onClose = { [weak self, weak next] in
                guard let self, let next, self.socket === next else { return }
                self.socket = nil
                self.broken()
            }
            self.change(to: next)
        }
        next.onClose = { [weak self] in self?.giveUp(attempt) }
    }

    private var isOpen: Bool { socket?.isOpen ?? false }

    /// The phone says the network is gone or back: no need to wait for the
    /// connection to notice.
    func networkLost() {
        if socket != nil { broken() }
    }

    func networkBack() {
        if isClosed || isOpen { return }
        timer?.cancel()
        timer = nil
        connect()
    }

    /// The phone went from one network to another (from Wi-Fi to the mobile one):
    /// the connection belongs to the old one and will fall silent. A new one is
    /// opened beside it, and gets the sound that has no words yet.
    func networkChanged() {
        if isClosed { return }
        timer?.cancel()
        timer = nil
        connect()
    }

    // MARK: The sound

    /// Before the current segment's own sound: `samples`, sent before already,
    /// once more, so that both are understood as one.
    func again(_ number: Int, _ samples: [Int16]) {
        if isClosed || number != current || segments.contains(where: { $0.number == number }) { return }
        append(samples)
        append([Int16](repeating: 0, count: Self.pause))
    }

    /// More of the current segment's sound.
    func append(_ samples: [Int16]) {
        if isClosed { return }
        let segment = segments.first { $0.number == current } ?? {
            let new = Segment(current)
            segments.append(new)
            return new
        }()
        segment.sound.append(samples)
        segment.samples += samples.count
        if isOpen { sendSound(samples) }
    }

    /// The segment is complete: its final words, please.
    func commit(_ number: Int) {
        if isClosed || number != current { return }
        current += 1
        guard let segment = segments.first(where: { $0.number == number }) else {
            dispatch(.words(segment: number, text: "", final: true))
            return
        }
        segment.committed = true
        segment.completeAt = time.now
        if isOpen { sendCommit(segment) }
    }

    /// Called several times a second.
    func tick() {
        if isClosed || !isOpen { return }
        let late = segments.filter { s in s.committedAt.map { time.now - $0 > Self.noAnswer } ?? false }
        if !late.isEmpty {
            segments.forEach { $0.committedAt = nil }
            broken()
            for segment in late {
                segment.unanswered += 1
                if segment.unanswered >= Self.unanswered {
                    finished(segment, CallWords.trimmed(segment.shown), lost: true)
                }
            }
        } else if opening == nil, segments.isEmpty, time.now - openedAt > Self.renewAfter {
            connect()
        }
    }

    /// The seconds of sound sent since the last time this was asked.
    func takeSeconds() -> Double {
        let seconds = Double(sent) / Double(Self.rate)
        sent = 0
        return (seconds * 10).rounded() / 10
    }

    func close() {
        isClosed = true
        timer?.cancel()
        if let opening {
            opening.isCancelled = true
            opening.timer?.cancel()
            drop(opening.socket)
        }
        opening = nil
        drop(socket)
        socket = nil
        segments = []
    }
}
