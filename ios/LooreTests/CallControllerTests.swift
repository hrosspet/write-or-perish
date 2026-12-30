import AVFoundation
import XCTest
#if canImport(Loore)
@testable import Loore
#endif

/// The live conversation beside the rest of the phone: Stop, a recording that goes on
/// alone, places for the sound, a long phone call, leaving, signing out. The session,
/// the rules and the transcription are the app's; the phone, the recording and the
/// network are pretended, and time passes when the test says so.
@MainActor
final class CallControllerTests: XCTestCase {
    private final class Audio: CallAudio {
        var microphone = AVAudioApplication.recordPermission.granted
        var place = CallPlace.speaker
        var places: [CallPlace] = [.phone, .speaker]
        var applied: [CallPlace] = []
        var timesAgain = 0
        var isTaken = false // by another app
        var timesToPlayback = 0
        func activateForCall() throws {}
        func reactivateForCall(on place: CallPlace) throws {
            timesAgain += 1
            if isTaken { throw CallFailure() }
        }
        func callToPlayback() { timesToPlayback += 1 }
        var timesToRecording = 0
        func callToRecording() throws { timesToRecording += 1 }
        func apply(_ place: CallPlace) { applied.append(place); self.place = place }
        func currentCallPlace() -> CallPlace { place }
        func callPlaces() -> [CallPlace] { places }
    }

    private final class Sound: CallSound {
        var onFrame: (([Int16]) -> Void)?
        var onLost: (() -> Void)?
        var onBack: (() -> Void)?
        var onGaveUp: (() -> Void)?
        let outlet = CallOutlet()
        var isOn = false
        var isBroken = false
        var isLost: Bool { !isOn }
        func start(_ mixer: CallMixer) throws {
            if isBroken { throw CallFailure() }
            isOn = true
        }
        var isListening = true
        func stopListening() { isListening = false }
        func mute(_ on: Bool) {}
        func hold() { isOn = false; onLost?() }
        func goOn() throws { isOn = true; onBack?() }
        func stop(_ then: @escaping @MainActor () -> Void) { isOn = false; then() }
        func stopNow() {}
    }

    /// The usual recording, which has the same microphone.
    private final class Along: CallAlong {
        let sessionId: String
        let microphone: PCMSource
        var cuts = 0
        var isStopped = false
        init(_ sessionId: String, _ microphone: PCMSource) { (self.sessionId, self.microphone) = (sessionId, microphone) }
        func next() -> CallLater<Int> { cuts += 1; return CallLater(cuts) }
        func stop() -> CallLater<Bool> { isStopped = true; microphone.stop(); return CallLater(true) }
        func saved() -> CallLater<Bool> { CallLater(true) }
        func discard() {}
    }

    /// A microphone that brings nothing, until the test says otherwise.
    private final class Engine: CallSoundEngine {
        let notificationObject: AnyObject = NSObject()
        var isRunning = false
        var tap: ((AVAudioPCMBuffer) -> Void)?
        func start(render: @escaping (UnsafeMutablePointer<Float>, Int) -> Void,
                   tap: ((AVAudioPCMBuffer) -> Void)?) throws {
            isRunning = true
            self.tap = tap
        }
        func startAgain() throws { isRunning = true }
        let summary = "made up"
        func mute(_ on: Bool) {}
        func stopTap() { tap = nil }
        func stop() { isRunning = false }
    }

    /// The ordinary recording's microphone.
    private final class Microphone: PCMSource {
        var onBuffer: ((AVAudioPCMBuffer) -> Void)?
        var onEnd: (() -> Void)?
        var isOn = false
        func start() throws { isOn = true }
        func pause() { isOn = false }
        func resume() throws { isOn = true }
        func stop() { isOn = false }
    }

    private final class Stream: CallStream { func cancel() {} }

    /// The transcription: a sentence for every segment.
    private final class Socket: CallSocket {
        var isOpen = false
        var onMessage: ((String) -> Void)?
        var onClose: (() -> Void)?
        private let network: Network

        init(_ network: Network) {
            self.network = network
            network.time.after(100) { [weak self] in
                self?.isOpen = true
                self?.onMessage?(#"{"type":"session.created"}"#)
            }
        }

        func send(_ message: String) {
            guard message.contains("commit") else {
                if message.contains("append") { network.sent += 1 }
                return
            }
            if network.isFirstWordKnown { network.isFirstWordKnown = false } else { network.items += 1 }
            let (id, text) = ("item\(network.items)", network.sentences.isEmpty ? "" : network.sentences.removeFirst())
            onMessage?(#"{"type":"input_audio_buffer.committed","item_id":"\#(id)"}"#)
            network.time.after(300) { [weak self] in
                self?.onMessage?(#"{"type":"conversation.item.input_audio_transcription.completed","item_id":"\#(id)","transcript":"\#(text)"}"#)
            }
        }

        /// A word of the sound that still goes on.
        func understand(_ word: String) {
            network.items += 1
            network.isFirstWordKnown = true
            onMessage?(#"{"type":"conversation.item.input_audio_transcription.delta","item_id":"item\#(network.items)","delta":"\#(word)"}"#)
        }

        func close() { isOpen = false }
    }

    /// Loore's voice, without a sound.
    private final class Player: CallVoicePlaying {
        var onSounding: ((_ replyId: Int) -> Void)?
        var onHeard: ((_ replyId: Int, _ index: Int) -> Void)?
        var isSounding = false
        var done: [String] = []
        func load(replyId: Int, index: Int, url: String) {}
        func begin(_ replyId: Int) { isSounding = true; onSounding?(replyId) }
        func quieter() { done.append("quieter") }
        func hold() { done.append("hold") }
        func louder() { done.append("louder") }
        func silence() { isSounding = false; done.append("silence") }
        func position() -> CallPosition? { isSounding ? CallPosition(part: 0, share: 0.3) : nil }
        func latest(_ count: Int) -> [Float] { [] }
        func close() {}
    }

    private final class Network: CallPhoneNetwork {
        let time: SimulatedTime
        var appCloses = false
        var isOnline = true
        /// The server thinks about the start until this is called.
        var isSlow = false
        var goesOn: (() -> Void)?
        /// How it refuses the start.
        var refusal: CallFailure?
        /// Of the transcription: each server answer brings a new one.
        var secret = "secret"
        var opened: [String] = [] // with which
        var sentences = ["I called my sister this morning."]
        var items = 0
        var sent = 0 // frames of sound
        var nodes = 10
        /// Stop brings Loore's closing turn.
        var closes = false
        /// What reached the server: path and words.
        var arrived: [(path: String, text: String)] = []
        var starts: [[String: JSONValue]] = []
        /// Loore's answer is on its way in this stream.
        var news: (@MainActor (CallStreamNews) -> Void)?

        init(_ time: SimulatedTime) { self.time = time }

        func post(_ path: String, _ body: [String: JSONValue], timeout: TimeInterval,
                  _ done: @escaping @MainActor (CallAnswer) -> Void) {
            if path == CallPath.start {
                starts.append(body)
                if isSlow { return goesOn = { [self] in answer(path, body, done) } }
            }
            time.after(100) { [self] in answer(path, body, done) }
        }

        private func answer(_ path: String, _ body: [String: JSONValue], _ done: (CallAnswer) -> Void) {
            guard isOnline else { return done(.failure(CallFailure())) }
            if path == CallPath.start, let refusal { return done(.failure(refusal)) }
            arrived.append((path, body["text"]?.stringValue ?? ""))
            nodes += 2
            var answer: [String: JSONValue] = ["call_id": .string("call\(nodes)"), "entry_id": .from(nodes),
                                               "reply_id": .from(nodes + 1)]
            if body["final"] != nil { (answer["closing"], answer["aloud"]) = (.bool(closes), .bool(closes)) }
            if body["final"] != nil, body["text"]?.stringValue?.isEmpty == true {
                answer["entry_id"] = .null
                if !closes { answer["reply_id"] = .null }
            }
            if body["have_secret"] == nil {
                answer["transcription"] = .object(["value": .string(secret), "url": "wss://example.invalid"])
            }
            done(.success(answer))
        }

        func postLast(_ path: String, _ body: [String: JSONValue]) {
            if isOnline { arrived.append((path, body["text"]?.stringValue ?? "")) }
        }

        /// The server takes no entry's sound for now.
        var takesSound = true
        var uploads = 0
        func upload(_ upload: CallUpload, _ done: @escaping @MainActor (CallAnswer) -> Void) {
            uploads += 1
            time.after(100) { done(self.isOnline && self.takesSound ? .success([:]) : .failure(CallFailure())) }
        }

        func follow(_ replyId: Int, _ news: @escaping @MainActor (CallStreamNews) -> Void) -> CallStream {
            self.news = news
            return Stream()
        }

        var isFirstWordKnown = false
        weak var socket: Socket?
        func socket(url: String, secret: String) -> CallSocket {
            opened.append(secret)
            let socket = Socket(self)
            self.socket = socket
            return socket
        }
        func loadSound(_ url: String) async -> CallPlayer.Loaded { .samples([Float](repeating: 0.1, count: 48000)) }
        func timesArrived(to path: String) -> Int { arrived.filter { $0.path == path }.count }
        func timesArrived(_ words: String) -> Int { arrived.filter { $0.text.contains(words) }.count }
    }

    private let time = SimulatedTime()
    private let audio = Audio()
    private var sounds: [Sound] = []
    private var networks: [Network] = []
    private var isSlow = false
    private var engines: [Engine]? // with these the call has the phone's own sound
    private var isBroken = false // the call's sound can't start
    private var microphones: [Microphone] = []
    private var along: Along!
    private var overs: [CallOutcome] = []
    private lazy var call = CallController(
        audio: audio, api: { makeStubbedClient() }, debugFolder: nil, time: time,
        makeNetwork: { [unowned self] _ in
            networks.append(Network(time))
            networks.last!.isSlow = isSlow
            networks.last!.secret = "secret \(networks.count)"
            return networks.last!
        },
        makeSound: { [unowned self] _ in
            if engines != nil {
                let folder = FileManager.default.temporaryDirectory.appendingPathComponent("call-\(UUID().uuidString)")
                return PhoneCallSound(time: time, recordingLog: RecordingLog(directory: folder), latency: { 0 }, makeEngine: { [unowned self] in
                    engines!.append(Engine())
                    return engines!.last!
                })
            }
            sounds.append(Sound())
            sounds.last!.isBroken = isBroken
            return sounds.last!
        },
        makeMicrophone: { [unowned self] in
            microphones.append(Microphone())
            return microphones.last!
        })

    private let headset = CallPlace(kind: .headset, name: "Headphones", uid: "AA-tsco")
    private let onHeadset = AudioRoute(inputs: [.init(type: .bluetoothHFP, name: "Headphones", uid: "AA-tsco")],
                                       outputs: [.init(type: .bluetoothHFP, name: "Headphones", uid: "AA-tsco")])
    private let onSpeaker = AudioRoute(inputs: [.init(type: .builtInMic, name: "iPhone Microphone", uid: "mic")],
                                       outputs: [.init(type: .builtInSpeaker, name: "Speaker", uid: "Speaker")])

    override func setUp() async throws {
        call.isOffered = { true }
        call.onOver = { [unowned self] in overs.append($0) }
    }

    /// Record is pressed, and the recording has its session.
    private func press(in node: Int? = nil) throws {
        along = Along("recording\(networks.count)", try XCTUnwrap(call.press(nodeId: node)))
        call.open(along: along, nodeId: node, entry: nil)
        XCTAssertEqual(call.phase, .starting)
    }

    private func start(in node: Int? = nil) throws {
        try press(in: node)
        time.pass(500)
        XCTAssertEqual(call.phase, .live)
    }

    /// A made-up voice, or a quiet room, 20 ms at a time.
    private func hear(voice: Bool, _ ms: Double) throws {
        let sound = try XCTUnwrap(sounds.last)
        for i in 0..<Int(ms / CallVoice.frameMs) {
            sound.onFrame?((0..<CallVoice.frame).map { k in
                guard voice else { return Int16.random(in: -9...9) }
                let t = Double(i * CallVoice.frame + k) / Double(CallVoice.rate)
                let pitch = 140 + 15 * sin(2 * .pi * 1.3 * t)
                let wave = (1...8).reduce(0.0) { $0 + sin(2 * .pi * pitch * Double($1) * t) / Double($1) }
                return Int16(max(-32000, min(32000, wave * 5000 * (0.35 + 0.65 * abs(sin(.pi * 3 * t))))))
            })
            time.pass(CallVoice.frameMs)
        }
    }

    /// One sentence, and Loore's answer to it has begun.
    private func sayASentenceAndLetLooreSpeak() async throws {
        try hear(voice: true, 1500)
        try hear(voice: false, 1500)
        let news = try XCTUnwrap(networks.last?.news, "the turn is sent and answered")
        news(.event(type: "text", data: #"{"text":"You could tell her on Sunday."}"#))
        news(.event(type: "part", data: #"{"index":0,"url":"/a.mp3","text":"You could tell her on Sunday."}"#))
        for _ in 0..<50 { await Task.yield() }
        time.pass(500)
    }

    // MARK: Stop

    func testStopIsAnsweredAsAfterARecording() async throws {
        try start(in: 7)
        var nodes: [Int] = []
        call.onNode = { nodes.append($0) }
        try await sayASentenceAndLetLooreSpeak()
        XCTAssertEqual(nodes.count, 1, "the thread's newest node")
        networks[0].sentences = ["And my brother?"]
        try hear(voice: true, 600)
        networks[0].socket?.understand("And") // which ends the answer
        try hear(voice: true, 400)
        XCTAssertFalse(call.letsAnswerEnd)
        XCTAssertTrue(call.stop())
        XCTAssertTrue(along.isStopped, "nothing more is recorded")
        XCTAssertFalse(sounds[0].isOn, "the microphone is off at once")
        XCTAssertEqual(audio.timesToPlayback, 1)
        time.pass(2000)
        XCTAssertEqual(networks[0].timesArrived("And my brother?"), 1)
        XCTAssertEqual(overs.count, 1)
        guard case .answered(_, let entryId, let closing)? = overs.first?.how else { return XCTFail("\(overs)") }
        XCTAssertNotNil(entryId)
        XCTAssertNil(closing, "the server decides")
        XCTAssertFalse(call.isOn)
        XCTAssertFalse(call.stop(), "there is nothing to stop any more")
    }

    /// Nothing is unanswered: Loore only closes the conversation, once the server knows how
    /// far its answer was heard.
    func testStopWithNothingUnansweredAsksLooreToClose() async throws {
        try start(in: 7)
        XCTAssertFalse(call.hasAnswered)
        try await sayASentenceAndLetLooreSpeak()
        XCTAssertTrue(call.hasAnswered)
        networks[0].closes = true
        // The second one means silence.
        XCTAssertTrue(call.stop())
        time.pass(1100)
        XCTAssertTrue(call.stop())
        time.pass(1000)
        let after = networks[0].arrived.filter { [CallPath.stop, CallPath.turn].contains($0.path) }.suffix(2)
        XCTAssertEqual(after.map(\.path), [CallPath.stop, CallPath.turn])
        XCTAssertEqual(after.last?.text, "")
        XCTAssertEqual(networks[0].timesArrived(to: CallPath.end), 0, "the server has ended it with that")
        guard case .answered(_, nil, let closing)? = overs.first?.how else { return XCTFail("\(overs)") }
        XCTAssertEqual(closing, CallClosing(aloud: true, why: .stopped))
        XCTAssertNotNil(overs.first?.parentId, "it stands under Loore's last answer")
        XCTAssertFalse(call.isOn)
        XCTAssertFalse(call.hasAnswered)
    }

    /// And nobody waits when that doesn't get through.
    func testThatDoesNotGetThrough() async throws {
        try start(in: 7)
        try await sayASentenceAndLetLooreSpeak()
        XCTAssertTrue(call.stop())
        time.pass(1100)
        networks[0].isOnline = false
        XCTAssertTrue(call.stop())
        time.pass(1500)
        XCTAssertEqual(overs.count, 0)
        time.pass(1500)
        XCTAssertEqual(overs.map(\.how), [.finished(.stopped, message: nil, code: nil)])
    }

    /// Loore has promised a change: without a connection the recording asks for it.
    func testAPromiseIsNotDroppedWithoutAConnection() async throws {
        try start(in: 7)
        try hear(voice: true, 1500)
        try hear(voice: false, 1500)
        let news = try XCTUnwrap(networks.last?.news)
        news(.event(type: "text", data: #"{"text":"I will prepare that.","at_stop":true}"#))
        news(.event(type: "part", data: #"{"index":0,"url":"/a.mp3","text":"I will prepare that."}"#))
        for _ in 0..<50 { await Task.yield() }
        time.pass(500)
        XCTAssertTrue(call.stop())
        time.pass(1100)
        networks[0].isOnline = false
        XCTAssertTrue(call.stop())
        time.pass(5000)
        XCTAssertEqual(overs.count, 0)
        time.pass(8000)
        XCTAssertEqual(overs.map(\.how), [.recording(.finalize)])
        XCTAssertNotNil(overs.first?.parentId)
    }

    /// Stop, as the answer that was waited for begins.
    func testStopAsLooreBeginsLetsItSayItsAnswer() async throws {
        try start()
        XCTAssertFalse(call.letsAnswerEnd)
        try await sayASentenceAndLetLooreSpeak()
        XCTAssertTrue(call.letsAnswerEnd)
        XCTAssertTrue(call.stop())
        XCTAssertTrue(along.isStopped, "nothing more is recorded")
        XCTAssertFalse(sounds[0].isListening, "the microphone is off")
        XCTAssertTrue(sounds[0].isOn, "and Loore's voice goes on")
        XCTAssertEqual(audio.timesToPlayback, 0)
        XCTAssertEqual(call.phase, .live)
        XCTAssertEqual(call.picture?.state, .speaking)
        XCTAssertEqual(call.picture?.last, true)
        call.mute(true)
        XCTAssertFalse(call.isMuted, "there is nothing to mute")
        time.pass(1100)
        XCTAssertEqual(overs.count, 0)
        XCTAssertEqual(networks[0].timesArrived(to: CallPath.stop), 0)

        // Pressed once more, it means silence.
        XCTAssertFalse(call.letsAnswerEnd)
        XCTAssertTrue(call.stop())
        time.pass(3000)
        XCTAssertEqual(networks[0].timesArrived(to: CallPath.stop), 1)
        XCTAssertEqual(overs.count, 1)
        XCTAssertFalse(sounds[0].isOn)
        XCTAssertEqual(audio.timesToPlayback, 1)
        XCTAssertFalse(call.isOn)
    }

    /// A phone call has the sound as the answer begins: it wouldn't be heard, and would wait.
    func testStopDuringAPhoneCallIsSilenceAtOnce() async throws {
        try start()
        try await sayASentenceAndLetLooreSpeak()
        call.interruptionBegan()
        XCTAssertFalse(call.letsAnswerEnd)
        XCTAssertTrue(call.stop())
        XCTAssertEqual(call.picture?.state, .ending, "at once")
        time.pass(500)
        XCTAssertEqual(overs.map(\.how), [.ended(.stopped, entryId: nil, code: nil)], "everything was answered")
        XCTAssertFalse(call.isOn)
    }

    /// It rings during the last answer: that goes on afterwards, but isn't waited for longer
    /// than any other.
    func testAPhoneCallDuringTheLastAnswer() async throws {
        for isLong in [false, true] {
            overs = []
            try start()
            try await sayASentenceAndLetLooreSpeak()
            XCTAssertTrue(call.stop())
            call.interruptionBegan()
            time.pass(100_000)
            XCTAssertTrue(call.isHeld)
            XCTAssertEqual(overs.count, 0)
            if isLong {
                time.pass(100_000)
            } else {
                XCTAssertTrue(call.goOn())
                XCTAssertEqual(call.picture?.last, true)
                XCTAssertTrue(call.stop())
                time.pass(3000)
            }
            XCTAssertEqual(overs.count, 1)
            XCTAssertFalse(call.isOn)
            call.reset()
        }
    }

    /// Its sound can't go on without the microphone: nobody waits for an answer that isn't
    /// heard, and no other microphone goes on.
    func testTheLastAnswerWithoutASound() async throws {
        try start()
        try await sayASentenceAndLetLooreSpeak()
        XCTAssertTrue(call.stop())
        sounds[0].onGaveUp?()
        time.pass(3000)
        XCTAssertEqual(overs.count, 1)
        XCTAssertEqual(microphones.count, 0)
        XCTAssertFalse(call.isOn)
    }

    // MARK: The recording goes on alone

    func testRefusedTheRecordingKeepsItsMicrophone() throws {
        try press()
        networks[0].refusal = CallFailure(status: 503, body: ["code": "live_call_off"])
        time.pass(500)
        XCTAssertEqual(overs.map(\.how), [.recording(.refused)])
        XCTAssertFalse(call.isOn)
        XCTAssertEqual(call.alone, .refused)
        XCTAssertTrue(call.hasSound)
        XCTAssertTrue(sounds[0].isOn)

        // From now on a microphone that stops is said as in any recording.
        var hasFailed = false
        call.onMicrophoneFailed = { hasFailed = true }
        sounds[0].onLost?()
        XCTAssertTrue(hasFailed)

        // A phone call: the recording holds the microphone and takes it again.
        hasFailed = false
        along.microphone.pause()
        XCTAssertFalse(sounds[0].isOn)
        XCTAssertFalse(hasFailed, "it knows")
        try along.microphone.resume()
        XCTAssertTrue(sounds[0].isOn)
        XCTAssertEqual(audio.timesAgain, 1)

        along.microphone.stop()
        XCTAssertFalse(call.hasSound)
        XCTAssertEqual(audio.timesToPlayback, 1)
    }

    /// The server says nothing for five seconds: the recording has gone on.
    func testAServerThatDoesNotAnswerIsNotWaitedForForEver() throws {
        isSlow = true
        try press()
        time.pass(19_900)
        XCTAssertEqual(call.phase, .starting)
        time.pass(200)
        XCTAssertEqual(overs.map(\.how), [.recording(.slow)])
        XCTAssertEqual(call.alone, .slow)
        networks[0].goesOn?()
        time.pass(1000)
        XCTAssertFalse(call.isOn, "too late")
    }

    func testWithoutItsSoundThereIsOnlyTheRecording() throws {
        isBroken = true
        XCTAssertNil(call.press(nodeId: nil), "the recording takes the microphone itself")
        XCTAssertFalse(call.isOn)
        XCTAssertFalse(call.hasSound)
        XCTAssertEqual(networks.count, 0, "nothing is asked of the server")
        isBroken = false
        try start()
    }

    func testNotOfferedNothingBegins() {
        call.isOffered = { false }
        XCTAssertNil(call.press(nodeId: 7))
        XCTAssertEqual(sounds.count + networks.count, 0)
        XCTAssertNil(call.alone)
    }

    // MARK: Leaving, and the next one

    func testLeavingSendsWhatWasSaid() throws {
        try start()
        try hear(voice: true, 1500)
        networks[0].socket?.understand("Sunday")
        call.reset()
        XCTAssertFalse(call.isOn)
        XCTAssertFalse(sounds[0].isOn, "the microphone is off at once")
        XCTAssertEqual(networks[0].timesArrived(to: CallPath.end), 1)
        XCTAssertEqual(overs, [], "the screen that is gone is told nothing")

        // The next one hears nothing of it.
        try start(in: 7)
        time.pass(30_000)
        XCTAssertEqual(call.phase, .live)
        XCTAssertNil(call.picture?.words)
        XCTAssertTrue(sounds[1].isOn)
        XCTAssertEqual(overs, [])
    }

    func testTheAppCloses() throws {
        try start()
        try hear(voice: true, 1500)
        NotificationCenter.default.post(name: UIApplication.willTerminateNotification, object: nil)
        XCTAssertTrue(networks[0].appCloses)
        XCTAssertEqual(networks[0].timesArrived(to: CallPath.end), 1)
    }

    /// The recording of an entry waits for its next try, the conversation is long over:
    /// it must not go out with the next account's sign-in.
    func testAfterSigningOutNoSoundIsSent() async throws {
        try start(in: 7)
        networks[0].takesSound = false
        try await sayASentenceAndLetLooreSpeak()
        networks[0].sentences = ["And my brother?"]
        try hear(voice: true, 1000)
        XCTAssertTrue(call.stop())
        time.pass(3000)
        XCTAssertEqual(overs.count, 1)
        let before = networks[0].uploads
        XCTAssertGreaterThan(before, 0)
        call.signedOut()
        time.pass(200_000)
        XCTAssertEqual(networks[0].uploads, before)
    }

    func testAfterSigningOutNothingOfItStays() async throws {
        try start()
        try await sayASentenceAndLetLooreSpeak()
        XCTAssertNotNil(call.picture)
        call.signedOut()
        XCTAssertNil(call.picture)
        XCTAssertFalse(call.isOn)
        XCTAssertFalse(sounds[0].isOn)
        let before = networks[0].arrived.count
        time.pass(30_000)
        XCTAssertEqual(networks[0].arrived.count, before, "nothing is sent for this account any more")
    }

    /// The key to the transcription is used again by the next recording, but only by
    /// the same sign-in's.
    func testTheSecretIsKeptForTheNextRecording() throws {
        try start()
        XCTAssertEqual(networks[0].opened, ["secret 1"])
        call.reset()
        try start()
        XCTAssertEqual(networks[1].starts.first?["have_secret"], true)
        XCTAssertEqual(networks[1].starts.first?["secret_of"], "call12", "the call it came with")
        XCTAssertEqual(networks[1].opened, ["secret 1"])
        call.reset()
        call.signedOut()
        try start()
        XCTAssertNil(networks[2].starts.first?["have_secret"])
        XCTAssertEqual(networks[2].opened, ["secret 3"])
    }

    /// Somebody signs out while the answer that brings the secret is still on its way.
    func testASecretThatComesAfterTheSignOutIsNotTheNextAccounts() throws {
        isSlow = true
        try press()
        call.signedOut()
        networks[0].goesOn?()
        time.pass(1000)
        isSlow = false
        try start()
        XCTAssertNil(networks[1].starts.first?["have_secret"])
        XCTAssertEqual(networks[1].opened, ["secret 2"])
        XCTAssertEqual(networks[0].opened, [])
    }

    // MARK: Where the sound goes

    /// iOS tells every change of the place in the same way, also the person's own choice.
    func testTheLoudspeakerCanBeChosenWithAHeadsetOn() async throws {
        audio.place = headset
        audio.places = [headset, .phone, .speaker]
        try start()
        XCTAssertEqual(call.place, headset)

        call.choose(.speaker)
        call.routeChanged(.override, from: onHeadset, to: onSpeaker)
        XCTAssertEqual(audio.applied, [.speaker])
        XCTAssertEqual(call.place, .speaker)

        // After a phone call iOS gives the headset first, then the loudspeaker again.
        call.interruptionBegan()
        call.goOn()
        call.routeChanged(.categoryChange, from: onHeadset, to: onSpeaker)
        XCTAssertEqual(audio.applied, [.speaker])

        // The headset that isn't in use goes away.
        audio.places = [.phone, .speaker]
        call.routeChanged(.oldDeviceUnavailable, from: onSpeaker, to: onSpeaker)
        XCTAssertEqual(call.place, .speaker)
    }

    /// Headphones that are put on after that take the sound again, and can be lost again.
    func testHeadphonesPutOnLaterAreTheNewerWish() throws {
        audio.place = headset
        audio.places = [headset, .phone, .speaker]
        try start()
        XCTAssertFalse(call.isAwayFromHeadset)
        call.choose(.phone)
        XCTAssertTrue(call.isAwayFromHeadset)
        call.routeChanged(.newDeviceAvailable, from: onSpeaker, to: onSpeaker)
        XCTAssertEqual(audio.applied, [.phone, headset])
        XCTAssertFalse(call.isAwayFromHeadset)
    }

    #if canImport(Loore)
    /// The recording goes on alone, with a headset on. The loudspeaker or the phone chosen
    /// for it is no lost headset: nothing pauses, and Resume after a phone call keeps the
    /// choice. A headset that is really lost pauses it, as in any recording.
    func testAPlaceChosenForARecordingThatGoesOnAlone() async throws {
        audio.place = headset
        audio.places = [headset, .phone, .speaker]
        isSlow = true
        let center = AudioCenter()
        let recorder = FakeRecorder()
        let turn = VoiceTurnController(backend: FakeVoiceBackend(), recorder: recorder, audio: FakeAudio(),
                                       notices: FakeNotices(), parentId: 50)
        turn.live = call
        center.call = call
        center.voiceController = turn
        func moved(_ reason: AVAudioSession.RouteChangeReason, _ from: AudioRoute, _ to: AudioRoute) {
            center.session.onEvent?(.routeChanged(reason: reason, from: from, to: to))
        }
        turn.start()
        for _ in 0..<400 where turn.state != .recording { try await Task.sleep(nanoseconds: 5_000_000) }
        time.pass(CallRules.startWithin + 1000) // the server doesn't answer the start
        XCTAssertEqual(turn.state, .recording)
        XCTAssertFalse(call.isOn)
        XCTAssertTrue(call.hasSound)

        for place in [CallPlace.speaker, .phone] {
            call.choose(place)
            moved(.override, onHeadset, onSpeaker)
            XCTAssertFalse(turn.isPaused, "\(place.kind) was chosen")
            call.choose(headset)
            moved(.override, onSpeaker, onHeadset)
        }
        call.choose(.speaker)
        moved(.override, onHeadset, onSpeaker)

        center.session.onEvent?(.interruptionBegan)
        XCTAssertTrue(turn.isPaused)
        center.session.onEvent?(.interruptionEnded(shouldResume: true))
        turn.resumeRecording()
        XCTAssertEqual(audio.timesAgain, 1)
        moved(.categoryChange, onHeadset, onSpeaker)
        XCTAssertFalse(turn.isPaused, "the loudspeaker is still chosen")

        call.choose(headset)
        moved(.override, onSpeaker, onHeadset)
        audio.place = .speaker
        audio.places = [.phone, .speaker]
        moved(.oldDeviceUnavailable, onHeadset, onSpeaker)
        XCTAssertTrue(turn.isPaused)
        XCTAssertFalse(recorder.calls.contains("stop"))
        turn.tearDown()
    }
    #endif

    /// A Bluetooth loudspeaker played music when the call began on the phone's own.
    func testACallThatBeginsOnTheLoudspeakerStaysThere() async throws {
        try start()
        let music = AudioRoute(inputs: [], outputs: [.init(type: .bluetoothA2DP, name: "Kitchen", uid: "BB-tacl")])
        call.routeChanged(.categoryChange, from: music, to: onSpeaker)
        XCTAssertEqual(audio.applied, [])
        XCTAssertEqual(call.place, .speaker)
    }

    func testAHeadsetThatGoesAwayHandsOverToTheEar() async throws {
        audio.place = headset
        audio.places = [headset, .phone, .speaker]
        try start()
        audio.place = .speaker
        audio.places = [.phone, .speaker]
        call.routeChanged(.oldDeviceUnavailable, from: onHeadset, to: onSpeaker)
        XCTAssertEqual(audio.applied, [.phone])
        XCTAssertEqual(call.place, .phone)
    }

    // MARK: A phone call in the middle

    /// The person talks on the phone for an hour, and the app is awake: the recording
    /// is all there is then, and waits as after any phone call.
    func testAfterThreeMinutesOnThePhoneTheRecordingIsAlone() async throws {
        try start()
        try await sayASentenceAndLetLooreSpeak()
        var wasHeld = false
        call.onOver = { [unowned self] in overs.append($0); wasHeld = call.isHeld }
        call.interruptionBegan()
        time.pass(170_000)
        XCTAssertTrue(call.isHeld)
        time.pass(15_000)
        XCTAssertEqual(overs.map(\.how), [.recording(.hidden)])
        XCTAssertNotNil(overs.first?.parentId, "under Loore's last answer")
        XCTAssertTrue(wasHeld, "the recording is paused")
        XCTAssertFalse(call.isOn)
        XCTAssertFalse(call.isHeld)
        XCTAssertFalse(call.goOn())
        XCTAssertFalse(sounds[0].isOn)
        try along.microphone.resume()
        XCTAssertTrue(sounds[0].isOn, "Resume, as after any phone call")
    }

    /// iOS has put the app to sleep meanwhile: no timer came.
    func testAfterAnHourTheMicrophoneDoesNotGoOnByItself() async throws {
        try start()
        try await sayASentenceAndLetLooreSpeak()
        call.interruptionBegan()
        time.sleep(3_600_000)
        call.appBecameActive()
        XCTAssertFalse(sounds[0].isOn)
        XCTAssertEqual(audio.timesAgain, 0)
        XCTAssertEqual(overs.map(\.how), [.recording(.hidden)])
    }

    func testAShortPhoneCallAndItGoesOn() async throws {
        try start()
        try await sayASentenceAndLetLooreSpeak()
        call.interruptionBegan()
        time.pass(100_000)
        XCTAssertTrue(call.goOn())
        XCTAssertTrue(sounds[0].isOn)
        // The next one is counted from its own beginning.
        call.interruptionBegan()
        time.pass(100_000)
        XCTAssertTrue(call.isHeld)
        XCTAssertEqual(call.phase, .live)
        XCTAssertTrue(call.goOn())
    }

    /// iOS says that the phone call is over a moment before it gives the sound to anybody.
    func testTheSoundIsFreeAndNotGivenYet() async throws {
        try start()
        call.interruptionBegan()
        audio.isTaken = true
        call.interruptionEnded(shouldResume: true)
        XCTAssertTrue(call.isHeld)
        time.pass(700)
        XCTAssertTrue(call.isHeld)
        audio.isTaken = false
        time.pass(400)
        XCTAssertFalse(call.isHeld, "it goes on by itself")
        XCTAssertTrue(sounds[0].isOn)
        let tries = audio.timesAgain
        time.pass(20_000)
        XCTAssertEqual(audio.timesAgain, tries)

        // It is taken again meanwhile: then nobody tries.
        call.interruptionBegan()
        audio.isTaken = true
        call.interruptionEnded(shouldResume: true)
        call.interruptionBegan()
        audio.isTaken = false
        time.pass(20_000)
        XCTAssertTrue(call.isHeld)
        XCTAssertTrue(call.goOn(), "Continue")
    }

    /// The other app keeps it: some seconds, then only "Continue" and the way back into the app.
    func testTheSoundIsNotGivenForLong() async throws {
        try start()
        call.interruptionBegan()
        audio.isTaken = true
        call.interruptionEnded(shouldResume: true)
        time.pass(60_000)
        XCTAssertEqual(audio.timesAgain, 10)
        XCTAssertTrue(call.isHeld)
        audio.isTaken = false
        XCTAssertTrue(call.goOn())

        // The screen is left while it tries.
        call.interruptionBegan()
        audio.isTaken = true
        call.interruptionEnded(shouldResume: true)
        call.reset()
        let tries = audio.timesAgain
        audio.isTaken = false
        time.pass(20_000)
        XCTAssertEqual(audio.timesAgain, tries)
        XCTAssertFalse(sounds[0].isOn)
    }

    // MARK: Between the press on Record and the server's answer

    private func buffer(_ count: AVAudioFrameCount) throws -> AVAudioPCMBuffer {
        let format = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: 48000, channels: 1))
        let buffer = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: count))
        buffer.frameLength = count
        return buffer
    }

    /// The server opens the recording after four seconds (staging, 29 December 2026).
    /// What was said since the press is in the recording and in the conversation.
    func testASlowServerCostsNoWord() throws {
        let microphone = try XCTUnwrap(call.press(nodeId: 7))
        var heard: [AVAudioFrameCount] = []
        microphone.onBuffer = { heard.append($0.frameLength) }
        for i in 1...40 { sounds[0].outlet.give(try buffer(AVAudioFrameCount(4800 + i))) }
        networks[0].sentences = ["I called my sister this morning."]
        try hear(voice: true, 1500)
        try hear(voice: false, 2500)
        XCTAssertEqual(networks[0].sent, 0)

        along = Along("recording", microphone)
        try microphone.start()
        XCTAssertEqual(heard, (1...40).map { AVAudioFrameCount(4800 + $0) }, "all of it, in its order")
        sounds[0].outlet.give(try buffer(1))
        XCTAssertEqual(heard.last, 1, "and what comes now after it")
        call.open(along: along, nodeId: 7, entry: nil)
        time.pass(700)
        XCTAssertEqual(call.phase, .live)
        XCTAssertGreaterThan(networks[0].sent, 0)
        XCTAssertEqual(call.picture?.words, "I called my sister this morning.")
        try hear(voice: false, 600)
        XCTAssertTrue(networks[0].arrived.contains { $0.text == "I called my sister this morning." },
                      "the pause was long enough already: Loore answers")
    }

    /// On a full connection the start is answered after ten seconds (30 December 2026, twice
    /// more than 5): the page says "Starting", and what is said until then is understood as
    /// one piece, with its pauses, and answered once.
    func testTheConversationBeginsWhenTheAnswerComes() throws {
        isSlow = true
        let microphone = try XCTUnwrap(call.press(nodeId: 7))
        networks[0].sentences = ["I called my sister this morning. And my brother?"]
        try hear(voice: true, 1500)
        try hear(voice: false, 1500)
        along = Along("recording", microphone)
        call.open(along: along, nodeId: 7, entry: nil)
        try hear(voice: true, 1500)
        try hear(voice: false, 5500)
        XCTAssertEqual(call.phase, .starting)
        XCTAssertNotEqual(call.picture?.state, .reconnecting, "it hasn't been there yet")
        XCTAssertEqual(networks[0].opened, [])
        XCTAssertEqual(overs.count, 0)

        networks[0].goesOn?()
        XCTAssertEqual(call.phase, .live)
        try hear(voice: false, 1500)
        XCTAssertEqual(networks[0].items, 1)
        XCTAssertGreaterThan(networks[0].sent, 3, "in pieces of a second")
        XCTAssertEqual(networks[0].arrived.filter { $0.path == CallPath.turn }.map(\.text),
                       ["I called my sister this morning. And my brother?"])
        XCTAssertEqual(along.cuts, 1, "the recording can let go of it")
    }

    /// The start may stay open for 20 s. A phone call takes the microphone from the recording,
    /// too, in that time, and gives it back; if the start is given up meanwhile, the recording
    /// is paused. A headset that is taken away hands over to the ear, as in a conversation.
    func testAPhoneCallAndALostHeadsetWhileTheStartIsOpen() throws {
        isSlow = true
        audio.place = headset
        audio.places = [headset, .phone, .speaker]
        try press()
        try along.microphone.start()
        audio.place = .speaker
        audio.places = [.phone, .speaker]
        call.routeChanged(.oldDeviceUnavailable, from: onHeadset, to: onSpeaker)
        XCTAssertEqual(audio.applied, [.phone])
        XCTAssertTrue(sounds[0].isOn)

        call.interruptionBegan()
        XCTAssertTrue(call.isHeld)
        XCTAssertFalse(sounds[0].isOn, "nothing is recorded")
        time.pass(5000)
        call.interruptionEnded(shouldResume: true)
        XCTAssertFalse(call.isHeld)
        XCTAssertTrue(sounds[0].isOn)
        XCTAssertEqual(call.phase, .starting)

        call.interruptionBegan()
        var wasHeld = false
        call.onOver = { [unowned self] in (wasHeld, overs) = (call.isHeld, overs + [$0]) }
        time.pass(20_000)
        XCTAssertEqual(overs.map(\.how), [.recording(.slow)])
        XCTAssertTrue(wasHeld, "the recording is paused")
        XCTAssertFalse(sounds[0].isOn)
        try along.microphone.resume()
        XCTAssertTrue(sounds[0].isOn, "Resume, as after any phone call")
    }

    /// A start that got no answer is asked for once more; not when nobody waits for it, and
    /// not when the server has refused it.
    func testAStartWithoutAnAnswerIsAskedForOnceMore() throws {
        isSlow = true
        func press(_ failure: CallFailure) throws -> Network {
            try self.press(in: 7)
            let network = networks.last!
            network.refusal = failure
            network.isSlow = false
            network.goesOn?()
            return network
        }
        var network = try press(CallFailure())
        network.refusal = nil
        XCTAssertEqual(call.phase, .starting)
        time.pass(1200)
        XCTAssertEqual(network.starts.count, 2)
        XCTAssertEqual(call.phase, .live)

        network = try press(CallFailure())
        call.reset()
        time.pass(5000)
        XCTAssertEqual(network.starts.count, 1)

        overs = []
        network = try press(CallFailure())
        time.pass(1200)
        XCTAssertEqual(network.starts.count, 2, "and not a third time")
        XCTAssertEqual(overs.map(\.how), [.recording(.slow)])
        time.pass(5000)
        XCTAssertEqual(network.starts.count, 2)

        overs = []
        network = try press(CallFailure(status: 429))
        XCTAssertEqual(overs.map(\.how), [.recording(.refused)], "at once")
        time.pass(5000)
        XCTAssertEqual(network.starts.count, 1)
    }

    /// The sound from before is cut into the same segments as if it had come live: not at
    /// every short pause.
    func testAShortPauseBeforeTheOpeningIsNoEndOfASentence() throws {
        func speak() throws {
            for pause in [240.0, 240, 700, 240, 1500] {
                try hear(voice: true, 500)
                try hear(voice: false, pause)
            }
        }
        try start(in: 7)
        try speak()
        time.pass(1000)
        call.reset()
        time.pass(1000)

        let microphone = try XCTUnwrap(call.press(nodeId: 7))
        try speak()
        along = Along("recording", microphone)
        call.open(along: along, nodeId: 7, entry: nil)
        time.pass(1000)
        XCTAssertGreaterThan(networks[0].items, 0)
        XCTAssertEqual(networks[1].items, networks[0].items)
    }

    /// A long silence before the opening: its words are not late, they are only sent now.
    func testALongSilenceBeforeTheOpening() throws {
        let microphone = try XCTUnwrap(call.press(nodeId: 7))
        try hear(voice: true, 1500)
        try hear(voice: false, 6000)
        along = Along("recording", microphone)
        call.open(along: along, nodeId: 7, entry: nil)
        time.pass(2000)
        XCTAssertEqual(networks[0].arrived.filter { $0.path == CallPath.turn }.map(\.text),
                       ["I called my sister this morning."], "one turn, with its words")
    }

    /// Something said before the recording was open got no words: Stop notices it as it
    /// does later, and the recording answers instead of the words that came after it.
    func testWordsFromBeforeTheOpeningAreMissedAtStop() {
        var now = 10_000.0
        let engine = CallEngine(clock: { now })
        engine.heard(since: now - 4000)
        _ = engine.handle(.sound(since: 3500, sure: true))
        _ = engine.handle(.silence(since: 1000))
        now += 300
        _ = engine.handle(.words(segment: 1, text: "", final: true))
        now += 5000
        _ = engine.handle(.sound(since: 0, sure: true))
        now += 1000
        _ = engine.handle(.stop())
        now += 300
        var how: [CallPlainReason] = []
        for command in engine.handle(.words(segment: 2, text: "And my brother?", final: true)) {
            if case .over(.recording(let why, _)) = command { how.append(why) }
            if case .turn = command { XCTFail("what was said first would be lost") }
        }
        XCTAssertEqual(how, [.finalize])
    }

    /// Two sentences before the opening. Of the second one's sound, which has the first one's
    /// again before it, only the repeated words come, and then the transcription says nothing
    /// more: the turn has to say that words are missing, or its recording is let go of.
    func testATranscriptionThatFallsSilentWhileItCatchesUp() {
        var now = 10_000.0
        var turns: [CallTurn] = []
        let engine = CallEngine(clock: { now })
        func handle(_ event: CallEvent) {
            for case .turn(let turn) in engine.handle(event) { turns.append(turn) }
        }
        func wait(_ ms: Double) {
            for _ in 0..<Int(ms / 100) {
                now += 100
                handle(.tick(dip: 0))
            }
        }
        engine.heard(since: now - 500)
        for _ in 0..<2 {
            handle(.sound(since: 0))
            wait(1500)
            handle(.silence(since: 0))
            wait(700)
            engine.nothingIsLate()
        }
        XCTAssertEqual(turns, [])
        wait(500)
        handle(.words(segment: 1, text: "I called my sister.", final: true))
        wait(200)
        handle(.words(segment: 2, text: "I called my sister."))
        wait(4000)
        XCTAssertEqual(turns.first?.segments, [1, 2])
        XCTAssertEqual(turns.first?.missing, true)
    }

    /// Muted while the server still opens the recording: nothing of that time is kept, for
    /// the recording or for the conversation.
    func testMuteBeforeTheRecordingIsOpen() throws {
        let microphone = try XCTUnwrap(call.press(nodeId: 7))
        var heard: [AVAudioFrameCount] = []
        microphone.onBuffer = { heard.append($0.frameLength) }
        networks[0].sentences = ["I called my sister this morning."]
        sounds[0].outlet.give(try buffer(1))
        try hear(voice: true, 1500)
        call.mute(true)
        sounds[0].outlet.give(try buffer(2))
        try hear(voice: true, 2000)
        call.mute(false)
        sounds[0].outlet.give(try buffer(3))
        try hear(voice: false, 500)
        along = Along("recording", microphone)
        try microphone.start()
        XCTAssertEqual(heard, [1, 3])
        call.open(along: along, nodeId: 7, entry: nil)
        time.pass(1500)
        XCTAssertLessThan(Double(networks[0].sent), 2500 / CallVoice.frameMs)
        XCTAssertEqual(networks[0].arrived.filter { $0.path == CallPath.turn }.map(\.text),
                       ["I called my sister this morning."])
    }

    /// The start is refused, and the conversation's sound brings nothing either: nobody is
    /// alarmed while it goes through its tries, and the ordinary microphone takes over.
    func testARefusedStartAndNoSound() throws {
        engines = []
        isSlow = true
        let microphone = try XCTUnwrap(call.press(nodeId: nil))
        networks[0].refusal = CallFailure(status: 429)
        along = Along("recording", microphone)
        try microphone.start()
        call.open(along: along, nodeId: nil, entry: nil)
        var hasFailed = false
        call.onMicrophoneFailed = { hasFailed = true }
        networks[0].goesOn?()
        XCTAssertFalse(call.isOn)
        time.pass(6000)
        XCTAssertFalse(hasFailed)
        XCTAssertEqual(microphones.map(\.isOn), [true])
    }

    /// It never opens it: the microphone goes off, and nothing of it is kept for the next.
    func testARecordingThatNeverOpensLeavesNothing() throws {
        let microphone = try XCTUnwrap(call.press(nodeId: nil))
        sounds[0].outlet.give(try buffer(4800))
        try hear(voice: true, 4000)
        call.reset()
        XCTAssertFalse(sounds[0].isOn)
        XCTAssertFalse(call.isOn)
        XCTAssertFalse(networks[0].arrived.contains { !$0.text.isEmpty })
        XCTAssertEqual(overs, [])

        var heard = 0
        microphone.onBuffer = { _ in heard += 1 }
        let next = try XCTUnwrap(call.press(nodeId: nil))
        next.onBuffer = { _ in heard += 1 }
        try next.start()
        along = Along("recording", next)
        call.open(along: along, nodeId: nil, entry: nil)
        time.pass(1000)
        XCTAssertEqual(heard, 0)
        XCTAssertEqual(networks[1].sent, 0)
    }

    /// Stop while the server still opens it: the microphone goes off at once, and what was
    /// said gets its answer.
    func testStopBeforeTheRecordingIsOpen() throws {
        let microphone = try XCTUnwrap(call.press(nodeId: 7))
        var heard = 0
        microphone.onBuffer = { _ in heard += 1 }
        sounds[0].outlet.give(try buffer(4800))
        networks[0].sentences = ["I called my sister this morning."]
        try hear(voice: true, 1500)
        call.stopEarly()
        XCTAssertFalse(sounds[0].isOn)
        time.pass(3000)
        call.appBecameActive()
        XCTAssertFalse(sounds[0].isOn, "it stays off")

        along = Along("recording", microphone)
        try microphone.start()
        XCTAssertEqual(heard, 1)
        call.open(along: along, nodeId: 7, entry: nil)
        XCTAssertNotEqual(call.picture?.state, .noMicrophone)
        XCTAssertTrue(call.stop())
        time.pass(3000)
        XCTAssertEqual(overs.count, 1)
        guard case .answered? = overs.first?.how else { return XCTFail("\(overs)") }
        XCTAssertEqual(networks[0].timesArrived("I called my sister this morning."), 1)
    }

    /// A phone call comes and ends while the server still opens it.
    func testAPhoneCallBeforeTheOpening() throws {
        let microphone = try XCTUnwrap(call.press(nodeId: 7))
        try hear(voice: true, 1000)
        call.interruptionBegan()
        XCTAssertFalse(sounds[0].isOn)
        time.pass(4000)
        call.interruptionEnded(shouldResume: true)
        XCTAssertTrue(sounds[0].isOn)
        XCTAssertFalse(call.isHeld)
        try hear(voice: true, 1000)
        along = Along("recording", microphone)
        call.open(along: along, nodeId: 7, entry: nil)
        time.pass(500)
        XCTAssertEqual(call.picture?.state, .listening)
        XCTAssertNil(call.picture?.blocked)

        // With Stop before it: the microphone stays off.
        call.reset()
        _ = try XCTUnwrap(call.press(nodeId: 7))
        try hear(voice: true, 1000)
        call.stopEarly()
        call.interruptionBegan()
        time.pass(1000)
        call.interruptionEnded(shouldResume: true)
        XCTAssertFalse(sounds[1].isOn)
        XCTAssertFalse(call.isHeld)
    }

    func testTheKeptSoundHasALimit() throws {
        let outlet = CallOutlet()
        for i in 1...2000 { outlet.give(try buffer(AVAudioFrameCount(4800 + i))) }
        var heard: [AVAudioFrameCount] = []
        outlet.set { heard.append($0.frameLength) }
        XCTAssertEqual(heard.first, 4801, "the beginning stays")
        let seconds = heard.reduce(0.0) { $0 + Double($1) / 48000 }
        XCTAssertEqual(seconds, CallOutlet.longestKept, accuracy: 0.2)
    }

    // MARK: A microphone that brings nothing from the start

    func testTheMicrophoneBringsNothingAndTheServerIsQuick() async throws {
        engines = []
        try start()
        time.pass(2500)
        XCTAssertEqual(call.picture?.state, .noMicrophone)
    }

    /// Two seconds without a sound are over before the server has answered.
    func testTheMicrophoneBringsNothingAndTheServerIsSlow() async throws {
        engines = []
        isSlow = true
        try press()
        time.pass(3000)
        XCTAssertEqual(call.phase, .starting)
        try XCTUnwrap(networks.last?.goesOn)()
        XCTAssertEqual(call.phase, .live)
        XCTAssertEqual(call.picture?.state, .noMicrophone)
        XCTAssertNil(call.picture?.blocked, "nothing to continue: no other app has said that it has the sound")

        // It comes after all.
        engines?.last?.tap?(try sound())
        for _ in 0..<500 where call.picture?.state == .noMicrophone { try await Task.sleep(nanoseconds: 2_000_000) }
        XCTAssertEqual(call.picture?.state, .listening)
    }

    private func sound() throws -> AVAudioPCMBuffer {
        let format = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: 48000, channels: 1))
        let buffer = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 4800))
        buffer.frameLength = 4800
        return buffer
    }

    /// The phone has a microphone, and the conversation's sound brings nothing of it: the
    /// ordinary one takes over within six seconds, and the recording goes on with it.
    func testAConversationWithoutSoundLeavesTheRecordingTheOrdinaryMicrophone() throws {
        engines = []
        try start(in: 7)
        var heard = 0
        along.microphone.onBuffer = { _ in heard += 1 }
        try along.microphone.start()
        var hasFailed = false
        call.onMicrophoneFailed = { hasFailed = true }
        time.pass(5500)
        XCTAssertEqual(overs.map(\.how), [.recording(.lost)])
        XCTAssertEqual(overs.first?.parentId, 7)
        XCTAssertEqual(call.alone, .lost)
        XCTAssertEqual(audio.timesToRecording, 1)
        XCTAssertFalse(engines!.contains { $0.isRunning })
        let ordinary = try XCTUnwrap(microphones.last)
        XCTAssertTrue(ordinary.isOn)
        ordinary.onBuffer?(try sound())
        XCTAssertEqual(heard, 1, "the same recording has its sound now")
        XCTAssertFalse(call.hasSound, "no place to choose, as in any recording")
        XCTAssertFalse(hasFailed, "nobody is alarmed")

        // A phone call, and the end, as in any recording.
        along.microphone.pause()
        XCTAssertFalse(ordinary.isOn)
        try along.microphone.resume()
        XCTAssertTrue(ordinary.isOn)
        XCTAssertEqual(audio.timesAgain, 0, "not the conversation's session")
        along.microphone.stop()
        XCTAssertFalse(ordinary.isOn)
        XCTAssertEqual(audio.timesToPlayback, 0)
        time.pass(60_000)
        XCTAssertEqual(microphones.count, 1)
    }

    /// The server was slow to begin the recording.
    func testTheSoundGaveUpBeforeTheRecordingHadItsSession() throws {
        engines = []
        let microphone = try XCTUnwrap(call.press(nodeId: nil))
        time.pass(7000)
        XCTAssertEqual(microphones.map(\.isOn), [true])
        along = Along("recording", microphone)
        call.open(along: along, nodeId: nil, entry: nil)
        time.pass(100)
        XCTAssertEqual(overs.map(\.how), [.recording(.lost)])
        XCTAssertFalse(call.isOn)
        XCTAssertTrue(microphones[0].isOn)
    }

    /// Twice in a row, and the next recording begins with the ordinary microphone: nothing
    /// of its first seconds is lost.
    func testAPhoneWithoutThatSoundIsNotAskedForEver() throws {
        engines = []
        for _ in 0..<2 {
            try start()
            time.pass(6000)
            along.microphone.stop()
        }
        XCTAssertEqual(overs.map(\.how), [.recording(.lost), .recording(.lost)])
        XCTAssertNil(call.press(nodeId: nil), "the recording takes the microphone itself")
    }

    // MARK: Over Loore's voice

    /// The web's test of the same: all of a whisper is sent, but Loore goes on at its
    /// level until there is a word, and that stops it.
    func testAWhisperOverLooreStopsItByItsFirstWordOnly() throws {
        let network = Network(time)
        let player = Player()
        let session = CallSession(
            time: time, server: CallServer(network: network, time: time),
            queue: CallRecordingQueue(network: network, time: time), player: player,
            timing: CallTiming(time: time) { _, _ in }, along: Along("recording", CallMicrophone(
                outlet: CallOutlet(), hold: {}, goOn: {}, end: {})),
            starting: CallLater(.begun(CallStart(callId: "c", secret: CallSecret(value: "s", url: "wss://example.invalid")))),
            onView: { _ in }, onOver: { _ in })
        func hear(_ ms: Double, _ size: (Double) -> Double) {
            let count = Int(ms / CallVoice.frameMs)
            for i in 0..<count {
                let loud = 9 + 6000 * size(Double(i) / Double(count))
                session.frame((0..<CallVoice.frame).map { _ in Int16(Double.random(in: -loud...loud)) })
                time.pass(CallVoice.frameMs)
            }
        }
        func syllables(_ count: Double) -> (Double) -> Double {
            { 0.12 + 0.88 * pow(sin(.pi * count * $0), 2) }
        }
        hear(500) { _ in 0 }
        hear(1500, syllables(6)) // a whisper is known while Loore is silent, too
        hear(1500) { _ in 0 }
        let news = try XCTUnwrap(network.news, "the turn is sent and answered")
        news(.event(type: "text", data: #"{"text":"You could tell her on Sunday."}"#))
        news(.event(type: "part", data: #"{"index":0,"url":"/a.mp3","seconds":9,"text":"You could tell her on Sunday."}"#))
        hear(1000) { _ in 0 }
        XCTAssertTrue(player.isSounding)

        let before = network.sent
        hear(620, syllables(3))
        hear(420) { _ in 0 }
        hear(1500, syllables(6))
        hear(100) { _ in 0 }
        XCTAssertGreaterThan(Double(network.sent - before) * CallVoice.frameMs, 2500, "from its first sound")
        XCTAssertEqual(player.done, [])
        XCTAssertEqual(network.timesArrived(to: CallPath.stop), 0)
        network.socket?.understand("Wait")
        XCTAssertEqual(player.done, ["silence"])
        time.pass(500)
        XCTAssertEqual(network.timesArrived(to: CallPath.stop), 1)
        session.drop()
    }
}
