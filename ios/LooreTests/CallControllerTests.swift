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
        func askForMicrophone() async -> Bool { true }
        func activateForCall() throws {}
        func reactivateForCall(on place: CallPlace) throws { timesAgain += 1 }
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
        func start(_ mixer: CallMixer) throws { isOn = true }
        func mute(_ on: Bool) {}
        func hold() { isOn = false; onLost?() }
        func goOn() throws { isOn = true; onBack?() }
        func stop(_ then: @escaping @MainActor () -> Void) { isOn = false; then() }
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
            guard message.contains("commit") else { return }
            network.items += 1
            let (id, text) = ("item\(network.items)", network.sentences.isEmpty ? "" : network.sentences.removeFirst())
            onMessage?(#"{"type":"input_audio_buffer.committed","item_id":"\#(id)"}"#)
            network.time.after(300) { [weak self] in
                self?.onMessage?(#"{"type":"conversation.item.input_audio_transcription.completed","item_id":"\#(id)","transcript":"\#(text)"}"#)
            }
        }

        func close() { isOpen = false }
    }

    private final class Network: CallPhoneNetwork {
        let time: SimulatedTime
        var appCloses = false
        var isOnline = true
        var sentences = ["I called my sister this morning."]
        var items = 0
        var nodes = 10
        /// What reached the server: path and words.
        var arrived: [(path: String, text: String)] = []
        /// Loore's answer is on its way in this stream.
        var news: (@MainActor (CallStreamNews) -> Void)?

        init(_ time: SimulatedTime) { self.time = time }

        func ask(_ path: String, _ body: [String: JSONValue]) async -> CallAnswer {
            nodes += 100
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

        func socket(url: String, secret: String) -> CallSocket { Socket(self) }
        func loadSound(_ url: String) async -> CallPlayer.Loaded { .samples([Float](repeating: 0.1, count: 48000)) }
        func timesArrived(_ words: String) -> Int { arrived.filter { $0.text.contains(words) }.count }
    }

    private let time = SimulatedTime()
    private let audio = Audio()
    private var sounds: [Sound] = []
    private var networks: [Network] = []
    private lazy var call = CallController(
        audio: audio, api: { makeStubbedClient() }, debugFolder: nil, time: time,
        makeNetwork: { [unowned self] _ in networks.append(Network(time)); return networks.last! },
        makeSound: { [unowned self] _ in sounds.append(Sound()); return sounds.last! })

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
}
