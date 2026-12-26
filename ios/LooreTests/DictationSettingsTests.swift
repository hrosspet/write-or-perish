import AVFoundation
import XCTest
@testable import Loore

/// None chosen in the form while a dictation runs (A.245): the real controller, recorder and
/// upload queue behind the form's record button, a silent file as the microphone, a stand-in server.
@MainActor
final class DictationSettingsTests: XCTestCase {
    private var root: URL!
    private var app: AppState!
    private var model: NodeFormModel!
    private var dictation: DictationController!
    /// What the server answers to a choice, and to Stop.
    private var settingsStatus = 200
    private var finalizeStatus = 200
    private var finalizeAnswer = "{}"

    override func setUp() async throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent("dictation-settings-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        let format = AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 1)!
        let silence = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 48_000 * 10)!
        silence.frameLength = silence.frameCapacity
        let file = root.appendingPathComponent("silence.caf")
        try AVAudioFile(forWriting: file, settings: format.settings).write(from: silence)
        var launch = LaunchOptions()
        launch.debugAudioFile = file.path
        let defaults = UserDefaults(suiteName: "loore-tests-\(UUID().uuidString)")!
        app = AppState(launch: launch, secureStore: InMemorySecureStore(), defaults: defaults)
        app.useForTesting(api: makeStubbedClient(environment: .local),
                          user: try decode(CurrentUser.self, StubbedAppTestCase.userJSON))
        let uploader = ChunkUploader(root: root.appendingPathComponent("uploads"), useBackgroundSession: false)
        uploader.delay = { _ in 0.001 }
        uploader.cookieHeader = { _ in [:] }
        uploader.transport = { request, _ in
            (Data("{}".utf8), HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
        }
        StubURLProtocol.install { [unowned self] request in
            switch request.url?.path(percentEncoded: true) ?? "" {
            case APIPath.streamingInit: return .json(200, #"{"session_id":"d1","draft_id":5}"#)
            case APIPath.streamingSettings("d1"): return .json(self.settingsStatus, "{}")
            case APIPath.streamingFinalize("d1"): return .json(self.finalizeStatus, self.finalizeAnswer)
            case APIPath.streamingStatus("d1"):
                return .json(200, #"{"session_id":"d1","streaming_status":"completed","content":"What was said.","chunks":[]}"#)
            case APIPath.drafts where request.httpMethod == "GET": return .json(404, "{}")
            case let path where path.contains("/sse/"): return .eventStream(": waiting\n\n", delay: 30)
            default: return .json(200, #"{"id":5,"content":""}"#)
            }
        }
        model = NodeFormModel(config: WriteNewEntrySheet.config(craftMode: true), app: app, defaults: defaults,
                              saveDelay: 60)
        await model.start()
        model.chooseAIUsage(.chat)
        dictation = StreamingMicButton.controller(app: app, model: model, uploader: uploader)
    }

    override func tearDown() async throws {
        dictation.cancel()
        StubbedAppTestCase.end(app)
        (dictation, model, app) = (nil, nil, nil)
        StubURLProtocol.reset()
        try? FileManager.default.removeItem(at: root)
    }

    private var calls: [String] {
        StubURLProtocol.requests.map { "\($0.httpMethod ?? "") \($0.url?.path(percentEncoded: true) ?? "")" }
    }

    private var locked: Bool { StreamingMicButton.isLocked(dictation.state, model: model, online: true) }

    private func wait(_ what: String, timeout: Double = 15, _ condition: () -> Bool) async {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() && Date() < deadline { try? await Task.sleep(nanoseconds: 20_000_000) }
        XCTAssertTrue(condition(), "timed out waiting: \(what)")
    }

    /// Record is pressed with Chat, and None chosen while it runs.
    private func recordAndChooseNone() async {
        XCTAssertFalse(locked)
        dictation.start(parentId: nil, privacy: "private", aiUsage: "chat")
        await wait("recording") { dictation.state == .recording }
        model.chooseAIUsage(.off)
        await wait("the choice goes to the recording") { calls.contains("POST /api/drafts/streaming/d1/settings") }
        await wait("0.5 s recorded") { dictation.elapsed >= 0.5 }
        XCTAssertEqual(dictation.state, .recording, "it goes on")
    }

    func testItGoesOnAndCanBeStoppedAndItsTextComesIn() async {
        await recordAndChooseNone()
        XCTAssertFalse(locked)
        XCTAssertFalse(StreamingMicButton.isLocked(.recording, model: model, online: false))
        dictation.stop()
        await wait("the text is in") { model.content == "What was said." }
        XCTAssertTrue(calls.contains("POST /api/drafts/streaming/d1/finalize"))
        XCTAssertEqual(model.aiUsage, .off)
        XCTAssertTrue(locked, "starting is what None locks")
    }

    func testAPausedOneCanBeResumedAndAFailedOneCleared() async {
        await recordAndChooseNone()
        dictation.systemInterruptionBegan()
        XCTAssertTrue(dictation.isInterrupted)
        XCTAssertFalse(locked)
        dictation.resume()
        XCTAssertFalse(dictation.isInterrupted)

        finalizeStatus = 500
        dictation.stop()
        await wait("failed") { dictation.state == .error }
        XCTAssertFalse(locked)
        dictation.clearError()
        XCTAssertEqual(dictation.state, .idle)
        XCTAssertTrue(locked)

        // The next one can start, with Chat. Loore still has the failed one, which stays at None.
        await app.recordingSettings.arrived()
        let sent = calls.filter { $0.hasSuffix("/settings") }.count
        model.chooseAIUsage(.chat)
        XCTAssertFalse(locked)
        await app.recordingSettings.arrived()
        XCTAssertEqual(calls.filter { $0.hasSuffix("/settings") }.count, sent)
    }

    /// Another device goes on with it, or ended it (A.247): it isn't this form's any more.
    func testAfterItWasEndedElsewhereAChoiceIsForTheNextTextOnly() async {
        for code in [RecordingDevice.takenOverCode, RecordingDevice.endedCode] {
            dictation.start(parentId: nil, privacy: "private", aiUsage: "chat")
            await wait("recording") { dictation.state == .recording }
            await wait("0.5 s recorded") { dictation.elapsed >= 0.5 }
            (finalizeStatus, finalizeAnswer) = (409, #"{"error":"It was ended elsewhere.","code":"\#(code)"}"#)
            dictation.stop()
            await wait("over") { dictation.state == .error }
            dictation.clearError()
            model.chooseAIUsage(.off)
            model.chooseAIUsage(.chat)
            await app.recordingSettings.arrived()
            XCTAssertFalse(calls.contains { $0.hasSuffix("/settings") }, code)
        }
    }

    /// The form is closed before the text is in, and the choice has not reached the server yet.
    func testAChoiceStillWaitingArrivesBeforeTheRecordingLeftBehindIsOffered() async {
        settingsStatus = 503
        app.recordingSettings.again = 0.2
        await recordAndChooseNone()
        await wait("2.5 s recorded") { dictation.elapsed >= 2.5 }
        let left = dictation.leave()
        try? await Task.sleep(nanoseconds: 1_000_000_000)
        XCTAssertFalse(calls.contains("POST /api/drafts/streaming/d1/release"))
        settingsStatus = 200
        _ = await left?.value
        await wait("released") { calls.contains("POST /api/drafts/streaming/d1/release") }
        XCTAssertTrue(app.recordingSettings.isEmpty)
        XCTAssertFalse(calls.last?.hasSuffix("/settings") ?? true)
    }
}
