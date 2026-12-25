import XCTest
@testable import Loore

/// Recordings kept (A.247): audio leaves the phone only once the server has confirmed it, and what
/// the server says about a recording reaches its recorder and the person.
@MainActor
final class RecordingsKeptTests: XCTestCase {
    /// A piece as the server gets it.
    private struct Piece {
        var recording: String
        var number: Int
        var fields: [String: String]
        var digest: String
    }

    private var root: URL!
    private var uploader: ChunkUploader!
    private var sent: [Piece] = []
    private var released: [String] = []
    /// Said by the app, and by the recorder at its limit or when its recording is over.
    private var messages: [String] = []
    private var limits: [String] = []
    private var over: [String] = []
    /// The recording a recorder on this phone records.
    private var recorded: String?
    /// The server's answer to a piece; nil: none comes.
    private var server: (Piece) -> (Int, [String: Any])? = { (202, RecordingsKeptTests.stored($0)) }

    private static let moved = "Part of this recording reached Loore after it had ended, so it is kept as a draft of its own: open Voice to continue or discard it."

    nonisolated private static func stored(_ piece: Piece, in recording: String? = nil, state: String = "open",
                                           message: String? = nil) -> [String: Any] {
        var answer: [String: Any] = ["chunk_index": piece.number, "status": "stored", "sha256": piece.digest,
                                     "session_id": recording ?? piece.recording, "recording": state]
        if let message { answer["message"] = message }
        return answer
    }

    override func setUp() async throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent("kept-\(UUID().uuidString)")
        uploader = launch()
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: root)
    }

    /// The app as it starts, with what an earlier run left on the phone.
    private func launch() -> ChunkUploader {
        let uploader = ChunkUploader(root: root, useBackgroundSession: false)
        uploader.delay = { _ in 0.001 }
        uploader.cookieHeader = { _ in [:] }
        uploader.transport = { [unowned self] request, file in try self.take(request, Data(contentsOf: file)) }
        uploader.memoryTransport = { [unowned self] request, body in try self.take(request, body) }
        uploader.release = { [unowned self] id in
            self.released.append(id)
            return true
        }
        uploader.isInHand = { [unowned self] in self.recorded == $0 }
        uploader.chunkURL = { URL(string: "http://test/\($0)/audio-chunk") }
        uploader.onMessage = { [unowned self] _, words in self.messages.append(words) }
        uploader.onLimit = { [unowned self] id, words in
            guard self.recorded == id else { return false }
            self.limits.append(words)
            return true
        }
        uploader.onOver = { [unowned self] id, words in
            guard self.recorded == id else { return false }
            if let words { self.over.append(words) }
            return true
        }
        return uploader
    }

    private func take(_ request: URLRequest, _ body: Data) throws -> (Data, HTTPURLResponse) {
        let boundary = request.value(forHTTPHeaderField: "Content-Type")!.components(separatedBy: "boundary=")[1]
        var piece = Piece(recording: request.url!.pathComponents[1], number: -1, fields: [:], digest: "")
        let mark = Data("--\(boundary)".utf8)
        var start = body.startIndex
        while let next = body.range(of: mark, in: start..<body.endIndex) {
            let part = body[start..<next.lowerBound]
            start = next.upperBound
            guard let head = part.range(of: Data("\r\n\r\n".utf8)) else { continue }
            let name = String(decoding: part[..<head.lowerBound], as: UTF8.self).components(separatedBy: "\"")[1]
            let value = part[head.upperBound...].dropLast(2)
            if name == "chunk" {
                piece.digest = ChunkUploader.digest(of: value)
            } else {
                piece.fields[name] = String(decoding: value, as: UTF8.self)
            }
        }
        piece.number = piece.fields["chunk_index"].flatMap { Int($0) } ?? -1
        sent.append(piece)
        guard let (status, answer) = server(piece) else { throw URLError(.notConnectedToInternet) }
        return (try JSONSerialization.data(withJSONObject: answer),
                HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!)
    }

    private func record(_ id: String, _ numbers: Range<Int>, from first: Int? = nil) {
        if let first { uploader.open(sessionId: id, uploadURL: URL(string: "http://test/\(id)/audio-chunk")!, firstIndex: first) }
        for number in numbers {
            uploader.enqueue(sessionId: id, chunk: RecordedChunk(index: number, data: Data(repeating: UInt8(number % 251), count: 40),
                                                                 duration: 15))
        }
    }

    private func files(_ id: String) -> [String] {
        ((try? FileManager.default.contentsOfDirectory(atPath: root.appendingPathComponent(id).path)) ?? []).sorted()
    }

    private func manifest(_ id: String) -> URL { root.appendingPathComponent("\(id)/manifest.json") }

    private func wait(_ what: String, timeout: Double = 3, _ condition: () -> Bool) async {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() && Date() < deadline { try? await Task.sleep(nanoseconds: 5_000_000) }
        XCTAssertTrue(condition(), "timed out waiting: \(what)")
    }

    // MARK: When a piece leaves the phone

    func testAPieceLeavesThePhoneOnlyWhenTheServerNamesItsVeryAudio() async {
        uploader.resumePending(account: 7)
        server = { piece in
            var other = Self.stored(piece)
            other["sha256"] = String(repeating: "0", count: 64)
            return (200, other)
        }
        record("a", 0..<1, from: 0)
        let first = await uploader.settle(sessionId: "a")
        XCTAssertEqual(first.failed, [0])
        XCTAssertEqual(files("a"), ["chunk_0.body", "manifest.json"])

        // Not the server's answer: a network's own page, for one.
        let works = uploader.transport
        for page in ["<html>Sign in to this network</html>", "", "[]"] {
            uploader.transport = { request, _ in
                (Data(page.utf8), HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!)
            }
            let kept = await uploader.settle(sessionId: "a")
            XCTAssertEqual(kept.failed, [0], page)
            XCTAssertEqual(files("a"), ["chunk_0.body", "manifest.json"], page)
        }
        uploader.transport = works

        // Its answer got lost before: the server says it has it.
        server = { (200, Self.stored($0)) }
        let second = await uploader.settle(sessionId: "a")
        XCTAssertEqual(second.failed, [])
        XCTAssertEqual(second.totalForFinalize, 1)
        XCTAssertEqual(files("a"), ["manifest.json"])

        // What an app promises that names the digest.
        for piece in sent {
            XCTAssertEqual(piece.fields["sha256"], piece.digest)
            XCTAssertEqual(piece.fields["recorded_by"], "7")
            XCTAssertEqual(piece.fields["device_key"], RecordingDevice.key)
        }
    }

    /// Whatever a server answers but "I have it": the piece stays, and goes at the next launch.
    func testEveryOtherAnswerKeepsThePiece() async {
        let answers: [(Int, [String: Any])] = [
            (400, ["code": "digest_mismatch"]), (400, ["code": "chunk_not_announced"]), (400, ["code": "init_parse_failed"]),
            (401, [:]), (402, ["error": "monthly_spend_limit_reached", "message": "No more this month."]), (403, [:]),
            (404, ["code": "session_unknown"]), (404, ["code": "session_not_found"]), (404, [:]),
            (409, ["code": "session_taken_over"]), (409, ["code": "session_busy"]), (413, ["code": "chunk_too_large"]), (413, [:]),
            (422, [:]), (429, ["code": "too_many_recordings"]), (500, [:]), (503, ["code": "usage_catching_up"]),
        ]
        // Each recording has its answer, also when it is tried again as the next one starts.
        server = { piece in answers[Int(piece.recording.dropFirst())!] }
        for (n, answer) in answers.enumerated() {
            record("a\(n)", 0..<1, from: 0)
            let outcome = await uploader.settle(sessionId: "a\(n)")
            XCTAssertEqual(outcome.stored, 0, "\(answer)")
            XCTAssertEqual(files("a\(n)"), ["chunk_0.body", "manifest.json"], "\(answer)")
        }
        // The server takes no more of the one whose piece is too large, and has all it takes.
        await uploader.released("a11")
        XCTAssertEqual(released, ["a11"])

        server = { (202, Self.stored($0)) }
        (sent, released) = ([], [])
        await launch().resumePending().value
        XCTAssertEqual(Set(sent.map(\.recording)).count, answers.count)
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: root.path), [])
        XCTAssertEqual(released.count, answers.count, "all of each is there: offered at once")
    }

    /// 401: the sign-in has ended. Said to the app once, not tried again until it is back.
    func testARefusedSignInIsToldAndThePieceWaits() async {
        uploader.resumePending(account: 7)
        var told = 0
        uploader.onUnauthorized = { told += 1 }
        server = { _ in (401, [:]) }
        record("a", 0..<3, from: 0)
        await wait("told") { told == 1 }
        try? await Task.sleep(nanoseconds: 30_000_000)
        XCTAssertEqual(sent.map(\.number), [0])

        uploader.hold()
        server = { (202, Self.stored($0)) }
        await uploader.resumePending(account: 7).value
        XCTAssertEqual(sent.map(\.number), [0, 0, 1, 2])
        XCTAssertEqual(files("a"), [])
    }

    // MARK: What the server says about the recording

    /// Case 2: another device went on. This phone's pieces are part of the recording all the same.
    func testWhatWasSaidBeforeAnotherDeviceWentOnIsStillSent() async {
        recorded = "a"
        server = { (202, Self.stored($0, state: "continued_elsewhere", message: RecordingDevice.takenOverMessage)) }
        record("a", 0..<2, from: 0)
        await wait("told") { !over.isEmpty }
        // The recorder stops and hands over its last piece.
        record("a", 2..<3)
        let outcome = await uploader.settle(sessionId: "a")
        XCTAssertEqual(sent.map(\.number), [0, 1, 2])
        XCTAssertEqual(over, [RecordingDevice.takenOverMessage], "once")
        XCTAssertEqual(outcome.over, RecordingDevice.takenOverMessage)
        XCTAssertEqual(messages, [])

        recorded = nil
        uploader.letGo(sessionId: "a")
        await wait("forgotten") { files("a").isEmpty }
        XCTAssertEqual(released, [], "it is the other device's")
    }

    /// Cases 5, 6, 8 and 10: it ended, and what comes later gets a recording of its own, which is
    /// offered at once.
    func testAPieceThatCameAfterTheEndLiesInARecordingOfItsOwn() async {
        recorded = "a"
        server = { (202, $0.number == 0 ? Self.stored($0) : Self.stored($0, in: "own", state: "ended", message: Self.moved)) }
        record("a", 0..<3, from: 0)
        let outcome = await uploader.settle(sessionId: "a")
        XCTAssertEqual(outcome.over, Self.moved)
        XCTAssertEqual(outcome.failed, [])
        XCTAssertEqual(over, [Self.moved])
        recorded = nil
        uploader.letGo(sessionId: "a")
        await wait("forgotten") { files("a").isEmpty }
        XCTAssertEqual(released, ["own"])
    }

    /// Case 3: a number that holds other audio. The recording goes on.
    func testAPieceWhoseNumberHoldsOtherAudioIsSaidAndTheRecordingGoesOn() async {
        recorded = "a"
        let words = "Part of this recording is kept as a draft of its own: open Voice to continue or discard it."
        server = { (202, $0.number == 1 ? Self.stored($0, in: "own", message: words) : Self.stored($0)) }
        record("a", 0..<3, from: 0)
        let outcome = await uploader.settle(sessionId: "a")
        XCTAssertEqual(messages, [words])
        XCTAssertNil(outcome.over)
        XCTAssertEqual(outcome.totalForFinalize, 3)
        await wait("offered") { released == ["own"] }
    }

    /// Case 11: the longest recording. The recorder stops, what came after is kept, and the
    /// recording is finalized with what it holds.
    func testAFullRecordingStopsAndIsFinalizedWithWhatItHolds() async {
        recorded = "a"
        let after = "This recording has reached the longest Loore takes. What came after that is kept as a draft of its own: open Voice to continue or discard it."
        server = { piece in
            switch piece.number {
            case 0: return (202, Self.stored(piece))
            case 1: return (202, Self.stored(piece, state: "full", message: ChunkUploader.longestRecordingMessage))
            default: return (202, Self.stored(piece, in: "own", state: "full", message: after))
            }
        }
        record("a", 0..<2, from: 0)
        await wait("full") { !limits.isEmpty }
        record("a", 2..<4)
        let outcome = await uploader.settle(sessionId: "a")
        XCTAssertEqual(limits, [ChunkUploader.longestRecordingMessage], "the recorder says it, once")
        XCTAssertEqual(messages, [after])
        XCTAssertNil(outcome.over, "it is still this phone's to finish")
        XCTAssertEqual(outcome.failed, [])
        XCTAssertEqual(outcome.totalForFinalize, 2)
        await wait("offered") { released == ["own"] }
    }

    /// The numbers of a recording this phone took over begin at the claim's.
    func testTheTotalOfAContinuedRecordingCountsItsOwnStretch() async {
        record("a", 20_000..<20_003, from: 20_000)
        let three = await uploader.settle(sessionId: "a")
        XCTAssertEqual(three.totalForFinalize, 20_003)
        XCTAssertTrue(three.continued)
        // Nothing said, or all of it went elsewhere: the stretch's first number.
        record("b", 0..<0, from: 10_000)
        let nothing = await uploader.settle(sessionId: "b")
        XCTAssertEqual(nothing.totalForFinalize, 10_000)
        XCTAssertTrue(nothing.continued)
        XCTAssertEqual(nothing.produced, 0)
    }

    /// A piece of an earlier stretch that the server doesn't take for now: Stop doesn't wait for it, and
    /// it stays here. An older server counts on, and there the text would lack it.
    func testAPieceOfAnEarlierStretchDoesNotHoldUpStop() async {
        let cases: [(first: Int, failed: [Int])] = [(10_000, []), (1, [0])]
        for (first, failed) in cases {
            let id = "from-\(first)"
            server = { $0.number == 0 ? (422, ["error": "no"]) : (202, Self.stored($0)) }
            record(id, 0..<1, from: 0)
            _ = await uploader.settle(sessionId: id)
            record(id, first..<(first + 2), from: first)
            let outcome = await uploader.settle(sessionId: id)
            XCTAssertEqual(outcome.failed, failed)
            XCTAssertEqual(outcome.totalForFinalize, first + 2)
            XCTAssertEqual(files(id), ["chunk_0.body", "manifest.json"])
        }
        // Finalized: the piece goes at the next launch, and takes its place late.
        uploader.finish(sessionId: "from-10000")
        XCTAssertEqual(files("from-10000"), ["chunk_0.body", "manifest.json"])
        server = { (202, Self.stored($0)) }
        await launch().resumePending().value
        XCTAssertEqual(files("from-10000"), [])
        XCTAssertEqual(sent.last { $0.recording == "from-10000" }?.number, 0)
    }

    /// Each sentence once per recording, also when the app was closed in between.
    func testASentenceIsSaidOnceAlsoAfterARelaunch() async {
        server = { $0.number == 0 ? (202, Self.stored($0, in: "own", state: "ended", message: Self.moved)) : nil }
        record("a", 0..<2, from: 0)
        _ = await uploader.settle(sessionId: "a")
        XCTAssertEqual(messages, [Self.moved])
        XCTAssertEqual(released, [], "not all of it is there")

        server = { (202, Self.stored($0, in: "own", state: "ended", message: Self.moved)) }
        await launch().resumePending().value
        XCTAssertEqual(messages, [Self.moved])
        XCTAssertEqual(released, ["own"])
        XCTAssertEqual(files("a"), [])
    }

    /// The dictation's stream says it, without a sentence.
    func testTheStreamsWordDependsOnWhetherTheServerKeepsEveryPiece() async {
        recorded = "a"
        record("a", 0..<1, from: 0)
        _ = await uploader.settle(sessionId: "a")
        uploader.takenOver("a")
        uploader.takenOver("a")
        XCTAssertEqual(over, [RecordingDevice.takenOverMessage])

        // A server that never named a digest takes nothing of it any more.
        uploader = launch()
        recorded = "b"
        server = { _ in (202, ["status": "stored"]) }
        record("b", 0..<1, from: 0)
        _ = await uploader.settle(sessionId: "b")
        uploader.takenOver("b")
        XCTAssertEqual(over.last, ChunkUploader.continuedKeptMessage)
    }

    // MARK: Sent later

    /// The connection is back, or the app: what waits goes, and the recording is offered.
    func testWhatWaitsGoesWhenTheConnectionIsBack() async {
        server = { _ in nil }
        record("a", 0..<3, from: 0)
        let stopped = await uploader.settle(sessionId: "a")
        XCTAssertEqual(stopped.failed, [0, 1, 2])
        uploader.letGo(sessionId: "a")
        XCTAssertEqual(released, [])
        sent = []
        server = { (202, Self.stored($0)) }
        uploader.sendWaiting()
        await wait("released") { released == ["a"] }
        XCTAssertEqual(sent.map(\.number), [0, 1, 2])
        await wait("forgotten") { files("a").isEmpty }
    }

    func testANewRecordingTakesWhatWaitsAlong() async {
        server = { _ in nil }
        record("a", 0..<1, from: 0)
        _ = await uploader.settle(sessionId: "a")
        server = { (202, Self.stored($0)) }
        recorded = "b"
        record("b", 0..<1, from: 0)
        await wait("sent") { released == ["a"] }
        XCTAssertEqual(Set(sent.suffix(2).map(\.recording)), ["a", "b"])
    }

    /// Whoever asks for the recording's text here gets all of it: what this phone still has goes first.
    func testTheRestIsSentBeforeAFormAsksForTheText() async {
        server = { _ in nil }
        record("a", 0..<2, from: 0)
        _ = await uploader.settle(sessionId: "a")
        let offline = await uploader.sendRest(of: "a")
        XCTAssertFalse(offline)
        server = { (202, Self.stored($0)) }
        let online = await uploader.sendRest(of: "a")
        XCTAssertTrue(online)
        XCTAssertEqual(released, ["a"])
        // Nothing of it was here, or a recorder has it.
        let unknown = await uploader.sendRest(of: "other")
        XCTAssertTrue(unknown)
        recorded = "b"
        record("b", 0..<1, from: 0)
        let running = await uploader.sendRest(of: "b")
        XCTAssertFalse(running)
    }

    /// While a recorder has it, also when all of it is sent: a form would take it before its Stop is through.
    func testARecordingThatIsInHandIsNotReleased() async {
        recorded = "a"
        record("a", 0..<1, from: 0)
        _ = await uploader.settle(sessionId: "a")
        uploader.sendWaiting()
        try? await Task.sleep(nanoseconds: 30_000_000)
        XCTAssertEqual(released, [], "its Stop is under way")
        recorded = nil
        uploader.letGo(sessionId: "a")
        await wait("released") { released == ["a"] }
    }

    // MARK: Full storage

    /// The piece is kept in memory and sent from there. The recorder stops, and says so.
    func testAPieceTheStorageHasNoRoomForIsSentFromMemory() async {
        recorded = "a"
        server = { _ in nil }
        uploader.writeFile = { _, _ in throw CocoaError(.fileWriteOutOfSpace) }
        record("a", 0..<2, from: 0)
        XCTAssertEqual(limits, [ChunkUploader.storageFullMessage], "at once, and once")
        XCTAssertEqual(files("a"), [])
        XCTAssertTrue(uploader.holdsUnsentAudio(account: nil))
        let stopped = await uploader.settle(sessionId: "a")
        XCTAssertEqual(stopped.failed, [0, 1], "not finalized without them")

        server = { (202, Self.stored($0)) }
        sent = []
        let outcome = await uploader.settle(sessionId: "a")
        XCTAssertEqual(sent.map(\.number), [0, 1])
        XCTAssertEqual(outcome.failed, [])
        XCTAssertEqual(outcome.totalForFinalize, 2)
        XCTAssertFalse(uploader.holdsUnsentAudio(account: nil))
    }

    /// Room again before it could be sent: written, so that it outlives the app.
    func testAPieceInMemoryIsWrittenAsSoonAsThereIsRoom() async {
        server = { _ in nil }
        let write = uploader.writeFile
        uploader.writeFile = { _, _ in throw CocoaError(.fileWriteOutOfSpace) }
        record("a", 0..<1, from: 0)
        XCTAssertEqual(messages, [ChunkUploader.storageFullMessage], "nobody records it any more: the app says it")
        uploader.writeFile = write
        _ = await uploader.settle(sessionId: "a")
        XCTAssertEqual(files("a"), ["chunk_0.body", "manifest.json"])
        server = { (202, Self.stored($0)) }
        sent = []
        await launch().resumePending().value
        XCTAssertEqual(sent.map(\.number), [0])
    }

    /// The storage's last room went to the piece; the manifest after it could not be written.
    func testAPieceItsManifestDoesNotListIsSentToo() async throws {
        server = { _ in nil }
        record("a", 0..<1, from: 0)
        _ = await uploader.settle(sessionId: "a")
        let before = try Data(contentsOf: manifest("a"))
        record("a", 1..<2)
        _ = await uploader.settle(sessionId: "a")
        try before.write(to: manifest("a"))
        server = { (202, Self.stored($0)) }
        sent = []
        await launch().resumePending().value
        XCTAssertEqual(sent.map(\.number), [0, 1])
        XCTAssertEqual(files("a"), [])
    }

    // MARK: Without a manifest that can be read

    /// Pieces of `id` recorded without a connection by the account signed in, and then their manifest lost
    /// (the storage was full when it was written) or cut off.
    private func leave(_ id: String, _ numbers: Range<Int>, manifest left: String?) async throws {
        server = { _ in nil }
        record(id, numbers, from: numbers.lowerBound)
        _ = await uploader.settle(sessionId: id)
        if let left {
            try Data(left.utf8).write(to: manifest(id))
        } else {
            try FileManager.default.removeItem(at: manifest(id))
        }
        server = { (202, Self.stored($0)) }
        sent = []
        released = []
    }

    func testAudioWithoutItsManifestIsSentAtTheNextLaunch() async throws {
        uploader.resumePending(account: 7)
        for (id, damage) in [("a", nil), ("b", "{\"sessionId\":")] as [(String, String?)] {
            try await leave(id, 3..<5, manifest: damage)
            await launch().resumePending(account: 7).value
            XCTAssertEqual(sent.map(\.number), [3, 4])
            XCTAssertEqual(sent.map(\.recording), [id, id])
            XCTAssertEqual(sent.map { $0.fields["recorded_by"] }, ["7", "7"])
            XCTAssertEqual(released, [id])
            XCTAssertEqual(files(id), [])
        }
    }

    /// Two people use the phone: the pieces say whose recording it is.
    func testAudioWithoutItsManifestBelongsToTheAccountItsPiecesName() async throws {
        uploader.resumePending(account: 7)
        for (id, damage) in [("a", nil), ("b", "{")] as [(String, String?)] {
            try await leave(id, 0..<2, manifest: damage)
            let kept = files(id)
            let phone = launch()

            await phone.resumePending(account: 8).value
            XCTAssertEqual(sent.count, 0, "never with another account's sign-in")
            XCTAssertFalse(phone.holdsUnsentAudio(account: 8), "that account's Logout says nothing of it")
            XCTAssertTrue(phone.holdsUnsentAudio(account: 7))
            phone.reset(account: 8)
            XCTAssertEqual(files(id), kept, "and leaves it")

            await phone.resumePending(account: 7).value
            XCTAssertEqual(sent.map(\.number), [0, 1])
            XCTAssertEqual(sent.map { $0.fields["recorded_by"] }, ["7", "7"])
            XCTAssertEqual(files(id), [])

            try await leave(id, 2..<3, manifest: damage)
            launch().reset(account: 7)
            XCTAssertEqual(files(id), [], "its own Logout deletes it")
        }
    }

    /// Pieces that name nobody, or two accounts: whose they are isn't known. Only going on with the
    /// recording shows it, which the server lets none but its own account do.
    func testAudioThatDoesNotSayWhoseItIsStaysAsItIs() async throws {
        try await leave("a", 0..<2, manifest: "{")
        uploader.resumePending(account: 7)
        try await leave("b", 0..<1, manifest: nil)
        uploader.resumePending(account: 8)
        try await leave("c", 1..<2, manifest: nil)
        try FileManager.default.moveItem(at: root.appendingPathComponent("c/chunk_1.body"),
                                         to: root.appendingPathComponent("b/chunk_1.body"))
        for (id, kept) in [("a", ["chunk_0.body", "chunk_1.body", "manifest.json"]), ("b", ["chunk_0.body", "chunk_1.body"])] {
            let phone = launch()
            sent = []
            for account in [7, 8] {
                await phone.resumePending(account: account).value
                XCTAssertFalse(phone.holdsUnsentAudio(account: account))
                phone.reset(account: account)
            }
            XCTAssertEqual(sent.count, 0)
            XCTAssertEqual(files(id), kept)

            await phone.resumePending(account: 7).value
            let next = phone.open(sessionId: id, uploadURL: URL(string: "http://test/\(id)/audio-chunk")!, firstIndex: 1)
            XCTAssertEqual(next, 2, "numbered past them")
            await wait("sent") { sent.count == 2 }
            XCTAssertEqual(sent.map(\.number), [0, 1])
        }
    }

    func testADeletedAccountsAudioWithoutItsManifestLeavesThePhoneAtItsEnd() async throws {
        uploader.resumePending(account: 7)
        try await leave("a", 0..<1, manifest: nil)
        let phone = launch(), end = Date(timeIntervalSince1970: 1_900_000_000)
        phone.now = { end.addingTimeInterval(-1) }
        phone.accountDeleted(DeletedAccount(account: 8, deleteOn: nil, restorable: false))
        phone.accountDeleted(DeletedAccount(account: 7, deleteOn: end, restorable: true))
        XCTAssertTrue(files("a").contains("chunk_0.body"), "it can still be restored")
        phone.now = { end }
        phone.removeEnded()
        XCTAssertEqual(files("a"), [])
    }

    // MARK: Queued by an earlier build

    /// Its pieces name neither their digest nor who recorded them: the digest is added before they
    /// are sent; whose recording it is, is not known.
    func testAPieceAnEarlierBuildQueuedNamesItsAudioToo() async throws {
        let audio = Data((0..<4_000).map { UInt8($0 % 256) })
        var form = MultipartFormData()
        form.addFile("chunk", filename: "chunk_0.mp4", mimeType: "audio/mp4", data: audio)
        form.addField("chunk_index", "0")
        form.addField("mime_type", "audio/mp4")
        form.addField("device_key", RecordingDevice.key)
        let folder = root.appendingPathComponent("a")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        try form.finalized().write(to: folder.appendingPathComponent("chunk_0.body"))
        let chunk = #"{"index":0,"status":"failed","contentType":"\#(form.contentType)","attempts":5,"bytes":4000}"#
        try Data(#"{"sessionId":"a","uploadURL":"http://test/a/audio-chunk","closed":true,"firstIndex":0,"chunks":{"0":\#(chunk)}}"#.utf8)
            .write(to: manifest("a"))

        await launch().resumePending(account: 7).value
        XCTAssertEqual(sent.count, 1)
        XCTAssertEqual(sent.first?.digest, ChunkUploader.digest(of: audio), "the audio is unchanged")
        XCTAssertEqual(sent.first?.fields, ["chunk_index": "0", "mime_type": "audio/mp4", "device_key": RecordingDevice.key,
                                            "sha256": ChunkUploader.digest(of: audio)])
        XCTAssertEqual(files("a"), [])
        XCTAssertEqual(ChunkUploader.digest(of: Data("abc".utf8)),
                       "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
    }
}

/// The signs of life a paused recording gives, and one whose audio isn't sent yet (A.247).
@MainActor
final class SignsOfLifeTests: XCTestCase {
    private var signs: SignsOfLife!
    private var clock = Date(timeIntervalSince1970: 1_800_000_000)
    private var asked: [String] = []
    private var heard: [RecordingAnswer] = []
    private var audioWaits = false
    private var answer: RecordingAnswer? = RecordingAnswer(state: .open, againIn: 60)

    override func setUp() async throws {
        signs = SignsOfLife()
        signs.now = { [unowned self] in self.clock }
        signs.audioWaits = { [unowned self] _ in self.audioWaits }
        signs.heard = { [unowned self] _, answer in self.heard.append(answer) }
        signs.ask = { [unowned self] id, sign in
            self.asked.append("\(id) \(sign)")
            return self.answer
        }
    }

    override func tearDown() async throws { signs.endAll() }

    /// Time goes by (the app looks at the clock again when it comes back, or the connection does).
    private func after(_ seconds: TimeInterval) async {
        clock += seconds
        signs.wake()
        try? await Task.sleep(nanoseconds: 20_000_000)
    }

    func testAPausedRecordingGivesOneAtOnceAndThenWhenTheServerWantsIt() async {
        signs.hold("a")
        await after(0)
        XCTAssertEqual(asked, [], "it records")
        signs.paused("a")
        await after(0)
        XCTAssertEqual(asked, ["a alive"])
        await after(59)
        XCTAssertEqual(asked.count, 1)
        await after(1)
        XCTAssertEqual(asked, ["a alive", "a alive"])
        // Without a connection the recording goes on, and so do its signs.
        answer = nil
        await after(60)
        await after(60)
        XCTAssertEqual(asked.count, 4)
        XCTAssertEqual(heard.count, 2)
    }

    func testResumeGivesOneAndEndsThem() async {
        signs.hold("a")
        signs.paused("a")
        await after(1)
        signs.resumed("a")
        await after(0)
        XCTAssertEqual(asked, ["a alive", "a resumed"])
        await after(600)
        XCTAssertEqual(asked.count, 2)
        signs.resumed("a")
        await after(0)
        XCTAssertEqual(asked.count, 2, "it was not paused")
    }

    func testAudioThatWaitsGivesThemAfterAMinuteWithoutAConfirmedPiece() async {
        signs.hold("a")
        audioWaits = true
        await after(59)
        XCTAssertEqual(asked, [])
        signs.confirmed("a")
        await after(59)
        XCTAssertEqual(asked, [])
        await after(1)
        XCTAssertEqual(asked, ["a alive"])
        await after(60)
        XCTAssertEqual(asked.count, 2)
        // All of it is sent.
        audioWaits = false
        await after(600)
        XCTAssertEqual(asked.count, 2)
    }

    /// `again_in: null`: none until the next piece or Resume. So does a server that doesn't know them.
    func testNoneIsGivenOnceTheServerWantsNoMore() async {
        for silent in [RecordingAnswer(state: .ended, message: "It ended."), RecordingAnswer()] {
            asked = []
            answer = silent
            signs.hold("a")
            signs.paused("a")
            await after(0)
            await after(600)
            XCTAssertEqual(asked, ["a alive"])
            answer = RecordingAnswer(state: .open, againIn: 60)
            signs.confirmed("a")
            await after(60)
            XCTAssertEqual(asked, ["a alive", "a alive"])
            signs.end("a")
        }
        XCTAssertEqual(heard.first?.state, .ended)
    }

    /// iOS is about to suspend the app: one for each recording that is paused or not all sent, and
    /// none for one that goes on recording.
    func testFallingAsleep() async {
        for id in ["records", "paused", "left", "sent"] { signs.hold(id) }
        signs.paused("paused")
        await after(0)
        asked = []
        signs.fallAsleep(left: ["left"])
        await after(0)
        XCTAssertEqual(asked.sorted(), ["left asleep", "paused asleep"])
        // Paused by a call while the app is in the background.
        asked = []
        signs.paused("records", asleep: true)
        await after(0)
        XCTAssertEqual(asked, ["records asleep"])
    }

    func testAFinishedRecordingGivesNone() async {
        signs.hold("a")
        signs.paused("a")
        await after(0)
        signs.end("a")
        audioWaits = true
        await after(600)
        signs.paused("a")
        await after(0)
        XCTAssertEqual(asked, ["a alive"])
    }
}

/// How a recording that was left unfinished is offered, and what the server says about it.
@MainActor
final class RecordingOfferTests: XCTestCase {
    private func draft(_ more: String = "") throws -> InterruptedDraft {
        try decode(InterruptedDraft.self, #"{"id":3,"session_id":"s","label":"Voice","chunk_count":4\#(more)}"#)
    }

    func testAnOrdinaryOne() throws {
        let offer = RecordingOffer(try draft())
        XCTAssertEqual(offer.title, "Unfinished Voice recording")
        XCTAssertNil(offer.note)
        XCTAssertEqual([offer.goOn, offer.dismiss], ["Continue recording", "Discard"])
    }

    func testOneOfItsOwnSaysWhereItComesFrom() throws {
        let note = "This part of a recording reached Loore after it had ended."
        let offer = RecordingOffer(try draft(#","recovered":true,"note":"\#(note)""#))
        XCTAssertEqual(offer.note, note)
        XCTAssertEqual(offer.dismiss, "Discard")
    }

    /// The web's words, which every app uses.
    func testOneAnotherDeviceHolds() throws {
        let held = try draft(#","live_elsewhere":true,"streaming_mime_type":"audio/mp4""#)
        let offer = RecordingOffer(held)
        XCTAssertEqual(offer.title + " " + (offer.note ?? ""),
                       "You have a recording open in another tab or on another device. Continue it here, and it stops there.")
        XCTAssertEqual([offer.goOn, offer.dismiss], ["Continue here", "Leave it there"])
        XCTAssertTrue(held.canContinueHere)
        XCTAssertFalse(try draft(#","live_elsewhere":true,"streaming_mime_type":"audio/webm;codecs=opus""#).canContinueHere)
    }

    func testAnAnswerIsReadByItsStateAndItsCodeNotItsWords() {
        let answer = RecordingAnswer(body: Data(#"{"recording":"continued_elsewhere","message":"Stopped here.","again_in":null,"valid_for":0,"sha256":"ab","session_id":"x"}"#.utf8))
        XCTAssertEqual(answer, RecordingAnswer(state: .continuedElsewhere, message: "Stopped here.", sha256: "ab", sessionId: "x"))
        XCTAssertEqual(RecordingAnswer(body: Data(#"{"recording":"open","again_in":60}"#.utf8)).againIn, 60)
        // A state this app doesn't know yet, an older server's words for itself, no JSON at all.
        XCTAssertNil(RecordingAnswer(body: Data(#"{"recording":"asleep"}"#.utf8)).state)
        XCTAssertNil(RecordingAnswer(body: Data(#"{"message":"stored"}"#.utf8)).message)
        XCTAssertEqual(RecordingAnswer(body: Data("<html>".utf8)), RecordingAnswer())
    }
}

/// What the app asks and tells for the recordings' queue.
@MainActor
final class RecordingsQueueInTheAppTests: StubbedAppTestCase {
    private var uploader: ChunkUploader!
    private var root: URL!

    override func setUp() async throws {
        try await super.setUp()
        root = FileManager.default.temporaryDirectory.appendingPathComponent("queue-\(UUID().uuidString)")
        uploader = ChunkUploader(root: root, useBackgroundSession: false)
        app.audio.connect(uploader)
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: root)
        try await super.tearDown()
    }

    private func answer(_ status: Int, _ body: String = "{}") {
        StubURLProtocol.install { _ in .json(status, body) }
    }

    func testAReleaseIsDoneUnlessNoServerHeardIt() async {
        for (status, done) in [(200, true), (404, true), (409, true), (401, false), (503, false)] {
            answer(status)
            let answered = await uploader.release("s1")
            XCTAssertEqual(answered, done, "\(status)")
        }
        XCTAssertEqual(body(of: "POST /api/drafts/streaming/s1/release")?["device_key"] as? String, RecordingDevice.key)
    }

    func testASignOfLifeNamesThisPhoneAndWhatItIsFor() async {
        answer(200, #"{"recording":"open","valid_for":180,"again_in":60}"#)
        let call = "POST /api/drafts/streaming/s1/alive"
        let open = await uploader.signs.ask("s1", .alive)
        XCTAssertEqual(open, RecordingAnswer(state: .open, againIn: 60))
        XCTAssertEqual(body(of: call) as? [String: String], ["device_key": RecordingDevice.key])
        _ = await uploader.signs.ask("s1", .resumed)
        XCTAssertEqual(body(of: call)?["resumed"] as? Bool, true)
        _ = await uploader.signs.ask("s1", .asleep)
        XCTAssertEqual(body(of: call)?["asleep"] as? Bool, true)

        // A server that doesn't know them wants none; without an answer they go on.
        answer(404, #"{"error":"Not found"}"#)
        let older = await uploader.signs.ask("s1", .alive)
        XCTAssertEqual(older, RecordingAnswer())
        for (status, page) in [(503, "{}"), (200, "<html>Sign in to this network</html>")] {
            answer(status, page)
            let none = await uploader.signs.ask("s1", .alive)
            XCTAssertNil(none, page)
        }
    }

    /// It says where to find what was said, so it stays until dismissed.
    func testAMessageStaysUntilItIsDismissed() {
        uploader.onMessage?("s1", "Part of it is kept.")
        XCTAssertEqual(app.toasts.toasts.map(\.message), ["Part of it is kept."])
        XCTAssertNotNil(app.toasts.toasts.first?.id)
    }

    /// Any request finds out whether the sign-in has ended.
    func testAnUnauthorizedPieceAsksTheServerWhoIsSignedIn() async {
        answer(200)
        uploader.onUnauthorized?()
        for _ in 0..<100 where !calls.contains("GET \(APIPath.dashboard)") {
            try? await Task.sleep(nanoseconds: 10_000_000)
        }
        XCTAssertTrue(calls.contains("GET \(APIPath.dashboard)"))
    }
}
