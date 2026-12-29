import AVFoundation
import os

/// The sound of a call: the microphone's frames in, Loore's voice (`CallMixer`)
/// out. The phone's (`PhoneCallSound`), or in Debug builds files (`FileCallSound`).
@MainActor
protocol CallSound: AnyObject {
    /// 20 ms of the person's sound (`CallVoice.frame` samples at 24 kHz).
    var onFrame: (([Int16]) -> Void)? { get set }
    /// The same sound for the recording that runs along.
    var outlet: CallOutlet { get }
    /// The microphone is gone for the moment, and back.
    var onLost: (() -> Void)? { get set }
    var onBack: (() -> Void)? { get set }
    /// It is gone now: a call that goes live later than that would not be told.
    var isLost: Bool { get }
    func start(_ mixer: CallMixer) throws
    func mute(_ on: Bool)
    /// Another app has the sound (a phone call); and it is over.
    func hold()
    func goOn() throws
    /// The call ends: the microphone goes off at once, Loore's voice fades out.
    /// `then`: nothing of the phone's sound is in use any more.
    func stop(_ then: @escaping @MainActor () -> Void)
    /// After `stop`: something else needs the phone's sound now. Loore's voice is cut.
    func stopNow()
}

/// Hands the microphone's buffers (one channel) to the recording, on the tap's
/// thread. What the recording keeps is the sound as it came, not the call's 24 kHz.
final class CallOutlet: @unchecked Sendable {
    private let lock = NSLock()
    private var taker: ((AVAudioPCMBuffer) -> Void)?

    func set(_ take: ((AVAudioPCMBuffer) -> Void)?) {
        lock.lock()
        taker = take
        lock.unlock()
    }

    func give(_ buffer: AVAudioPCMBuffer) {
        lock.lock()
        let take = taker
        lock.unlock()
        take?(buffer)
    }
}

/// The call's microphone as the recording's (`VoiceRecorder`): it runs since the
/// press on Record, and goes on when the live conversation does not.
final class CallMicrophone: PCMSource {
    var onBuffer: ((AVAudioPCMBuffer) -> Void)?
    var onEnd: (() -> Void)?
    private let outlet: CallOutlet
    private let hold: @MainActor () -> Void
    private let goOn: @MainActor () throws -> Void
    private let end: @MainActor () -> Void

    init(outlet: CallOutlet, hold: @escaping @MainActor () -> Void, goOn: @escaping @MainActor () throws -> Void,
         end: @escaping @MainActor () -> Void) {
        self.outlet = outlet
        self.hold = hold
        self.goOn = goOn
        self.end = end
    }

    func start() throws { outlet.set(onBuffer) }
    func pause() { MainActor.assumeIsolated { hold() } }
    func resume() throws { try MainActor.assumeIsolated { try goOn() } }

    func stop() {
        outlet.set(nil)
        MainActor.assumeIsolated { end() }
    }
}

/// The parts of `AVAudioEngine` a call uses. A seam: the tests drive the
/// restarts without a device.
protocol CallSoundEngine: AnyObject {
    /// The object `AVAudioEngineConfigurationChange` is posted for.
    var notificationObject: AnyObject { get }
    var isRunning: Bool { get }
    /// Microphone and loudspeaker with the phone's voice processing (echo
    /// cancellation, noise suppression, gain control).
    func start(render: @escaping (UnsafeMutablePointer<Float>, Int) -> Void,
               tap: @escaping (AVAudioPCMBuffer) -> Void) throws
    func mute(_ on: Bool)
    func stopTap()
    func stop()
}

/// `AVAudioEngine` with voice processing. AVFAudio answers what it cannot do with
/// Objective-C exceptions; they become errors here.
final class AVCallSoundEngine: CallSoundEngine {
    private let engine = AVAudioEngine()
    private var source: AVAudioSourceNode?
    private var isTapped = false

    var notificationObject: AnyObject { engine }
    var isRunning: Bool { engine.isRunning }

    private func attempt(_ act: () throws -> Void) throws {
        var failed: Error?
        try ObjCException.catching {
            do { try act() } catch { failed = error }
        }
        if let failed { throw failed }
    }

    func start(render: @escaping (UnsafeMutablePointer<Float>, Int) -> Void,
               tap: @escaping (AVAudioPCMBuffer) -> Void) throws {
        try attempt {
            let input = engine.inputNode
            try input.setVoiceProcessingEnabled(true)
            // Loore's own voice is not "other audio" to be turned down.
            input.voiceProcessingOtherAudioDuckingConfiguration = .init(enableAdvancedDucking: false,
                                                                         duckingLevel: .min)
            guard let format = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: CallMixer.rate,
                                             channels: 1, interleaved: false) else {
                throw MicrophoneSource.SourceError.noInput
            }
            let source = AVAudioSourceNode(format: format) { _, _, count, list in
                let buffers = UnsafeMutableAudioBufferListPointer(list)
                guard let out = buffers.first?.mData?.assumingMemoryBound(to: Float.self) else { return noErr }
                render(out, Int(count))
                return noErr
            }
            self.source = source
            engine.attach(source)
            engine.connect(source, to: engine.mainMixerNode, format: format)
            let heard = input.outputFormat(forBus: 0)
            guard heard.sampleRate > 0, heard.channelCount > 0 else { throw MicrophoneSource.SourceError.noInput }
            // About 100 ms, the least a tap gives.
            input.installTap(onBus: 0, bufferSize: AVAudioFrameCount(heard.sampleRate / 10), format: nil) { buffer, _ in
                tap(buffer)
            }
            isTapped = true
            engine.prepare()
            try engine.start()
        }
    }

    func mute(_ on: Bool) {
        try? ObjCException.catching { engine.inputNode.isVoiceProcessingInputMuted = on }
    }

    func stopTap() {
        guard isTapped else { return }
        isTapped = false
        try? ObjCException.catching { engine.inputNode.removeTap(onBus: 0) }
    }

    func stop() {
        stopTap()
        try? ObjCException.catching { engine.stop() }
    }
}

/// A tap's buffers as frames of 20 ms at 24 kHz, 16 bit, one channel. Used on the
/// tap's thread only.
final class CallFrames {
    private let format = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: CallMixer.rate,
                                       channels: 1, interleaved: true)!
    private var converter: AVAudioConverter?
    private var rest: [Int16] = []

    func take(_ buffer: AVAudioPCMBuffer) -> [[Int16]] {
        Self.firstChannel(buffer).map(take(mono:)) ?? []
    }

    func take(mono: AVAudioPCMBuffer) -> [[Int16]] {
        if converter?.inputFormat != mono.format { converter = AVAudioConverter(from: mono.format, to: format) }
        let capacity = AVAudioFrameCount(Double(mono.frameLength) * CallMixer.rate / mono.format.sampleRate) + 64
        guard let converter, let out = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: capacity) else { return [] }
        var given = false
        var error: NSError?
        converter.convert(to: out, error: &error) { _, status in
            status.pointee = given ? .noDataNow : .haveData
            defer { given = true }
            return given ? nil : mono
        }
        guard error == nil, let samples = out.int16ChannelData?[0] else { return [] }
        rest.append(contentsOf: UnsafeBufferPointer(start: samples, count: Int(out.frameLength)))
        var frames: [[Int16]] = []
        var at = 0
        while at + CallVoice.frame <= rest.count {
            frames.append(Array(rest[at..<at + CallVoice.frame]))
            at += CallVoice.frame
        }
        rest.removeFirst(at)
        return frames
    }

    /// With voice processing iPhones hand over up to nine channels; the voice is in
    /// the first, and mixing them would add the raw microphones to it.
    static func firstChannel(_ buffer: AVAudioPCMBuffer) -> AVAudioPCMBuffer? {
        let count = Int(buffer.frameLength)
        guard count > 0, let format = AVAudioFormat(commonFormat: .pcmFormatFloat32,
                                                    sampleRate: buffer.format.sampleRate, channels: 1,
                                                    interleaved: false),
              let mono = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: buffer.frameLength),
              let out = mono.floatChannelData?[0] else { return nil }
        mono.frameLength = buffer.frameLength
        let step = buffer.format.isInterleaved ? Int(buffer.format.channelCount) : 1
        if let samples = buffer.floatChannelData?[0] {
            for i in 0..<count { out[i] = samples[i * step] }
        } else if let samples = buffer.int16ChannelData?[0] {
            for i in 0..<count { out[i] = Float(samples[i * step]) / 32768 }
        } else {
            return nil
        }
        return mono
    }
}

/// The phone's microphone and loudspeaker. After every change of the route a new
/// engine is made (as the ordinary recording's microphone does since #423), and
/// Loore's voice goes on in it where it stopped. A microphone that brings nothing
/// is started again, too.
@MainActor
final class PhoneCallSound: CallSound {
    var onFrame: (([Int16]) -> Void)?
    let outlet = CallOutlet()
    var onLost: (() -> Void)?
    var onBack: (() -> Void)?

    // INTRODUCED HEURISTICS: the waits between tries after a new route (Bluetooth
    // needs a moment), and from then on; no sound for this long is a dead microphone.
    static let restartDelays = [500.0, 1000, 2000]
    static let againEvery = 3000.0
    static let stalledAfter = 2000.0
    // So many new engines at once without a sound from the microphone between them; then
    // each has to wait (`againEvery`). One that ran this long was no failure.
    static let atOnce = 3
    static let ranLongEnough = 5000.0
    /// Silence is over by then (`CallMixer.fadeSeconds`).
    static let fadeOut = 120.0

    private let time: CallTime
    private let makeEngine: () -> CallSoundEngine
    private let latency: () -> Double
    private let recordingLog: RecordingLog
    private var engine: CallSoundEngine?
    private var mixer: CallMixer?
    private var isMuted = false
    private var isHeld = false
    private var isStopped = false
    private var whenStopped: (@MainActor () -> Void)?
    private(set) var isLost = false
    private var generation = 0 // of the engine: what an old one still sends is ignored
    private var retry: CallTimer?
    private var watch: CallTimer?
    private var lastFrameAt = 0.0
    private var startedAt = 0.0
    private var restarts = 0 // since the last frame
    private var observer: NSObjectProtocol?

    init(time: CallTime, recordingLog: RecordingLog = .shared,
         latency: @escaping () -> Double = {
             AVAudioSession.sharedInstance().outputLatency + AVAudioSession.sharedInstance().ioBufferDuration
         },
         makeEngine: @escaping () -> CallSoundEngine = { AVCallSoundEngine() }) {
        self.time = time
        self.recordingLog = recordingLog
        self.latency = latency
        self.makeEngine = makeEngine
    }

    func start(_ mixer: CallMixer) throws {
        self.mixer = mixer
        try startEngine()
        lastFrameAt = time.now
        watch = time.every(500) { [weak self] in self?.lookForFrames() }
    }

    private func startEngine() throws {
        guard let mixer else { return }
        stopEngine()
        generation += 1
        let number = generation
        let engine = makeEngine()
        self.engine = engine
        let frames = CallFrames()
        observer = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine.notificationObject, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.changed(number) }
        }
        do {
            try engine.start(render: { mixer.render($0, $1) }, tap: { [weak self, outlet] buffer in
                guard let mono = CallFrames.firstChannel(buffer) else { return }
                outlet.give(mono)
                let taken = frames.take(mono: mono)
                guard !taken.isEmpty else { return }
                DispatchQueue.main.async {
                    MainActor.assumeIsolated { self?.take(taken, number) }
                }
            })
        } catch {
            recordingLog.note("call: the sound did not start: \(AudioSessionController.describe(error))")
            stopEngine()
            throw error
        }
        if isMuted { engine.mute(true) }
        mixer.latency = latency()
        startedAt = time.now
        recordingLog.note("call: sound started")
    }

    private func stopEngine() {
        if let observer { NotificationCenter.default.removeObserver(observer) }
        observer = nil
        engine?.stop()
        engine = nil
    }

    private func take(_ taken: [[Int16]], _ number: Int) {
        guard number == generation, !isStopped, !isHeld else { return }
        lastFrameAt = time.now
        restarts = 0
        back()
        taken.forEach { onFrame?($0) }
    }

    /// The route or its format has changed. iOS stops the engine then; one that
    /// still runs (voice processing announces its own start) is left alone.
    private func changed(_ number: Int) {
        guard number == generation, !isStopped, !isHeld, engine?.isRunning != true else { return }
        recordingLog.note("call: the sound's configuration changed")
        restart()
    }

    private func lookForFrames() {
        // Muted, the system may bring nothing at all.
        guard !isStopped, !isHeld, !isMuted, time.now - lastFrameAt > Self.stalledAfter else { return }
        lost()
        guard retry == nil, time.now - startedAt > Self.stalledAfter else { return }
        recordingLog.note("call: no sound from the microphone")
        restart()
    }

    private func lost() {
        guard !isLost else { return }
        isLost = true
        onLost?()
    }

    private func back() {
        guard isLost else { return }
        isLost = false
        onBack?()
    }

    /// A new engine, at once: the route has changed, or the microphone brings nothing.
    /// An engine whose start changes the route again would go round for ever.
    private func restart() {
        guard retry == nil else { return }
        if time.now - startedAt > Self.ranLongEnough { restarts = 0 }
        restarts += 1
        if restarts <= Self.atOnce { return tryAgain() }
        lost()
        retry = time.after(Self.againEvery) { [weak self] in self?.tryAgain() }
    }

    private func tryAgain(_ attempt: Int = 0) {
        retry = nil
        guard !isStopped, !isHeld else { return }
        if (try? startEngine()) != nil {
            // Muted, no frame may come to say so.
            if isMuted { back() }
            return
        }
        if attempt > 0 { lost() }
        retry = time.after(attempt < Self.restartDelays.count ? Self.restartDelays[attempt] : Self.againEvery) {
            [weak self] in self?.tryAgain(attempt + 1)
        }
    }

    func mute(_ on: Bool) {
        isMuted = on
        lastFrameAt = time.now
        engine?.mute(on)
    }

    func hold() {
        guard !isStopped else { return }
        isHeld = true
        isLost = true
        retry?.cancel()
        retry = nil
        stopEngine()
        onLost?()
    }

    func goOn() throws {
        guard !isStopped, isHeld else { return }
        try startEngine()
        isHeld = false
        lastFrameAt = time.now
        restarts = 0
        if isMuted { back() }
    }

    func stop(_ then: @escaping @MainActor () -> Void) {
        guard !isStopped else { return }
        isStopped = true
        retry?.cancel()
        watch?.cancel()
        engine?.stopTap()
        whenStopped = then
        // Loore's voice fades out first. Held strongly until then.
        time.after(Self.fadeOut) { self.stopNow() }
    }

    func stopNow() {
        guard isStopped, let then = whenStopped else { return }
        whenStopped = nil
        stopEngine()
        then()
    }
}

#if DEBUG
/// Debug builds with `-LooreDebugCallSound <folder>`: the person is a folder of
/// sound files, and Loore's voice goes into one, so that a whole call runs in the
/// simulator without a microphone, a loudspeaker or an audio session.
///
/// The files are said in the order of their names, each when Loore has finished
/// (`1.wav`), or over it, so many tenths of a second after it began
/// (`2-over-25.wav`). What both said is written to `call.wav` in the folder when
/// the call ends: the person left, Loore right.
@MainActor
final class FileCallSound: CallSound {
    var onFrame: (([Int16]) -> Void)?
    let outlet = CallOutlet()
    var onLost: (() -> Void)?
    var onBack: (() -> Void)?

    private struct Clip {
        var samples: [Int16]
        /// Seconds after Loore began, or nil: when it has finished.
        var over: Double?
    }

    /// INTRODUCED (for tests only): a person thinks this long before they answer.
    private static let pause = 1.4

    private let folder: URL
    private let time: CallTime
    private var clips: [Clip] = []
    private var mixer: CallMixer?
    private var timer: CallTimer?
    private var now: Clip?
    private var at = 0
    private var isMuted = false
    private var isHeld = false
    private var whenStopped: (@MainActor () -> Void)?
    var isLost: Bool { isHeld }
    private var clock = 0.0 // seconds
    private var quietSince = 0.0
    /// When Loore was first heard after the person's last sound file.
    private var looreSince: Double? = 0 // the first file waits for nothing
    private var due = 0.0
    private var heard: [Int16] = []

    init(folder: URL, time: CallTime) {
        self.folder = folder
        self.time = time
    }

    func start(_ mixer: CallMixer) throws {
        self.mixer = mixer
        let files = try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
            .filter { $0.pathExtension == "wav" && $0.lastPathComponent != "call.wav" }
            .sorted { $0.lastPathComponent.compare($1.lastPathComponent, options: .numeric) == .orderedAscending }
        clips = files.compactMap { url in
            guard let data = try? Data(contentsOf: url), let samples = CallSoundFile.samples(data) else { return nil }
            let name = url.deletingPathExtension().lastPathComponent
            let over = name.range(of: "-over-").flatMap { Double(name[$0.upperBound...]) }
            return Clip(samples: samples.map { Int16(max(-1, min(1, $0)) * 32767) }, over: over.map { $0 / 10 })
        }
        due = time.now
        next()
    }

    private func next() {
        due += 20
        timer = time.after(max(0, due - time.now)) { [weak self] in
            self?.step()
            self?.next()
        }
    }

    /// 20 ms: Loore's voice out, the person's in.
    private func step() {
        guard !isHeld, let mixer else { return }
        clock += CallVoice.frameMs / 1000
        var loore = [Float](repeating: 0, count: CallVoice.frame)
        loore.withUnsafeMutableBufferPointer { mixer.render($0.baseAddress!, $0.count) }
        let isLoud = loore.contains { abs($0) > CallSoundFile.silentBelow }
        if isLoud {
            quietSince = clock
            if now == nil, looreSince == nil { looreSince = clock }
        }
        if now == nil, let looreSince, let clip = clips.first,
           clip.over.map({ clock - looreSince >= $0 }) ?? (clock - quietSince > Self.pause) {
            now = clips.removeFirst()
            at = 0
        }
        var frame = [Int16](repeating: 0, count: CallVoice.frame)
        if let clip = now, !isMuted {
            let piece = clip.samples[at..<min(at + CallVoice.frame, clip.samples.count)]
            frame.replaceSubrange(0..<piece.count, with: piece)
            at += CallVoice.frame
            quietSince = clock
            if at >= clip.samples.count { now = nil; looreSince = nil }
        }
        // A room is never quite silent.
        for i in frame.indices { frame[i] = frame[i] &+ Int16.random(in: -9...9) }
        for i in frame.indices {
            heard.append(frame[i])
            heard.append(Int16(max(-1, min(1, loore[i])) * 32767))
        }
        if let buffer = Self.buffer(frame) { outlet.give(buffer) }
        onFrame?(frame)
    }

    private static let format = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: CallMixer.rate,
                                              channels: 1, interleaved: true)!

    private static func buffer(_ frame: [Int16]) -> AVAudioPCMBuffer? {
        guard let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(frame.count)),
              let samples = buffer.int16ChannelData?[0] else { return nil }
        buffer.frameLength = AVAudioFrameCount(frame.count)
        for i in frame.indices { samples[i] = frame[i] }
        return buffer
    }

    func mute(_ on: Bool) { isMuted = on }
    func hold() { isHeld = true; onLost?() }
    func goOn() throws { isHeld = false; onBack?() }

    func stop(_ then: @escaping @MainActor () -> Void) {
        guard timer != nil else { return }
        timer?.cancel()
        timer = nil
        var file = CallPCM.wav(heard, rate: CallVoice.rate)
        // Two channels.
        file.replaceSubrange(22..<24, with: [2, 0])
        withUnsafeBytes(of: UInt32(CallVoice.rate * 4).littleEndian) { file.replaceSubrange(28..<32, with: $0) }
        file.replaceSubrange(32..<34, with: [4, 0])
        try? file.write(to: folder.appendingPathComponent("call.wav"))
        whenStopped = then
        time.after(0) { self.stopNow() }
    }

    func stopNow() {
        guard timer == nil, let then = whenStopped else { return }
        whenStopped = nil
        then()
    }
}
#endif
