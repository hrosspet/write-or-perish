import Foundation

/// Settings chosen in a writing form while it dictates, or before a recording's text is in, on
/// their way to the recording's own draft (A.245, web `recordingSettings.js`). They are not the
/// form's: they have to arrive also when it has let go of the recording by then, or was closed.
@MainActor
final class RecordingSettings {
    /// The wait before a request that got no answer is made again: as often as the form saves its text.
    var again: TimeInterval = 3
    /// By recording (its session): what was chosen, until the server has it or refuses it.
    private var onTheWay: [String: ChosenSettings] = [:]
    private var sending: [String: Task<Void, Never>] = [:]

    var isEmpty: Bool { onTheWay.isEmpty }
    func isOnTheWay(_ sessionId: String) -> Bool { onTheWay[sessionId] != nil }
    /// What was chosen for a recording, with `settings` as its draft has them.
    func newest(for sessionId: String, over settings: ChosenSettings) -> ChosenSettings {
        onTheWay[sessionId]?.after(settings) ?? settings
    }

    /// - Parameter settings: every setting chosen for the recording's text so far.
    func save(_ settings: ChosenSettings, for sessionId: String, api: APIClient) {
        let before = onTheWay[sessionId]
        onTheWay[sessionId] = settings.after(before)
        // One request at a time: this choice follows the one that is on its way.
        guard before == nil else { return }
        sending[sessionId] = Task {
            while let sent = onTheWay[sessionId] {
                if await Self.answered(sent, for: sessionId, api: api) {
                    if onTheWay[sessionId] == sent { onTheWay[sessionId] = nil }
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
    private static func answered(_ settings: ChosenSettings, for sessionId: String, api: APIClient) async -> Bool {
        var body: [String: JSONValue] = [:]
        if let privacy = settings.privacy { body["privacy_level"] = .string(privacy.rawString) }
        if let aiUsage = settings.aiUsage { body["ai_usage"] = .string(aiUsage.rawString) }
        do {
            let _: EmptyResponse = try await api.post(APIPath.streamingSettings(sessionId), json: .object(body))
            return true
        } catch {
            return ((error as? APIError)?.status).map { $0 < 500 } ?? false
        }
    }
}
