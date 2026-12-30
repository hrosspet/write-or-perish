import Foundation
import UIKit
import os

/// What the app needs of a call's network beside (`CallController`).
@MainActor
protocol CallPhoneNetwork: CallNetwork {
    /// iOS is closing the app: what is sent now has to be waited for.
    var appCloses: Bool { get set }
    func loadSound(_ url: String) async -> CallPlayer.Loaded
}

/// The live call's network (`CallNetwork`): Loore's server through the app's
/// own `APIClient`, and the transcription service straight from the phone,
/// with its own short-lived key and without Loore's cookies.
@MainActor
final class LiveCallNetwork: CallPhoneNetwork {
    private let api: APIClient
    /// What is not Loore's server: no cookies, and nothing written to the phone.
    private let outside: URLSession
    var appCloses = false
    /// INTRODUCED: iOS gives a closing app about five seconds.
    private static let closingWait = 3.0

    init(api: APIClient) {
        self.api = api
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.urlCache = nil
        outside = URLSession(configuration: config)
    }

    deinit { outside.invalidateAndCancel() }

    /// The phone's languages, best first and without the country: a hint for the
    /// transcription, as the browser's are (`live_call.hint_languages`).
    static func languages(_ preferred: [String] = Locale.preferredLanguages) -> String {
        var codes: [String] = []
        for tag in preferred {
            let code = String(tag.prefix { $0 != "-" && $0 != "_" }).lowercased()
            if !code.isEmpty, !codes.contains(code) { codes.append(code) }
        }
        return codes.prefix(4).enumerated().map { $0 == 0 ? $1 : "\($1);q=0.\(10 - $0)" }.joined(separator: ", ")
    }

    private func request(_ path: String, _ body: [String: JSONValue], timeout: TimeInterval) -> APIRequest {
        var request = APIRequest.json(.post, path, .object(body))
        request.timeout = timeout
        if path == CallPath.start || path == CallPath.secret {
            request.extraHeaders["Accept-Language"] = Self.languages()
        }
        return request
    }

    func post(_ path: String, _ body: [String: JSONValue], timeout: TimeInterval,
              _ done: @escaping @MainActor (CallAnswer) -> Void) {
        Task { done(await self.send(self.request(path, body, timeout: timeout))) }
    }

    /// Sent now, for as long as it may take; its answer changes nothing.
    func postLast(_ path: String, _ body: [String: JSONValue]) {
        guard !appCloses else {
            // Waited for here, on the main thread: the app is gone when this returns.
            let isSent = DispatchSemaphore(value: 0)
            api.session.dataTask(with: api.urlRequest(for: request(path, body, timeout: Self.closingWait))) { _, _, _ in
                isSent.signal()
            }.resume()
            _ = isSent.wait(timeout: .now() + Self.closingWait)
            return
        }
        // A locked phone keeps the app running for it.
        final class Token { var id = UIBackgroundTaskIdentifier.invalid }
        let token = Token()
        func finished() {
            guard token.id != .invalid else { return }
            UIApplication.shared.endBackgroundTask(token.id)
            token.id = .invalid
        }
        token.id = UIApplication.shared.beginBackgroundTask(withName: "loore.call.end") {
            MainActor.assumeIsolated { finished() }
        }
        Task {
            _ = await self.send(self.request(path, body, timeout: 25))
            finished()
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
        switch await file(url) {
        case .failed(let mayPass): return .failed(mayPass: mayPass)
        case .here(let data):
            // Beside the main thread: a long part takes longer than a picture on the screen.
            let decoded = await Task.detached(priority: .userInitiated) { CallSoundFile.samples(data) }.value
            return decoded.map { .samples($0) } ?? .failed(mayPass: false)
        }
    }

    /// The same for the line of a reply that the usual player says (`ReplyLine`), which loads
    /// it, too: not in Low Data Mode.
    func loadPoints(_ url: String) async -> SpeechPoints? {
        guard case .here(let data) = await file(url, isSpare: true) else { return nil }
        return await Task.detached(priority: .userInitiated) { SpeechPoints(data) }.value
    }

    private enum File { case here(Data), failed(mayPass: Bool) }

    private func file(_ url: String, isSpare: Bool = false) async -> File {
        do {
            let data: Data
            let http: HTTPURLResponse
            if url.hasPrefix("/") {
                var request = APIRequest(.get, url)
                request.isSpare = isSpare
                (data, http) = try await api.answer(for: request)
            } else {
                // Its own host: without Loore's cookies.
                guard let address = URL(string: url) else { return .failed(mayPass: false) }
                var request = URLRequest(url: address)
                request.allowsConstrainedNetworkAccess = !isSpare
                let (body, response) = try await outside.data(for: request)
                guard let response = response as? HTTPURLResponse else { return .failed(mayPass: true) }
                (data, http) = (body, response)
            }
            guard (200..<300).contains(http.statusCode) else {
                return .failed(mayPass: http.statusCode == 408 || http.statusCode == 429 || http.statusCode >= 500)
            }
            return .here(data)
        } catch {
            return .failed(mayPass: true)
        }
    }

    /// The times of a turn, with the difference between the two clocks (the web's
    /// `voiceTiming`). A failure changes nothing for the call.
    static func reportTiming(_ api: APIClient, _ replyId: Int, _ marks: [String: Double]) async {
        struct Clock: Decodable { var t: Double } // seconds
        var best: (rtt: Double, offset: Double)?
        for _ in 0..<3 {
            let asked = Date().timeIntervalSince1970 * 1000
            guard let server: Clock = try? await api.get(APIPath.voiceTimingClock, poll: true) else { return }
            let answered = Date().timeIntervalSince1970 * 1000
            if answered - asked < best?.rtt ?? .infinity {
                best = (answered - asked, server.t * 1000 - (asked + answered) / 2)
            }
        }
        guard let best else { return }
        _ = try? await api.data(for: .json(.post, APIPath.voiceTiming, .object([
            "node_id": .from(replyId), "marks": .object(marks.mapValues { .number($0) }),
            "offset_ms": .number(best.offset), "rtt_ms": .number(best.rtt),
        ])))
    }

    func follow(_ replyId: Int, _ news: @escaping @MainActor (CallStreamNews) -> Void) -> CallStream {
        let stream = LiveCallStream()
        stream.start(api: api, replyId: replyId, news: news)
        return stream
    }

    func socket(url: String, secret: String) -> CallSocket {
        LiveCallSocket(session: outside, url: url, secret: secret)
    }
}

/// `GET /api/call/reply/<id>` once: no reconnecting here (`CallReplyFollower`
/// opens it again when it breaks).
@MainActor
private final class LiveCallStream: CallStream {
    private var task: Task<Void, Never>?
    private var isCancelled = false

    func start(api: APIClient, replyId: Int, news: @escaping @MainActor (CallStreamNews) -> Void) {
        task = Task {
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
    private let waiting = OSAllocatedUnfairLock(initialState: 0)
    var unsent: Int { waiting.withLock { $0 } }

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

    func send(_ message: String) {
        let length = message.utf8.count
        waiting.withLock { $0 += length }
        task?.send(.string(message)) { [weak self, waiting] error in
            waiting.withLock { $0 -= length }
            guard error != nil else { return }
            Task { @MainActor in self?.closeNow() }
        }
    }

    func close() {
        guard !closed else { return }
        closed = true
        isOpen = false
        task?.cancel(with: .normalClosure, reason: nil)
    }

    /// Nobody holds it any more: an open connection costs money.
    deinit { task?.cancel() }

    private func closeNow() {
        guard !closed else { return }
        closed = true
        isOpen = false
        onClose?()
    }
}
