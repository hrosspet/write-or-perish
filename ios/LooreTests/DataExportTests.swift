import XCTest
@testable import Loore

/// The export and an entry's audio are private files in `tmp/` for the share
/// sheet. One that arrives after its person signed out stays nowhere: the
/// sign-out swept `tmp/` before it was there (`AppState.fileOfThisSignIn`).
@MainActor
final class DataExportTests: StubbedAppTestCase {
    private static let writing = "A walk by the river."

    override func setUp() async throws {
        try await super.setUp()
        PrivateFiles.sweepTemporary()
    }

    override func tearDown() async throws {
        PrivateFiles.sweepTemporary()
        try await super.tearDown()
    }

    /// The app's private files in `tmp/` now, those in a download's own folder included.
    private func files() throws -> [String] {
        let tmp = FileManager.default.temporaryDirectory
        return try FileManager.default.contentsOfDirectory(atPath: tmp.path).filter {
            $0.hasPrefix("loore-export-") || $0.hasPrefix("CFNetworkDownload_") || UUID(uuidString: $0) != nil
        }
    }

    /// The server's answers: `path` after some seconds (`signOut` takes less: it waits for WebKit's stores), everything
    /// else at once. No request counted yet.
    private func answer(_ path: String, after seconds: TimeInterval = 0, failWith: URLError? = nil) {
        StubURLProtocol.install { request in
            switch request.url?.path {
            case path:
                return StubResponse(headers: ["Content-Type": "text/plain"], chunks: [Data(Self.writing.utf8)],
                                    chunkDelay: seconds, failWith: failWith)
            case "/api/nodes/7/audio":
                return .json(200, #"{"original_url":null,"tts_url":"/media/speech.mp3","has_audio_chunks":false}"#)
            default:
                return .json(200, "{}")
            }
        }
    }

    /// Starts `download`, signs out once `path` is asked for, and waits for the download's end.
    private func signOut(during path: String, _ download: @escaping @MainActor () async throws -> URL?) async throws -> URL? {
        let running = Task { try await download() }
        for _ in 0..<200 where !calls.contains("GET \(path)") { try await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertTrue(calls.contains("GET \(path)"))
        await app.signOut()
        XCTAssertEqual(app.phase, .signedOut)
        return try await running.value
    }

    func testTheExportIsAFileToShare() async throws {
        answer(APIPath.exportThreads)
        let file = try await DataExport.download(app)
        let export = try XCTUnwrap(file)
        XCTAssertTrue(export.lastPathComponent.hasPrefix("loore-export-"))
        XCTAssertEqual(try String(contentsOf: export, encoding: .utf8), Self.writing)
        XCTAssertEqual(try files(), [export.lastPathComponent])
    }

    func testAnExportThatArrivesAfterTheSignOutIsNotKept() async throws {
        answer(APIPath.exportThreads, after: 2)
        let file = try await signOut(during: APIPath.exportThreads) { try await DataExport.download(self.app) }
        XCTAssertNil(file)
        XCTAssertEqual(try files(), [])
    }

    func testAFailedExportIsReportedOnlyToThePersonWhoAsked() async throws {
        answer(APIPath.exportThreads, failWith: URLError(.networkConnectionLost))
        do {
            _ = try await DataExport.download(app)
            XCTFail("the person is still there")
        } catch {}
        answer(APIPath.exportThreads, after: 2, failWith: URLError(.networkConnectionLost))
        let file = try await signOut(during: APIPath.exportThreads) { try await DataExport.download(self.app) }
        XCTAssertNil(file)
    }

    func testAnEntrysAudioThatArrivesAfterTheSignOutIsNotKept() async throws {
        answer("/media/speech.mp3", after: 2)
        let file = try await signOut(during: "/media/speech.mp3") {
            try await self.app.fileOfThisSignIn { try await AudioDownloader.download(nodeId: 7, api: self.app.api) }
        }
        XCTAssertNil(file)
        XCTAssertEqual(try files(), [])
    }
}
