import Foundation

/// Small things about sound as numbers: 16-bit samples at 24 kHz (the web's
/// `call/pcm.js`).
enum CallPCM {
    static func base64(_ samples: ArraySlice<Int16>) -> String {
        samples.withUnsafeBytes { Data($0) }.base64EncodedString()
    }

    /// The samples at half the rate (each pair's mean).
    static func halved(_ samples: [Int16]) -> [Int16] {
        (0..<samples.count / 2).map { i in
            Int16(((Double(samples[2 * i]) + Double(samples[2 * i + 1])) / 2).rounded())
        }
    }

    /// A WAV file: 44 bytes of header, then the samples.
    static func wav(_ samples: [Int16], rate: Int) -> Data {
        var data = Data()
        data.reserveCapacity(44 + samples.count * 2)
        func add<T: FixedWidthInteger>(_ value: T) { withUnsafeBytes(of: value.littleEndian) { data.append(contentsOf: $0) } }
        let size = UInt32(samples.count * 2)
        data.append(contentsOf: "RIFF".utf8)
        add(36 + size)
        data.append(contentsOf: "WAVEfmt ".utf8)
        add(UInt32(16))
        add(UInt16(1)) // PCM
        add(UInt16(1)) // mono
        add(UInt32(rate))
        add(UInt32(rate * 2))
        add(UInt16(2))
        add(UInt16(16))
        data.append(contentsOf: "data".utf8)
        add(size)
        samples.withUnsafeBytes { data.append(contentsOf: $0) }
        return data
    }
}

/// The sound of a call's entries (the web's `call/recordings.js`). Kept in
/// memory until the entry is complete, then sent after its turn, one at a time.
/// Never written to the phone's storage.
struct CallRecordings {
    /// INTRODUCED HEURISTIC (the web's): from here on (about seven minutes of
    /// speech) half the rate is sent.
    static let large = 7 * 60 * CallVoice.rate

    private var segments: [Int: [[Int16]]] = [:]

    mutating func append(_ number: Int, _ samples: [Int16]) {
        segments[number, default: []].append(samples)
    }

    private func sound(of numbers: [Int]) -> [Int16]? {
        let pieces = numbers.flatMap { segments[$0] ?? [] }
        return pieces.isEmpty ? nil : Array(pieces.joined())
    }

    /// The sound of these segments, or about the last `seconds` of it, from a
    /// quiet place on. Nil when there is none.
    func end(of numbers: [Int], seconds: Double?) -> [Int16]? {
        guard let samples = sound(of: numbers) else { return nil }
        guard let seconds, Double(samples.count) > seconds * Double(CallVoice.rate) else { return samples }
        return Array(samples[Self.quietPlace(samples, seconds)...])
    }

    /// The sound of these segments as one file; nil when there is none.
    func file(of numbers: [Int]) -> Data? {
        guard let samples = sound(of: numbers) else { return nil }
        return samples.count > Self.large
            ? CallPCM.wav(CallPCM.halved(samples), rate: CallVoice.rate / 2)
            : CallPCM.wav(samples, rate: CallVoice.rate)
    }

    /// Their entry is complete: they are let go, and those before them, which
    /// held no words.
    mutating func forget(_ numbers: [Int]) {
        let last = numbers.max() ?? 0
        segments = segments.filter { $0.key > last }
    }

    /// The quietest place about `seconds` before the end: between two words.
    static func quietPlace(_ samples: [Int16], _ seconds: Double) -> Int {
        let rate = Double(CallVoice.rate)
        let each = CallVoice.rate / 50 // 20 ms
        let from = max(0, samples.count - Int(((seconds + 0.5) * rate).rounded()))
        let to = samples.count - Int(((seconds - 1) * rate).rounded())
        var place = from
        var quietest = Double.infinity
        var at = from
        while at + 4 * each <= to {
            var sum = 0.0
            for i in at..<at + 4 * each { sum += Double(samples[i]) * Double(samples[i]) }
            if sum < quietest {
                quietest = sum
                place = at + 2 * each
            }
            at += each
        }
        return place
    }
}

/// Sends the recordings, one after the other, also after the call's screen was
/// left. The words are saved already: a recording that cannot be sent is given
/// up quietly.
@MainActor
final class CallRecordingQueue {
    // INTRODUCED HEURISTIC (the web's).
    static let retry = [2000.0, 6000, 20000, 60000]

    private let network: CallNetwork
    private let time: CallTime
    private var waiting: [(upload: CallUpload, isSaved: CallLater<Bool>)] = []
    private var isSending = false
    private var isDropped = false
    /// Called when the last one is saved or given up.
    var onEmpty: (() -> Void)?
    var isEmpty: Bool { !isSending && waiting.isEmpty }

    init(network: CallNetwork, time: CallTime) {
        self.network = network
        self.time = time
    }

    /// Known when it is saved (true) or given up.
    @discardableResult
    func send(_ upload: CallUpload) -> CallLater<Bool> {
        let isSaved = CallLater<Bool>()
        guard !isDropped else { isSaved.set(false); return isSaved }
        waiting.append((upload, isSaved))
        if !isSending { next() }
        return isSaved
    }

    /// Signed out: what still waits would go out with the next account's sign-in.
    func drop() {
        isDropped = true
        waiting = []
        isSending = false
        onEmpty?()
    }

    private func next() {
        guard !waiting.isEmpty else {
            isSending = false
            onEmpty?()
            return
        }
        isSending = true
        let first = waiting.removeFirst()
        attempt(first.upload, first.isSaved, 0)
    }

    private func attempt(_ upload: CallUpload, _ isSaved: CallLater<Bool>, _ i: Int) {
        guard !isDropped else { return }
        network.upload(upload) { answer in
            switch answer {
            case .failure(let failure) where failure.mayPass && i < Self.retry.count:
                self.time.after(Self.retry[i]) { self.attempt(upload, isSaved, i + 1) }
            case .failure:
                isSaved.set(false)
                self.next()
            case .success:
                isSaved.set(true)
                self.next()
            }
        }
    }

    struct Heard {
        var replyId: Int?
        var text: String?
        var then: CallThen?
        var failure: CallFailure?
    }

    /// The live words were not usable: the entry's words come from its recording.
    /// Goes ahead of the queue; the person waits for it.
    /// - Parameter wantsReply: asked at every try: false once the call has ended
    func transcribe(_ upload: CallUpload, wantsReply: @escaping @MainActor () -> Bool,
                    _ done: @escaping @MainActor (Heard) -> Void) {
        func attempt(_ i: Int) {
            guard !isDropped else { return }
            var upload = upload
            upload.transcribe = true
            upload.reply = wantsReply()
            network.upload(upload) { answer in
                switch answer {
                // 202: the transcript takes longer. Asked again, the server waits on.
                case .success(let body) where body["code"]?.stringValue == "still_transcribing":
                    if i >= Self.retry.count { done(Heard()) } else { attempt(i + 1) }
                case .success(let body):
                    let text = body["text"]?.stringValue
                    done(Heard(replyId: body["reply_id"]?.intValue, text: text?.isEmpty == true ? nil : text,
                               then: body["then"]?.stringValue.flatMap(CallThen.init)))
                case .failure(let failure):
                    if !failure.mayPass || i >= Self.retry.count { return done(Heard(failure: failure)) }
                    self.time.after(Self.retry[i]) { attempt(i + 1) }
                }
            }
        }
        attempt(0)
    }
}
