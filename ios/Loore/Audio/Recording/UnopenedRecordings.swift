import AVFoundation
import Foundation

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
    /// False: too short to be kept.
    func keep(_ sound: [AVAudioPCMBuffer], parentId: Int?, aiUsage: String) -> Bool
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
/// start (docs/LIVE-CALL.md, "From the press on"): what was said since the press on Record waits in the upload queue, on the phone and
/// under its account, until the server opens a recording for it. Then it is sent, and
/// offered as unfinished like any recording that was left. Never finalized by itself.
@MainActor
final class UnopenedRecordings: KeepsUnopened {
    // INTRODUCED HEURISTIC (seconds): the waits between tries. After them, at the next
    // start of the app and each time Voice is opened. The Android app has the same.
    static let retry = [2.0, 6, 20, 60]
    /// backend/utils/recording_limits.py
    private static let tooManyRecordings = "too_many_recordings"

    private let uploader: ChunkUploader
    private let backend: UnopenedBackend
    private let sleep: (Double) async -> Void
    /// One is on the server now, and offered.
    var onOffered: (() -> Void)?
    /// The server refused one, which is dropped: why, in the usual words.
    var onRefused: ((String) -> Void)?
    /// For tests.
    private(set) var sending: Task<Void, Never>?
    private var isAskedAgain = false
    private let background = CallBackgroundTime()

    init(uploader: ChunkUploader, backend: UnopenedBackend,
         sleep: @escaping (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000)) }) {
        (self.uploader, self.backend, self.sleep) = (uploader, backend, sleep)
    }

    @discardableResult
    func keep(_ sound: [AVAudioPCMBuffer], parentId: Int?, aiUsage: String) -> Bool {
        let seconds = sound.reduce(0) { $0 + Double($1.frameLength) / $1.format.sampleRate }
        guard seconds >= VoiceRecorder.shortestKeptRecording else { return false }
        RecordingLog.shared.note("the recording was never open: \(String(format: "%.1f", seconds)) s are kept")
        // At once: a sign-out that follows deletes or holds it as it does the others.
        let id = uploader.openLater(.init(parentId: parentId, aiUsage: aiUsage))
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

    /// Tries to open what waits.
    func send() {
        guard sending == nil else { isAskedAgain = true; return }
        guard !uploader.unopened().isEmpty else { return background.end() }
        background.begin()
        sending = Task {
            var waits = Self.retry[...]
            while true {
                isAskedAgain = false
                for (id, about) in uploader.unopened() { await open(id, about) }
                if uploader.unopened().isEmpty { break }
                if isAskedAgain { waits = Self.retry[...]; continue }
                guard let wait = waits.popFirst() else { break }
                await sleep(wait)
            }
            sending = nil
            background.end()
        }
    }

    private func open(_ id: String, _ about: ChunkUploader.Unopened) async {
        let sessionId: String
        do {
            sessionId = try await start(about)
        } catch {
            guard let refusal = Self.refusal(error) else { return }
            uploader.forget(sessionId: id)
            RecordingLog.shared.note("the recording that was left was refused")
            onRefused?(refusal)
            return
        }
        guard uploader.opened(id, as: sessionId, uploadURL: backend.uploadURL(sessionId: sessionId)) else {
            // Signed out meanwhile.
            return await backend.discard(sessionId: sessionId)
        }
        let outcome = await uploader.settle(sessionId: sessionId)
        // What the server hasn't got stays in the queue, as of any recording.
        guard outcome.fatalMessage == nil, outcome.produced > 0, outcome.failed.isEmpty else { return }
        uploader.forget(sessionId: sessionId)
        await backend.release(sessionId: sessionId)
        onOffered?()
    }

    private func start(_ about: ChunkUploader.Unopened) async throws -> String {
        do {
            return try await backend.startSession(parentId: about.parentId, aiUsage: about.aiUsage).sessionId
        } catch let error as APIError where error.isNotFound && about.parentId != nil {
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
