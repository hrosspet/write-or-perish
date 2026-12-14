import AVFoundation
import XCTest
@testable import Loore

/// EXPERIMENT (`RecordingSetup`): the chooser's setting → the audio session's
/// category, mode, options, preferred input and voice processing. Pure; nothing
/// here touches the audio hardware.
final class RecordingSetupTests: XCTestCase {
    private let todaysOptions: AVAudioSession.CategoryOptions = [.allowBluetoothHFP, .allowBluetoothA2DP, .defaultToSpeaker]

    func testLabels() {
        XCTAssertEqual(RecordingSetup.allCases.map(\.label), [
            "Today's setup", "Default mode", "Voice chat with voice processing", "Least processing",
            "High-quality Bluetooth", "iPhone microphone",
        ])
    }

    func testTodaysSetupIsPR424s() {
        let config = RecordingSetup.todays.configuration()
        XCTAssertEqual(config.category, .playAndRecord)
        XCTAssertEqual(config.mode, .videoChat)
        XCTAssertEqual(config.options, todaysOptions)
        XCTAssertEqual(config.preferredInput, .headset)
        XCTAssertFalse(config.voiceProcessing)
        XCTAssertTrue(config.pausesWhenHeadsetMicLost)
    }

    func testDefaultMode() {
        let config = RecordingSetup.defaultMode.configuration()
        XCTAssertEqual(config.category, .playAndRecord)
        XCTAssertEqual(config.mode, .default)
        XCTAssertEqual(config.options, todaysOptions)
        XCTAssertEqual(config.preferredInput, .headset)
        XCTAssertFalse(config.voiceProcessing)
        XCTAssertTrue(config.pausesWhenHeadsetMicLost)
    }

    func testVoiceChatWithVoiceProcessing() {
        let config = RecordingSetup.voiceChatWithVoiceProcessing.configuration()
        XCTAssertEqual(config.category, .playAndRecord)
        XCTAssertEqual(config.mode, .voiceChat)
        XCTAssertEqual(config.options, todaysOptions)
        XCTAssertEqual(config.preferredInput, .headset)
        XCTAssertTrue(config.voiceProcessing)
        XCTAssertTrue(config.pausesWhenHeadsetMicLost)
    }

    func testLeastProcessing() {
        let config = RecordingSetup.leastProcessing.configuration()
        XCTAssertEqual(config.mode, .measurement)
        XCTAssertEqual(config.options, todaysOptions)
        XCTAssertEqual(config.preferredInput, .headset)
        XCTAssertFalse(config.voiceProcessing)
    }

    func testHighQualityBluetooth() throws {
        guard #available(iOS 26.0, *) else { throw XCTSkip("the option is iOS 26") }
        let config = RecordingSetup.highQualityBluetooth.configuration()
        XCTAssertEqual(config.category, .playAndRecord)
        XCTAssertEqual(config.mode, .default, "Apple: compatible only with mode Default")
        XCTAssertEqual(config.options, todaysOptions.union(.bluetoothHighQualityRecording))
        XCTAssertTrue(config.options.contains(.allowBluetoothHFP), "HFP stays the fallback")
        XCTAssertEqual(config.preferredInput, .headset)
        XCTAssertFalse(config.voiceProcessing)
        XCTAssertTrue(RecordingSetup.highQualityBluetooth.isAvailable)
        XCTAssertEqual(RecordingSetup.available, RecordingSetup.allCases)
    }

    func testIPhoneMicrophone() {
        let config = RecordingSetup.iPhoneMicrophone.configuration()
        XCTAssertEqual(config.category, .playAndRecord)
        XCTAssertEqual(config.mode, .default)
        XCTAssertEqual(config.options, todaysOptions, "A2DP allowed: the output stays on the headphones")
        XCTAssertEqual(config.preferredInput, .builtInMic)
        XCTAssertFalse(config.voiceProcessing)
        XCTAssertFalse(config.pausesWhenHeadsetMicLost, "the phone's mic is the chosen input")
    }

    func testOnlyVoiceChatHasVoiceProcessing() {
        XCTAssertEqual(RecordingSetup.allCases.filter { $0.configuration().voiceProcessing },
                       [.voiceChatWithVoiceProcessing])
    }

    func testStoredValuesDecode() {
        XCTAssertEqual(RecordingSetupSetting.decode(nil), .defaultMode, "nothing stored: Default mode")
        XCTAssertEqual(RecordingSetupSetting.decode("no-such-setup"), .defaultMode)
        for setup in RecordingSetup.available {
            XCTAssertEqual(RecordingSetupSetting.decode(setup.rawValue), setup)
        }
    }

    /// The chooser starts on Default mode; a choice stored on the phone by an
    /// earlier build (the same key and raw values) is kept.
    func testStoredChoiceIsKeptAndDefaultModeIsTheDefault() throws {
        let suite = "RecordingSetupTests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        XCTAssertEqual(RecordingSetupSetting.defaultsKey, "loore.experiment.recordingSetup")
        XCTAssertEqual(RecordingSetup.todays.rawValue, "todays")
        XCTAssertEqual(RecordingSetupSetting.stored(defaults), .defaultMode)
        defaults.set("todays", forKey: RecordingSetupSetting.defaultsKey)
        let expected: RecordingSetup = RecordingSetupSetting.experimentEnabled ? .todays : .defaultMode
        XCTAssertEqual(RecordingSetupSetting.stored(defaults), expected)
        defaults.set("least-processing", forKey: RecordingSetupSetting.defaultsKey)
        XCTAssertEqual(RecordingSetupSetting.stored(defaults),
                       RecordingSetupSetting.experimentEnabled ? .leastProcessing : .defaultMode)
    }

    /// Default mode is PR 911's recording session, so the experiment's default
    /// records as the app outside the experiment does.
    @MainActor
    func testDefaultModeIsPR911sSession() {
        let config = RecordingSetup.defaultMode.configuration()
        XCTAssertEqual(config.category, AudioSessionController.recording.category)
        XCTAssertEqual(config.mode, AudioSessionController.recording.mode)
        XCTAssertEqual(config.options, AudioSessionController.recording.options)
        XCTAssertEqual(config.preferredInput, .headset)
        XCTAssertEqual(RecordingSetupSetting.standard, .defaultMode)
    }

    func testOptionNames() {
        XCTAssertEqual(RecordingSetup.optionNames(todaysOptions),
                       ["allowBluetoothHFP", "defaultToSpeaker", "allowBluetoothA2DP"])
        XCTAssertEqual(RecordingSetup.optionNames(AVAudioSession.CategoryOptions(rawValue: 1 << 19)),
                       ["bluetoothHighQualityRecording"])
        XCTAssertEqual(RecordingSetup.optionNames(AVAudioSession.CategoryOptions(rawValue: 1 << 30)), ["0x40000000"])
        XCTAssertEqual(RecordingSetup.shortName("AVAudioSessionModeVideoChat", prefix: "AVAudioSessionMode"), "VideoChat")
    }

    func testAPISummaries() {
        XCTAssertEqual(RecordingSetup.todays.apiSummary, ".videoChat")
        XCTAssertEqual(RecordingSetup.voiceChatWithVoiceProcessing.apiSummary, ".voiceChat · voice processing on")
        XCTAssertEqual(RecordingSetup.leastProcessing.apiSummary, ".measurement")
        XCTAssertEqual(RecordingSetup.iPhoneMicrophone.apiSummary, ".default · preferred input: iPhone mic")
        if #available(iOS 26.0, *) {
            XCTAssertEqual(RecordingSetup.highQualityBluetooth.apiSummary, ".default · + .bluetoothHighQualityRecording")
        }
    }

    // MARK: Voice processing's tap format

    func testVoiceProcessingTapsTheProcessorsFormat() throws {
        let hardware = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 2))
        let processed = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: 24_000, channels: 1))
        XCTAssertThrowsError(try MicrophoneSource.tapFormat(hardware: hardware, output: processed),
                             "without voice processing a rate mismatch is still refused")
        XCTAssertEqual(try MicrophoneSource.tapFormat(hardware: hardware, output: processed, voiceProcessing: true),
                       processed)
        XCTAssertThrowsError(try MicrophoneSource.tapFormat(hardware: hardware, output: AVAudioFormat(),
                                                            voiceProcessing: true))
    }

    // MARK: Headset mic for the high-quality route

    func testABluetoothMicrophonePortIsAHeadsetMic() {
        let hq = AudioRoute.Port(type: .bluetoothLE, name: "Buds", uid: "AA:BB-le", isBluetoothMicrophone: true)
        let builtIn = AudioRoute.Port(type: .builtInMic, name: "iPhone Microphone", uid: "Built-In Microphone")
        let speaker = AudioRoute.Port(type: .builtInSpeaker, name: "Speaker", uid: "Speaker")
        let before = AudioRoute(inputs: [hq], outputs: [hq])
        XCTAssertTrue(before.hasHeadsetInput)
        XCTAssertTrue(AudioRoute.headsetMicLost(from: before, to: AudioRoute(inputs: [builtIn], outputs: [speaker])))
        XCTAssertEqual(AudioRoute.preferredHeadsetInput(current: before, available: [builtIn, hq]), hq)
        XCTAssertTrue(AudioRoute.phoneMicDespiteHeadset(current: AudioRoute(inputs: [builtIn], outputs: [speaker]),
                                                        available: [builtIn, hq]),
                      "PR 911's log line also counts the high-quality route's mic")
    }

    // MARK: PR 911's re-prefer count on the test screen

    @MainActor
    func testHeadsetMicRePreferredLine() {
        let monitor = RecordingSetupMonitor()
        XCTAssertNil(monitor.headsetMicRePreferredLine, "no recording yet")
        monitor.recordingStarted(.defaultMode)
        XCTAssertEqual(monitor.headsetMicRePreferredLine, "Headset microphone re-preferred: 0 times this recording")
        monitor.noteHeadsetMicRePreferred()
        XCTAssertEqual(monitor.headsetMicRePreferredLine, "Headset microphone re-preferred: 1 time this recording")
        monitor.noteHeadsetMicRePreferred()
        monitor.recordingEnded()
        XCTAssertEqual(monitor.headsetMicRePreferredLine, "Headset microphone re-preferred: 2 times this recording",
                       "kept after Stop for the last recording")
        monitor.recordingStarted(.todays)
        XCTAssertEqual(monitor.headsetMicRePreferredLine, "Headset microphone re-preferred: 0 times this recording",
                       "a new recording counts from zero")
        monitor.recordingStarted(.iPhoneMicrophone)
        XCTAssertNil(monitor.headsetMicRePreferredLine, "iPhone microphone does not re-prefer the headset's mic")
    }
}

/// A capture engine with voice processing on whose start fails (EXPERIMENT).
private final class FailingVoiceProcessingEngine: CaptureEngine {
    let format = AVAudioFormat(standardFormatWithSampleRate: 16_000, channels: 1)!
    var notificationObject: AnyObject { self }
    var isRunning: Bool { false }
    var voiceProcessing: VoiceProcessingState { .on }
    func inputFormats() throws -> (hardware: AVAudioFormat, output: AVAudioFormat) { (format, format) }
    func installTap(format: AVAudioFormat, bufferSize: AVAudioFrameCount,
                    block: @escaping (AVAudioPCMBuffer) -> Void) throws {}
    func removeTap() {}
    func start() throws { throw NSError(domain: "test.vp", code: -10875) }
    func pause() {}
    func stop() {}
}

final class VoiceProcessingFallbackTests: XCTestCase {
    func testAVoiceProcessingEngineThatDoesNotStartFallsBackToAPlainOne() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("loore-vp-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: directory) }
        let log = RecordingLog(directory: directory)
        log.begin("test")
        let plain = FakeCaptureEngine(hardware: 16_000)
        let source = MicrophoneSource(recordingLog: log) { FailingVoiceProcessingEngine() }
        source.makeEngineWithoutVoiceProcessing = { plain }
        var started: [RecordingMicrophoneFacts] = []
        source.onStarted = { started.append($0) }
        try source.start()
        XCTAssertTrue(plain.isRunning)
        guard case .refused(let reason) = source.voiceProcessingState else {
            return XCTFail("voice processing should read as refused")
        }
        XCTAssertTrue(reason.contains("-10875"))
        XCTAssertEqual(started.map(\.tapSampleRate), [16_000])
        source.stop()
        let file = try XCTUnwrap(log.currentFile)
        log.end()
        let text = try String(contentsOf: file, encoding: .utf8)
        XCTAssertTrue(text.contains("voice processing dropped"))
        XCTAssertTrue(text.contains("microphone started: 16000 Hz, 1 ch, voice processing refused"))
    }

    func testWithoutAFallbackTheFailureIsThrown() {
        let source = MicrophoneSource(recordingLog: RecordingLog(directory: FileManager.default.temporaryDirectory
            .appendingPathComponent("loore-vp-\(UUID().uuidString)"))) { FailingVoiceProcessingEngine() }
        XCTAssertThrowsError(try source.start())
    }
}
