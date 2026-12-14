import AVFoundation

/// EXPERIMENT (`RecordingSetup`): "Check microphone" on the recording-setup test
/// screen. Sets the session up as the chosen setup would at a record tap, runs
/// a capture engine (with voice processing when the setup asks for it) for a
/// second without recording anything, puts what iOS chose on the screen, and
/// deactivates. Nothing is written, uploaded or logged.
@MainActor
enum MicrophoneCheck {
    static func run(session: AudioSessionController, seconds: Double = 1) async {
        let monitor = RecordingSetupMonitor.shared
        guard !monitor.checking else { return }
        monitor.checkStarted()
        defer { monitor.checking = false }
        let begun: (setup: RecordingSetup, token: UUID)
        do {
            begun = try session.beginMicrophoneCheck()
        } catch let busy as AudioSessionController.CheckError {
            monitor.checkMessage = busy.description
            return
        } catch {
            monitor.checkMessage = "The audio session refused: \(AudioSessionController.describe(error))"
            return
        }
        defer { session.endMicrophoneCheck(begun.token) }
        // The preferred input takes a moment to become the route's.
        try? await Task.sleep(nanoseconds: 300_000_000)
        let refused = monitor.session?.refusedSetup
        monitor.update(session: session.recordingFacts(setup: begun.setup, refused: refused, source: "microphone check"))

        let engine = AVCaptureEngine(voiceProcessing: begun.setup.configuration().voiceProcessing)
        let clock = BufferClock()
        var formats: (hardware: AVAudioFormat, output: AVAudioFormat)?
        var tapFormat: AVAudioFormat?
        do {
            let found = try engine.inputFormats()
            formats = found
            let format = try MicrophoneSource.tapFormat(hardware: found.hardware, output: found.output,
                                                        voiceProcessing: engine.voiceProcessing == .on)
            tapFormat = format
            try engine.installTap(format: format, bufferSize: MicrophoneSource.tapBufferSize) { _ in clock.tick() }
            try engine.start()
            try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            monitor.checkMessage = nil
        } catch {
            monitor.checkMessage = "The microphone did not start: \(AudioSessionController.describe(error))"
        }
        engine.removeTap()
        engine.stop()
        monitor.update(microphone: RecordingMicrophoneFacts(
            hardwareSampleRate: formats?.hardware.sampleRate ?? 0,
            tapSampleRate: tapFormat?.sampleRate ?? formats?.output.sampleRate ?? 0,
            channels: Int(tapFormat?.channelCount ?? formats?.output.channelCount ?? 0),
            voiceProcessing: engine.voiceProcessing, buffersInCheck: clock.takeDelivered(),
            source: "microphone check", at: Date()))
    }
}
