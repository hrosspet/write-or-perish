import Foundation

/// Where the wait of a call's turn goes: from the person's last sound to
/// Loore's first (the web's `call/timing.js`). Times only; a failure is ignored.
@MainActor
final class CallTiming {
    private struct Turn {
        var key: String
        var replyId: Int?
        var marks: [String: Double]
    }

    private let time: CallTime
    /// Sends the marks of a turn, under the server's names for the moments.
    private let report: (_ replyId: Int, _ marks: [String: Double]) -> Void
    private var turn: Turn?

    init(time: CallTime, report: @escaping (Int, [String: Double]) -> Void) {
        self.time = time
        self.report = report
    }

    /// A turn is sent; `pausedAt`: the person's last sound.
    func start(_ key: String, pausedAt: Double) {
        turn = Turn(key: key, marks: ["rec_stop": pausedAt])
    }

    func answered(_ key: String, _ replyId: Int?) {
        guard turn?.key == key else { return }
        turn?.replyId = replyId
        turn?.marks["finalize_acked"] = time.now
        turn?.marks["llm_node_known"] = time.now
    }

    func firstPart(_ replyId: Int) {
        guard turn?.replyId == replyId, turn?.marks["chunk_ready"] == nil else { return }
        turn?.marks["chunk_ready"] = time.now
    }

    func firstSound(_ replyId: Int) {
        guard var done = turn, done.replyId == replyId else { return }
        done.marks["playing"] = time.now
        turn = nil
        report(replyId, done.marks)
    }
}

/// What the recording's log says of the way to the transcription service. Numbers only.
struct CallNotes {
    // INTRODUCED HEURISTICS: what is written down. Words that take longer than this after
    // the end of a sentence (as long as a turn waits for them, `CallRules.lastWords`), and
    // sound that waits to leave the phone, at every so much more of it; under the last
    // number it has caught up.
    static let late = CallRules.lastWords
    static let step = 2000.0
    static let caughtUp = 500.0

    var onNote: ((String) -> Void)?
    private var brokeAt: Double?
    private var steps = 0

    mutating func broke(_ now: Double) {
        guard brokeAt == nil else { return }
        brokeAt = now
        onNote?("the transcription broke")
    }

    mutating func isBack(_ now: Double) {
        guard let brokeAt else { return }
        self.brokeAt = nil
        onNote?("the transcription is back after \(Int(now - brokeAt)) ms")
    }

    func wordsAfter(_ ms: Double) {
        if ms > Self.late { onNote?("the words of a sentence came \(Int(ms)) ms after it") }
    }

    mutating func unsent(_ ms: Double) {
        let now = Int(ms / Self.step)
        if now > steps {
            steps = now
            onNote?("\(Int(ms)) ms of sound wait to be sent")
        } else if steps > 0, ms < Self.caughtUp {
            steps = 0
            onNote?("all sound is sent")
        }
    }
}
