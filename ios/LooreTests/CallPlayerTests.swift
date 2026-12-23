import XCTest
@testable import Loore

/// Loore's voice in a call: waiting, going on and stopping (the web's
/// `player.test.js`). The mixer is played by hand here, no device is used.
@MainActor
final class CallPlayerTests: XCTestCase {
    private var files: [String: [Float]] = [:]
    private var heard: [Int] = []

    override func setUp() async throws {
        files = [:]
        heard = []
    }

    private func sound(_ seconds: Double, quiet: ClosedRange<Double>? = nil) -> [Float] {
        (0..<Int(seconds * CallMixer.rate)).map { i in
            let at = Double(i) / CallMixer.rate
            return quiet?.contains(at) == true ? 0 : (i % 2 == 0 ? 0.5 : -0.5)
        }
    }

    private func makePlayer(_ time: CallTime) -> CallPlayer {
        let player = CallPlayer(time: time) { [unowned self] url, done in
            done(self.files[url].map { .samples($0) } ?? .failed(mayPass: false))
        }
        player.onHeard = { [unowned self] _, index in self.heard.append(index) }
        return player
    }

    @discardableResult
    private func play(_ mixer: CallMixer, _ seconds: Double) -> [Float] {
        var out = [Float](repeating: 0, count: Int(seconds * CallMixer.rate))
        out.withUnsafeMutableBufferPointer { mixer.render($0.baseAddress!, $0.count) }
        return out
    }

    func testHeldItWaitsAndGoesOnFromTheLastPauseBetweenTwoWords() {
        let time = SimulatedTime()
        files = ["a": sound(2), "b": sound(4, quiet: 1.2...1.3)]
        let player = makePlayer(time)
        player.load(replyId: 7, index: 0, url: "a")
        player.load(replyId: 7, index: 1, url: "b")
        player.begin(7)
        play(player.mixer, 4) // 2 s into the second part
        player.hold()
        let held = player.position()
        XCTAssertEqual(held?.part, 1)
        XCTAssertEqual(held?.share ?? 0, 0.5, accuracy: 0.02)
        let waiting = play(player.mixer, 3)
        XCTAssertEqual(waiting[Int(0.05 * CallMixer.rate)...].map(abs).max(), 0) // silent within 50 ms
        XCTAssertEqual(player.position(), held)
        XCTAssertFalse(player.isSounding)
        // What comes meanwhile waits too.
        files["c"] = sound(1)
        player.load(replyId: 7, index: 2, url: "c")
        XCTAssertEqual(play(player.mixer, 1).map(abs).max(), 0)
        player.louder()
        let again = play(player.mixer, 0.05)
        XCTAssertEqual(again.first, 0) // the pause
        XCTAssertGreaterThan(again.map(abs).max() ?? 0, 0.4) // and the word after it, at its full height
        XCTAssertEqual(player.position()?.share ?? 0, 1.3 / 4, accuracy: 0.03)
        // The rest of the second part, and the third one after it without a gap.
        let rest = play(player.mixer, 4 - 1.3 + 1 - 0.1)
        XCTAssertEqual(rest[Int(0.1 * CallMixer.rate)...].map(abs).min(), 0.5)
        play(player.mixer, 1)
        time.pass(100)
        XCTAssertEqual(heard, [0, 1, 2])
    }

    func testAPartHeldAtItsVeryEndCountsAsHeardAndTheNextOneFollows() {
        let time = SimulatedTime()
        files = ["a": sound(1), "b": sound(1)]
        let player = makePlayer(time)
        player.load(replyId: 7, index: 0, url: "a")
        player.begin(7)
        play(player.mixer, 1.1)
        player.hold()
        time.pass(100)
        XCTAssertEqual(heard, []) // not while it waits
        player.louder()
        play(player.mixer, 0.1)
        time.pass(100)
        XCTAssertEqual(heard, [0])
        player.load(replyId: 7, index: 1, url: "b")
        XCTAssertGreaterThan(play(player.mixer, 0.2).map(abs).max() ?? 0, 0.4)
        player.hold()
        play(player.mixer, 0.2)
        player.silence()
        XCTAssertEqual(play(player.mixer, 0.2).map(abs).max(), 0) // nothing is played once more
        XCTAssertNil(player.position())
    }

    func testNothingOfItWasHeardYet() {
        files = ["a": sound(1)]
        let player = makePlayer(SimulatedTime())
        player.load(replyId: 7, index: 0, url: "a")
        player.begin(7)
        player.hold()
        XCTAssertFalse(player.mixer.isHeld)
        XCTAssertGreaterThan(play(player.mixer, 0.2).map(abs).max() ?? 0, 0.4)
    }

    func testItGoesBackASecondAndAFifthAtMost() {
        let samples = sound(5, quiet: 0.5...0.7)
        let rate = CallMixer.rate
        XCTAssertGreaterThanOrEqual(Double(CallMixer.goOnFrom(samples, Int(3 * rate))),
                                    (3 - CallMixer.backSeconds) * rate - 1)
        XCTAssertEqual(CallMixer.goOnFrom(samples, Int(0.1 * rate)), 0)
    }
}
