import Foundation

/// Why a request has no good answer: the server's status and words, or no
/// status when nothing came back.
struct CallFailure: Error, Equatable {
    var status: Int?
    var body: [String: JSONValue] = [:]

    var entryId: Int? { body["entry_id"]?.intValue }

    /// The server's word for a refusal: its `code`, or the 402's `error`.
    var code: String? {
        if let code = body["code"]?.stringValue { return code }
        guard let error = body["error"]?.stringValue, !error.contains(" ") else { return nil }
        return error
    }

    static let signedOutText = "You are signed out. Sign in again to go on."

    /// The server's own words, when it sent a sentence.
    var text: String? {
        if status == 401 { return Self.signedOutText }
        if let error = body["error"]?.stringValue, error.contains(" ") { return error }
        return body["message"]?.stringValue
    }

    /// Whether trying again may help: no answer, a busy server, a server error.
    /// A refusal that names the entry has kept what was said, and stays.
    var mayPass: Bool {
        guard let status else { return true }
        if entryId != nil { return false }
        return status == 408 || status == 429 || status >= 500
    }

    /// Not now and not later in this call: spending, AI usage, a waiting
    /// approval. Too many at once (429) passes, and so does a recording without
    /// words (422).
    var ends: Bool {
        guard let status else { return false }
        return status < 500 && ![408, 422, 429].contains(status)
    }
}

typealias CallAnswer = Result<[String: JSONValue], CallFailure>

/// The recording of an entry.
struct CallUpload {
    var callId: String
    var entryId: Int
    var file: Data
    /// Its words are wanted.
    var transcribe = false
    /// And an answer to them.
    var reply = true
    var silent = false
}

/// A reply's stream: `cancel` ends it, and nothing comes any more.
@MainActor
protocol CallStream: AnyObject {
    func cancel()
}

enum CallStreamNews {
    case open
    case event(type: String, data: String)
    /// It broke; `refused`: the server answered, but not with a stream.
    case closed(refused: Bool)
}

/// The connection to the transcription service. It opens at once; `onClose`
/// comes when it cannot, or when it breaks, not after `close()`.
@MainActor
protocol CallSocket: AnyObject {
    var isOpen: Bool { get }
    var onMessage: ((String) -> Void)? { get set }
    var onClose: (() -> Void)? { get set }
    func send(_ message: String)
    func close()
    /// Characters that `send` was given and that iOS has not taken yet, for the log. What it
    /// has taken can still wait in its own buffer, several seconds of sound.
    var unsent: Int { get }
}

extension CallSocket {
    var unsent: Int { 0 }
}

/// What a call needs of the network: Loore's server and the transcription.
/// Every answer comes on the main actor, and later than the question.
@MainActor
protocol CallNetwork: AnyObject {
    func post(_ path: String, _ body: [String: JSONValue], timeout: TimeInterval,
              _ done: @escaping @MainActor (CallAnswer) -> Void)
    /// The screen or the app closes: sent now, and waited for as long as it may.
    func postLast(_ path: String, _ body: [String: JSONValue])
    func upload(_ upload: CallUpload, _ done: @escaping @MainActor (CallAnswer) -> Void)
    func follow(_ replyId: Int, _ news: @escaping @MainActor (CallStreamNews) -> Void) -> CallStream
    func socket(url: String, secret: String) -> CallSocket
}

enum CallPath {
    /// The two that ask for a key to the transcription service.
    static let start = "/api/call/start"
    static let secret = "/api/call/secret"
    static let turn = "/api/call/turn"
    static let stop = "/api/call/stop"
    static let end = "/api/call/end"
    static let recording = "/api/call/recording"
    static func reply(_ id: Int) -> String { "/api/call/reply/\(id)" }
    static func audio(_ entryId: Int) -> String { "/api/call/entry/\(entryId)/audio" }
}

/// A short-lived key to the transcription service, made by Loore's server.
struct CallSecret: Equatable {
    var value: String
    var url: String
    /// Since when it is known here, when that was not now.
    var since: Double?
    /// The call it came with: the server gives it to nobody but that call's account.
    var callId: String?

    init(value: String, url: String, since: Double? = nil) {
        self.value = value
        self.url = url
        self.since = since
    }

    init?(_ json: JSONValue?) {
        guard let value = json?["value"]?.stringValue, let url = json?["url"]?.stringValue else { return nil }
        self.init(value: value, url: url)
    }
}

/// The last secret, for the next call. A secret opens connections for five
/// minutes, and an account gets so many in an hour; every press on Record is a
/// call, so the next one uses it again while it is good. One for each sign-in
/// (`CallController.signedOut`): an answer that comes after a sign-out must not
/// leave its secret to the next account.
@MainActor
final class CallSecretKept {
    /// INTRODUCED HEURISTIC (the web's): this long, so that a connection can still be opened.
    static let lasts = 3.0 * 60 * 1000

    private var secret: CallSecret?

    func keep(_ new: CallSecret?, of callId: String, now: Double) -> CallSecret? {
        secret = new
        secret?.since = now
        secret?.callId = callId
        return secret
    }

    func good(now: Double) -> CallSecret? {
        guard let since = secret?.since, now - since < Self.lasts else { return nil }
        return secret
    }
}

/// The end of a call as the server is told (the web's `endBody`).
struct CallEnd {
    var callId: String
    var key: String
    var text: String?
    var parentId: Int?
    var seconds: Double
    /// Something was said whose words are not known here.
    var recording: Bool
    /// Maybe something was, and live has no word of it.
    var unheard = false
    /// The recording that ran along: it has them.
    var session: String?

    var body: [String: JSONValue] {
        var body: [String: JSONValue] = ["call_id": .string(callId), "key": .string(key)]
        if let text, !text.isEmpty { body["text"] = .string(text) }
        if let parentId { body["parent_id"] = .from(parentId) }
        if seconds > 0 { body["seconds"] = .number(seconds) }
        if recording { body["recording"] = true }
        if unheard { body["unheard"] = true }
        if let session { body["session"] = .string(session) }
        return body
    }
}

/// What came of a turn.
struct CallTurnAnswer: Equatable {
    var refused = false
    var entryId: Int?
    var replyId: Int?
    /// The entry's words, when they came from its recording.
    var text: String?
    /// What follows it: the live time is used up.
    var then: CallThen?
    /// To Stop: the reply is Loore's closing turn, and its words may be said.
    var closing = false
    var aloud = false
    var message: String?
    var code: String?
    var ends = false

    static func refusal(_ failure: CallFailure) -> CallTurnAnswer {
        CallTurnAnswer(refused: true, entryId: failure.entryId, message: failure.text, code: failure.code,
                       ends: failure.ends)
    }
}

/// What a live call asks of Loore's server: the web's `call/server.js`.
@MainActor
struct CallServer {
    let network: CallNetwork
    let time: CallTime
    var kept = CallSecretKept()

    // INTRODUCED HEURISTIC (the web's): the waits between tries of a turn.
    // Without an answer at all it is tried until the call ends; a server that
    // answers with an error is asked this many times.
    static let turnRetry = [400.0, 1000, 2000, 4000, 8000]
    static let serverErrors = 4

    /// Known when the server has answered, or was waited for long enough. What is said until
    /// then is kept (`CallSession`). `isWanted`: false once nobody waits for it any more.
    func start(_ nodeId: Int?, isWanted: @escaping @MainActor () -> Bool = { true }) -> CallLater<CallStarting> {
        let starting = CallLater<CallStarting>()
        let timer = time.after(CallRules.startWithin) { starting.set(.slow) }
        func answered(_ answer: CallStarting) {
            timer.cancel()
            starting.set(answer)
        }
        askToStart(nodeId) { answer in
            guard case .slow = answer else { return answered(answer) }
            time.after(CallRules.startAgain) {
                guard !starting.isKnown, isWanted() else { return answered(.slow) }
                askToStart(nodeId, answered)
            }
        }
        return starting
    }

    private func askToStart(_ nodeId: Int?, _ done: @escaping @MainActor (CallStarting) -> Void) {
        let have = kept.good(now: time.now)
        var body: [String: JSONValue] = [:]
        if let nodeId { body["node_id"] = .from(nodeId) }
        if let have {
            body["have_secret"] = true
            body["secret_of"] = have.callId.map { .string($0) }
        }
        network.post(CallPath.start, body, timeout: 60) { answer in
            switch answer {
            case .failure(let failure): done(failure.status == nil ? .slow : .refused)
            case .success(let body):
                guard var start = CallStart(body) else { return done(.refused) }
                start.secret = start.secret.flatMap { kept.keep($0, of: start.callId, now: time.now) } ?? have
                done(.begun(start))
            }
        }
    }

    func freshSecret(_ callId: String, _ done: @escaping @MainActor (Result<CallSecret, CallFailure>) -> Void) {
        network.post(CallPath.secret, ["call_id": .string(callId)], timeout: 60) { answer in
            switch answer {
            case .success(let body):
                let secret = CallSecret(body["transcription"] ?? .object(body))
                guard let secret = kept.keep(secret, of: callId, now: time.now) else { return done(.failure(CallFailure())) }
                done(.success(secret))
            case .failure(let failure): done(.failure(failure))
            }
        }
    }

    /// What the running recording `session` holds from before its chunk `before`
    /// was said in `entryId`, which is answered: what comes now belongs under
    /// `parentId`. Known when it did (true) or could not be told.
    func letGo(callId: String, session: String, before: Int, entryId: Int?, parentId: Int?) -> CallLater<Bool> {
        let done = CallLater<Bool>()
        let body: [String: JSONValue] = [
            "call_id": .string(callId), "session": .string(session), "before": .from(before),
            "entry_id": .from(entryId), "parent_id": .from(parentId),
        ]
        func send(_ isLast: Bool) {
            network.post(CallPath.recording, body, timeout: 60) { answer in
                switch answer {
                case .success: done.set(true)
                case .failure(let failure) where failure.mayPass && !isLast: time.after(1000) { send(true) }
                case .failure: done.set(false)
                }
            }
        }
        send(false)
        return done
    }

    /// Sends one turn until the server has taken or refused it; the same key
    /// every time, so a repeated one makes nothing twice.
    /// - Parameters:
    ///   - onTrouble: a try has failed, another follows
    ///   - isTaken: whether something else has its words now
    func sendTurn(_ turn: [String: JSONValue], onTrouble: @escaping @MainActor () -> Void,
                  isTaken: @escaping @MainActor () -> Bool,
                  _ done: @escaping @MainActor (CallTurnAnswer) -> Void) {
        func attempt(_ i: Int, _ errors: Int) {
            network.post(CallPath.turn, turn, timeout: 20) { answer in
                switch answer {
                case .success(let body):
                    done(CallTurnAnswer(entryId: body["entry_id"]?.intValue, replyId: body["reply_id"]?.intValue,
                                        then: body["then"]?.stringValue.flatMap(CallThen.init),
                                        closing: body["closing"]?.boolValue == true,
                                        aloud: body["aloud"]?.boolValue == true,
                                        code: body["code"]?.stringValue))
                case .failure(let failure):
                    let errors = errors + (failure.status == nil ? 0 : 1)
                    if !failure.mayPass || errors >= Self.serverErrors { return done(.refusal(failure)) }
                    if isTaken() { return done(CallTurnAnswer(refused: true)) }
                    onTrouble()
                    time.after(Self.turnRetry[min(i, Self.turnRetry.count - 1)]) {
                        if isTaken() { return done(CallTurnAnswer(refused: true)) }
                        attempt(i + 1, errors)
                    }
                }
            }
        }
        attempt(0, 0)
    }

    /// Known when the server knows it.
    /// - Parameter ended: it was not the person's voice that stopped it
    func stopReply(_ replyId: Int, heard: Int, ended: Bool) -> CallLater<Bool> {
        let done = CallLater<Bool>()
        var body: [String: JSONValue] = ["reply_id": .from(replyId), "heard": .from(heard)]
        if ended { body["ended"] = true }
        network.post(CallPath.stop, body, timeout: 60) { answer in
            // Tried once more: it stops a model that costs money.
            guard case .failure(let failure) = answer, failure.mayPass else { return done.set(true) }
            time.after(1000) { network.post(CallPath.stop, body, timeout: 60) { _ in done.set(true) } }
        }
        return done
    }

    func endCall(_ end: CallEnd, _ done: @escaping @MainActor (CallAnswer) -> Void) {
        network.post(CallPath.end, end.body, timeout: 15, done)
    }

    func endCallNow(_ end: CallEnd) { network.postLast(CallPath.end, end.body) }

    /// Follows a reply as it is written and spoken, until it is over.
    func followReply(_ replyId: Int, _ onEvent: @escaping @MainActor (CallEvent) -> Void) -> CallReplyFollower {
        CallReplyFollower(replyId: replyId, network: network, time: time, onEvent)
    }
}

/// The web's `followReply`. A stream that broke is opened again, and the server
/// then tells everything from the start; what is known already changes nothing.
@MainActor
final class CallReplyFollower {
    // INTRODUCED HEURISTICS (the web's): a stream that says nothing for this
    // long is opened again; a reply that brings nothing new for this long won't
    // come, or won't go on. A stream the server refuses is tried this often,
    // once a second (a deploy takes some seconds).
    static let quietStream = 45000.0
    static let noReply = 150_000.0
    static let refusedStreams = 20

    private let replyId: Int
    private let network: CallNetwork
    private let time: CallTime
    private let onEvent: @MainActor (CallEvent) -> Void
    private var stream: CallStream?
    private var timer: CallTimer?
    private var isOver = false
    private var last: Double
    private var newsAt: Double
    private var isClosed = false
    private var refused = 0
    private var wasRefused = false
    private var told: Set<String> = []
    private var opened = 0

    init(replyId: Int, network: CallNetwork, time: CallTime,
         _ onEvent: @escaping @MainActor (CallEvent) -> Void) {
        self.replyId = replyId
        self.network = network
        self.time = time
        self.onEvent = onEvent
        last = time.now
        newsAt = time.now
        timer = time.every(500) { [weak self] in self?.look() }
        open()
    }

    func stop() {
        isOver = true
        timer?.cancel()
        stream?.cancel()
        stream = nil
    }

    private func open() {
        stream?.cancel()
        last = time.now
        isClosed = false
        opened += 1
        let number = opened
        stream = network.follow(replyId) { [weak self] news in
            guard let self, !self.isOver, number == self.opened else { return }
            self.take(news)
        }
    }

    private func take(_ news: CallStreamNews) {
        switch news {
        case .open:
            last = time.now
            refused = 0
        case .closed(let refused):
            isClosed = true
            wasRefused = refused
        case .event(let type, let data):
            guard let event = Self.event(type, data, replyId) else { return }
            last = time.now
            if told.insert(data).inserted { newsAt = time.now }
            if ["listening", "done", "failed"].contains(type) { stop() }
            onEvent(event)
        }
    }

    private func look() {
        guard !isOver else { return }
        let quiet = time.now - last
        if time.now - newsAt > Self.noReply || refused >= Self.refusedStreams {
            stop()
            onEvent(.failed(replyId: replyId, error: nil))
        } else if isClosed ? quiet > 1000 : quiet > Self.quietStream {
            if isClosed, wasRefused { refused += 1 }
            open()
        }
    }

    static func event(_ type: String, _ data: String, _ replyId: Int) -> CallEvent? {
        let json = (try? JSONDecoder().decode(JSONValue.self, from: Data(data.utf8))) ?? .null
        let text = json["text"]?.stringValue
        let isAtStop = json["at_stop"]?.boolValue == true
        switch type {
        case "text": return .text(replyId: replyId, text: text ?? "", atStop: isAtStop)
        case "part":
            guard let index = json["index"]?.intValue, let url = json["url"]?.stringValue else { return nil }
            return .part(replyId: replyId, index: index, url: url, seconds: json["seconds"]?.doubleValue,
                         text: text ?? "")
        case "listening": return .listening(replyId: replyId, untilStop: json["until_stop"]?.boolValue == true)
        case "done":
            return .done(replyId: replyId, text: text, speech: json["speech"]?.boolValue ?? true, atStop: isAtStop)
        case "failed": return .failed(replyId: replyId, error: json["error"]?.stringValue)
        default: return nil
        }
    }
}
