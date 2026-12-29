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
