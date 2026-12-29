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

        controller.callToPlayback()
        XCTAssertEqual(session.category, .playback, "for Loore's answer")
        try controller.activateForRecording()
        XCTAssertEqual(session.category, .playAndRecord)
        XCTAssertEqual(session.mode, .default)
        XCTAssertEqual(session.categoryOptions, AudioSessionController.recording.options)
        XCTAssertNil(session.preferredInput)
        controller.deactivate()
    }

    /// The loudspeaker is the category's option: forced, iOS sets it anew at each start of
    /// the voice processing, which stops the engine.
    func testTheLoudspeakerIsNotForced() throws {
        let controller = AudioSessionController(recordingLog: log())
        let session = AVAudioSession.sharedInstance()
        try controller.activateForCall()
        XCTAssertTrue(session.categoryOptions.contains(.defaultToSpeaker))
        controller.apply(.phone)
        XCTAssertFalse(session.categoryOptions.contains(.defaultToSpeaker))
        XCTAssertEqual(session.mode, .voiceChat)
        controller.apply(.speaker)
        XCTAssertTrue(session.categoryOptions.contains(.defaultToSpeaker))
        try controller.reactivateForCall(on: .phone)
        XCTAssertFalse(session.categoryOptions.contains(.defaultToSpeaker))
        controller.callToPlayback()
        controller.deactivate()
    }

    /// The conversation's sound brought nothing: the ordinary recording's session.
    func testTheOrdinaryRecordingTakesTheSessionOver() throws {
        let controller = AudioSessionController(recordingLog: log())
        let session = AVAudioSession.sharedInstance()
        try controller.activateForCall()
        try controller.callToRecording()
        XCTAssertEqual(session.mode, .default)
        XCTAssertEqual(session.categoryOptions, AudioSessionController.recording.options)
        controller.switchToPlaybackAfterRecording()
        XCTAssertEqual(session.category, .playback, "Stop, as after any recording")
        controller.deactivate()
    }

    /// iOS has started its sound services anew, and the call could not go on.
    func testAfterAResetTheCallsSettingsAreTakenBackToo() throws {
        let controller = AudioSessionController(recordingLog: log())
        let session = AVAudioSession.sharedInstance()
        try controller.activateForCall()
        XCTAssertTrue(session.prefersNoInterruptionsFromSystemAlerts)
        NotificationCenter.default.post(name: AVAudioSession.mediaServicesWereResetNotification, object: session)
        controller.callToPlayback()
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
        var timesAgain = 0
        var fails: Bool
        var tap: ((AVAudioPCMBuffer) -> Void)?

        init(fails: Bool) { self.fails = fails }

        func start(render: @escaping (UnsafeMutablePointer<Float>, Int) -> Void,
                   tap: @escaping (AVAudioPCMBuffer) -> Void) throws {
            if fails { throw MicrophoneSource.SourceError.noInput }
            (isRunning, isTapped, self.tap) = (true, true, tap)
        }
        func startAgain() throws {
            timesAgain += 1
            if fails { throw MicrophoneSource.SourceError.noInput }
            isRunning = true
        }
        let summary = "made up"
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

    /// iOS has changed the route, and stopped the engine.
    private func change() {
        let engine = engines.last!
        engine.isRunning = false
        NotificationCenter.default.post(name: .AVAudioEngineConfigurationChange, object: engine.notificationObject)
        RunLoop.main.run(until: Date().addingTimeInterval(0.01))
    }

    private func makeSound() -> PhoneCallSound {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("call-\(UUID().uuidString)")
        let sound = PhoneCallSound(time: time, recordingLog: RecordingLog(directory: folder), latency: { 0 }) { [unowned self] in
            self.engines.append(Engine(fails: self.fails))
            return self.engines.last!
        }
        sound.onFrame = { [unowned self] _ in self.frames += 1 }
        sound.onLost = { [unowned self] in self.said.append("lost") }
        sound.onBack = { [unowned self] in self.said.append("back") }
        sound.onGaveUp = { [unowned self] in self.said.append("gave up") }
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

    /// An iPhone 11, 29 December 2026: the start of the voice processing changes the route,
    /// and iOS stops the engine 100 ms later. A new engine would begin with the same change.
    func testAnEngineThatItsOwnStartHasStoppedIsStartedAgain() throws {
        let sound = makeSound()
        try sound.start(CallMixer())
        time.pass(100)
        change()
        XCTAssertEqual(engines.count, 1)
        XCTAssertEqual(engines[0].timesAgain, 1)
        XCTAssertTrue(engines[0].isRunning)
        time.pass(100)
        change()
        XCTAssertEqual(engines[0].timesAgain, 2, "a second change")
        for _ in 0..<80 {
            time.pass(100)
            hear(engines[0])
        }
        XCTAssertEqual(engines.count, 1)
        XCTAssertEqual(said, [])
        XCTAssertTrue(sound.hasWorked)

        // Headphones, minutes later: its formats are the old route's, so a new one, whose
        // own start is a change again.
        change()
        XCTAssertEqual(engines.count, 2)
        time.pass(100)
        change()
        XCTAssertEqual(engines.count, 2)
        XCTAssertEqual(engines[1].timesAgain, 1)
        XCTAssertTrue(engines[1].isRunning)
    }

    /// Every start stops it again: nothing goes round for ever.
    func testWhereNothingHelpsItGivesUpSoon() throws {
        let sound = makeSound()
        try sound.start(CallMixer())
        var waited = 0.0
        while !said.contains("gave up"), waited < 10_000 {
            time.pass(100)
            waited += 100
            if engines.last!.isRunning { change() }
        }
        XCTAssertLessThan(waited, 3000)
        XCTAssertEqual(engines.map(\.timesAgain), [2, 0])
        XCTAssertFalse(engines.contains { $0.isRunning }, "the ordinary microphone can have it")
        XCTAssertFalse(sound.hasWorked)
        time.pass(60_000)
        XCTAssertEqual(engines.count, 2)
        XCTAssertEqual(said.filter { $0 == "gave up" }.count, 1)
    }

    /// Engines that run and bring nothing.
    func testWithoutAnySoundItGivesUpWithinSixSeconds() throws {
        let sound = makeSound()
        try sound.start(CallMixer())
        time.pass(PhoneCallSound.giveUpAfter)
        XCTAssertEqual(said, ["lost", "gave up"])
        XCTAssertFalse(engines.contains { $0.isRunning })
    }

    /// Bluetooth that needs a moment after the change.
    func testARouteThatIsNotReadyIsWaitedFor() throws {
        let sound = makeSound()
        try sound.start(CallMixer())
        time.pass(1000)
        hear(engines[0])
        fails = true
        change()
        XCTAssertEqual(engines.count, 2)
        time.pass(600)
        XCTAssertEqual(engines.count, 3)
        fails = false
        time.pass(1000)
        XCTAssertEqual(engines.count, 4)
        hear(engines[3])
        XCTAssertFalse(said.contains("gave up"))
        time.pass(600)
        hear(engines[3])
        XCTAssertFalse(sound.isLost)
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
        time.pass(500)
        XCTAssertEqual(engines.count, 2)
        fails = false
        time.pass(1000)
        XCTAssertEqual(engines.count, 3)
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
    /// The web's old address of a call.
    func testALinkToACallOpensVoice() {
        XCTAssertEqual(AppRoute.parse("/call?node=7", environment: .production), .voice(parentId: 7, resumeLLMId: nil))
        XCTAssertEqual(AppRoute.parse("/call", environment: .production), .voice(parentId: nil, resumeLLMId: nil))
    }

    /// An entry whose sound has loaded meanwhile does not begin in a live conversation.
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
