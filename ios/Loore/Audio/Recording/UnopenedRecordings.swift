import AVFoundation
import Foundation
import Observation

/// The microphone of a recording that may have heard something before the server had
/// opened it (`CallMicrophone`).
protocol EarlySound: AnyObject {
    /// What it has kept, given away once.
    func takeKept() -> [AVAudioPCMBuffer]
}

/// Keeps what was said into a recording that the server has not opened (live:
/// `UnopenedRecordings`).
@MainActor
protocol KeepsUnopened: AnyObject {
    /// Who is signed in: asked at the press on Record.
    var account: Int? { get }
    /// False: too short to be kept.
    func keep(_ sound: [AVAudioPCMBuffer], of press: RecordPress) -> Bool
}

/// The press on Record that a kept sound belongs to, as everything was then.
struct RecordPress: Equatable {
    var parentId: Int?
    var aiUsage: String
    var account: Int?
    var at = Date()
}

/// What it needs of the server (live: `LiveVoiceBackend`).
@MainActor
protocol UnopenedBackend: AnyObject {
    func startSession(parentId: Int?, aiUsage: String) async throws -> StreamingInitResponse
    func uploadURL(sessionId: String) -> URL
    func discard(sessionId: String) async
    func release(sessionId: String) async
}

/// Voice was left while it still said "Starting", or the server could not be reached for the
/// start (docs/LIVE-CALL.md, "From the press on"): what was said since the press on Record
/// waits in the upload queue, on the phone and under its account, until the server opens a
/// recording for it. Then it is sent, and offered as unfinished like any recording that was
/// left. Never finalized by itself.
///
/// It leaves the phone only when the server has it, when the person discards it, or with
/// their own sign-out: not with a refusal. Many of those pass by themselves or with
/// something the person does (the usage limit, a change that waits for approval, too many
/// open recordings).
@MainActor @Observable
final class UnopenedRecordings: KeepsUnopened {
    /// One whose first try has failed: Voice shows it below Record.
    struct Waiting: Identifiable, Equatable {
        let id: String
        var pressedAt: Date?
        var seconds: Double?
        var refusal: String?

        /// "2026/12/29 21:01 · 00:14"
        var line: String {
            [LooreDateFormat.dateTime(pressedAt), seconds.map(AudioTimeFormat.recording) ?? ""]
                .filter { !$0.isEmpty }.joined(separator: " · ")
        }
        var why: String { refusal ?? "It is sent when Loore can be reached." }
    }

    // The Android app says the same.
    static let heading = "What you said is kept on this phone"
    static let signedOutMessage = "You're signed out. What you said is kept and is offered when you sign in again."

    // INTRODUCED HEURISTIC (seconds): the waits between tries. After them, at the next
    // start of the app and each time Voice is opened. The Android app has the same.
    static let retry = [2.0, 6, 20, 60]
    /// backend/utils/recording_limits.py
    private static let tooManyRecordings = "too_many_recordings"

    /// Those of the account signed in now, the oldest first.
    private(set) var waiting: [Waiting] = []

    @ObservationIgnored private let uploader: ChunkUploader
    @ObservationIgnored private let backend: UnopenedBackend
    @ObservationIgnored private let sleep: (Double) async -> Void
    /// One is on the server now, and offered.
    @ObservationIgnored var onOffered: (() -> Void)?
    /// The server refused one, which stays: why, in the usual words. Each reason once per
    /// start of the app.
    @ObservationIgnored var onRefused: ((String) -> Void)?
    @ObservationIgnored private var said: Set<String> = []
    /// For tests.
    @ObservationIgnored private(set) var sending: Task<Void, Never>?
    @ObservationIgnored private var isAskedAgain = false
    @ObservationIgnored private let background = CallBackgroundTime()

    init(uploader: ChunkUploader, backend: UnopenedBackend,
         sleep: @escaping (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000)) }) {
        (self.uploader, self.backend, self.sleep) = (uploader, backend, sleep)
    }

    var account: Int? { uploader.account }

    @discardableResult
    func keep(_ sound: [AVAudioPCMBuffer], of press: RecordPress) -> Bool {
        let seconds = sound.reduce(0) { $0 + Double($1.frameLength) / $1.format.sampleRate }
        guard seconds >= VoiceRecorder.shortestKeptRecording else { return false }
        RecordingLog.shared.note("the recording was never open: \(String(format: "%.1f", seconds)) s are kept")
        // At once: a sign-out that follows deletes or holds it as it does the others.
        let id = uploader.openLater(.init(parentId: press.parentId, aiUsage: press.aiUsage,
                                          pressedAt: press.at, seconds: seconds), account: press.account)
        background.begin()
        Task {
            let inbox = ChunkInbox()
            if let writer = try? FMP4SegmentWriter(realTime: false, onChunk: { inbox.push($0) }) {
                let converter = PCMConverter()
                for (i, buffer) in sound.enumerated() {
                    if let pcm = converter.convert(buffer) { writer.append(pcm) }
                    if i % 50 == 49 { await Task.yield() }
                }
                await writer.finish()
            }
            inbox.popAll().forEach { uploader.enqueue(sessionId: id, chunk: $0) }
            uploader.close(sessionId: id)
            send()
        }
        return true
    }

    /// What waits, as Voice shows it: read from the queue each time, which names only those
    /// of the account signed in. Also called when somebody has signed out.
    func look() {
        let now = uploader.unopened().filter { $0.about.hasFailed == true }.map {
            Waiting(id: $0.name, pressedAt: $0.about.pressedAt, seconds: $0.about.seconds, refusal: $0.about.refusal)
        }.sorted { ($0.pressedAt ?? .distantPast) < ($1.pressedAt ?? .distantPast) }
        if now != waiting { waiting = now }
    }

    /// The person doesn't want it. Only one of the account signed in.
    func discard(_ id: String) {
        if isHere(id) { uploader.forget(sessionId: id) }
        look()
    }

    /// It still waits, and its account is signed in.
    private func isHere(_ id: String) -> Bool { uploader.unopened().contains { $0.name == id } }

    /// Tries to open what waits.
    func send() {
        look()
        guard sending == nil else { isAskedAgain = true; return }
        guard !uploader.unopened().isEmpty else { return background.end() }
        background.begin()
        sending = Task {
            var waits = Self.retry[...]
            var refused: Set<String> = [] // not again before the next round
            while true {
                if isAskedAgain { (waits, refused) = (Self.retry[...], []) }
                isAskedAgain = false
                for (id, _) in uploader.unopened() where !refused.contains(id) {
                    // Discarded or signed out while another one was tried.
                    guard let about = uploader.unopened().first(where: { $0.name == id })?.about else { continue }
                    if await !open(id, about) { refused.insert(id) }
                    look()
                }
                if isAskedAgain { continue }
                if uploader.unopened().allSatisfy({ refused.contains($0.name) }) { break }
                guard let wait = waits.popFirst() else { break }
                await sleep(wait)
            }
            sending = nil
            background.end()
        }
    }

    /// False: refused, and not to be tried again in this round.
    private func open(_ id: String, _ about: ChunkUploader.Unopened) async -> Bool {
        let sessionId: String
        do {
            sessionId = try await start(id, about)
        } catch {
            let refusal = Self.refusal(error)
            guard uploader.notOpened(id, refusal: refusal), let refusal else { return true }
            RecordingLog.shared.note("the recording that was left was refused; it stays on the phone")
            if said.insert(refusal).inserted { onRefused?(refusal) }
            return false
        }
        guard uploader.opened(id, as: sessionId, uploadURL: backend.uploadURL(sessionId: sessionId)) else {
            // Signed out or discarded meanwhile.
            await backend.discard(sessionId: sessionId)
            return true
        }
        look()
        let outcome = await uploader.settle(sessionId: sessionId)
        // What the server hasn't got stays in the queue, as of any recording.
        guard outcome.fatalMessage == nil, outcome.produced > 0, outcome.failed.isEmpty else { return true }
        uploader.forget(sessionId: sessionId)
        await backend.release(sessionId: sessionId)
        onOffered?()
        return true
    }

    private func start(_ id: String, _ about: ChunkUploader.Unopened) async throws -> String {
        do {
            return try await backend.startSession(parentId: about.parentId, aiUsage: about.aiUsage).sessionId
        } catch let error as APIError where error.isNotFound && about.parentId != nil && isHere(id) {
            // Its thread is gone by now; the words aren't.
            return try await backend.startSession(parentId: nil, aiUsage: about.aiUsage).sessionId
        }
    }

    /// Why the server doesn't want it; nil: it may pass (no network, a server in trouble, a
    /// sign-in that has ended).
    static func refusal(_ error: Error) -> String? {
        guard let error = error as? APIError else { return nil }
        switch error {
        case .transport, .decoding, .unauthorized: return nil
        case .server(let status, _) where status >= 500 || status == 408: return nil
        // Too many requests just now, not too many open recordings.
        case .server(429, let body) where body?.code != tooManyRecordings: return nil
        case .spendCap: return SpendCap.toastMessage(.record)
        case .notApproved, .subscriptionRequired, .server:
            return error.userMessage(fallback: "Could not start recording. Please try again.")
        }
    }
}
