import AVFoundation
import os

/// Loore's voice as samples: the parts of a reply one after the other without a
/// gap, quieter, waiting and silent within 40 ms, and exact to the sample about
/// how much of it was heard. The phone's audio thread takes from it (`render`), or in
/// tests and the simulator a clock does. While nobody takes (a phone call, a new
/// route) nothing passes, so the voice goes on where it stopped.
final class CallMixer: @unchecked Sendable {
    static let rate = Double(CallVoice.rate)
    /// 40 ms: a voice that is cut at once clicks.
    static let fadeSeconds = 0.04
    /// How loud it is while the person makes a sound (INTRODUCED HEURISTIC, the web's).
    static let quiet: Float = 0.22
    /// Sound is still in the room for a moment.
    static let after = 0.3
    // INTRODUCED HEURISTICS (the web's): after it was held the voice begins again
    // at the shortest pause between two words that it finds this far back.
    static let backSeconds = 1.2
    static let backLeast = 0.1
    static let gapSeconds = 0.04

    private struct Part {
        var samples: [Float]
        /// On the mixer's own time line: when its first sample went out.
        var startsAt: Int?
    }

    private struct Voice {
        var parts: [Part] = []
        var part = 0
        var at = 0
        var gain: Float = 1
        var target: Float = 1
        var isBegun = false
        /// When its last sound went out.
        var lastAt: Int?
        /// Where it waits: the part, and the sample of it that was heard last.
        var held: (part: Int, at: Int)?
    }

    private let lock = OSAllocatedUnfairLock()
    private var current = Voice()
    private var leaving: [Voice] = [] // silenced, on their way to nothing
    private var time = 0 // samples that went out, silence too
    private var takenAt = 0.0 // the phone's time then
    private var ring = [Float](repeating: 0, count: 1 << 15)
    /// From leaving here to being heard, in seconds.
    private var latencySeconds = 0.0

    private static func uptime() -> Double { ProcessInfo.processInfo.systemUptime }

    var latency: Double {
        get { lock.withLockUnchecked { latencySeconds } }
        set { lock.withLockUnchecked { latencySeconds = min(1, max(0, newValue)) } }
    }

    // MARK: Filling it (main thread)

    /// The next part of the reply. Empty: one that could not be loaded.
    func add(_ samples: [Float]) {
        lock.withLockUnchecked { current.parts.append(Part(samples: samples)) }
    }

    func begin() { lock.withLockUnchecked { current.isBegun = true } }

    func fade(to gain: Float) { lock.withLockUnchecked { current.target = gain } }

    /// The voice stops, and what is added next is another one.
    func silence() {
        lock.withLockUnchecked {
            fadeOut()
            current = Voice()
        }
    }

    /// What still sounds goes on for the 40 ms of its way to nothing.
    private func fadeOut() {
        guard current.held == nil, current.lastAt != nil, current.part < current.parts.count else { return }
        var going = current
        going.target = 0
        leaving.append(going)
    }

    /// The voice waits where it is. Nothing happens when nothing of it was heard.
    func hold() {
        lock.withLockUnchecked {
            guard current.held == nil, let place = place() else { return }
            fadeOut()
            current.held = place
        }
    }

    var isHeld: Bool { lock.withLockUnchecked { current.held != nil } }

    /// The voice that waited goes on, from the last pause between two words.
    func goOn() {
        lock.withLockUnchecked {
            guard let held = current.held else { return }
            let samples = current.parts[held.part].samples
            let at = held.at < samples.count ? Self.goOnFrom(samples, held.at) : samples.count
            current.held = nil
            current.part = held.part
            current.at = at
            current.gain = 1
            current.target = 1
            // As if it had been played from its beginning without a break.
            current.parts[held.part].startsAt = time - at
            for later in current.parts.indices where later > held.part { current.parts[later].startsAt = nil }
        }
    }

    /// Where to begin again after the voice was held at `at` (a sample): at the
    /// quietest moment shortly before.
    static func goOnFrom(_ samples: [Float], _ at: Int) -> Int {
        let size = Int((gapSeconds * rate).rounded())
        let last = at - Int(backLeast * rate) - size
        var from = max(0, at - Int(backSeconds * rate))
        guard last > from else { return from }
        var least = Float.infinity
        for i in stride(from: from, through: last, by: size / 2) {
            var sum: Float = 0
            for sample in samples[i..<min(i + size, samples.count)] { sum += abs(sample) }
            if sum <= least {
                least = sum
                from = i
            }
        }
        return from + size / 2
    }

    // MARK: How far it has come

    /// The place on the time line that is heard now.
    private func heardNow() -> Double {
        // Between two takings time goes on, but not beyond the next one.
        let since = min(0.03, max(0, Self.uptime() - takenAt))
        return Double(time) + (since - latencySeconds) * Self.rate
    }

    func position() -> CallPosition? {
        lock.withLockUnchecked {
            guard let place = current.held ?? place() else { return nil }
            let count = current.parts[place.part].samples.count
            return CallPosition(part: place.part, share: count == 0 ? 1 : Double(place.at) / Double(count))
        }
    }

    /// The part that is heard now, and the sample of it.
    private func place() -> (part: Int, at: Int)? {
        guard current.isBegun else { return nil }
        let at = heardNow()
        guard let part = current.parts.lastIndex(where: { $0.startsAt.map { Double($0) <= at } ?? false }),
              let startsAt = current.parts[part].startsAt else { return nil }
        return (part, min(current.parts[part].samples.count, Int(at) - startsAt))
    }

    /// Whether its sound is in the room now (and shortly after).
    var isSounding: Bool {
        lock.withLockUnchecked {
            guard let lastAt = current.lastAt else { return false }
            return heardNow() < Double(lastAt) + Self.after * Self.rate
        }
    }

    /// Whether something of it was heard.
    var isOut: Bool {
        lock.withLockUnchecked {
            let at = heardNow()
            return current.parts.contains { part in
                !part.samples.isEmpty && (part.startsAt.map { Double($0) <= at } ?? false)
            }
        }
    }

    /// How many parts were heard to their end.
    var partsHeard: Int {
        lock.withLockUnchecked {
            let at = heardNow()
            // While it waits the time goes on, but not the part it waits in.
            return current.parts.prefix(current.held?.part ?? current.parts.count).prefix { part in
                part.startsAt.map { Double($0 + part.samples.count) <= at } ?? false
            }.count
        }
    }

    /// The last `count` samples that were heard. Nothing when nobody takes them.
    func latest(_ count: Int) -> [Float] {
        lock.withLockUnchecked {
            guard Self.uptime() - takenAt < 0.2 else { return [Float](repeating: 0, count: count) }
            let end = Int(heardNow())
            return (0..<count).map { i in
                let at = end - count + i
                return at < 0 || at >= time || at < time - ring.count ? 0 : ring[at & (ring.count - 1)]
            }
        }
    }

    // MARK: Taking from it (the audio thread)

    func render(_ out: UnsafeMutablePointer<Float>, _ count: Int) {
        lock.withLockUnchecked {
            for i in 0..<count { out[i] = 0 }
            if current.isBegun, current.held == nil { Self.play(&current, into: out, count, time) }
            if !leaving.isEmpty {
                for k in leaving.indices { Self.play(&leaving[k], into: out, count, time) }
                leaving.removeAll { $0.gain == 0 || $0.part >= $0.parts.count }
            }
            for i in 0..<count { ring[(time + i) & (ring.count - 1)] = out[i] }
            time += count
            takenAt = Self.uptime()
        }
    }

    private static func play(_ voice: inout Voice, into out: UnsafeMutablePointer<Float>, _ count: Int, _ time: Int) {
        let step = Float(1 / (fadeSeconds * rate))
        var i = 0
        while voice.part < voice.parts.count {
            if voice.parts[voice.part].startsAt == nil { voice.parts[voice.part].startsAt = time + i }
            let samples = voice.parts[voice.part].samples
            while i < count, voice.at < samples.count {
                if voice.gain != voice.target {
                    voice.gain = voice.gain < voice.target
                        ? min(voice.target, voice.gain + step) : max(voice.target, voice.gain - step)
                }
                out[i] += samples[voice.at] * voice.gain
                voice.at += 1
                i += 1
            }
            if !samples.isEmpty { voice.lastAt = time + i }
            if voice.at < samples.count { return }
            voice.part += 1
            voice.at = 0
            // The next part goes on at once, so that no gap is heard between them.
        }
    }
}

/// A speech file (MP3, WAV, AAC …) as samples at 24 kHz. Read from memory:
/// nothing of what Loore says is written to the phone's storage.
enum CallSoundFile {
    private final class Bytes {
        let data: Data
        init(_ data: Data) { self.data = data }
    }

    static func samples(_ data: Data) -> [Float]? {
        var all: [Float] = []
        guard read(data, { all.append(contentsOf: $0) }), !all.isEmpty else { return nil }
        return all
    }

    /// Hands them over bit by bit. False: this is no sound, or it breaks off.
    static func read(_ data: Data, _ take: (ArraySlice<Float>) -> Void) -> Bool {
        guard !data.isEmpty else { return false }
        let bytes = Bytes(data)
        return withExtendedLifetime(bytes) {
            var file: AudioFileID?
            let status = AudioFileOpenWithCallbacks(
                Unmanaged.passUnretained(bytes).toOpaque(),
                { context, position, wanted, buffer, given in
                    let data = Unmanaged<Bytes>.fromOpaque(context).takeUnretainedValue().data
                    let count = max(0, min(Int(wanted), data.count - Int(position)))
                    if count > 0 {
                        data.copyBytes(to: buffer.assumingMemoryBound(to: UInt8.self),
                                       from: data.startIndex + Int(position)..<data.startIndex + Int(position) + count)
                    }
                    given.pointee = UInt32(count)
                    return noErr
                }, nil,
                { Int64(Unmanaged<Bytes>.fromOpaque($0).takeUnretainedValue().data.count) }, nil, 0, &file)
            guard status == noErr, let file else { return false }
            defer { AudioFileClose(file) }
            var wrapped: ExtAudioFileRef?
            guard ExtAudioFileWrapAudioFileID(file, false, &wrapped) == noErr, let wrapped else { return false }
            defer { ExtAudioFileDispose(wrapped) }
            var format = AudioStreamBasicDescription(
                mSampleRate: CallMixer.rate, mFormatID: kAudioFormatLinearPCM,
                mFormatFlags: kAudioFormatFlagIsFloat | kAudioFormatFlagIsPacked, mBytesPerPacket: 4,
                mFramesPerPacket: 1, mBytesPerFrame: 4, mChannelsPerFrame: 1, mBitsPerChannel: 32, mReserved: 0)
            guard ExtAudioFileSetProperty(wrapped, kExtAudioFileProperty_ClientDataFormat,
                                          UInt32(MemoryLayout.size(ofValue: format)), &format) == noErr else { return false }
            let size = 4096
            var piece = [Float](repeating: 0, count: size)
            while true {
                var count = UInt32(size)
                let status = piece.withUnsafeMutableBytes { raw -> OSStatus in
                    var list = AudioBufferList(mNumberBuffers: 1, mBuffers: AudioBuffer(
                        mNumberChannels: 1, mDataByteSize: UInt32(raw.count), mData: raw.baseAddress))
                    return ExtAudioFileRead(wrapped, &count, &list)
                }
                guard status == noErr else { return false }
                if count == 0 { return true }
                take(piece.prefix(Int(count)))
            }
        }
    }

    /// INTRODUCED HEURISTICS (the web's): -48 dB is silence; so much stays before
    /// the first sound.
    static let silentBelow: Float = 0.004
    static let keepBefore = 0.03

    /// The samples of silence before the first sound, less a little: speech files
    /// begin with up to a third of a second of it.
    static func silenceBefore(_ samples: [Float]) -> Int {
        guard let first = samples.prefix(Int(CallMixer.rate)).firstIndex(where: { abs($0) > silentBelow })
        else { return 0 }
        return max(0, first - Int(keepBefore * CallMixer.rate))
    }
}
