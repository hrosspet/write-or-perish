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
    // the end of a sentence (as long as a turn waits for them, `CallRules.lastWords`), its
    // sound longer than this until the service has it, and sound that waits in the app, at
    // every so much more of it; under the last number it has caught up.
    static let late = CallRules.lastWords
    static let slow = 1000.0
    static let step = 2000.0
    static let caughtUp = 500.0

    var onNote: ((String) -> Void)?
    private var brokeAt: Double?
    private var steps = 0

    mutating func broke(_ now: Double) {
        guard brokeAt == nil else { return }
        brokeAt = now
        steps = 0
        onNote?("the transcription broke")
    }

    mutating func isBack(_ now: Double) {
        guard let brokeAt else { return }
        self.brokeAt = nil
        onNote?("the transcription is back after \(Int(now - brokeAt)) ms")
    }

    func words(after ms: Double, came: Bool) {
        if !came {
            onNote?("no words for a sentence after \(Int(ms)) ms")
        } else if ms > Self.late {
            onNote?("the words of a sentence came \(Int(ms)) ms after it")
        }
    }

    /// The way up in full: also what iOS holds back.
    func confirmed(after ms: Double) {
        if ms > Self.slow { onNote?("the sound of a sentence was there \(Int(ms)) ms after it") }
    }

    mutating func unsent(_ ms: Double) {
        let now = Int(ms / Self.step)
        if now > steps {
            steps = now
            onNote?("\(Int(ms)) ms of sound wait in the app")
        } else if steps > 0, ms < Self.caughtUp {
            steps = 0
            onNote?("nothing waits in the app any more")
        }
    }
}
