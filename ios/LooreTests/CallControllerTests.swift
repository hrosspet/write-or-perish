import AVFoundation
import XCTest
#if canImport(Loore)
@testable import Loore
#endif

/// The call beside the rest of the phone: a call that is still ending when the next
/// one begins, places for the sound, a long phone call, leaving, signing out. The
/// session, the rules and the transcription are the app's; the phone and the network
/// are pretended, and time passes when the test says so.
@MainActor
final class CallControllerTests: XCTestCase {
    private final class Audio: CallAudio {
        var microphone = AVAudioApplication.recordPermission.granted
        var place = CallPlace.speaker
        var places: [CallPlace] = [.phone, .speaker]
        var applied: [CallPlace] = []
        var timesAgain = 0
        var isTaken = false // by another app
        func askForMicrophone() async -> Bool { true }
        func activateForCall() throws {}
        func reactivateForCall(on place: CallPlace) throws {
            timesAgain += 1
            if isTaken { throw CallFailure() }
        }
        func deactivateCall() {}
        func apply(_ place: CallPlace) { applied.append(place); self.place = place }
        func currentCallPlace() -> CallPlace { place }
        func callPlaces() -> [CallPlace] { places }
    }

    private final class Sound: CallSound {
        var onFrame: (([Int16]) -> Void)?
        var onLost: (() -> Void)?
        var onBack: (() -> Void)?
        var isOn = false
        var isLost: Bool { !isOn }
        func start(_ mixer: CallMixer) throws { isOn = true }
        func mute(_ on: Bool) {}
        func hold() { isOn = false; onLost?() }
        func goOn() throws { isOn = true; onBack?() }
        func stop(_ then: @escaping @MainActor () -> Void) { isOn = false; then() }
    }

    /// A microphone that brings nothing, until the test says otherwise.
    private final class Engine: CallSoundEngine {
        let notificationObject: AnyObject = NSObject()
        var isRunning = false
        var tap: ((AVAudioPCMBuffer) -> Void)?
        func start(render: @escaping (UnsafeMutablePointer<Float>, Int) -> Void,
                   tap: @escaping (AVAudioPCMBuffer) -> Void) throws {
            isRunning = true
            self.tap = tap
        }
        func mute(_ on: Bool) {}
        func stopTap() { tap = nil }
        func stop() { isRunning = false }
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
        /// The server thinks about the start of the call until this is resumed.
        var isSlow = false
        var goesOn: CheckedContinuation<Void, Never>?
        var sentences = ["I called my sister this morning."]
        var items = 0
        var sent = 0 // frames of sound
        var nodes = 10
        /// What reached the server: path and words.
        var arrived: [(path: String, text: String)] = []
        /// Loore's answer is on its way in this stream.
        var news: (@MainActor (CallStreamNews) -> Void)?

        init(_ time: SimulatedTime) { self.time = time }

        func ask(_ path: String, _ body: [String: JSONValue]) async -> CallAnswer {
            nodes += 100
            if isSlow { await withCheckedContinuation { goesOn = $0 } }
            return .success(["call_id": .string("call\(nodes)"),
                             "transcription": .object(["value": "secret", "url": "wss://example.invalid"])])
        }

        func post(_ path: String, _ body: [String: JSONValue], timeout: TimeInterval,
                  _ done: @escaping @MainActor (CallAnswer) -> Void) {
            time.after(100) { [self] in
                guard isOnline else { return done(.failure(CallFailure())) }
                arrived.append((path, body["text"]?.stringValue ?? ""))
                nodes += 2
                done(.success(["entry_id": .from(nodes), "reply_id": .from(nodes + 1), "value": "secret", "url": "wss://example.invalid"]))
            }
        }

        func postLast(_ path: String, _ body: [String: JSONValue]) {
            if isOnline { arrived.append((path, body["text"]?.stringValue ?? "")) }
        }

        func upload(_ upload: CallUpload, _ done: @escaping @MainActor (CallAnswer) -> Void) {
            time.after(100) { done(self.isOnline ? .success([:]) : .failure(CallFailure())) }
        }

        func follow(_ replyId: Int, _ news: @escaping @MainActor (CallStreamNews) -> Void) -> CallStream {
            self.news = news
            return Stream()
        }

        var isFirstWordKnown = false
        weak var socket: Socket?
        func socket(url: String, secret: String) -> CallSocket {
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
    private lazy var call = CallController(
        audio: audio, api: { makeStubbedClient() }, debugFolder: nil, time: time,
        makeNetwork: { [unowned self] _ in 
            networks.append(Network(time))
            networks.last!.isSlow = isSlow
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
            return sounds.last!
        })

    private let headset = CallPlace(kind: .headset, name: "Headphones", uid: "AA-tsco")
    private let onHeadset = AudioRoute(inputs: [.init(type: .bluetoothHFP, name: "Headphones", uid: "AA-tsco")],
                                       outputs: [.init(type: .bluetoothHFP, name: "Headphones", uid: "AA-tsco")])
    private let onSpeaker = AudioRoute(inputs: [.init(type: .builtInMic, name: "iPhone Microphone", uid: "mic")],
                                       outputs: [.init(type: .builtInSpeaker, name: "Speaker", uid: "Speaker")])

    /// The page opens and its button is pressed.
    private func startCall(in node: Int? = nil) async throws {
        call.appeared(nodeId: node)
        call.start()
        for _ in 0..<500 where call.phase == .starting { await Task.yield() }
        XCTAssertEqual(call.phase, .live)
        time.pass(500)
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

    // MARK: The end of a call, and the next one

    /// Its last words were not saved when the page was left. When they are, the next
    /// call is already on, and hears nothing of it.
    func testWhatAnOldCallStillSaysDoesNotTouchTheNextOne() async throws {
        try await startCall()
        let first = networks[0]
        first.isOnline = false
        try hear(voice: true, 1500)
        try hear(voice: false, 1500)
        call.end()
        time.pass(6000)
        XCTAssertEqual(call.phase, .over)
        XCTAssertEqual(call.over?.trying, true)
        XCTAssertTrue(call.needsItsScreen, "no other page takes the unsaved words away")
        call.closed()

        try await startCall(in: 7)
        first.isOnline = true
        time.pass(30_000)
        XCTAssertEqual(first.timesArrived("I called my sister"), 1, "the words are saved, once")
        XCTAssertEqual(call.phase, .live)
        XCTAssertEqual(call.nodeId, 7)
        XCTAssertTrue(sounds[1].isOn)
        XCTAssertNil(call.over)
    }

    /// The page goes while the connection is gone: what was said last is tried on.
    func testLeavingWithoutAConnectionLosesNothing() async throws {
        try await startCall()
        networks[0].isOnline = false
        try hear(voice: true, 1500)
        call.closed()
        XCTAssertEqual(call.phase, .before)
        XCTAssertFalse(sounds[0].isOn, "the microphone is off at once")
        time.pass(4000)
        networks[0].isOnline = true
        time.pass(60_000)
        XCTAssertEqual(networks[0].timesArrived("I called my sister"), 1)
    }

    /// Then iOS closes the app: they go out in the seconds it gives.
    func testTheAppClosesWhileACallThatWasLeftIsStillEnding() async throws {
        try await startCall()
        networks[0].isOnline = false
        try hear(voice: true, 1500)
        call.closed()
        time.pass(4000)
        networks[0].isOnline = true
        NotificationCenter.default.post(name: UIApplication.willTerminateNotification, object: nil)
        XCTAssertTrue(networks[0].appCloses)
        XCTAssertEqual(networks[0].timesArrived("I called my sister"), 1)
    }

    func testAfterSigningOutNothingOfTheCallStays() async throws {
        try await startCall()
        try await sayASentenceAndLetLooreSpeak()
        XCTAssertNotNil(call.picture)
        call.signedOut()
        XCTAssertNil(call.picture)
        XCTAssertNil(call.nodeId)
        XCTAssertFalse(sounds[0].isOn)
    }

    /// What is said in a call is something of the person's own: Home no longer asks the
    /// first question (the web's `onEntry`).
    func testTheFirstTurnIsTheFirstEntry() async throws {
        let app = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(),
                           defaults: try XCTUnwrap(UserDefaults(suiteName: "call-first-entry")))
        app.useForTesting(api: makeStubbedClient(), user: try decode(
            CurrentUser.self, #"{"id": 1, "username": "ada", "approved": true, "has_own_entries": false}"#))
        call.app = app
        try await startCall()
        XCTAssertEqual(app.user?.hasOwnEntries, false)
        try hear(voice: true, 1500)
        try hear(voice: false, 1500)
        XCTAssertEqual(app.user?.hasOwnEntries, true)
    }

    // MARK: Where the sound goes

    /// iOS tells every change of the place in the same way, also the person's own choice.
    func testTheLoudspeakerCanBeChosenWithAHeadsetOn() async throws {
        audio.place = headset
        audio.places = [headset, .phone, .speaker]
        try await startCall()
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

    /// A Bluetooth loudspeaker played music when the call began on the phone's own.
    func testACallThatBeginsOnTheLoudspeakerStaysThere() async throws {
        try await startCall()
        let music = AudioRoute(inputs: [], outputs: [.init(type: .bluetoothA2DP, name: "Kitchen", uid: "BB-tacl")])
        call.routeChanged(.categoryChange, from: music, to: onSpeaker)
        XCTAssertEqual(audio.applied, [])
        XCTAssertEqual(call.place, .speaker)
    }

    func testAHeadsetThatGoesAwayHandsOverToTheEar() async throws {
        audio.place = headset
        audio.places = [headset, .phone, .speaker]
        try await startCall()
        audio.place = .speaker
        audio.places = [.phone, .speaker]
        call.routeChanged(.oldDeviceUnavailable, from: onHeadset, to: onSpeaker)
        XCTAssertEqual(audio.applied, [.phone])
        XCTAssertEqual(call.place, .phone)
    }

    // MARK: A phone call in the middle

    /// The person talks on the phone for an hour, and the app is awake.
    func testACallThatWaitsForThreeMinutesEndsAlsoWhenLooreWasSpeaking() async throws {
        try await startCall()
        try await sayASentenceAndLetLooreSpeak()
        call.interruptionBegan()
        time.pass(170_000)
        XCTAssertTrue(call.isHeld)
        time.pass(15_000)
        XCTAssertEqual(call.phase, .over)
        XCTAssertEqual(call.over?.reason, .quiet)
        XCTAssertFalse(call.goOn())
    }

    /// iOS has put the app to sleep meanwhile: no timer came.
    func testAfterAnHourTheMicrophoneDoesNotGoOnAgain() async throws {
        try await startCall()
        try await sayASentenceAndLetLooreSpeak()
        call.interruptionBegan()
        time.sleep(3_600_000)
        call.appBecameActive()
        XCTAssertFalse(sounds[0].isOn)
        XCTAssertEqual(audio.timesAgain, 0)
        time.pass(5000)
        XCTAssertEqual(call.phase, .over)
        XCTAssertEqual(call.over?.reason, .quiet)
    }

    func testAShortPhoneCallAndItGoesOn() async throws {
        try await startCall()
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
        try await startCall()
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
        try await startCall()
        call.interruptionBegan()
        audio.isTaken = true
        call.interruptionEnded(shouldResume: true)
        time.pass(60_000)
        XCTAssertEqual(audio.timesAgain, 10)
        XCTAssertTrue(call.isHeld)
        audio.isTaken = false
        XCTAssertTrue(call.goOn())

        // The call is left while it tries.
        call.interruptionBegan()
        audio.isTaken = true
        call.interruptionEnded(shouldResume: true)
        call.closed()
        let tries = audio.timesAgain
        audio.isTaken = false
        time.pass(20_000)
        XCTAssertEqual(audio.timesAgain, tries)
        XCTAssertFalse(sounds[0].isOn)
    }

    // MARK: A microphone that brings nothing from the start

    func testTheMicrophoneBringsNothingAndTheServerIsQuick() async throws {
        engines = []
        try await startCall()
        time.pass(2500)
        XCTAssertEqual(call.picture?.state, .noMicrophone)
    }

    /// Two seconds without a sound are over before the server has answered.
    func testTheMicrophoneBringsNothingAndTheServerIsSlow() async throws {
        engines = []
        isSlow = true
        call.appeared(nodeId: nil)
        call.start()
        for _ in 0..<500 where networks.last?.goesOn == nil { await Task.yield() }
        time.pass(3000)
        XCTAssertEqual(call.phase, .starting)
        try XCTUnwrap(networks.last?.goesOn).resume()
        for _ in 0..<500 where call.phase == .starting { await Task.yield() }
        XCTAssertEqual(call.phase, .live)
        XCTAssertEqual(call.picture?.state, .noMicrophone)
        XCTAssertNil(call.picture?.blocked, "nothing to continue: no other app has said that it has the sound")
        time.pass(10_000)
        XCTAssertEqual(call.picture?.state, .noMicrophone)

        // It comes after all.
        let format = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: 48000, channels: 1))
        let buffer = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 4800))
        buffer.frameLength = 4800
        engines?.last?.tap?(buffer)
        for _ in 0..<500 where call.picture?.state == .noMicrophone { try await Task.sleep(nanoseconds: 2_000_000) }
        XCTAssertEqual(call.picture?.state, .listening)
    }

    // MARK: Over Loore's voice

    /// The web's test of the same: all of a whisper is sent, but Loore goes on at its
    /// level until there is a word, and that stops it.
    func testAWhisperOverLooreStopsItByItsFirstWordOnly() throws {
        let network = Network(time)
        let player = Player()
        let session = CallSession(
            time: time, network: network, queue: CallRecordingQueue(network: network, time: time), player: player,
            timing: CallTiming(time: time) { _, _ in },
            started: CallStart(callId: "c", secret: CallSecret(value: "s", url: "wss://example.invalid")),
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
