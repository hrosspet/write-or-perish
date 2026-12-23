import Foundation

/// Loore's voice in a live call (the web's `call/player.js`): loads the parts of
/// a reply and hands them to the mixer in their order. One reply at a time; what
/// arrives for one that was silenced is never heard.
@MainActor
final class CallPlayer: CallVoicePlaying {
    enum Loaded {
        case samples([Float])
        /// `mayPass`: trying again may help.
        case failed(mayPass: Bool)
    }
    typealias Load = (_ url: String, _ done: @escaping @MainActor (Loaded) -> Void) -> Void

    // INTRODUCED HEURISTICS. A part that can't be loaded is a hole in what Loore
    // says. The web gives up after three quick tries; a phone that goes from Wi-Fi
    // to the mobile network needs some seconds.
    static let tryFor = 15000.0
    static let tries = 3 // when the server says no
    static let lookEvery = 40.0

    let mixer: CallMixer
    var onSounding: ((Int) -> Void)?
    var onHeard: ((Int, Int) -> Void)?

    private enum Part {
        case loading
        /// Empty: it could not be loaded.
        case here([Float])
    }

    private final class Reply {
        let id: Int
        var parts: [Int: Part] = [:]
        var added = 0
        var heard = 0
        var isBegun = false
        var isOut = false
        init(_ id: Int) { self.id = id }
    }

    private let time: CallTime
    private let load: Load
    private var reply: Reply?
    private var looking: CallTimer?

    init(time: CallTime, mixer: CallMixer = CallMixer(), load: @escaping Load) {
        self.time = time
        self.mixer = mixer
        self.load = load
    }

    func load(replyId: Int, index: Int, url: String) {
        if reply?.id != replyId {
            silence()
            reply = Reply(replyId)
        }
        guard let reply, reply.parts[index] == nil else { return }
        reply.parts[index] = .loading
        fetch(reply, index, url, since: time.now, tries: 1)
    }

    private func fetch(_ reply: Reply, _ index: Int, _ url: String, since: Double, tries: Int) {
        load(url) { [weak self, weak reply] loaded in
            guard let self, let reply, self.reply === reply else { return }
            switch loaded {
            case .samples(let samples):
                reply.parts[index] = .here(samples)
                self.addParts(reply)
            case .failed(let mayPass):
                let wait = min(2000, 300 * Double(tries))
                if mayPass ? self.time.now + wait - since < Self.tryFor : tries < Self.tries {
                    self.time.after(wait) { [weak self, weak reply] in
                        guard let self, let reply, self.reply === reply else { return }
                        self.fetch(reply, index, url, since: since, tries: tries + 1)
                    }
                } else {
                    reply.parts[index] = .here([])
                    self.addParts(reply)
                }
            }
        }
    }

    /// The parts that are here, in their order.
    private func addParts(_ reply: Reply) {
        while case .here(let samples)? = reply.parts[reply.added] {
            let skip = reply.added == 0 ? CallSoundFile.silenceBefore(samples) : 0
            mixer.add(skip > 0 ? Array(samples[skip...]) : samples)
            reply.added += 1
        }
        look()
    }

    func begin(_ replyId: Int) {
        guard let reply, reply.id == replyId, !reply.isBegun else { return }
        reply.isBegun = true
        mixer.begin()
        look()
    }

    /// Looks how far the voice has come, while there is something to be heard.
    private func look() {
        guard let reply, reply.isBegun, looking == nil else { return }
        if !reply.isOut, mixer.isOut {
            reply.isOut = true
            onSounding?(reply.id)
        }
        // What the calls below change may be this reply itself.
        while self.reply === reply, reply.heard < mixer.partsHeard {
            reply.heard += 1
            onHeard?(reply.id, reply.heard - 1)
        }
        guard self.reply === reply, reply.heard < reply.added else { return }
        looking = time.after(Self.lookEvery) { [weak self] in
            self?.looking = nil
            self?.look()
        }
    }

    func quieter() { mixer.fade(to: CallMixer.quiet) }
    func hold() { mixer.hold() }
    func louder() { mixer.isHeld ? mixer.goOn() : mixer.fade(to: 1) }

    func silence() {
        reply = nil
        looking?.cancel()
        looking = nil
        mixer.silence()
    }

    func position() -> CallPosition? { mixer.position() }
    var isSounding: Bool { mixer.isSounding }
    func latest(_ count: Int) -> [Float] { mixer.latest(count) }
    func close() { silence() }
}
