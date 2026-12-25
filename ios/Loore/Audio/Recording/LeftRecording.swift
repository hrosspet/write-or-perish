import Foundation

/// How a recording that waits for the person is offered, in the web's words
/// (`RecoveryBanner`): one that was left behind, one that Loore made for audio
/// that came after its recording had ended (`note`), or one another tab or
/// device still holds (A.247).
struct RecordingOffer: Equatable {
    var title: String
    var note: String?
    var goOn: String
    var dismiss: String

    /// - Parameter inForm: a writing form offers it, which wants its text. Voice
    ///   goes on recording it.
    init(_ recording: InterruptedDraft, inForm: Bool = false) {
        let notes: [String?]
        if recording.liveElsewhere {
            title = "You have a recording open in another tab or on another device."
            notes = [recording.note, "Continue it here, and it stops there.",
                     inForm ? "The recording is turned into text in this box." : nil]
            goOn = "Continue here"
            dismiss = "Leave it there"
        } else {
            title = "Unfinished \(recording.label ?? "Voice") recording"
            notes = [recording.note, inForm ? "Recover turns the recording into text in this box." : nil]
            goOn = inForm ? "Recover" : "Continue recording"
            dismiss = "Discard"
        }
        let said = notes.compactMap { $0 }
        note = said.isEmpty ? nil : said.joined(separator: " ")
    }
}

/// What Voice and the writing form do with a recording they offer (web
/// `leftRecording.js`, A.247).
@MainActor
struct LeftRecording {
    static let discardFailed = "The recording couldn't be discarded. Please try again."
    static let textFailed = "The recording couldn't be turned into text. Please try again."
    static let notReady = "The text of this recording isn't ready yet. Please try again in a few minutes."
    static let noWords = "Loore didn't hear any words in this recording. "
        + "Its audio is saved with what you write and send here."
    static let goesOn = "This recording is still in progress in another tab or on another device."
    static let ended = "This recording was ended in another tab or on another device."
    /// Why the form can't have the recording, by the server's code. Any other
    /// refusal may pass: the recording stays on offer.
    static let notForTheForm = [
        "session_live": goesOn, "session_not_found": ended, "session_not_active": ended,
        "recording_held": "Open Voice to continue or discard this recording.",
    ]
    /// INTRODUCED HEURISTIC (the web's): a form that waits for a recording's
    /// text gives up when nothing new has come for this long.
    static let nothingNewFor: TimeInterval = 5 * 60

    let api: APIClient
    let uploader: ChunkUploader
    /// Between two looks at the recording (tests shorten it).
    var lookAgainAfter: TimeInterval = 3
    var now: () -> Date = Date.init

    /// Discards the recording, with what this phone still holds of it.
    /// - Returns: nil once it is gone, else why it is still there.
    func discard(_ sessionId: String) async -> String? {
        do {
            _ = try await api.data(for: .streamingDiscard(sessionId))
        } catch {
            guard (error as? APIError)?.status == 404 else { return Self.words(error) ?? Self.discardFailed }
        }
        uploader.forget(sessionId: sessionId)
        return nil
    }

    /// What became of a recording a form asked for its text.
    enum Outcome: Equatable {
        /// The form has it: its text (empty: no words were heard).
        case text(String)
        /// Not now: it stays on offer.
        case stays(String)
        /// The form doesn't get it.
        case notHere(String)
        /// The form went away. The recording is offered again.
        case formGone
    }

    /// The text of a recording for the form that takes it over, which ends it.
    /// - Parameters:
    ///   - accepted: the recording is this form's now, and its text on the way.
    ///   - onSettings: what the recording has now, each time before its text.
    ///   - onText: the text so far.
    ///   - isOver: whether the form is gone.
    func text(of recording: InterruptedDraft, accepted: () async -> Void, onSettings: (ChosenSettings) -> Void,
              onText: (String) -> Void, isOver: () -> Bool) async -> Outcome {
        let sessionId = recording.sessionId
        if uploader.isInHand(sessionId) { return .notHere(Self.goesOn) }
        // What this phone still has of it belongs to its text.
        guard await uploader.sendRest(of: sessionId) else { return .stays(Self.textFailed) }
        do {
            if recording.liveElsewhere {
                // The device that holds it stops, and it lies there as one that was left behind.
                _ = try await api.data(for: .streamingClaim(sessionId, takeOver: true))
                _ = try await api.data(for: .streamingRelease(sessionId))
            }
            _ = try await api.data(for: APIRequest(.post, APIPath.streamingTranscribeRemaining(sessionId)))
        } catch {
            let refusal = error as? APIError
            if let why = refusal?.code.flatMap({ Self.notForTheForm[$0] }) ?? (refusal?.status == 404 ? Self.ended : nil) {
                return .notHere(why)
            }
            return .stays(Self.words(error) ?? Self.textFailed)
        }
        await accepted()
        var seen: [Int]?
        var newAt = now()
        while !isOver() {
            do {
                let status: StreamingSessionStatus = try await api.get(APIPath.streamingStatus(sessionId), poll: true)
                if isOver() { break }
                // Somebody has gone on recording: it is theirs.
                if status.live { return .notHere(Self.goesOn) }
                if let its = status.recorded { onSettings(its) }
                if status.streamingStatus == .completed || status.streamingStatus == .failed { return .text(status.content) }
                if !status.content.isEmpty { onText(status.content) }
                let news = [status.completedChunks, status.failedChunks, status.content.utf16.count]
                // Only an answer says that nothing is new: not a phone that slept or has no connection.
                if news != seen {
                    seen = news
                    newAt = now()
                } else if now().timeIntervalSince(newAt) >= Self.nothingNewFor {
                    return .stays(Self.notReady)
                }
            } catch {
                if (error as? APIError)?.status == 404 { return .notHere(Self.ended) }
                // No answer: look again.
            }
            await Poller.sleep(lookAgainAfter, wake: .foreground)
        }
        return .formGone
    }

    /// The server's sentence about a refusal; its faults have none for a person.
    private static func words(_ error: Error) -> String? {
        guard let error = error as? APIError, let status = error.status, status < 500 || error.code != nil else { return nil }
        return error.serverMessage
    }
}
