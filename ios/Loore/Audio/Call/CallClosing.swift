import Foundation

/// After Stop, while Loore makes its closing turn: the web's `call/closing.js`, with the same
/// cases (`conformance/closing.json`; docs/LIVE-CALL.md, "The closing turn"). Record is there
/// again, and what this says stands above it.
struct ClosingTurn: Equatable {
    static let notingText = "Loore is noting this down."

    enum Event {
        /// Its `llm-status`. aloud nil: as it was at the beginning.
        case status(TaskStatus?, content: String?, aloud: Bool?)
        /// It answered 404 or 410: there was nothing to say.
        case gone
        /// It gives no answer any more.
        case lost
        /// The person presses Record. The turn goes on without the app: its words are not said
        /// any more, and its cards wait in the thread until the conversation that begins now
        /// is over.
        case record
    }

    /// `notingText` stands on the screen.
    private(set) var isNoting = true
    /// Its words so far.
    private(set) var text: String?
    /// All is done: what it proposes can be shown.
    private(set) var showsCards = false
    /// Its speech is to be played when it comes.
    private(set) var plays: Bool
    /// What the next conversation, and its recording, go under. The server understands the
    /// closing turn's id also when that node is gone by then.
    private(set) var parent: Int
    /// Nothing more is asked.
    private(set) var isOver = false

    private let place: Int?
    private let isAloud: Bool

    /// `placeId`: what the turn stands under (the entry of Stop, else Loore's last answer).
    init(replyId: Int, placeId: Int?, aloud: Bool) {
        (parent, place, isAloud, plays) = (replyId, placeId, aloud, aloud)
    }

    mutating func take(_ event: Event) {
        if case .record = event {} else if isOver { return }
        switch event {
        // In the thread it stands as any reply that failed. Nothing is said here: what the
        // person said is saved.
        case .status(.failed?, _, _), .gone:
            (text, plays) = (nil, false)
            parent = place ?? parent
            end()
        case .status(let status, let content, let aloud):
            if let content, !content.isEmpty { text = content }
            // There are no words to speak after all.
            if !(aloud ?? isAloud) { plays = false }
            guard status == .completed else { return }
            showsCards = true
            end()
        case .lost: end()
        case .record:
            plays = false
            end()
        }
    }

    /// Only on the phones: its speech failed. What it says can still be read.
    mutating func voiceFailed() { plays = false }

    private mutating func end() { (isNoting, isOver) = (false, true) }
}
