import Foundation

/// Loore's voice in a call (`CallPlayer`; a simulated one in the tests).
@MainActor
protocol CallVoicePlaying: AnyObject {
    /// The reply's first sound is out.
    var onSounding: ((_ replyId: Int) -> Void)? { get set }
    /// The part was played to its end (or could not be loaded: it is left out).
    var onHeard: ((_ replyId: Int, _ index: Int) -> Void)? { get set }
    func load(replyId: Int, index: Int, url: String)
    func begin(_ replyId: Int)
    func quieter()
    /// It waits where it is, until `louder`.
    func hold()
    func louder()
    func silence()
    /// How far the voice has come, nil when nothing of a reply was heard yet.
    func position() -> CallPosition?
    /// Whether its sound is in the room now (and shortly after).
    var isSounding: Bool { get }
    /// The last samples that left it, for the line on the screen.
    func latest(_ count: Int) -> [Float]
    func close()
}

/// The usual recording, which runs along with the call (`VoiceRecorder`): whatever
/// happens to the call, it has what was said since the last answer.
@MainActor
protocol CallAlong: AnyObject {
    /// The recording as the server knows it.
    var sessionId: String { get }
    /// It is cut here: the number of the chunk that begins now.
    func next() -> CallLater<Int>
    /// Stop: nothing more is recorded. Known when its last sound is on its way.
    func stop() -> CallLater<Bool>
    /// All that was recorded so far is on the server, or was given up.
    func saved() -> CallLater<Bool>
    /// It holds nothing, and no call can say so to the server.
    func discard()
}

/// What came of the request for a conversation: refused by the server, or no answer.
enum CallStarting: Equatable {
    case begun(CallStart), refused, slow

    var start: CallStart? { if case .begun(let start) = self { return start } else { return nil } }
}

/// The server's answer to a call's start.
struct CallStart: Equatable {
    var callId: String
    var parentId: Int?
    var secret: CallSecret?

    init(callId: String, parentId: Int? = nil, secret: CallSecret? = nil) {
        self.callId = callId
        self.parentId = parentId
        self.secret = secret
    }

    init?(_ body: [String: JSONValue]) {
        guard let callId = body["call_id"]?.stringValue else { return nil }
        self.init(callId: callId, parentId: body["parent_id"]?.intValue, secret: CallSecret(body["transcription"]))
    }
}

/// How a call ended, with the newest node it made.
struct CallOutcome: Equatable {
    var how: CallPicture.Over
    /// Where a recording that goes on belongs, or what the answer to Stop follows.
    var parentId: Int?
    var node: Int?
    /// Loore has given an answer in it that was heard, in part at least.
    var hasAnswered = false
}

/// 20 ms of the microphone's sound, and when it came.
struct CallHeard {
    var at: Double
    var samples: [Int16]
}

/// One live call: puts the microphone, the transcription, the rules
/// (`CallEngine`), Loore's voice and the server together (the web's
/// `call/session.js`). The usual recording runs along (`CallAlong`). It knows
/// neither the phone's sound (`CallSound`) nor the screen (`CallController`); time
/// and network come from outside, so that whole calls run in the tests
/// (`CallSimulationTests`).
@MainActor
final class CallSession {
    // INTRODUCED HEURISTICS (the web's).
    static let tickFrames = 5 // a tick with every fifth frame: ten a second
    // INTRODUCED HEURISTIC (ms, only on the phones): so long without a frame before the
    // recording was open, and the microphone was off.
    static let gap = 500.0
    static let tickMs = 250.0 // and without frames (no microphone), from a timer
    static let endRetry = [1000.0, 3000, 8000, 20000]
    /// So long the end waits for the recording's last sound to arrive, and for the
    /// answered part to be let go of.
    static let savedWithin = 5000.0
    static let letGoWithin = 2000.0
    /// And a Stop with nothing unanswered for the answer that it has interrupted.
    static let stoppedWithin = 1000.0

    static let noAnswerText = "Loore couldn't answer. What you said is saved. Say something to try again."
    static let notSentText = "Loore can't be reached. What you said is kept and goes with your next words."
    static let notUnderstoodText = "Loore couldn't make out what you said. Say it once more."

    let wave: CallWave
    private let time: CallTime
    private let server: CallServer
    private let queue: CallRecordingQueue
    private let player: CallVoicePlaying
    private let timing: CallTiming
    private let along: CallAlong
    private let recording: String
    /// The server's answer to the start; nil: there is no live conversation. What is
    /// said until it comes is kept and goes out with it.
    private let starting: CallLater<CallStarting>
    /// Whether the engine was told that there is no transcription (yet).
    private var isOffline = false
    private let callKey: String
    private let entry: String?
    private let onView: (CallPicture) -> Void
    private let onOver: (CallOutcome) -> Void
    /// Something said is only in the recording (the call was refused or closed in the
    /// middle of it): it can be offered.
    var onLeft: (() -> Void)?
    /// The call is over, and nothing of it is still to be sent.
    var onSettled: (() -> Void)?

    private var engine: CallEngine!
    private var transcriber: CallTranscriber!
    private var recordings = CallRecordings()
    private let detector = CallVoiceDetector()
    private var gate = CallGate<[Int16]>()
    private var isDrawn = false // the person's voice, on the line
    private var meter = CallLevelMeter()
    private var toneMeter = CallToneMeter()

    private var callId: String?
    private var isFirstSecret = true
    private var isOver = false
    private var isDeaf = false // the call ends: nothing more is heard
    private var isDropped = false // signed out: what still comes changes nothing
    private var isMuted = false
    private var replayed: Double? // the moment that is gone through (`begin`); nil: now
    private var segment = 1 // the one sound goes to now
    private var frames = 0
    private var shown: CallPicture?
    private var ticking: CallTimer?
    private var following: [Int: CallReplyFollower] = [:]
    /// Which segments an entry's recording in the thread already has.
    private var attached: [Int: [Int]] = [:]
    /// Whether an entry's own recording is saved.
    private var saved: [Int: CallLater<Bool>] = [:]
    /// Where the running recording is cut: the number of the chunk that began in the
    /// pause after which the last turn was sent. All that is said later may not be in
    /// its entry. And the cuts the server was told of, or not yet.
    private var sinceTurn = CallLater(0)
    private var lettingGo = CallLater(true)
    /// The newest answered part that the recording still has.
    private var held: LetGo?
    /// At an end with nothing unanswered the server drops all of it (`/end`).
    private var isNothingLeft = false
    private var finalKey: String? // of the turn that Stop sent
    private var finalParent: Int?
    private var interrupting = CallLater(true) // the server learns where Loore was interrupted
    private var stopped = CallLater(true)

    private var events: [CallEvent] = []
    private var isWorking = false

    /// - Parameters:
    ///   - along: the recording; the microphone is its own
    ///   - queue: sends the entries' recordings; it outlives the call
    ///   - nodeId: the node the first entry comes under
    ///   - entry: "glean" when a new thread is started from the Glean card
    ///   - onView: what the screen shows, when it has changed
    ///   - onOver: the call is over
    init(time: CallTime, server: CallServer, queue: CallRecordingQueue, player: CallVoicePlaying,
         timing: CallTiming, along: CallAlong, starting: CallLater<CallStarting>, nodeId: Int? = nil,
         entry: String? = nil, callKey: String = CallSession.randomKey(),
         onView: @escaping (CallPicture) -> Void, onOver: @escaping (CallOutcome) -> Void) {
        self.time = time
        self.server = server
        self.queue = queue
        self.player = player
        self.timing = timing
        self.along = along
        self.starting = starting
        self.entry = entry
        self.onView = onView
        self.onOver = onOver
        self.callKey = "\(callKey)-"
        recording = along.sessionId
        wave = CallWave(time: time)
        wave.latest = { [weak player] in player?.latest($0) ?? [] }

        engine = CallEngine(clock: { [weak self] in MainActor.assumeIsolated { self?.replayed ?? time.now } },
                            position: { [weak player] in MainActor.assumeIsolated { player?.position() } },
                            keyPrefix: self.callKey, parentId: nodeId)
        player.onSounding = { [weak self] replyId in
            self?.timing.firstSound(replyId)
            self?.dispatch(.sounding(replyId: replyId))
        }
        player.onHeard = { [weak self] in self?.dispatch(.heard(replyId: $0, index: $1)) }
        transcriber = CallTranscriber(
            time: time,
            whenReady: { ready in starting.then { if $0.start != nil { ready() } } },
            getSecret: { [weak self] in self?.getSecret($0) },
            openSocket: { server.network.socket(url: $0.url, secret: $0.value) },
            dispatch: { [weak self] in self?.transcribed($0) })
        transcriber.onDelay = { [weak self] in self?.notes.words(after: $0, came: $1) }
        transcriber.onConfirmed = { [weak self] in self?.notes.confirmed(after: $0) }
        ticking = time.every(Self.tickMs) { [weak self] in self?.tick() }
        show()
        starting.then { [weak self] started in
            guard let self, !self.isDropped else { return }
            guard let start = started.start else {
                return self.goOnAlone(started == .slow ? .slow : .refused, atOnce: true)
            }
            self.callId = start.callId
            // From now on it is a connection like any other that is not there.
            if self.isOffline { self.dispatch(.offline()) }
        }
    }

    private func transcribed(_ event: CallEvent) {
        switch event {
        case .offline(let starting):
            isOffline = true
            if !starting { notes.broke(time.now) }
        case .online:
            notes.isBack(time.now)
            guard isOffline else { return }
            isOffline = false
        default: break
        }
        dispatch(event)
    }

    nonisolated static func randomKey() -> String {
        (0..<9).map { _ in String(format: "%02x", UInt8.random(in: 0...255)) }.joined()
    }

    private func getSecret(_ done: @escaping @MainActor (CallSecret?) -> Void) {
        starting.then { [weak self] started in
            guard let self, let started = started.start else { return done(nil) }
            if self.isFirstSecret, let secret = started.secret {
                self.isFirstSecret = false
                return done(secret)
            }
            self.server.freshSecret(started.callId) { [weak self] answer in
                // Without a secret there is no live transcription, now or in a minute.
                if case .failure(let failure) = answer, !failure.mayPass || failure.status == 429 {
                    self?.goOnAlone(.lost)
                }
                done(try? answer.get())
            }
        }
    }

    // MARK: Events in, commands out

    /// Events that come while commands are carried out wait their turn.
    private func dispatch(_ event: CallEvent) {
        if isDropped { return }
        events.append(event)
        if isWorking { return }
        isWorking = true
        while !events.isEmpty { engine.handle(events.removeFirst()).forEach(carryOut) }
        isWorking = false
        let view = engine.view()
        if view.state == .ending { stopHearing() }
        show(view)
    }

    private func show(_ view: CallPicture? = nil) {
        let view = view ?? engine.view()
        if view == shown { return }
        if view.state != shown?.state { onNote?("the screen says \(view.state.rawValue)") }
        shown = view
        onView(view)
    }

    private func carryOut(_ command: CallCommand) {
        switch command {
        case .again(let number, let segments, let seconds):
            if let sound = recordings.end(of: segments, seconds: seconds) { transcriber.again(number, sound) }
        case .commit(let number):
            gate.close()
            segment = number + 1
            transcriber.commit(number)
        case .turn(let turn):
            if turn.final == nil { sinceTurn = along.next() }
            takeTurn(turn)
        case .follow(let replyId):
            following[replyId] = server.followReply(replyId) { [weak self] in self?.takeReply(replyId, $0) }
        case .unfollow(let replyId): following.removeValue(forKey: replyId)?.stop()
        case .load(let replyId, let index, let url, _): player.load(replyId: replyId, index: index, url: url)
        case .begin(let replyId): player.begin(replyId)
        case .quieter:
            noteLevels("Loore gets quieter")
            player.quieter()
        case .hold:
            noteLevels("Loore waits")
            player.hold()
        case .louder:
            noteLevels("Loore is as loud as before")
            player.louder()
        case .silence: player.silence()
        case .stop(let replyId, let heard, let ended):
            onNote?(heard == 0 && !ended ? "an answer was dropped before it was heard" : "an answer was stopped after \(heard) characters")
            interrupting = server.stopReply(replyId, heard: heard, ended: ended)
        case .deaf:
            isSayingItsLast = true
            stopHearing()
        case .recording(let entryId, let segments): keepRecording(entryId, segments)
        case .passed(let entryId, let parentId, let clean): passed(entryId, parentId, clean)
        case .lessSensitive: detector.lessSensitive()
        case .asSensitive: detector.asSensitive()
        case .finish(let how): finish(how)
        case .over(let how): handOver(how)
        }
    }

    private func takeReply(_ replyId: Int, _ event: CallEvent) {
        if case .part = event { timing.firstPart(replyId) }
        if case .failed(let id, nil) = event {
            dispatch(.failed(replyId: id, error: Self.noAnswerText))
        } else {
            dispatch(event)
        }
    }

    // MARK: The turn

    private func takeTurn(_ turn: CallTurn) {
        let key = turn.key
        let number = key.split(separator: "-").last.map(String.init) ?? ""
        let sentAt = time.now
        var tries = 1
        func took() -> String { "\(Int(time.now - sentAt)) ms" + (tries > 1 ? ", at try \(tries)" : "") }
        onNote?("turn \(number) goes out \(Int(sentAt - turn.pausedAt)) ms after the last sound"
                + (turn.missing ? ", its words come from the recording" : "") + (turn.final != nil ? ", for Stop" : ""))
        if turn.final != nil { (finalKey, finalParent) = (key, turn.parentId) }
        timing.start(key, pausedAt: turn.pausedAt)
        // Taken now: the call may end meanwhile and let go of the sound.
        let file = turn.missing ? recordings.file(of: turn.segments) : nil
        var body: [String: JSONValue] = [
            "key": .string(key), "text": .string(turn.text), "parent_id": .from(turn.parentId),
            "seconds": .number(transcriber.takeSeconds()), "session": .string(recording),
        ]
        if let replaces = turn.replaces { body["replaces"] = .from(replaces) }
        if turn.silent { body["silent"] = true }
        if turn.missing { body["recording"] = true }
        if let entry, turn.parentId == nil { body["entry"] = .string(entry) }
        if let final = turn.final {
            body["final"] = true
            if final.promised { body["promised"] = true }
            if let after = final.after { body["after"] = .string(after) }
        }
        // Strongly held: a turn is brought to its end also when the screen is gone.
        starting.then { started in
            guard let started = started.start else { return } // the recording goes on
            body["call_id"] = .string(started.callId)
            // The closing turn reads how far Loore's last answer was heard. Words are sent at
            // once: the app may close.
            let isEmpty = turn.final != nil && turn.text.isEmpty
            self.time.within(Self.stoppedWithin, isEmpty ? [self.interrupting] : []) {
                self.server.sendTurn(body, onTrouble: {
                    self.onNote?("turn \(number): no answer after \(took())")
                    tries += 1
                    self.dispatch(.trouble(key: key))
                }, isTaken: {
                    // Its words went with Stop's turn, or are the recording's now.
                    self.isOver || (self.finalKey != nil && self.finalKey != key)
                }, { answer in
                    self.onNote?("turn \(number) \(answer.refused ? "refused" : "taken") after \(took())")
                    if turn.missing, !answer.refused, let entryId = answer.entryId {
                        self.dispatch(.taken(key: key))
                        self.fromRecording(turn, started.callId, entryId, file) {
                            self.onNote?("turn \(number): \($0.refused ? "no words" : "the words") from the recording after \(took())")
                            self.turnAnswered(key, $0)
                        }
                    } else {
                        self.turnAnswered(key, answer)
                    }
                })
            }
        }
    }

    private func turnAnswered(_ key: String, _ answer: CallTurnAnswer) {
        if answer.refused {
            dispatch(.refused(key: key, message: answer.message ?? (answer.ends ? nil : Self.notSentText),
                              code: answer.code, ends: answer.ends, entryId: answer.entryId))
        } else {
            timing.answered(key, answer.replyId)
            dispatch(.answered(key: key, entryId: answer.entryId, replyId: answer.replyId, text: answer.text,
                               then: answer.then, closing: answer.closing, aloud: answer.aloud, code: answer.code))
        }
    }

    /// The transcription broke down: the words come from the recording.
    private func fromRecording(_ turn: CallTurn, _ callId: String, _ entryId: Int, _ file: Data?,
                               _ done: @escaping @MainActor (CallTurnAnswer) -> Void) {
        func take(_ heard: CallRecordingQueue.Heard) {
            if heard.text != nil { attached[entryId] = turn.segments }
            if heard.replyId != nil {
                done(CallTurnAnswer(entryId: entryId, replyId: heard.replyId, text: heard.text, then: heard.then))
            } else {
                // The entry and its recording are saved; the call goes on.
                done(CallTurnAnswer(refused: true, entryId: entryId,
                                    message: heard.failure?.text ?? Self.notUnderstoodText))
            }
        }
        guard let file else { return take(.init()) }
        queue.transcribe(CallUpload(callId: callId, entryId: entryId, file: file, silent: turn.silent),
                         wantsReply: { !self.isOver }, take)
    }

    private func keepRecording(_ entryId: Int, _ segments: [Int]) {
        if attached[entryId] == segments {
            saved[entryId] = CallLater(true)
        } else if let callId, let file = recordings.file(of: segments) {
            saved[entryId] = queue.send(CallUpload(callId: callId, entryId: entryId, file: file))
        } else {
            saved[entryId] = CallLater(false)
        }
        recordings.forget(segments)
    }

    // MARK: The running recording

    /// An answered part the recording still has; asked once at a time.
    @MainActor
    private final class LetGo {
        private let ask: () -> CallLater<Bool>
        private var asking: CallLater<Bool>?
        init(_ ask: @escaping () -> CallLater<Bool>) { self.ask = ask }

        func now() -> CallLater<Bool> {
            if let asking { return asking }
            let asked = ask()
            asking = asked
            asked.then { [weak self] _ in self?.asking = nil }
            return asked
        }
    }

    /// An entry was answered, and what comes now is the next one's. Once its own
    /// recording is saved, the running one holds nothing of it any more.
    private func passed(_ entryId: Int?, _ parentId: Int?, _ clean: Bool) {
        guard let callId else { return }
        let cut = clean ? along.next() : sinceTurn
        let part = LetGo { [server, recording] in
            let isGone = CallLater<Bool>()
            cut.then { before in
                server.letGo(callId: callId, session: recording, before: before, entryId: entryId, parentId: parentId)
                    .then { isGone.set($0) }
            }
            return isGone
        }
        held = part
        let before = lettingGo
        let done = CallLater<Bool>()
        lettingGo = done
        (entryId.flatMap { saved[$0] } ?? CallLater(false)).then { isSaved in
            before.then { _ in
                guard isSaved, !self.isNothingLeft, !self.isDropped else { return done.set(false) }
                part.now().then { isGone in
                    if isGone, self.held === part { self.held = nil }
                    done.set(isGone)
                }
            }
        }
    }

    // MARK: The microphone

    /// For the recording's log: numbers only.
    var onNote: ((String) -> Void)? { didSet { notes.onNote = onNote } }
    private var notes = CallNotes()

    private func noteLevels(_ what: String) {
        func dB(_ x: Double?) -> String { x.map { String(Int($0.rounded())) } ?? "unknown" }
        onNote?("\(what): sound \(dB(detector.loudest)), room \(dB(detector.room)), leak \(dB(detector.leak)), "
                + "needed \(dB(detector.needed)) dB")
    }

    /// Loore's voice comes from the phone's own loudspeaker, or from the ear or a headset.
    func leaks(fromTheLoudspeaker isLoud: Bool) { detector.leaks(fromTheLoudspeaker: isLoud) }

    /// What the microphone brought since the press on Record, before there was a
    /// recording for a conversation to run along with. With the clock of then: a short
    /// pause in a sentence stays a short one, and a long one is over already.
    /// `isAnswered`: the server has answered the start by now. If not, this and what is said
    /// until it does stays in one piece.
    func begin(with early: [CallHeard], isAnswered: Bool) {
        if !isAnswered, callId == nil, !isOver { transcribed(.offline(starting: true)) }
        guard var last = early.first?.at else { return }
        engine.heard(since: last - Self.gap)
        for heard in early {
            if heard.at - last > Self.gap { nothingMoreHeard() }
            last = heard.at
            replayed = last
            frame(heard.samples)
            engine.nothingIsLate()
        }
        // Stop came before it was open, or a phone call.
        if time.now - last > Self.gap { nothingMoreHeard() }
        replayed = nil
        engine.nothingIsLate()
    }

    private func nothingMoreHeard() {
        if detector.voice { dispatch(.silence(since: 0)) }
        quietMicrophone()
    }

    /// 20 ms of the microphone's sound (`CallVoice.frame` samples).
    func frame(_ samples: [Int16]) {
        if isOver || isDeaf { return }
        frames += 1
        if !isMuted {
            let isLoore = player.isSounding
            detector.loore(isLoore)
            let change = detector.push(meter.level(samples), toneMeter.tone(samples))
            drawVoice(detector.voice && (detector.sure || !isLoore), change)
            if let change {
                dispatch(change.voice ? .sound(since: change.since, sure: change.sure) : .silence(since: change.since))
            }
            if isOver { return }
            for frame in gate.push(samples, detector.voice, since: change?.from ?? 0) {
                transcriber.append(frame)
                recordings.append(segment, frame)
            }
        }
        wave.frame(samples, CallVoice.frameMs)
        if frames % Self.tickFrames == 0 { tick() }
    }

    /// On the line, too, a key that is pressed while Loore speaks is no voice.
    private func drawVoice(_ on: Bool, _ change: CallVoiceDetector.Change? = nil) {
        if on == isDrawn { return }
        isDrawn = on
        wave.voice(on, since: change.map { ($0.from > 0 ? $0.from : $0.since) + 40 } ?? 0)
    }

    private func tick() {
        if isOver { return }
        transcriber.tick()
        notes.unsent(transcriber.unsent)
        dispatch(.tick(dip: detector.dip))
    }

    private func quietMicrophone() {
        drawVoice(false)
        detector.reset()
        gate.reset()
    }

    /// The microphone is gone (a phone call, another app, a headset that went
    /// away); `blocked`: what the person can do.
    func microphoneLost(blocked: String? = nil) {
        if isOver || isDeaf { return }
        quietMicrophone()
        dispatch(.microphone(ok: false, blocked: blocked))
    }

    func microphoneBack() {
        if isOver || isDeaf { return }
        dispatch(.microphone(ok: true))
    }

    func mute(_ on: Bool) {
        if isOver || isMuted == on { return }
        isMuted = on
        quietMicrophone()
        dispatch(on ? .mute : .unmute)
    }

    /// From the press on Stop nothing more is heard; the last words may still be on
    /// their way. The recording ends with the listening.
    private func stopHearing() {
        if isDeaf { return }
        isDeaf = true
        stopped = along.stop()
    }

    // MARK: The network

    func networkLost() { if !isOver { transcriber.networkLost() } }
    func networkBack() { if !isOver { transcriber.networkBack() } }
    func networkChanged() { if !isOver { transcriber.networkChanged() } }

    // MARK: The end

    /// The person presses Stop.
    func stop(atOnce: Bool = false) { dispatch(.stop(atOnce: atOnce)) }

    /// Stop now would let the answer that has just begun be said to its end.
    var letsAnswerEnd: Bool { !isOver && engine.letsAnswerEnd }
    /// It is: the microphone is off, Loore's voice goes on.
    private(set) var isSayingItsLast = false
    /// Loore has given an answer that was heard, in part at least.
    var hasAnswered: Bool { engine.hasAnswered }

    /// The conversation can't go on; the recording does.
    func goOnAlone(_ why: CallPlainReason, atOnce: Bool = false) { dispatch(.plain(why: why, atOnce: atOnce)) }

    /// The screen, or the app, closes: what was said goes out now, and nothing is
    /// waited for.
    func leave() { dispatch(.leave) }

    /// Signed out: nothing can be sent any more, and nothing goes on.
    func drop() {
        guard !isDropped else { return }
        isDropped = true
        isOver = true
        close()
        onSettled?()
    }

    private func close() {
        ticking?.cancel()
        isDeaf = true
        transcriber.close()
        following.values.forEach { $0.stop() }
        following = [:]
        player.close()
    }

    /// Stop was answered, or the recording goes on without the call.
    private func handOver(_ over: CallOver) {
        isOver = true
        noteLevels("the conversation's levels at its end")
        let node = engine.view().node
        close()
        var outcome: CallOutcome
        var why: CallPlainReason?
        switch over {
        case .leave:
            onSettled?()
            return
        case .answered(let replyId, let entryId, let closing):
            outcome = CallOutcome(how: .answered(replyId: replyId, entryId: entryId, closing: closing), parentId: finalParent)
        case .ended(let reason, let entryId, let code):
            outcome = CallOutcome(how: .ended(reason, entryId: entryId, code: code))
        case .refused(let message, let code, let entryId):
            outcome = CallOutcome(how: .refused(message: message, code: code, entryId: entryId))
        case .recording(let reason, let parentId):
            why = reason
            outcome = CallOutcome(how: .recording(reason), parentId: parentId)
        }
        outcome.node = node
        outcome.hasAnswered = hasAnswered
        // The recording finds only what was not answered. The own recording of the
        // last answered entry may still be on its way (it is sent on): its words are
        // in the thread, and would be there twice.
        let last = why != nil ? held?.now() ?? lettingGo : lettingGo
        last.then { [onSettled] _ in onSettled?() }
        guard why == .finalize else { return onOver(outcome) }
        time.within(Self.letGoWithin, [stopped, last]) { [onOver, outcome] in
            if !self.isDropped { onOver(outcome) }
        }
    }

    private func finish(_ how: CallFinish) {
        isOver = true
        noteLevels("the conversation's levels at its end")
        let holdsWords = how.text?.isEmpty == false || how.missing || how.unheard
        let node = engine.view().node
        close()
        let end = CallEnd(callId: callId ?? "", key: "\(callKey)end", text: how.text, parentId: how.parentId,
                          seconds: transcriber.takeSeconds(), recording: how.missing, unheard: how.unheard,
                          session: recording)
        if how.reason == .leave {
            if callId != nil { server.endCallNow(end) }
            onSettled?()
            return
        }
        isNothingLeft = !holdsWords
        let outcome = CallOutcome(how: .finished(how.reason, message: how.message, code: how.code), node: node)
        let over = {
            if self.isDropped { return }
            self.onOver(outcome)
            self.sendEnd(end) { isEnded in
                if !isEnded, !holdsWords, !self.isDropped { self.along.discard() }
                self.onSettled?()
            }
        }
        guard holdsWords else { return over() }
        // The last sound of it goes out first: `onOver` ends the recording.
        let isSaved = CallLater<Bool>()
        stopped.then { _ in self.along.saved().then { isSaved.set($0) } }
        time.within(Self.savedWithin, [isSaved], over)
    }

    private func sendEnd(_ end: CallEnd, _ done: @escaping @MainActor (Bool) -> Void) {
        starting.then { started in
            guard let started = started.start else { return done(false) }
            var end = end
            end.callId = started.callId
            @MainActor func attempt(_ i: Int) {
                self.server.endCall(end) { answer in
                    switch answer {
                    case .success(let body):
                        if body["recording"]?.boolValue == true, !self.isDropped { self.onLeft?() }
                        done(true)
                    case .failure(let failure):
                        guard failure.mayPass, i < Self.endRetry.count, !self.isDropped else { return done(false) }
                        self.time.after(Self.endRetry[i]) { attempt(i + 1) }
                    }
                }
            }
            attempt(0)
        }
    }
}
