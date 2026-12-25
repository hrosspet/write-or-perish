import Foundation

/// Settings chosen in a writing form while it dictates, or before a recording's text is in, on
/// their way to the recording's own draft (A.245, web `recordingSettings.js`). They are not the
/// form's: they have to arrive also when it has let go of the recording by then, or was closed.
@MainActor
final class RecordingSettings {
    /// The wait before a request that got no answer is made again: as often as the form saves its text.
    var again: TimeInterval = 3
    /// By recording (its session): what was chosen, until the server has it or refuses it.
    private var onTheWay: [String: Choice] = [:]
    private var sending: [String: Task<Void, Never>] = [:]

    /// A setting is in one of the two at most.
    private struct Choice: Equatable {
        /// Chosen for the recording itself.
        var itsOwn = ChosenSettings()
        /// The form's that takes the recording up, or chosen there once its text doesn't come: each
        /// counts only where it is stricter than what the recording has when it arrives. Something
        /// stricter can have been chosen on another device since the form asked.
        var beside = ChosenSettings()

        mutating func add(_ new: ChosenSettings, beside isBeside: Bool) {
            itsOwn = isBeside ? itsOwn.whereMissing(in: new) : new.after(itsOwn)
            beside = isBeside ? new.after(beside) : beside.whereMissing(in: new)
        }

        /// What of this wasn't in `sent`, which is answered now. nil: nothing.
        func afterAnswer(to sent: Choice) -> Choice? {
            let left = Choice(itsOwn: itsOwn.without(sent.itsOwn), beside: beside.without(sent.beside))
            return left == Choice() ? nil : left
        }

        func over(_ has: ChosenSettings) -> ChosenSettings {
            itsOwn.after(beside.stricter(than: has)).after(has)
        }

        var body: JSONValue {
            let all = itsOwn.after(beside)
            var body: [String: JSONValue] = [:]
            if let privacy = all.privacy { body["privacy_level"] = .string(privacy.rawString) }
            if let aiUsage = all.aiUsage { body["ai_usage"] = .string(aiUsage.rawString) }
            let onlyStricter = [beside.aiUsage.map { _ in "ai_usage" }, beside.privacy.map { _ in "privacy_level" }]
                .compactMap { $0 }
            if !onlyStricter.isEmpty { body["only_stricter"] = .array(onlyStricter.map(JSONValue.string)) }
            return .object(body)
        }
    }

    var isEmpty: Bool { onTheWay.isEmpty }
    func isOnTheWay(_ sessionId: String) -> Bool { onTheWay[sessionId] != nil }
    /// What was chosen for a recording, with `settings` as its draft has them.
    func newest(for sessionId: String, over settings: ChosenSettings) -> ChosenSettings {
        onTheWay[sessionId]?.over(settings) ?? settings
    }

    /// Each choice goes there once. Sent again with a later one it could take the place of what was
    /// chosen for the recording on another device since.
    /// - Parameters:
    ///   - settings: only what was chosen now.
    ///   - beside: chosen for another text: for the recording only where they are stricter.
    func save(_ settings: ChosenSettings, for sessionId: String, beside: Bool = false, api: APIClient) {
        let isSending = isOnTheWay(sessionId)
        onTheWay[sessionId, default: Choice()].add(settings, beside: beside)
        // One request at a time: this choice follows the one that is on its way.
        guard !isSending else { return }
        sending[sessionId] = Task {
            while let sent = onTheWay[sessionId] {
                if await Self.answered(sent, for: sessionId, api: api) {
                    onTheWay[sessionId] = onTheWay[sessionId]?.afterAnswer(to: sent)
                } else {
                    try? await Task.sleep(nanoseconds: UInt64(again * 1_000_000_000))
                }
            }
            sending[sessionId] = nil
        }
    }

    /// Waits until everything has arrived or was refused.
    func arrived() async {
        for task in sending.values { await task.value }
    }

    /// Sign-out.
    func forget() { onTheWay = [:] }

    /// Whether the server has them now, or refused them (404: the recording is an entry already or
    /// was discarded, or the server is older): then the choice goes with the form's text only.
    private static func answered(_ choice: Choice, for sessionId: String, api: APIClient) async -> Bool {
        do {
            let _: EmptyResponse = try await api.post(APIPath.streamingSettings(sessionId), json: choice.body)
            return true
        } catch {
            return ((error as? APIError)?.status).map { $0 < 500 } ?? false
        }
    }
}
