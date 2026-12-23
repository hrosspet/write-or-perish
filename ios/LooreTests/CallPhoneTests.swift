import AVFoundation
import XCTest
@testable import Loore

/// What only a phone's call has: the audio session beside an ordinary recording's,
/// the places the sound goes to, and a microphone that goes away.
@MainActor
final class CallAudioSessionTests: XCTestCase {
    /// #423: an ordinary recording is the same before and after a call, and nothing
    /// else gets the session during one.
    func testARecordingBeforeDuringAndAfterACall() throws {
        let controller = AudioSessionController(recordingLog: log())
        let session = AVAudioSession.sharedInstance()

        try controller.activateForRecording()
        XCTAssertEqual(session.mode, .default)

        try controller.activateForCall()
        XCTAssertEqual(session.mode, .voiceChat)
        XCTAssertThrowsError(try controller.activateForRecording())
        controller.activateForPlayback()
        controller.switchToPlaybackAfterRecording()
        controller.deactivate()
        XCTAssertEqual(session.category, .playAndRecord)
        XCTAssertEqual(session.mode, .voiceChat, "the call keeps its session")

        controller.deactivateCall()
        try controller.activateForRecording()
        XCTAssertEqual(session.category, .playAndRecord)
        XCTAssertEqual(session.mode, .default)
        XCTAssertEqual(session.categoryOptions, AudioSessionController.recording.options)
        XCTAssertNil(session.preferredInput)
        controller.deactivate()
    }

    /// iOS has started its sound services anew, and the call could not go on.
    func testAfterAResetTheCallsSettingsAreTakenBackToo() throws {
        let controller = AudioSessionController(recordingLog: log())
        let session = AVAudioSession.sharedInstance()
        try controller.activateForCall()
        XCTAssertTrue(session.prefersNoInterruptionsFromSystemAlerts)
        NotificationCenter.default.post(name: AVAudioSession.mediaServicesWereResetNotification, object: session)
        controller.deactivateCall()
        XCTAssertFalse(session.prefersNoInterruptionsFromSystemAlerts)
        XCTAssertNil(session.preferredInput)
    }

    private func log() -> RecordingLog {
        RecordingLog(directory: FileManager.default.temporaryDirectory.appendingPathComponent("call-\(UUID().uuidString)"))
    }
}

final class CallPlaceTests: XCTestCase {
    private let hfp = AudioRoute.Port(type: .bluetoothHFP, name: "Headphones", uid: "AA:BB:CC:DD:EE:FF-tsco")
    private let builtIn = AudioRoute.Port(type: .builtInMic, name: "iPhone Microphone", uid: "Built-In Microphone")
    private let speaker = AudioRoute.Port(type: .builtInSpeaker, name: "Speaker", uid: "Speaker")
    private let plug = AudioRoute.Port(type: .headphones, name: "Headphones", uid: "Wired Headphones")
    private let wired = AudioRoute.Port(type: .headsetMic, name: "Headset Microphone", uid: "Wired Headset")

    func testThePlacesToChooseFrom() {
        let phone = AudioRoute(inputs: [builtIn], outputs: [speaker])
        XCTAssertEqual(CallPlace.all(phone, available: [builtIn]).map(\.kind), [.phone, .speaker])
        XCTAssertEqual(CallPlace.all(phone, available: [builtIn, hfp]).map(\.kind), [.headset, .phone, .speaker])
        let plugged = AudioRoute(inputs: [wired], outputs: [plug])
        XCTAssertEqual(CallPlace.all(plugged, available: [builtIn, wired]).map(\.kind), [.headset, .speaker],
                       "with a cable in, iOS has no earpiece")
        XCTAssertEqual(CallPlace.current(plugged).uid, wired.uid)
    }

    /// iOS has two names for the two ports of one cable. The menu ticks the entry that is
    /// the same as the place in use.
    func testACableHasOneName() {
        let plugged = AudioRoute(inputs: [wired], outputs: [plug])
        XCTAssertEqual(CallPlace.all(plugged, available: [builtIn, wired]).map(\.name), ["Headphones", "Speaker"])
        XCTAssertTrue(CallPlace.all(plugged, available: [builtIn, wired]).contains(.current(plugged)))
        let aloud = AudioRoute(inputs: [builtIn], outputs: [speaker])
        XCTAssertEqual(CallPlace.all(aloud, available: [builtIn, wired]).map(\.name), ["Headphones", "Speaker"])

        // A USB headset whose microphone is called something else.
        let usb = AudioRoute(inputs: [.init(type: .usbAudio, name: "Microphone", uid: "usb-in")],
                             outputs: [.init(type: .usbAudio, name: "Desk Phone", uid: "usb-out")])
        let places = CallPlace.all(usb, available: [builtIn] + usb.inputs)
        XCTAssertEqual(places.map(\.name), ["Desk Phone", "Speaker"])
        XCTAssertTrue(places.contains(.current(usb)))
    }
}

/// The phone's sound with engines that only pretend.
@MainActor
final class PhoneCallSoundTests: XCTestCase {
    private final class Engine: CallSoundEngine {
        let notificationObject: AnyObject = NSObject()
        var isRunning = false
        var isMuted = false
        var isTapped = false
        var fails: Bool
        var tap: ((AVAudioPCMBuffer) -> Void)?

        init(fails: Bool) { self.fails = fails }

        func start(render: @escaping (UnsafeMutablePointer<Float>, Int) -> Void,
                   tap: @escaping (AVAudioPCMBuffer) -> Void) throws {
            if fails { throw MicrophoneSource.SourceError.noInput }
            (isRunning, isTapped, self.tap) = (true, true, tap)
        }
        func mute(_ on: Bool) { isMuted = on }
        func stopTap() { isTapped = false }
        func stop() { (isRunning, isTapped) = (false, false) }

        /// 100 ms of a quiet room, as the tap gives it.
        func hear() {
            let format = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 48000, channels: 1, interleaved: false)!
            let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 4800)!
            buffer.frameLength = 4800
            tap?(buffer)
        }
    }

    private let time = SimulatedTime()
    private var engines: [Engine] = []
    private var fails = false
    private var frames = 0
    private var said: [String] = []

    private func makeSound() -> PhoneCallSound {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("call-\(UUID().uuidString)")
        let sound = PhoneCallSound(time: time, recordingLog: RecordingLog(directory: folder), latency: { 0 }) { [unowned self] in
            self.engines.append(Engine(fails: self.fails))
            return self.engines.last!
        }
        sound.onFrame = { [unowned self] _ in self.frames += 1 }
        sound.onLost = { [unowned self] in self.said.append("lost") }
        sound.onBack = { [unowned self] in self.said.append("back") }
        return sound
    }

    private func hear(_ engine: Engine) {
        engine.hear()
        RunLoop.main.run(until: Date().addingTimeInterval(0.02)) // the tap's thread hands over to the main one
    }

    func testAPhoneCallTakesTheMicrophoneAndItGoesOnMuted() throws {
        let sound = makeSound()
        try sound.start(CallMixer())
        hear(engines[0])
        XCTAssertGreaterThan(frames, 2)
        sound.mute(true)

        sound.hold()
        XCTAssertFalse(engines[0].isRunning)
        XCTAssertEqual(said, ["lost"])
        time.pass(60_000)
        XCTAssertEqual(engines.count, 1, "nothing is tried while another app has the sound")

        fails = true
        XCTAssertThrowsError(try sound.goOn())
        time.pass(60_000)
        XCTAssertEqual(engines.count, 2, "it still waits")

        fails = false
        try sound.goOn()
        XCTAssertTrue(engines[2].isMuted)
        XCTAssertEqual(said, ["lost", "back"], "muted, no frame may come to say it")
        hear(engines[2])
        XCTAssertEqual(said, ["lost", "back"])
    }

    /// An engine whose start changes the route, which stops it again, and so on.
    func testRestartsHaveALimit() throws {
        let sound = makeSound()
        try sound.start(CallMixer())
        func change() {
            let engine = engines.last!
            engine.isRunning = false
            NotificationCenter.default.post(name: .AVAudioEngineConfigurationChange, object: engine.notificationObject)
            RunLoop.main.run(until: Date().addingTimeInterval(0.01))
        }
        for _ in 0..<10 { change() }
        XCTAssertEqual(engines.count, 1 + PhoneCallSound.atOnce)
        XCTAssertEqual(said, ["lost"], "the page says so")
        time.pass(PhoneCallSound.againEvery + 1)
        XCTAssertEqual(engines.count, 2 + PhoneCallSound.atOnce)
        for _ in 0..<10 { change() }
        XCTAssertEqual(engines.count, 2 + PhoneCallSound.atOnce, "from then on each waits")

        // It works at last, and the next change is an ordinary one.
        time.pass(PhoneCallSound.againEvery + 1)
        hear(try XCTUnwrap(engines.last))
        XCTAssertEqual(said, ["lost", "back"])
        let before = engines.count
        change()
        XCTAssertEqual(engines.count, before + 1)
    }

    /// Engines that start and bring nothing: each new one doesn't count as sound.
    func testNothingHeardForTwoSecondsIsSaidAlsoWhenTheEngineWasNew() throws {
        let sound = makeSound()
        try sound.start(CallMixer())
        hear(engines[0])
        time.pass(1500)
        engines[0].isRunning = false
        NotificationCenter.default.post(name: .AVAudioEngineConfigurationChange, object: engines[0].notificationObject)
        RunLoop.main.run(until: Date().addingTimeInterval(0.01))
        XCTAssertEqual(engines.count, 2)
        time.pass(1100)
        XCTAssertEqual(said, ["lost"])
    }

    func testAMicrophoneThatBringsNothingIsStartedAgain() throws {
        let sound = makeSound()
        try sound.start(CallMixer())
        fails = true
        time.pass(2600)
        XCTAssertEqual(said, ["lost"])
        XCTAssertGreaterThan(engines.count, 1)
        fails = false
        time.pass(4000)
        hear(try XCTUnwrap(engines.last))
        XCTAssertEqual(said, ["lost", "back"])
    }

    /// Muted, iOS may bring no frames at all: that is no dead microphone.
    func testMutedNothingIsStartedAgain() throws {
        let sound = makeSound()
        try sound.start(CallMixer())
        sound.mute(true)
        time.pass(60_000)
        XCTAssertEqual(engines.count, 1)
        XCTAssertEqual(said, [])
    }

    func testAtTheEndTheMicrophoneGoesOffAtOnceAndTheSessionAfterTheFade() throws {
        let sound = makeSound()
        try sound.start(CallMixer())
        var isDone = false
        sound.stop { isDone = true }
        XCTAssertFalse(engines[0].isTapped)
        XCTAssertTrue(engines[0].isRunning, "Loore's voice fades out")
        XCTAssertFalse(isDone)
        time.pass(PhoneCallSound.fadeOut + 1)
        XCTAssertFalse(engines[0].isRunning)
        XCTAssertTrue(isDone)
        time.pass(60_000)
        XCTAssertEqual(engines.count, 1)
    }
}

@MainActor
final class CallLanguageTests: XCTestCase {
    func testThePhonesLanguagesAreTheHint() {
        XCTAssertEqual(LiveCallNetwork.languages(["cs-CZ", "en-GB", "en-US", "de"]), "cs, en;q=0.9, de;q=0.8")
        XCTAssertEqual(LiveCallNetwork.languages(["en_US"]), "en")
    }
}

/// The rest of the app beside a call.
@MainActor
final class CallBesideTheAppTests: XCTestCase {
    /// The web's `CallPage`: a link to a call, on an account without live calls.
    func testALinkToACallOpensVoiceWhereCallsAreOff() {
        XCTAssertEqual(RouteDestination.shown(.call(nodeId: 7), liveCall: false),
                       .voice(parentId: 7, resumeLLMId: nil, glean: false))
        XCTAssertEqual(RouteDestination.shown(.call(nodeId: 7), liveCall: true), .call(nodeId: 7))
        XCTAssertEqual(RouteDestination.shown(.log, liveCall: false), .log)
    }

    /// An entry whose sound has loaded meanwhile does not begin in the call.
    func testNothingBeginsToPlayDuringACall() {
        let player = ChunkQueuePlayer()
        var isInCall = true
        var hasPlayed = false
        player.mayPlay = { !isInCall }
        player.willPlay = { hasPlayed = true }
        player.load(urls: ["file:///nothing.m4a"], title: "An entry", source: nil)
        XCTAssertTrue(player.isLoaded)
        XCTAssertFalse(player.isPlaying)
        XCTAssertFalse(hasPlayed)
        isInCall = false
        player.play()
        XCTAssertTrue(player.isPlaying)
        player.close()
    }
}

/// The times of a call's turn, against the shapes of `backend/routes/voice.py`.
@MainActor
final class CallTimingReportTests: XCTestCase {
    override func tearDown() { StubURLProtocol.reset() }

    /// `GET /api/voice/timing/clock` answers `{"t": seconds}`, not a bare number.
    func testTheTimesOfATurnArriveWithTheServersClock() async throws {
        StubURLProtocol.install { request in
            request.httpMethod == "GET"
                ? .json(200, #"{"t": \#(Date().timeIntervalSince1970 + 60)}"#) : .json(200, "{}")
        }
        await LiveCallNetwork.reportTiming(makeStubbedClient(), 7, ["rec_stop": 1000, "playing": 2500])

        XCTAssertEqual(StubURLProtocol.requests.filter { $0.url?.path == "/api/voice/timing/clock" }.count, 3)
        let sent = try XCTUnwrap(StubURLProtocol.requests.first { $0.httpMethod == "POST" })
        XCTAssertEqual(sent.url?.path, "/api/voice/timing")
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: try XCTUnwrap(sent.httpBody)) as? [String: Any])
        XCTAssertEqual(body["node_id"] as? Int, 7)
        XCTAssertEqual(body["marks"] as? [String: Double], ["rec_stop": 1000, "playing": 2500])
        // The server's clock is a minute ahead of the phone's.
        XCTAssertEqual(try XCTUnwrap(body["offset_ms"] as? Double), 60_000, accuracy: 2_000)
        XCTAssertGreaterThanOrEqual(try XCTUnwrap(body["rtt_ms"] as? Double), 0)
    }

    func testWithoutTheServersClockNothingIsReported() async {
        StubURLProtocol.install { _ in .json(500, #"{"error":"no"}"#) }
        await LiveCallNetwork.reportTiming(makeStubbedClient(), 7, ["playing": 1])
        XCTAssertTrue(StubURLProtocol.requests.allSatisfy { $0.httpMethod == "GET" })
    }
}
