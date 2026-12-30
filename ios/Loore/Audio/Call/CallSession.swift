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

/// How a call ended.
struct CallOutcome: Equatable {
    var reason: CallEndReason
    var message: String?
    /// Where the thread opens.
    var node: Int?
    /// Words that are not saved ("" when only their sound is known).
    var unsaved: String?
    /// They are tried again, and another outcome says when it worked.
    var trying = false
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

/// One live call: puts the microphone, the transcription, the rules
/// (`CallEngine`), Loore's voice and the server together (the web's
/// `call/session.js`). It knows neither the phone's sound (`CallSound`) nor the
/// screen (`CallController`); time and network come from outside, so that whole
/// calls run in the tests (`CallSimulationTests`).
@MainActor
final class CallSession {
    // INTRODUCED HEURISTICS (the web's).
    static let tickFrames = 5 // a tick with every fifth frame: ten a second
    static let tickMs = 250.0 // and without frames (no microphone), from a timer
    static let endRetry = [1000.0, 3000, 8000, 20000]
    /// A turn that takes longer than this at the end is said to be not saved yet.
    static let notYetSaved = 2000.0

    static let noAnswerText = "Loore couldn't answer. What you said is saved. Say something to try again."
    static let notSentText = "Loore can't be reached. What you said is kept and goes with your next words."
    static let notUnderstoodText = "Loore couldn't make out what you said. Say it once more."

    let wave: CallWave
    private let time: CallTime
    private let server: CallServer
    private let queue: CallRecordingQueue
    private let player: CallVoicePlaying
    private let timing: CallTiming
    private let callId: String
    private let callKey: String
    private let onView: (CallPicture) -> Void
    private let onOver: (CallOutcome) -> Void
    /// The microphone isn't needed any more: the call ends.
    var onDeaf: (() -> Void)?
    /// Everything that was said is saved, or given up.
    var onSettled: (() -> Void)?

    private var engine: CallEngine!
    private var transcriber: CallTranscriber!
    private var recordings = CallRecordings()
    private let detector = CallVoiceDetector()
    private var gate = CallGate<[Int16]>()
    private var isDrawn = false // the person's voice, on the line
    private var meter = CallLevelMeter()
    private var toneMeter = CallToneMeter()

    private var isOver = false
    private var isDeaf = false // the call ends: nothing more is heard
    private var isDropped = false // signed out: what still comes changes nothing
    private var isMuted = false
    private var segment = 1 // the one sound goes to now
    private var frames = 0
    private var shown: CallPicture?
    private var ticking: CallTimer?
    private var following: [Int: CallReplyFollower] = [:]
    /// The turns the server has not answered yet, and who waits for each; and
    /// those of which a try has failed.
    private var onTheWay: [String: [(CallTurnAnswer) -> Void]] = [:]
    private var inTrouble: Set<String> = []
    /// The segments whose words went with the call's end, not with a turn.
    private var endTook: [Int] = []
    /// Which segments an entry's recording in the thread already has.
    private var attached: [Int: [Int]] = [:]

    private var events: [CallEvent] = []
    private var isWorking = false

    private var isClosing = false // the app closes: nothing can be waited for
    private var unsent: (() -> CallEnd)? // what a closing app still sends after the call's end

    /// - Parameters:
    ///   - nodeId: the thread the call goes on in
    ///   - queue: sends the recordings; it outlives the call
    ///   - onView: what the screen shows, when it has changed
    ///   - onOver: the call has ended; again when it is known what became of the last words
    init(time: CallTime, network: CallNetwork, queue: CallRecordingQueue, player: CallVoicePlaying,
         timing: CallTiming, started: CallStart, nodeId: Int? = nil, callKey: String = CallSession.randomKey(),
         onView: @escaping (CallPicture) -> Void, onOver: @escaping (CallOutcome) -> Void) {
        self.time = time
        self.queue = queue
        self.player = player
        self.timing = timing
        self.onView = onView
        self.onOver = onOver
        self.callKey = "\(callKey)-"
        callId = started.callId
        server = CallServer(network: network, time: time)
        wave = CallWave(time: time)
        wave.latest = { [weak player] in player?.latest($0) ?? [] }

        engine = CallEngine(clock: { MainActor.assumeIsolated { time.now } },
                            position: { [weak player] in MainActor.assumeIsolated { player?.position() } },
                            keyPrefix: self.callKey, parentId: started.parentId ?? nodeId)
        player.onSounding = { [weak self] replyId in
            self?.timing.firstSound(replyId)
            self?.dispatch(.sounding(replyId: replyId))
        }
        player.onHeard = { [weak self] in self?.dispatch(.heard(replyId: $0, index: $1)) }
        transcriber = CallTranscriber(
            time: time, secret: started.secret,
            getSecret: { [server, callId] in server.freshSecret(callId, $0) },
            openSocket: { network.socket(url: $0.url, secret: $0.value) },
            dispatch: { [weak self] in self?.dispatch($0) })
        ticking = time.every(Self.tickMs) { [weak self] in self?.tick() }
        show()
    }

    nonisolated static func randomKey() -> String {
        (0..<9).map { _ in String(format: "%02x", UInt8.random(in: 0...255)) }.joined()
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
        if view.state == .ending { closeMicrophone() }
        show(view)
    }

    private func show(_ view: CallPicture? = nil) {
        let view = view ?? engine.view()
        if view == shown { return }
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
        case .turn(let turn): takeTurn(turn)
        case .follow(let replyId):
            following[replyId] = server.followReply(replyId) { [weak self] in self?.takeReply(replyId, $0) }
        case .unfollow(let replyId): following.removeValue(forKey: replyId)?.stop()
        case .load(let replyId, let index, let url, _): player.load(replyId: replyId, index: index, url: url)
        case .begin(let replyId): player.begin(replyId)
        case .quieter: player.quieter()
        case .hold: player.hold()
        case .louder: player.louder()
        case .silence: player.silence()
        case .stop(let replyId, let heard): server.stopReply(replyId, heard: heard)
        case .recording(let entryId, let segments): keepRecording(entryId, segments)
        case .lessSensitive: detector.lessSensitive()
        case .asSensitive: detector.asSensitive()
        case .finish(let how): finish(how)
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
        timing.start(key, pausedAt: turn.pausedAt)
        var body: [String: JSONValue] = [
            "call_id": .string(callId), "key": .string(key), "text": .string(turn.text),
            "parent_id": .from(turn.parentId), "seconds": .number(transcriber.takeSeconds()),
        ]
        if let replaces = turn.replaces { body["replaces"] = .from(replaces) }
        if turn.silent { body["silent"] = true }
        if turn.missing { body["recording"] = true }
        onTheWay[key] = []
        // Taken now: the call may end meanwhile and let go of the sound.
        let file = turn.missing ? recordings.file(of: turn.segments) : nil
        // Strongly held: a turn is brought to its end also when the screen is gone.
        server.sendTurn(body, onTrouble: {
            self.inTrouble.insert(key)
            self.dispatch(.trouble(key: key))
        }, isTaken: {
            turn.segments.contains(where: self.endTook.contains)
        }, isLast: { self.isOver }, { answer in
            if turn.missing, !answer.refused, let entryId = answer.entryId {
                self.inTrouble.remove(key)
                self.dispatch(.taken(key: key))
                self.fromRecording(turn, entryId, file) { self.turnAnswered(key, $0) }
            } else {
                self.turnAnswered(key, answer)
            }
        })
    }

    private func turnAnswered(_ key: String, _ answer: CallTurnAnswer) {
        inTrouble.remove(key)
        onTheWay.removeValue(forKey: key)?.forEach { $0(answer) }
        if answer.refused {
            dispatch(.refused(key: key, message: answer.message ?? (answer.ends ? nil : Self.notSentText),
                              ends: answer.ends, entryId: answer.entryId))
        } else if let entryId = answer.entryId {
            timing.answered(key, answer.replyId)
            dispatch(.answered(key: key, entryId: entryId, replyId: answer.replyId, text: answer.text))
        }
    }

    /// The transcription broke down: the words come from the recording.
    private func fromRecording(_ turn: CallTurn, _ entryId: Int, _ file: Data?,
                               _ done: @escaping @MainActor (CallTurnAnswer) -> Void) {
        func take(_ heard: CallRecordingQueue.Heard) {
            if heard.text != nil { attached[entryId] = turn.segments }
            // After the end of the call there is no reply to wait for.
            if heard.replyId != nil || (isOver && heard.text != nil) {
                done(CallTurnAnswer(entryId: entryId, replyId: heard.replyId, text: heard.text))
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
        if attached[entryId] != segments, let file = recordings.file(of: segments) {
            queue.send(CallUpload(callId: callId, entryId: entryId, file: file))
        }
        recordings.forget(segments)
    }

    // MARK: The microphone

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

    /// From the press on End nothing more is heard; the last words may still be
    /// on their way.
    private func closeMicrophone() {
        if isDeaf { return }
        isDeaf = true
        onDeaf?()
    }

    // MARK: The network

    func networkLost() { transcriber.networkLost() }
    func networkBack() { transcriber.networkBack() }
    func networkChanged() { transcriber.networkChanged() }

    // MARK: The end

    func end(_ reason: CallEndReason = .person) { dispatch(.end(reason: reason)) }

    /// The screen is gone, the app is not (the web's `leave`): an ordinary end, whose
    /// words are tried on. A call that has ended goes on trying as it is.
    func leave() { dispatch(.end(reason: .leave)) }

    /// The app closes: what was said goes out now, and nothing is waited for.
    func closeNow() {
        isClosing = true
        if let unsent { server.endCallNow(unsent()) }
        dispatch(.leave)
    }

    /// Signed out: nothing can be sent any more, and nothing goes on.
    func drop() {
        isDropped = true
        isOver = true
        isClosing = true
        unsent = nil
        close()
        onSettled?()
    }

    private func close() {
        ticking?.cancel()
        closeMicrophone()
        transcriber.close()
        following.values.forEach { $0.stop() }
        following = [:]
        player.close()
    }

    private func finish(_ how: CallFinish) {
        isOver = true
        let file = how.segments.isEmpty ? nil : recordings.file(of: how.segments)
        let recording = how.missing && file != nil && !isClosing
        let end = CallEnd(callId: callId, key: "\(callKey)end", text: how.text, parentId: how.parentId,
                          seconds: transcriber.takeSeconds(), recording: recording)
        close()
        if isClosing {
            endTook = how.segments
            server.endCallNow(end)
            onSettled?()
            return
        }
        lastTurn(how, end) { end in self.sendEnd(how, end, file) }
    }

    private func say(_ how: CallFinish, node: Int? = nil, unsaved: String? = nil, trying: Bool = false) {
        onOver(CallOutcome(reason: how.reason, message: how.message, node: node ?? engine.view().node,
                           unsaved: unsaved, trying: trying))
    }

    /// The last turn may still be on its way. What was said after it belongs under
    /// its entry, so its answer is waited for, however long it takes.
    private func lastTurn(_ how: CallFinish, _ end: CallEnd, _ done: @escaping (CallEnd) -> Void) {
        guard let key = how.after, onTheWay[key] != nil else { return done(end) }
        var instead = end
        instead.text = how.unsaved
        instead.recording = false
        unsent = { self.inTrouble.contains(key) ? instead : end }
        let notYet = time.after(Self.notYetSaved) { self.say(how, unsaved: how.unsaved ?? "", trying: true) }
        onTheWay[key]?.append { answer in
            notYet.cancel()
            var end = end
            if let entryId = answer.entryId {
                end.parentId = entryId
            } else if let unsaved = how.unsaved {
                end.text = unsaved
            }
            // The engine hears of the answer first, so that the thread is known.
            self.time.after(0) { done(end) }
        }
    }

    private func sendEnd(_ how: CallFinish, _ end: CallEnd, _ file: Data?) {
        let isWorthIt = end.text?.isEmpty == false || end.recording
        unsent = isWorthIt ? { end } : nil
        func attempt(_ i: Int) {
            server.endCall(end) { answer in
                switch answer {
                case .success(let body): over(body["entry_id"]?.intValue, nil)
                // Nothing to save: the end itself is not worth waiting for.
                case .failure where !isWorthIt: over(nil, nil)
                case .failure(let failure) where !failure.mayPass: over(nil, end.text ?? "")
                case .failure:
                    // Said meanwhile, so that the words can be seen; tried on as
                    // long as the app is open.
                    self.say(how, unsaved: end.text ?? "", trying: true)
                    self.time.after(Self.endRetry[min(i, Self.endRetry.count - 1)]) { attempt(i + 1) }
                }
            }
        }
        func over(_ entryId: Int?, _ unsaved: String?) {
            unsent = nil
            say(how, node: entryId, unsaved: unsaved)
            guard let entryId, let file else { onSettled?(); return }
            let kept = CallUpload(callId: callId, entryId: entryId, file: file)
            if end.recording {
                queue.transcribe(kept, wantsReply: { false }) { _ in self.onSettled?() }
            } else {
                queue.send(kept)
                onSettled?()
            }
        }
        attempt(0)
    }
}
