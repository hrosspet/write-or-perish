import Foundation
#if canImport(Loore)
@testable import Loore
#endif

/// Time that passes only when the test says so.
@MainActor
final class SimulatedTime: CallTime {
    private struct Waiting {
        var at: Double
        var order: Int
        var timer: CallTimer
        var then: @MainActor () -> Void
    }

    private(set) var now = 1.8e12
    private var waiting: [Waiting] = [] // the next one last
    private var order = 0

    @discardableResult
    func after(_ ms: Double, _ then: @escaping @MainActor () -> Void) -> CallTimer {
        let next = Waiting(at: now + max(0, ms), order: order, timer: CallTimer(), then: then)
        order += 1
        // From the end: most of them are soon.
        var i = waiting.count
        while i > 0, waiting[i - 1].at <= next.at { i -= 1 }
        waiting.insert(next, at: i)
        return next.timer
    }

    func pass(_ ms: Double) {
        let until = now + ms
        while let next = waiting.last, next.at <= until {
            waiting.removeLast()
            now = max(now, next.at)
            if !next.timer.isCancelled { next.then() }
        }
        now = until
    }

    /// The phone sleeps: what waits comes only when it is awake again.
    func sleep(_ ms: Double) { now += ms }
}

/// A whole call without a phone: the app's side as it is (session, engine,
/// transcriber, recordings, server) against a simulated person, microphone,
/// recording that runs along, transcription, Loore server and loudspeaker, with
/// everything that can break. The web's `call/simulation.js`, with a phone's own troubles beside: another
/// network, and a microphone that goes away. Every spoken word carries its number
/// in its sound, so that each can be looked for in the thread afterwards.
@MainActor
final class CallSimulation {
    struct Options {
        /// Not: a few words now and then, whatever Loore does. True: whole
        /// sentences with breaths in them, the next ones after Loore has answered.
        var conversation = false
        var transcriptionFails = true
        var networkFails = true
        var mutes = true
        /// The phone changes its network, and a phone call takes the microphone.
        var phoneTroubles = true
        var leaves = false // the screen closes, instead of Stop
        var listening = 0.15
        /// Of these: that it was asked to only listen.
        var untilStop = 0.1
        var failed = 0.08
        var lateFinal = 0.05
        /// A conversation that goes on for so many ms, with much interrupting; then
        /// the live time is used up.
        var lively: Double?
        /// Turns that may go on with the last answer (`reflection_live.AGAIN_AFTER`).
        var again = 8
        /// The start is refused.
        var startFails = false
        /// Ms the server may take to answer the start; nil: it answers at once.
        var startsWithin: Double?
    }

    struct Result {
        var problems: [String]
        var log: [String]
        var waits: [Double]
        var turns: Int
        var dropped: Int
        var outcomes: [CallOutcome]
        /// After the live time was used up: turns that went on with the last answer.
        var again: Int
        /// The lines for the recording's log.
        var notes: [String]
    }

    private static let rate = Double(CallVoice.rate)
    private static let frameMs = CallVoice.frameMs
    private static let wordFrames = 22
    private static let wordMs = Double(wordFrames) * frameMs
    private static let heardFrames = 12 // of a word; with fewer it is not understood
    private static let mark: Int16 = 32001 // the next sample is a word's number
    private static let chunkMs = 15000.0 // of the running recording

    // MARK: Chance, always the same for the same seed

    private var seed: UInt32
    private func random() -> Double {
        seed = seed &+ 0x6D2B79F5
        var t = (seed ^ (seed >> 15)) &* (1 | seed)
        t = (t &+ ((t ^ (t >> 7)) &* (61 | t))) ^ t
        return Double(t ^ (t >> 14)) / 4294967296
    }
    private func between(_ a: Double, _ b: Double) -> Double { a + random() * (b - a) }
    private func chance(_ share: Double) -> Bool { random() < share }
    private func upTo(_ n: Int) -> Int { Int(random() * Double(n)) }

    // MARK: Words

    private struct Word {
        var id: Int
        var from: Double
        var first: Bool
        var last: Bool
        var frames = 0
    }

    private static let syllables = ["ba", "ko", "mi", "tu", "re", "sha", "lo", "ni", "pe", "gu", "va", "zo", "di"]
    private static func name(_ id: Int) -> String { "\(syllables[id % syllables.count])\(id)" }
    private static let numbered = try! NSRegularExpression(pattern: "[a-z]+(\\d+)")
    private static func numbers(in text: String) -> [Int] {
        let ns = text as NSString
        return numbered.matches(in: text, range: NSRange(location: 0, length: ns.length))
            .compactMap { Int(ns.substring(with: $0.range(at: 1))) }
    }

    private struct Heard {
        var id: Int
        var frames = 0
        var end = 0
    }

    private static func words(in samples: [Int16]) -> [Heard] {
        var found: [Heard] = []
        for at in stride(from: 0, to: samples.count - 1, by: CallVoice.frame) where samples[at] == mark {
            let id = Int(samples[at + 1])
            let i = found.firstIndex { $0.id == id } ?? {
                found.append(Heard(id: id))
                return found.count - 1
            }()
            found[i].frames += 1
            found[i].end = at + CallVoice.frame
        }
        return found.filter { $0.frames >= heardFrames }
    }

    private static func samples(_ data: Data) -> [Int16] {
        [Int16](unsafeUninitializedCapacity: data.count / 2) { buffer, count in
            count = data.copyBytes(to: buffer) / 2
        }
    }

    // MARK: The transcription, with the times measured with the real model

    /// It understands 3.7 times as fast as people speak, from 0.5 s after a
    /// segment's first sound. A word is written when the next one was heard; the
    /// last one, with its full stop, only after the commit.
    private final class Item {
        let id: String
        let startsAt: Double
        var sound: [Int16] = []
        var understood = 0.0
        var told = 0
        var committedAt: Double?
        var falseStop: Bool?
        var timer: CallTimer?
        init(id: String, startsAt: Double) {
            self.id = id
            self.startsAt = startsAt
        }
    }

    private final class Socket: CallSocket {
        var onMessage: ((String) -> Void)?
        var onClose: (() -> Void)?
        var isOpen = false
        var isClosed = false
        var isDead = false
        var item: Item?
        private unowned let world: CallSimulation

        init(_ world: CallSimulation) {
            self.world = world
            isDead = world.serviceIsSilent
            world.sockets.append(self)
            world.later(world.between(80, 400)) { [self] in
                if isClosed || isDead { return }
                if world.serviceIsSilent { isDead = true; return }
                if !world.serviceIsUp { return lose() }
                isOpen = true
                say(["type": "session.created"])
            }
        }

        func say(_ message: [String: JSONValue]) {
            guard isOpen, !isDead, let data = try? JSONEncoder().encode(JSONValue.object(message)) else { return }
            onMessage?(String(decoding: data, as: UTF8.self))
        }

        func lose() {
            if isClosed { return }
            let told = onClose
            close()
            told?()
        }

        func close() {
            isClosed = true
            isOpen = false
            world.sockets.removeAll { $0 === self }
        }

        func send(_ message: String) {
            let json = try? JSONDecoder().decode(JSONValue.self, from: Data(message.utf8))
            switch json?["type"]?.stringValue {
            case "input_audio_buffer.append":
                world.append(Data(base64Encoded: json?["audio"]?.stringValue ?? "") ?? Data(), to: self)
            case "input_audio_buffer.commit": world.commit(self)
            default: break
            }
        }
    }

    private var sockets: [Socket] = []
    private var serviceIsUp = true
    private var serviceIsSilent = false
    private var items = 0

    private func append(_ audio: Data, to socket: Socket) {
        if socket.isDead { return }
        let item = socket.item ?? {
            items += 1
            let new = Item(id: "i\(items)", startsAt: time.now + 500)
            socket.item = new
            new.timer = time.every(50) { [unowned self] in understand(new, socket) }
            return new
        }()
        item.sound += Self.samples(audio)
    }

    private func commit(_ socket: Socket) {
        if socket.isDead { return }
        guard let item = socket.item else {
            later(50) { socket.say(["type": "error", "error": ["code": "input_audio_buffer_commit_empty"]]) }
            return
        }
        socket.item = nil
        item.committedAt = time.now + between(250, 350) + (chance(options.lateFinal) ? between(1500, 5000) : 0)
        socket.say(["type": "input_audio_buffer.committed", "item_id": .string(item.id)])
    }

    private func understand(_ item: Item, _ socket: Socket) {
        if !socket.isOpen || socket.isDead { item.timer?.cancel(); return }
        if time.now < item.startsAt { return }
        item.understood = min(Double(item.sound.count), item.understood + 3.7 * Self.rate * 0.05)
        let words = Self.words(in: item.sound)
        let isDone = item.committedAt.map { time.now >= $0 && item.understood == Double(item.sound.count) } ?? false
        let ready = isDone ? words.count
            : words.dropLast().filter { Double($0.end) + 0.25 * Self.rate <= item.understood }.count
        let text = words.enumerated().map { i, heard -> String in
            let word = spoken[heard.id - 1]
            let stop = word.last || (i == words.count - 1 && item.falseStop == true)
            return (i == 0 && !word.first ? "xe\(heard.id)" : Self.name(heard.id)) + (stop ? "." : "")
        }
        while item.told < ready {
            socket.say(["type": "conversation.item.input_audio_transcription.delta", "item_id": .string(item.id),
                        "delta": .string((item.told > 0 ? " " : "") + text[item.told])])
            item.told += 1
        }
        if item.committedAt == nil, item.falseStop == nil { item.falseStop = chance(0.6) }
        guard isDone else { return }
        item.timer?.cancel()
        later(between(250, 450)) { [self] in
            note("HEARD", "\(item.id) \(text.joined(separator: " "))")
            socket.say(["type": "conversation.item.input_audio_transcription.completed", "item_id": .string(item.id),
                        "transcript": .string(text.joined(separator: " "))])
        }
    }

    // MARK: Loore's server

    /// `deaf`: it does what it is asked, and its answer is lost.
    private enum ServerIs: String { case up, gone, hangs, broken, deaf }

    private struct Entry {
        var id: Int
        var text: String
        var parent: Int?
        var waits = false
    }

    private final class Reply {
        let id: Int
        let entryId: Int
        var events: [(type: String, data: String)] = []
        var streams: [Stream] = []
        var isStopped = false
        var isUnheard = false
        var isDone = false
        init(id: Int, entryId: Int) {
            self.id = id
            self.entryId = entryId
        }
    }

    private final class Stream: CallStream {
        let news: @MainActor (CallStreamNews) -> Void
        var told = 0
        var isOpen = false
        var isOver = false
        init(_ news: @escaping @MainActor (CallStreamNews) -> Void) { self.news = news }
        func cancel() { isOver = true }
        func lose(refused: Bool) {
            if isOver { return }
            isOver = true
            news(.closed(refused: refused))
        }
    }

    private var serverIs = ServerIs.up
    private var newest = 100
    private var entries: [Entry] = []
    private var answers: [String: [String: JSONValue]] = [:]
    private var replies: [Int: Reply] = [:]
    private var requests: [(at: Double, path: String)] = []
    /// The recording that runs along: its chunks (each frame's word), the entry it
    /// belongs to.
    private struct Recording {
        var isOn = true
        var chunks: [Int: [Int]] = [:]
        var gone = 0
        var link: Int?
        var parent: Int? = 5
    }
    private var recording = Recording()
    private var finalKey: String? // of the turn that Stop sent
    private var closings = 0 // those without words
    private var then: Int? // the entry the live time ended with
    private var again = 0

    private func newNode() -> Int { newest += 1; return newest }

    private func newReply(_ entryId: Int) -> Int {
        let reply = Reply(id: newNode(), entryId: entryId)
        replies[reply.id] = reply
        func say(_ type: String, _ data: JSONValue) {
            if reply.isStopped { return }
            reply.events.append((type, (try? JSONEncoder().encode(data)).map { String(decoding: $0, as: UTF8.self) } ?? ""))
            reply.streams.forEach { flush($0, reply) }
        }
        let kind = random()
        var at = between(900, 2200)
        if kind < options.listening {
            let isUntilStop = chance(options.untilStop)
            later(at) { say("listening", isUntilStop ? ["until_stop": true] : [:]) }
        } else if kind < options.listening + options.failed {
            later(at) { say("failed", ["error": "Loore failed here."]) }
        } else {
            let parts = (0..<1 + upTo(3)).map { "Reply \(reply.id) part \($0) says something calm." }
            let text = JSONValue.string(parts.joined(separator: " "))
            later(at) { say("text", ["text": text]) }
            for (index, part) in parts.enumerated() {
                at += between(500, 1500)
                later(at) {
                    say("part", ["index": .from(index), "url": .string("/m/\(reply.id)/\(index)"),
                                 "seconds": 2, "text": .string(part)])
                }
            }
            later(at + between(20, 300)) {
                reply.isDone = !reply.isStopped
                say("done", ["text": text, "speech": true])
            }
        }
        return reply.id
    }

    private func flush(_ stream: Stream, _ reply: Reply) {
        while stream.isOpen, !stream.isOver, isThere, stream.told < reply.events.count {
            let event = reply.events[stream.told]
            stream.told += 1
            stream.news(.event(type: event.type, data: event.data))
        }
    }

    private var isThere: Bool { serverIs == .up || serverIs == .deaf }
    private func index(of entry: Int?) -> Int? { entries.firstIndex { $0.id == entry } }
    private func replaceReply(_ entry: Int?) {
        replies.values.filter { $0.entryId == entry }.forEach { ($0.isStopped, $0.isUnheard) = (true, true) }
    }
    /// Whether Stop brings Loore's closing turn (`live_call_closing.is_closing`).
    private var isClosing: Bool {
        replies.values.contains { !$0.isUnheard && $0.events.contains { $0.type == "text" } }
    }

    /// What the recording holds, joined with the entry it belongs to
    /// (`live_call_turns.words_of_recording`).
    private func finalize() {
        guard recording.isOn else { return }
        recording.isOn = false
        finalKey = "the recording"
        let frames = recording.chunks.sorted { $0.key < $1.key }.flatMap(\.value)
        var heard: [Int] = []
        for id in frames where !heard.contains(id) && frames.filter({ $0 == id }).count >= Self.heardFrames {
            heard.append(id)
        }
        note("FINALIZED", "link \(recording.link ?? 0) under \(recording.parent ?? 0) \(heard)")
        func write(_ words: [Int], _ parent: Int?) {
            if words.isEmpty { return }
            entries.append(Entry(id: newNode(), text: words.map(Self.name).joined(separator: " "), parent: parent))
        }
        guard let i = index(of: recording.link) else { return write(heard, recording.parent) }
        let known = Self.numbers(in: entries[i].text)
        if let answer = replies.values.first(where: { $0.entryId == entries[i].id && !$0.isStopped }), answer.isDone {
            return write(heard.filter { !known.contains($0) }, answer.id)
        }
        replaceReply(entries[i].id)
        entries[i].text = (known.filter { !heard.contains($0) } + heard).map(Self.name).joined(separator: " ")
        entries[i].waits = false
    }

    private func takeTurn(_ body: [String: JSONValue]) -> [String: JSONValue] {
        let text = body["text"]?.stringValue ?? ""
        let isRecording = body["recording"]?.boolValue == true
        let isFinal = body["final"]?.boolValue == true
        var id = body["replaces"]?.intValue
            ?? body["after"]?.stringValue.flatMap { answers[$0]?["entry_id"]?.intValue }
        if let i = index(of: id) {
            replaceReply(id)
            entries[i].text = text
        } else {
            id = newNode()
            entries.append(Entry(id: id!, text: text, parent: body["parent_id"]?.intValue))
        }
        if isRecording, let i = index(of: id) { entries[i].waits = true }
        if body["session"] != nil, recording.isOn {
            recording.link = id
            if isFinal { recording.isOn = false }
        }
        if isFinal { finalKey = body["key"]?.stringValue }
        if then != nil { again += 1 }
        let replyId = isRecording ? nil : newReply(id!)
        var answer: [String: JSONValue] = ["entry_id": .from(id), "reply_id": .from(replyId)]
        if isFinal { (answer["closing"], answer["aloud"]) = (.bool(isClosing), true) }
        if let lively = options.lively, !isFinal, time.now - beganAt > lively {
            answer["then"] = "record"
            then = then ?? id
        }
        note("TURN", "\(id!) reply \(replyId ?? 0) \(text)\(isRecording ? " + recording" : "")\(isFinal ? " final" : "")")
        return answer
    }

    /// Stop, and nothing is unanswered.
    private func takeStop(_ body: [String: JSONValue]) -> [String: JSONValue] {
        finalKey = body["key"]?.stringValue
        recording.isOn = false
        closings += 1
        let id = isClosing ? newNode() : nil
        note("CLOSES", "\(id ?? 0)")
        return ["entry_id": .null, "reply_id": .from(id), "closing": .bool(id != nil), "aloud": .bool(id != nil)]
    }

    private func takeEnd(_ body: [String: JSONValue]) -> [String: JSONValue] {
        let text = body["text"]?.stringValue
        let isRecording = body["recording"]?.boolValue == true
        let parent = body["parent_id"]?.intValue
        let isUnheard = body["unheard"]?.boolValue == true || entries.isEmpty
        let isUnsent = text != nil || isRecording
        let isOn = recording.isOn
        if isOn, isUnheard, !isUnsent {
            if let parent { recording.parent = parent }
            note("END", "the recording is left")
            return ["entry_id": .null, "recording": true]
        }
        if isOn, !isUnsent { recording.isOn = false }
        if isOn, isUnsent, !recording.chunks.isEmpty {
            if let parent { recording.parent = parent }
            note("END", "the recording is left; \(text ?? "")")
            return ["entry_id": .null, "recording": true]
        }
        var id: Int?
        if isUnsent {
            if let last = entries.last, last.text == text, last.parent == parent {
                id = last.id
            } else {
                id = newNode()
                entries.append(Entry(id: id!, text: text ?? "", parent: parent, waits: isRecording))
            }
        }
        if isOn, isUnsent { recording.link = id }
        note("END", "\(id ?? 0) \(text ?? "")\(isRecording ? " + recording" : "") under \(parent ?? 0)")
        return ["entry_id": .from(id)]
    }

    private func answer(_ path: String, _ body: [String: JSONValue]) -> CallAnswer {
        let key = body["key"]?.stringValue ?? ""
        if let given = answers[key] { return .success(given) }
        var answer: [String: JSONValue] = [:]
        switch path {
        case CallPath.start:
            if options.startFails { return .failure(CallFailure(status: 503)) }
            return .success(["call_id": "c", "parent_id": 5, "transcription": ["value": "s", "url": "wss://x"]])
        case CallPath.secret: return .success(["value": "s", "url": "wss://x"])
        case CallPath.recording:
            guard recording.isOn else { return .failure(CallFailure(status: 404)) }
            let before = body["before"]?.intValue ?? 0
            recording.gone = max(recording.gone, before)
            recording.chunks = recording.chunks.filter { $0.key >= before }
            recording.parent = body["parent_id"]?.intValue
            if recording.link == body["entry_id"]?.intValue { recording.link = nil }
            note("LETS GO", "before \(before) of \(body["entry_id"]?.intValue ?? 0)")
        case CallPath.turn:
            let isEmpty = body["text"]?.stringValue?.isEmpty != false && body["recording"] == nil
            if isEmpty, body["final"] == nil {
                return .failure(CallFailure(status: 400, body: ["error": "There are no words.", "code": "empty"]))
            }
            if finalKey != nil { return .failure(CallFailure(status: 404, body: ["code": "call_over"])) }
            if then != nil, body["final"] == nil, again >= options.again {
                note("LIVE OVER")
                return .failure(CallFailure(status: 409, body: ["code": "live_over"]))
            }
            answer = isEmpty ? takeStop(body) : takeTurn(body)
        case CallPath.stop:
            let reply = replies[body["reply_id"]?.intValue ?? 0]
            reply?.isStopped = true
            reply?.isUnheard = body["heard"]?.intValue ?? 0 == 0
        case CallPath.end: answer = takeEnd(body)
        default: break
        }
        if !key.isEmpty { answers[key] = answer }
        return .success(answer)
    }

    // MARK: The recording that runs along

    /// Its chunks go out as `ChunkUploader` sends them: five tries, and what is still
    /// on the phone then again when the network is back.
    private final class Tape: CallAlong {
        unowned let world: CallSimulation
        let sessionId = "rec"
        var isOn = true
        var frames: [Int] = []
        private var number = 0
        private var since = 0.0
        private var pending = 0
        private var failed: [(Int, [Int])] = []
        private var waiting: [CallLater<Bool>] = []
        var isDiscarded = false
        init(_ world: CallSimulation) { self.world = world }

        func hear(_ word: Int?) {
            if let word { frames.append(word) }
            since += CallSimulation.frameMs
            if since >= CallSimulation.chunkMs { cut() }
        }

        func cut() {
            if since > 0 {
                upload(number, frames, 0)
                number += 1
            }
            frames = []
            since = 0
        }

        private func upload(_ index: Int, _ frames: [Int], _ i: Int) {
            if i == 0 { pending += 1 }
            let isThere = world.isThere
            world.later(isThere ? world.between(100, 500) : 200) { [self] in
                if isThere, world.isThere {
                    if world.recording.isOn, index >= world.recording.gone { world.recording.chunks[index] = frames }
                    if world.serverIs == .up { return settled() }
                }
                guard i < 4 else {
                    failed.append((index, frames))
                    return settled()
                }
                world.later([2000, 4000, 8000, 16000][i]) { self.upload(index, frames, i + 1) }
            }
        }

        private func settled() {
            pending -= 1
            guard pending == 0 else { return }
            let told = waiting
            waiting = []
            told.forEach { $0.set(true) }
        }

        func retry() {
            let again = failed
            failed = []
            again.forEach { upload($0.0, $0.1, 0) }
        }

        func next() -> CallLater<Int> {
            cut()
            return CallLater(number)
        }
        func stop() -> CallLater<Bool> {
            if isOn {
                isOn = false
                cut()
            }
            return CallLater(true)
        }
        func saved() -> CallLater<Bool> {
            cut()
            if pending == 0 { return CallLater(true) }
            let later = CallLater<Bool>()
            waiting.append(later)
            return later
        }
        func discard() { isDiscarded = true }
    }

    /// The network between the app and the two servers.
    private final class Network: CallNetwork {
        unowned let world: CallSimulation
        init(_ world: CallSimulation) { self.world = world }

        private func isBroken(_ timeout: Double, _ done: @escaping @MainActor (CallAnswer) -> Void) -> Bool {
            switch world.serverIs {
            case .up, .deaf: return false
            case .gone: world.later(world.between(5, 200)) { done(.failure(CallFailure())) }
            case .hangs: world.later(timeout * 1000) { done(.failure(CallFailure())) }
            case .broken: world.later(world.between(20, 200)) { done(.failure(CallFailure(status: 502))) }
            }
            return true
        }

        func post(_ path: String, _ body: [String: JSONValue], timeout: TimeInterval,
                  _ done: @escaping @MainActor (CallAnswer) -> Void) {
            world.requests.append((world.time.now, path))
            if isBroken(min(timeout, 20), done) { return }
            let slowest = path == CallPath.start ? world.options.startsWithin : nil
            let ms = slowest.map { world.between(0, $0) } ?? world.between(60, 500)
            if slowest != nil { world.later(ms) { [world] in world.note("STARTED") } }
            let answer = world.answer(path, body)
            world.later(ms) { [world] in done(world.serverIs == .deaf ? .failure(CallFailure()) : answer) }
        }

        func postLast(_ path: String, _ body: [String: JSONValue]) {
            if world.isThere { _ = world.answer(path, body) }
        }

        func upload(_ upload: CallUpload, _ done: @escaping @MainActor (CallAnswer) -> Void) {
            world.requests.append((world.time.now, "recording"))
            if isBroken(15, done) { return }
            guard upload.transcribe else {
                world.later(300) { done(.success(["entry_id": .from(upload.entryId)])) }
                return
            }
            let words = CallSimulation.words(in: CallSimulation.samples(upload.file.dropFirst(44)))
            let text = words.map { CallSimulation.name($0.id) }.joined(separator: " ")
            guard !text.isEmpty, let i = world.entries.firstIndex(where: { $0.id == upload.entryId }) else {
                world.later(1000) {
                    done(.failure(CallFailure(status: 422, body: [
                        "error": "No words here.", "entry_id": .from(upload.entryId), "code": "no_words"])))
                }
                return
            }
            // What the entry says that is not in the recording stays before it.
            let heard = CallSimulation.numbers(in: text)
            let stays = CallSimulation.numbers(in: world.entries[i].text).filter { !heard.contains($0) }
            if world.entries[i].waits {
                world.entries[i].text = (stays.map(CallSimulation.name) + [text]).joined(separator: " ")
                world.entries[i].waits = false
            }
            let started = world.replies.values.first { $0.entryId == upload.entryId && !$0.isStopped }
            let replyId = !upload.reply ? nil : started?.id ?? (world.finalKey == nil ? world.newReply(upload.entryId) : nil)
            world.note("TRANSCRIBED", "\(upload.entryId) \(text)")
            world.later(world.between(1000, 3000)) { [world] in
                if world.serverIs == .deaf { return done(.failure(CallFailure())) }
                done(.success(["entry_id": .from(upload.entryId), "text": .string(text), "reply_id": .from(replyId)]))
            }
        }

        func follow(_ replyId: Int, _ news: @escaping @MainActor (CallStreamNews) -> Void) -> CallStream {
            let stream = Stream(news)
            world.later(world.isThere ? 50 : 100) { [world] in
                if stream.isOver { return }
                guard world.isThere else { return stream.lose(refused: world.serverIs == .broken) }
                stream.isOpen = true
                news(.open)
                guard let reply = world.replies[replyId] else { return }
                reply.streams.append(stream)
                world.flush(stream, reply)
            }
            return stream
        }

        func socket(url: String, secret: String) -> CallSocket { Socket(world) }
    }

    // MARK: The loudspeaker

    private final class Player: CallVoicePlaying {
        struct Part {
            var isReady = false
            var length: Double
        }
        final class Sound {
            let id: Int
            var parts: [Part?] = []
            var isBegun = false
            var isOut = false
            var isHeld = false
            var part = 0
            var at = 0.0
            init(_ id: Int) { self.id = id }
        }

        unowned let world: CallSimulation
        var onSounding: ((Int) -> Void)?
        var onHeard: ((Int, Int) -> Void)?
        var sound: Sound?
        var endedAt = 0.0
        init(_ world: CallSimulation) { self.world = world }

        func load(replyId: Int, index: Int, url: String) {
            let sound = sound.flatMap { $0.id == replyId ? $0 : nil } ?? Sound(replyId)
            self.sound = sound
            while sound.parts.count <= index { sound.parts.append(nil) }
            sound.parts[index] = Part(length: world.between(1500, 3500))
            world.later(world.between(60, 300)) { sound.parts[index]?.isReady = true }
        }
        func begin(_ replyId: Int) {
            guard let sound, sound.id == replyId, !sound.isBegun else { return }
            sound.isBegun = true
            world.begins.append(world.time.now)
            world.note("BEGIN", "\(replyId)")
        }
        func step() {
            guard let sound, sound.isBegun, !sound.isHeld, sound.part < sound.parts.count,
                  let part = sound.parts[sound.part], part.isReady else { return }
            if !sound.isOut {
                sound.isOut = true
                onSounding?(sound.id)
            }
            endedAt = world.time.now
            sound.at += CallSimulation.frameMs
            if sound.at < part.length { return }
            sound.part += 1
            sound.at = 0
            onHeard?(sound.id, sound.part - 1)
        }
        func quieter() {}
        func hold() { if let sound, sound.isOut { sound.isHeld = true } }
        func louder() {
            guard let sound, sound.isHeld else { return }
            sound.isHeld = false
            sound.at = max(0, sound.at - 600)
        }
        func silence() { sound = nil }
        func position() -> CallPosition? {
            guard let sound, sound.isOut else { return nil }
            let part = sound.part < sound.parts.count ? sound.parts[sound.part] : nil
            return CallPosition(part: min(sound.part, sound.parts.count - 1), share: part.map { sound.at / $0.length } ?? 1)
        }
        var isSounding: Bool { sound?.isOut ?? false }
        func latest(_ count: Int) -> [Float] { [] }
        func close() { sound = nil }
    }

    // MARK: The call

    let time = SimulatedTime()
    private let options: Options
    private let beganAt: Double
    private var log: [String] = []
    private var spoken: [Word] = []
    private var begins: [Double] = []

    init(seed: Int, options: Options = Options()) {
        self.seed = UInt32(truncatingIfNeeded: seed * 7919 + 13)
        self.options = options
        beganAt = time.now
    }

    private func later(_ ms: Double, _ then: @escaping @MainActor () -> Void) { _ = time.after(ms, then) }
    private func note(_ what: String, _ data: String = "") {
        log.append(String(format: "%.2f ", (time.now - beganAt) / 1000) + "\(what) \(data)")
    }

    private func say(at start: Double, _ count: Int, isSentence: Bool, pauseAfter: (Int) -> Double) -> Double {
        var from = start
        for i in 0..<count {
            spoken.append(Word(id: spoken.count + 1, from: from, first: i == 0, last: isSentence && i == count - 1))
            from += Self.wordMs + (i < count - 1 ? pauseAfter(i) : 0)
        }
        return from
    }

    private func about(_ middle: Double, _ spread: Double) -> Double {
        middle * exp(spread * sqrt(-2 * log1p(-random())) * cos(2 * .pi * random()))
    }

    private func sayExchange(_ at: Double) -> (from: Double, until: Double) {
        var from = at
        let sentences = 1 + upTo(4)
        for i in 0..<sentences {
            let count = 5 + upTo(9)
            let breath = chance(0.35) ? 1 + upTo(count - 2) : -1
            from = say(at: from, count, isSentence: true) {
                $0 == breath ? min(1300, max(300, about(600, 0.4))) : 40
            }
            if i < sentences - 1 { from += min(2000, max(300, about(700, 0.45))) }
        }
        return (at, from)
    }

    func run() -> Result {
        var plan: [(at: Double, what: () -> Void)] = []
        var exchanges: [(from: Double, until: Double)] = []
        var endAt = Double.infinity
        if options.conversation || options.lively != nil {
            exchanges.append(sayExchange(800))
        } else {
            var at = 600.0
            for _ in 0..<2 + upTo(6) {
                at = say(at: at, 1 + upTo(6), isSentence: chance(0.5)) { _ in
                    chance(0.15) ? between(150, 550) : 40
                }
                at += chance(0.5) ? between(400, 3000) : between(3000, 11000)
            }
            let until = spoken.last!.from + Self.wordMs
            endAt = chance(0.35) ? between(until * 0.3, until) : until + between(0, 9000)
        }

        func breaks(_ kinds: [() -> Void], _ up: @escaping () -> Void) {
            let last = min(endAt, 60000) + 5000
            var at = between(0, 15000)
            while at < last {
                let ms = chance(0.5) ? between(200, 3000) : between(3000, 25000)
                plan.append((at, kinds[upTo(kinds.count)]))
                plan.append((at + ms, up))
                at += ms + between(3000, 30000)
            }
        }
        func service(_ up: Bool, _ silent: Bool) {
            note("TRANSCRIPTION", silent ? "silent" : up ? "up" : "closes")
            serviceIsUp = up
            serviceIsSilent = silent
            if silent { sockets.forEach { $0.isDead = true } } else if !up { sockets.forEach { $0.lose() } }
        }
        let tape = Tape(self)
        func server(_ how: ServerIs) {
            note("SERVER", how.rawValue)
            serverIs = how
            if how == .up { return tape.retry() }
            for reply in replies.values {
                let streams = reply.streams
                reply.streams = []
                streams.forEach { $0.lose(refused: false) }
            }
        }
        if options.transcriptionFails, chance(0.6) {
            breaks([{ service(false, false) }, { service(true, true) }], { service(true, false) })
        }
        if options.networkFails, chance(0.5) {
            breaks([{ server(.gone) }, { server(.hangs) }, { server(.broken) }, { server(.deaf) }], { server(.up) })
        }

        var outcomes: [CallOutcome] = []
        var isMuted = false
        var isTaken = false // a phone call has the microphone
        var isEnded = false
        var isAlone = false // the recording goes on without the call
        let network = Network(self)
        let player = Player(self)
        let queue = CallRecordingQueue(network: network, time: time)
        /// The usual Stop of a recording.
        func stopRecording() {
            isAlone = false
            note("FINALIZES")
            _ = tape.stop()
            tape.saved().then { [unowned self] _ in
                requests.append((time.now, "finalize"))
                if isThere { finalize() }
            }
        }
        var state = ""
        let callServer = CallServer(network: network, time: time)
        let session = CallSession(
            time: time, server: callServer, queue: queue, player: player,
            timing: CallTiming(time: time) { _, _ in }, along: tape, starting: callServer.start(5),
            nodeId: 5, callKey: "k",
            onView: { [unowned self] view in
                let next = view.state.rawValue + (view.note.map { " (\($0.prefix(30)))" } ?? "")
                if next != state { note("state", next) }
                state = next
            },
            onOver: { [unowned self] in
                outcomes.append($0)
                note("OVER", "\($0)")
                switch $0.how {
                case .recording(.finalize): stopRecording()
                case .recording: isAlone = true
                default: tape.isOn = false
                }
            })

        // Only on the phones: the recording's log. Numbers, never what was said.
        var notes: [String] = []
        session.onNote = { notes.append($0) }
        session.begin(with: [], isAnswered: false)

        if options.mutes, !options.conversation, options.lively == nil, chance(0.3) {
            let at = between(0, endAt)
            plan.append((at, { [unowned self] in isMuted = true; note("MUTES"); session.mute(true) }))
            plan.append((at + between(500, 5000), { [unowned self] in
                isMuted = false
                note("UNMUTES")
                session.mute(false)
            }))
        }
        if options.phoneTroubles, !options.conversation, options.lively == nil {
            if chance(0.3) {
                plan.append((between(0, endAt), { [unowned self] in note("OTHER NETWORK"); session.networkChanged() }))
            }
            if chance(0.2) {
                let at = between(0, endAt)
                plan.append((at, { [unowned self] in isTaken = true; note("PHONE CALL"); session.microphoneLost() }))
                plan.append((at + between(2000, 12000), { [unowned self] in
                    isTaken = false
                    note("PHONE CALL OVER")
                    session.microphoneBack()
                }))
            }
        }

        // They fall into Loore's words most of the time, soon after it began, and
        // else answer quickly.
        var nextAt: Double?
        func goOnLively(_ t: Double) {
            if isAlone || !outcomes.isEmpty { endAt = t; return }
            guard let until = exchanges.last?.until, t >= until else { return }
            if nextAt == nil, begins.contains(where: { $0 - beganAt > until }) {
                nextAt = chance(0.7) ? t + between(200, 2000) : .infinity
            }
            let isSilent = time.now - max(player.endedAt, beganAt + until) > 1000
            if let at = nextAt ?? .some(until + 12000), t >= at || (nextAt == .infinity && isSilent) {
                nextAt = nil
                exchanges.append(sayExchange(t + 20))
            }
        }

        var t = 0.0
        // Stop as Loore begins to speak: that answer is said to its end.
        func isBeingSaid() -> Bool { state == CallPicture.State.speaking.rawValue && outcomes.isEmpty }
        while t < endAt + 9000 || (isBeingSaid() && t < endAt + 60000) {
            for step in plan where step.at > t - Self.frameMs && step.at <= t { step.what() }
            if options.lively != nil, !isEnded {
                goOnLively(t)
            } else if options.conversation, !isEnded, let until = exchanges.last?.until, t >= until + 1000 {
                // The next exchange, when Loore has answered (or nothing comes).
                let answered = begins.last { $0 - beganAt > until }
                let isDone = answered.map { time.now - max($0, player.endedAt) >= 2000 } ?? (t >= until + 15000)
                if isDone {
                    if exchanges.count < 4 { exchanges.append(sayExchange(t + 100)) } else { endAt = t }
                }
            }
            if !isEnded, t >= endAt {
                isEnded = true
                note("ENDS", options.leaves ? "leaves" : "")
                if options.leaves {
                    session.leave()
                    // What it heard last goes out, too (`VoiceRecorder.leave`).
                    _ = tape.stop()
                } else if isAlone { stopRecording() } else { session.stop() }
            }
            let i = spoken.lastIndex { t >= $0.from && t < $0.from + Self.wordMs }
            let loud = i.map { 5000 + 6000 * abs(sin((t - spoken[$0].from) / 40 + 0.4)) } ?? 12
            var samples = (0..<CallVoice.frame).map { Int16(loud * sin(Double($0) / 4)) }
            if let i {
                if t < spoken[i].from + Self.frameMs { note("says", Self.name(spoken[i].id) + (spoken[i].last ? "." : "")) }
                samples[0] = Self.mark
                samples[1] = Int16(spoken[i].id)
                if !isMuted, !isEnded, !isTaken { spoken[i].frames += 1 }
            }
            time.pass(Self.frameMs)
            player.step()
            if tape.isOn, !isTaken {
                // Muted, nothing is recorded.
                if !isMuted { tape.hear(i.map { spoken[$0].id }) }
                session.frame(isMuted ? [Int16](repeating: 0, count: CallVoice.frame) : samples)
            }
            t += Self.frameMs
        }

        // Everything works again, and time passes.
        let isStillOn = tape.isOn
        let requestsDuring = requests.count
        service(true, false)
        server(.up)
        time.pass(200_000)
        let requestsThen = requests.count
        let socketsLeft = sockets.count
        time.pass(300_000)
        // What the app could not finish it offers when it is opened again.
        if recording.isOn, !recording.chunks.isEmpty, !tape.isDiscarded { finalize() }

        // What must be true.
        var problems: [String] = []
        for word in spoken {
            let at = entries.filter { Self.numbers(in: $0.text).contains(word.id) }.map(\.id)
            let times = entries.reduce(0) { $0 + Self.numbers(in: $1.text).filter { $0 == word.id }.count }
            if word.frames >= Self.wordFrames, at.isEmpty { problems.append("LOST \(word.id)") }
            if times > 1 { problems.append("DOUBLED \(word.id) in \(at)") }
        }
        let order = entries.flatMap { Self.numbers(in: $0.text) }
        if zip(order, order.dropFirst()).contains(where: { $0 > $1 }) { problems.append("ORDER \(order)") }
        if isStillOn { problems.append("MICROPHONE ON") }
        if notes.contains(where: { !Self.numbers(in: $0).isEmpty }) { problems.append("SAID IN THE LOG") }
        if socketsLeft > 0 { problems.append("SOCKET OPEN") }
        if requests.count != requestsThen { problems.append("REQUESTS GO ON") }
        if requestsDuring > 45 + 14 * exchanges.count { problems.append("REQUESTS \(requestsDuring)") }
        if outcomes.count != (options.leaves && !isAlone ? 0 : 1) { problems.append("OVER \(outcomes.count)") }
        // One answer to an entry.
        let standing = replies.values.filter { !$0.isStopped }.map(\.entryId)
        if Set(standing).count < standing.count { problems.append("TWO REPLIES \(standing.sorted())") }
        if closings > 1 { problems.append("CLOSED \(closings) TIMES") }

        // How well it went.
        let turns = requests.filter { $0.path == CallPath.turn }.map { $0.at - beganAt }
        var waits: [Double] = []
        var dropped = 0
        for (i, exchange) in exchanges.enumerated() {
            let next = i + 1 < exchanges.count ? exchanges[i + 1].from : .infinity
            let own = turns.filter { $0 > exchange.from && $0 < next }
            let began = begins.map { $0 - beganAt }.filter { $0 > exchange.from && $0 < next }
            dropped += max(0, own.count - 1)
            if let final = own.last(where: { $0 >= exchange.until && $0 <= began.last ?? .infinity }) {
                waits.append(final - exchange.until)
            }
        }
        return Result(problems: problems, log: log, waits: waits, turns: exchanges.count, dropped: dropped,
                      outcomes: outcomes, again: again, notes: notes)
    }
}
