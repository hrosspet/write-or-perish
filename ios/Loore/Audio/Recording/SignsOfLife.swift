import Foundation

/// Tells the server that this phone still holds a recording while no audio of
/// it comes (A.247; `POST …/alive`): it is paused, or its audio is not sent
/// yet. The server takes a recording that sent nothing for 45 s for one that
/// was left behind, and a form on another device may then take it and end it.
/// What is said after that is not lost, but it is a recording of its own.
///
/// - While the recording is paused, or while audio of it waits here and the
///   server confirmed none for `quietFor`: at once, then every `again_in`
///   seconds of the answer.
/// - Once when the person presses Resume. The answer says at once when the
///   recording is not this phone's any more.
/// - Once when iOS is about to suspend the app, which can't ask again before
///   it is opened: the server then holds the recording for hours.
///
/// No answer changes nothing: the recording goes on, and the next sign comes
/// at its time.
@MainActor
final class SignsOfLife {
    enum Sign: Equatable { case alive, resumed, asleep }

    /// How long after the last confirmed piece audio that still waits here
    /// needs a sign (the contract's minute).
    static let quietFor: TimeInterval = 60
    /// Between two signs when no answer named a time.
    static let againIn: TimeInterval = 60

    /// Asks the server (`AudioCenter.connect`). nil: no answer. An answer
    /// without a state and a time (a server from before A.247): it wants none.
    var ask: (String, Sign) async -> RecordingAnswer? = { _, _ in nil }
    /// Told every answer (the upload queue).
    var heard: (String, RecordingAnswer) -> Void = { _, _ in }
    /// Whether audio of the recording waits on this phone.
    var audioWaits: (String) -> Bool = { _ in false }
    /// The clock (tests move it).
    var now: () -> Date = Date.init

    private struct Held {
        var pausedAt: Date?
        /// The last piece the server confirmed, or when this phone took the
        /// recording up.
        var confirmedAt: Date
        var lastSign: Date?
        var againIn = SignsOfLife.againIn
        /// The server wants no sign before the next piece or Resume.
        var enough = false
        /// The round of signs under way, and whether it has one to give or waits for its answer.
        var round = 0
        var signs: Task<Void, Never>?
        var asking = false
    }
    private var held: [String: Held] = [:]

    // MARK: What happens to the recording

    /// This phone records it, or has audio of it to send.
    func hold(_ sessionId: String) {
        if held[sessionId] == nil { held[sessionId] = Held(confirmedAt: now()) }
        if held[sessionId]?.signs == nil { begin(sessionId) }
    }

    /// The server holds another piece.
    func confirmed(_ sessionId: String) {
        held[sessionId]?.confirmedAt = now()
        held[sessionId]?.enough = false
    }

    /// - Parameter asleep: its microphone is off and the app in the
    ///   background, so iOS suspends the app soon.
    func paused(_ sessionId: String, asleep: Bool = false) {
        guard held[sessionId] != nil else { return }
        held[sessionId]?.pausedAt = now()
        begin(sessionId, with: asleep ? .asleep : .alive)
    }

    func resumed(_ sessionId: String) {
        guard held[sessionId]?.pausedAt != nil else { return }
        held[sessionId]?.pausedAt = nil
        held[sessionId]?.enough = false
        begin(sessionId, with: .resumed)
    }

    /// Nobody records it any more (Stop, or its screen went away): from here on
    /// only audio that waits needs signs.
    func stopped(_ sessionId: String) {
        held[sessionId]?.pausedAt = nil
    }

    /// The app goes to the background, where iOS may suspend it: a word for
    /// every recording that is paused, and for those nobody records any more
    /// that are not all sent (`left`).
    func fallAsleep(left: [String]) {
        for (sessionId, state) in held where state.pausedAt != nil || left.contains(sessionId) {
            begin(sessionId, with: .asleep)
        }
    }

    /// The app is back, or the connection: a sign that is due by now is given.
    func wake() {
        for (sessionId, state) in held where !state.asking { begin(sessionId) }
    }

    /// Finished, sent, discarded, or not this account's any more.
    func end(_ sessionId: String) {
        held.removeValue(forKey: sessionId)?.signs?.cancel()
    }

    func endAll() {
        for sessionId in Array(held.keys) { end(sessionId) }
    }

    // MARK: The signs

    private func begin(_ sessionId: String, with first: Sign? = nil) {
        guard var state = held[sessionId] else { return }
        state.signs?.cancel()
        state.round += 1
        // Resume's sign, or the one before the app sleeps: `wake` in the same moment leaves it to be
        // given, and doesn't begin a round without it.
        state.asking = first != nil
        let round = state.round
        state.signs = Task { [weak self] in
            if let first { await self?.give(sessionId, first, round) }
            while !Task.isCancelled, let wait = self?.untilDue(sessionId) {
                if wait > 0 {
                    // Asked again after it: the audio may be sent by then.
                    try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
                } else {
                    await self?.give(sessionId, .alive, round)
                }
            }
            if self?.held[sessionId]?.round == round { self?.held[sessionId]?.signs = nil }
        }
        held[sessionId] = state
    }

    /// Seconds until the next sign; nil: none is needed.
    private func untilDue(_ sessionId: String) -> TimeInterval? {
        guard let state = held[sessionId], !state.enough else { return nil }
        var due: Date
        if let pausedAt = state.pausedAt {
            due = pausedAt
        } else if audioWaits(sessionId) {
            due = state.confirmedAt.addingTimeInterval(Self.quietFor)
        } else {
            return nil
        }
        if let last = state.lastSign { due = max(due, last.addingTimeInterval(state.againIn)) }
        return max(0, due.timeIntervalSince(now()))
    }

    private func give(_ sessionId: String, _ sign: Sign, _ round: Int) async {
        guard held[sessionId]?.round == round else { return }
        held[sessionId]?.lastSign = now()
        held[sessionId]?.asking = true
        let time = sign == .asleep ? BackgroundTime("loore.recording-alive") : nil
        let answer = await ask(sessionId, sign)
        time?.end()
        // A later round (paused again, resumed) has its own answer.
        guard held[sessionId]?.round == round else { return }
        held[sessionId]?.asking = false
        guard let answer else { return }
        held[sessionId]?.againIn = answer.againIn ?? Self.againIn
        held[sessionId]?.enough = answer.againIn == nil
        heard(sessionId, answer)
    }
}
