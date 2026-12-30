import XCTest
@testable import Loore

/// The line above a spoken reply is its sound: what the player says at a moment stands at
/// that moment's place in the line.
@MainActor
final class ReplyLineTests: XCTestCase {
    private let first = URL(string: "https://loore.test/a.mp3")!
    private let second = URL(string: "https://loore.test/b.mp3")!
    private var time: SimulatedTime!
    private var line: ReplyLine!
    private var files: [URL: [Float]] = [:]
    private var readings: [URL] = []
    /// The player: what it says, from where, since when.
    private var playing: (url: URL, seconds: Double, since: Double)?
    private var rate = 1.0

    override func setUp() async throws {
        time = SimulatedTime()
        files = [first: Self.sound([(1, 0.5), (1, 0.05), (1, 0), (1, 0.25)]), second: Self.sound([(1, 0.1)])]
        readings = []
        playing = nil
        rate = 1
        line = ReplyLine(time: time, place: { [unowned self] in
            playing.map { .init(url: $0.url, seconds: $0.seconds + (time.now - $0.since) / 1000 * rate, rate: rate) }
        }, read: { [unowned self] url in
            readings.append(url)
            return files[url].map { SpeechPoints(samples: $0) }
        })
    }

    /// Seconds of a tone, each as loud as it says.
    private static func sound(_ pieces: [(seconds: Double, loud: Float)]) -> [Float] {
        pieces.flatMap { piece in
            (0..<Int(piece.seconds * Double(CallVoice.rate))).map { piece.loud * sin(Float($0) * 0.2) }
        }
    }

    private func moment(_ urls: [URL]? = nil, _ current: Int = 0, whole: Bool = true, begun: Bool = true,
                        playing: Bool = true, over: Bool = false) -> ReplyLine.Moment {
        .init(urls: urls ?? [first], current: current, mayRead: whole, hasBegun: begun,
              isHeard: playing && !over, isOver: over)
    }

    private func follow(_ moment: ReplyLine.Moment) async {
        line.follow(moment)
        for _ in 0..<20 { await Task.yield() }
    }

    private func say(_ url: URL, from seconds: Double = 0) { playing = (url, seconds, time.now) }

    /// The page draws for so long, 60 times a second.
    private func draw(_ ms: Double) {
        let until = time.now + ms
        while time.now < until {
            time.pass(min(1000 / 60, until - time.now))
            line.wave.look()
        }
    }

    /// How high the line is, so long ago, and that it is Loore's.
    private func height(_ ago: Double) -> Float {
        let at = Int(((time.now - ago) / CallWave.pointMs).rounded(.down))
        let points = (-2...2).map { line.wave.point(at + $0) }
        XCTAssertFalse(points.contains { $0.who == .you })
        return points.map { abs($0.value) }.max() ?? 0
    }

    func testLoudAndQuietPlacesStandWhereTheyWereSaid() async {
        await follow(moment())
        say(first)
        draw(4000)
        XCTAssertEqual(height(3500), 0.5, accuracy: 0.01)
        XCTAssertEqual(height(2500), 0.05, accuracy: 0.005)
        XCTAssertEqual(height(1500), 0)
        XCTAssertEqual(height(500), 0.25, accuracy: 0.01)
        // By turns up and down, as sound swings.
        let at = Int((time.now - 500) / CallWave.pointMs)
        XCTAssertLessThan(line.wave.point(at).value * line.wave.point(at + 1).value, 0)
        XCTAssertEqual(readings, [first], "read once")
    }

    func testPausedItIsFlatAndMovedItGoesOnAtTheNewPlace() async {
        await follow(moment())
        say(first)
        draw(500)
        playing = nil
        draw(1000)
        XCTAssertEqual(height(500), 0, "paused")
        XCTAssertEqual(height(1250), 0.5, accuracy: 0.01, "what was said stays in the line and leaves with it")
        XCTAssertTrue(line.isShown)
        say(first, from: 3)
        draw(500)
        XCTAssertEqual(height(250), 0.25, accuracy: 0.01)
        XCTAssertEqual(height(1000), 0)
    }

    func testFasterItIsTheSoundOfThatMoment() async {
        rate = 2
        await follow(moment())
        say(first)
        draw(2000)
        XCTAssertEqual(height(1750), 0.5, accuracy: 0.02)
        XCTAssertEqual(height(1250), 0.05, accuracy: 0.005)
        XCTAssertEqual(height(750), 0)
        XCTAssertEqual(height(250), 0.25, accuracy: 0.02)
    }

    /// The player says that it plays, and its time stands still: it loads.
    func testWhileItLoadsNothingIsDrawn() async {
        await follow(moment())
        line = nil
        line = ReplyLine(time: time, place: { [first] in .init(url: first, seconds: 0.5) },
                         read: { [unowned self] in files[$0].map { SpeechPoints(samples: $0) } })
        await follow(moment())
        draw(1000)
        XCTAssertEqual(height(500), 0)
    }

    func testItRestsUntilItSounds() async {
        XCTAssertTrue(line.isShown, "from the first moment")
        await follow(moment(begun: false))
        draw(3000)
        XCTAssertTrue(line.isShown, "it may wait for Play")
        XCTAssertEqual(height(500), 0)
    }

    /// A second look at a piece that is still on its way would take the line from the player.
    func testAPieceIsReadWhenThePlayerHasAllOfIt() async {
        let urls = (0..<4).map { URL(string: "https://loore.test/\($0).mp3")! }
        for url in urls { files[url] = Self.sound([(1, 0.5)]) }
        files[urls[2]] = nil
        await follow(moment(urls, whole: false))
        XCTAssertEqual(readings, [])
        await follow(moment(urls))
        XCTAssertEqual(readings, [urls[0]], "and nothing ahead")
        await follow(moment(urls, 1, whole: false))
        XCTAssertEqual(readings, [urls[0]])
        await follow(moment(urls, 1))
        XCTAssertEqual(readings, Array(urls[0...1]))
        await follow(moment(urls, 2))
        XCTAssertFalse(line.isShown, "it can't be read: never a line that doesn't move while Loore speaks")
        await follow(moment(urls, 3))
        XCTAssertTrue(line.isShown)
        say(urls[3])
        draw(500)
        XCTAssertEqual(height(250), 0.5, accuracy: 0.01)
        await follow(moment(urls, 0))
        XCTAssertEqual(readings, urls, "once each")
    }

    /// The player goes on to the next piece before this one was read, or needs the line for it
    /// once more.
    func testAReadingThatComesTooLateIsBrokenOff() async {
        var broken = 0
        line = ReplyLine(time: time, place: { nil }, read: { [unowned self] url in
            readings.append(url)
            while url == first, !Task.isCancelled { await Task.yield() }
            if Task.isCancelled { broken += 1 }
            return Task.isCancelled ? nil : SpeechPoints(samples: files[url]!)
        })
        await follow(moment([first, second]))
        await follow(moment([first, second], whole: false))
        XCTAssertEqual(broken, 1)
        await follow(moment([first, second]))
        XCTAssertEqual(readings, [first, first], "broken off is not failed")
        await follow(moment([first, second], 1, whole: false))
        XCTAssertEqual(broken, 2)
        XCTAssertEqual(readings, [first, first])
        await follow(moment([first, second], 1))
        XCTAssertEqual(readings, [first, first, second])
        XCTAssertTrue(line.isShown)

        // The page is left.
        await follow(moment([first, second]))
        XCTAssertEqual(readings.count, 4)
        line.leave()
        for _ in 0..<20 { await Task.yield() }
        XCTAssertEqual(broken, 3)
        XCTAssertEqual(readings.count, 4, "and not begun again")
        await follow(moment([first, second]))
        XCTAssertEqual(readings.count, 5, "until it is back")
        line.leave()
    }

    /// The file bit by bit has the same points as all of it at once.
    func testAFileIsReadBitByBit() throws {
        let samples = files[first]!
        let points = try XCTUnwrap(SpeechPoints(Self.wav(samples)))
        let whole = SpeechPoints(samples: samples)
        for at in stride(from: 0, to: 200, by: 7) {
            XCTAssertEqual(points.peak(at..<at + 1, highest: true), whole.peak(at..<at + 1, highest: true), accuracy: 0.001)
            XCTAssertEqual(points.peak(at..<at + 1, highest: false), whole.peak(at..<at + 1, highest: false), accuracy: 0.001)
        }
        XCTAssertEqual(points.peak(500..<600, highest: true), 0, "after its end")
        XCTAssertNil(SpeechPoints(Data("no sound".utf8)))
    }

    private static func wav(_ samples: [Float]) -> Data {
        func bytes<T: FixedWidthInteger>(_ value: T) -> Data { withUnsafeBytes(of: value.littleEndian) { Data($0) } }
        let rate = UInt32(CallVoice.rate)
        var file = Data("RIFF".utf8) + bytes(UInt32(36 + samples.count * 2)) + Data("WAVEfmt ".utf8)
        file += bytes(UInt32(16)) + bytes(UInt16(1)) + bytes(UInt16(1)) + bytes(rate)
        file += bytes(rate * 2) + bytes(UInt16(2)) + bytes(UInt16(16))
        file += Data("data".utf8) + bytes(UInt32(samples.count * 2))
        for sample in samples { file += bytes(Int16(sample * 32767)) }
        return file
    }

    /// The player doesn't have all of the piece, though it is said already.
    func testThePulseWhileAPieceIsLate() async {
        await follow(moment(whole: false, begun: false))
        time.pass(2000)
        await follow(moment(whole: false))
        time.pass(600)
        XCTAssertTrue(line.isShown, "it may be there in a moment")
        time.pass(200)
        XCTAssertFalse(line.isShown)
        await follow(moment(whole: false, playing: false))
        await follow(moment(whole: false))
        XCTAssertFalse(line.isShown, "no other picture for a pause")
        await follow(moment())
        XCTAssertTrue(line.isShown)

        // A later one has the line at rest for longer: not another picture with each piece.
        await follow(moment([first, second], 1, whole: false))
        time.pass(2900)
        XCTAssertTrue(line.isShown)
        await follow(moment([first, second], 1, whole: false, playing: false))
        time.pass(60_000)
        XCTAssertTrue(line.isShown, "a pause doesn't count")
        await follow(moment([first, second], 1, whole: false))
        time.pass(50)
        XCTAssertTrue(line.isShown)
        time.pass(100)
        XCTAssertFalse(line.isShown)
        await follow(moment([first, second], 1))
        XCTAssertTrue(line.isShown)
    }

    func testAfterTheLastWordItComesToRest() async {
        await follow(moment())
        await follow(moment(over: true))
        time.pass(2900)
        XCTAssertTrue(line.isShown)
        await follow(moment(begun: false)) // said once more, from the beginning
        time.pass(5000)
        XCTAssertTrue(line.isShown)
        await follow(moment(over: true))
        time.pass(3100)
        XCTAssertFalse(line.isShown, "the page as after any reply")
        await follow(moment(begun: false))
        XCTAssertTrue(line.isShown)
    }
}
