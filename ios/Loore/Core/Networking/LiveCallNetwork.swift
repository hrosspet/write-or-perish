import Foundation
import UIKit
import os

/// The live call's network (`CallNetwork`): Loore's server through the app's
/// own `APIClient`, and the transcription service straight from the phone,
/// with its own short-lived key and without Loore's cookies.
@MainActor
final class LiveCallNetwork: CallNetwork {
    private let api: APIClient
    private let log = Logger(subsystem: "org.loore.app", category: "call")
    /// No Loore cookies, no cache: only the transcription secret.
    private let transcriptionSession: URLSession

    init(api: APIClient) {
        self.api = api
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.urlCache = nil
        transcriptionSession = URLSession(configuration: config)
    }

    func post(_ path: String, _ body: [String: JSONValue], timeout: TimeInterval,
              _ done: @escaping @MainActor (CallAnswer) -> Void) {
        Task {
            var request = APIRequest.json(.post, path, .object(body))
            request.timeout = timeout
            done(await self.send(request))
        }
    }

    /// Sent now, for as long as it may take; no answer is waited for. A
    /// background task keeps the phone from suspending it on a lock.
    func postLast(_ path: String, _ body: [String: JSONValue]) {
        final class Token { var id = UIBackgroundTaskIdentifier.invalid }
        let token = Token()
        token.id = UIApplication.shared.beginBackgroundTask(withName: "loore.call.last") {
            UIApplication.shared.endBackgroundTask(token.id)
            token.id = .invalid
        }
        Task {
            var request = APIRequest.json(.post, path, .object(body))
            request.timeout = 25
            _ = await self.send(request)
            if token.id != .invalid {
                UIApplication.shared.endBackgroundTask(token.id)
                token.id = .invalid
            }
        }
    }

    private func send(_ request: APIRequest) async -> CallAnswer {
        do {
            let (data, http) = try await api.answer(for: request)
            let body = (try? JSONDecoder().decode([String: JSONValue].self, from: data)) ?? [:]
            if (200..<300).contains(http.statusCode) { return .success(body) }
            return .failure(CallFailure(status: http.statusCode, body: body))
        } catch is CancellationError {
            return .failure(CallFailure())
        } catch {
            return .failure(CallFailure())
        }
    }

    func upload(_ upload: CallUpload, _ done: @escaping @MainActor (CallAnswer) -> Void) {
        Task {
            var form = MultipartFormData()
            form.addField("call_id", upload.callId)
            form.addFile("audio_file", filename: "entry.wav", mimeType: "audio/wav", data: upload.file)
            if upload.transcribe, !upload.reply { form.addField("reply", "0") }
            if upload.transcribe, upload.silent { form.addField("silent", "1") }
            var path = CallPath.audio(upload.entryId)
            if upload.transcribe { path += "?transcribe=1" }
            var request = form.request(.post, path)
            request.timeout = 600
            done(await self.send(request))
        }
    }

    /// A reply's speech part, decoded at once (`CallPlayer`): nothing of it is
    /// written to the phone's storage.
    func loadSound(_ url: String) async -> CallPlayer.Loaded {
        do {
            let data: Data
            let http: HTTPURLResponse
            if url.hasPrefix("/") {
                (data, http) = try await api.answer(for: APIRequest(.get, url))
            } else {
                // Its own host (a CDN): no Loore cookies.
                guard let address = URL(string: url) else { return .failed(mayPass: false) }
                let (body, response) = try await URLSession.shared.data(from: address)
                guard let response = response as? HTTPURLResponse else { return .failed(mayPass: true) }
                (data, http) = (body, response)
            }
            guard (200..<300).contains(http.statusCode) else {
                return .failed(mayPass: http.statusCode == 408 || http.statusCode == 429 || http.statusCode >= 500)
            }
            guard let samples = CallSoundFile.samples(data) else { return .failed(mayPass: false) }
            return .samples(samples)
        } catch {
            return .failed(mayPass: true)
        }
    }

    func follow(_ replyId: Int, _ news: @escaping @MainActor (CallStreamNews) -> Void) -> CallStream {
        let stream = LiveCallStream()
        stream.start(api: api, replyId: replyId, news: news)
        return stream
    }

    func socket(url: String, secret: String) -> CallSocket {
        LiveCallSocket(session: transcriptionSession, url: url, secret: secret)
    }
}

/// `GET /api/call/reply/<id>` once: no reconnecting here (`CallReplyFollower`
/// opens it again when it breaks).
@MainActor
private final class LiveCallStream: CallStream {
    private var task: Task<Void, Never>?
    private var isCancelled = false

    func start(api: APIClient, replyId: Int, news: @escaping @MainActor (CallStreamNews) -> Void) {
        task = Task { [weak self] in
            var request = APIRequest(.get, CallPath.reply(replyId))
            request.accept = "text/event-stream"
            request.timeout = 90
            request.extraHeaders["Cache-Control"] = "no-cache"
            do {
                let urlRequest = api.urlRequest(for: request)
                let (bytes, response) = try await api.session.bytes(for: urlRequest)
                guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
                    if !Task.isCancelled { news(.closed(refused: true)) }
                    return
                }
                if !Task.isCancelled { news(.open) }
                var splitter = SSELineSplitter()
                var parser = SSEParser()
                for try await byte in bytes {
                    if Task.isCancelled { return }
                    guard let line = splitter.append(byte) else { continue }
                    if let event = parser.feed(line: line) { news(.event(type: event.event, data: event.data)) }
                }
                if !Task.isCancelled { news(.closed(refused: false)) }
            } catch {
                if !Task.isCancelled { news(.closed(refused: false)) }
            }
        }
    }

    func cancel() {
        guard !isCancelled else { return }
        isCancelled = true
        task?.cancel()
    }
}

/// `URLSessionWebSocketTask` to the transcription service, with the subprotocols
/// it expects (`realtime`, `openai-insecure-api-key.<secret>`). Text frames only.
@MainActor
private final class LiveCallSocket: CallSocket {
    private(set) var isOpen = false
    var onMessage: ((String) -> Void)?
    var onClose: (() -> Void)?

    private var task: URLSessionWebSocketTask?
    private var closed = false

    init(session: URLSession, url: String, secret: String) {
        guard let url = URL(string: url) else {
            closed = true
            // After this initializer returns, so the caller can attach `onClose` first.
            Task { @MainActor in self.onClose?() }
            return
        }
        let task = session.webSocketTask(with: url, protocols: ["realtime", "openai-insecure-api-key.\(secret)"])
        self.task = task
        task.resume()
        isOpen = true
        listen()
    }

    private func listen() {
        task?.receive { [weak self] result in
            Task { @MainActor in
                guard let self, !self.closed else { return }
                switch result {
                case .success(.string(let text)): self.onMessage?(text); self.listen()
                case .success(.data(let data)): if let text = String(data: data, encoding: .utf8) { self.onMessage?(text) }; self.listen()
                case .failure: self.closeNow()
                @unknown default: self.listen()
                }
            }
        }
    }

    func send(_ message: String) { task?.send(.string(message)) { [weak self] error in
        guard error != nil else { return }
        Task { @MainActor in self?.closeNow() }
    } }

    func close() {
        guard !closed else { return }
        closed = true
        isOpen = false
        task?.cancel(with: .normalClosure, reason: nil)
    }

    private func closeNow() {
        guard !closed else { return }
        closed = true
        isOpen = false
        onClose?()
    }
}
