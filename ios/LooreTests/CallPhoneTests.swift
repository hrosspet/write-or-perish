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

    private func log() -> RecordingLog {
        RecordingLog(directory: FileManager.default.temporaryDirectory.appendingPathComponent("call-\(UUID().uuidString)"))
    }
}

final class CallPlaceTests: XCTestCase {
    private let hfp = AudioRoute.Port(type: .bluetoothHFP, name: "Headphones", uid: "AA:BB:CC:DD:EE:FF-tsco")
    private let builtIn = AudioRoute.Port(type: .builtInMic, name: "iPhone Microphone", uid: "Built-In Microphone")
    private let speaker = AudioRoute.Port(type: .builtInSpeaker, name: "Speaker", uid: "Speaker")
    private let receiver = AudioRoute.Port(type: .builtInReceiver, name: "Receiver", uid: "Built-In Receiver")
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

    func testAHeadsetThatGoesAway() {
        let headset = AudioRoute(inputs: [hfp], outputs: [hfp])
        XCTAssertTrue(CallPlace.headsetGone(from: headset, to: AudioRoute(inputs: [builtIn], outputs: [speaker])))
        XCTAssertFalse(CallPlace.headsetGone(from: AudioRoute(inputs: [builtIn], outputs: [receiver]),
                                             to: AudioRoute(inputs: [builtIn], outputs: [speaker])),
                       "the person chose the loudspeaker")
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
        hear(engines[2])
        XCTAssertEqual(said, ["lost", "back"])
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
