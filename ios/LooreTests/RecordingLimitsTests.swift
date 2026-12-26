import XCTest
@testable import Loore

/// The server's limits on one recording (`backend/utils/recording_limits.py`):
/// past the length one recording may have transcribed, the rest of a dictation
/// is kept as audio without its text. The phone says it once, when the recording
/// is that long or when the transcription stream says so with a `chunk_error`
/// carrying a code, and keeps recording. A start refused while other recordings are in progress
/// is shown in the server's words (`APIError.userMessage`, no change here).
final class RecordingLimitsTests: StubbedAppTestCase {
    func testChunkErrorCarriesTheCode() {
        let kept = TranscriptionStreamEvent(SSEEvent(event: "chunk_error",
            data: #"{"chunk_index":480,"error":"Saved as audio","status":"failed","code":"recording_too_long"}"#))
        XCTAssertEqual(kept, .chunkError(chunkIndex: 480, error: "Saved as audio", code: "recording_too_long"))

        // A failure carries no code (and an older server sends none).
        let failed = TranscriptionStreamEvent(SSEEvent(event: "chunk_error",
            data: #"{"chunk_index":3,"error":"Transcription failed","status":"failed"}"#))
        XCTAssertEqual(failed, .chunkError(chunkIndex: 3, error: "Transcription failed", code: nil))
    }

    func testMessages() {
        // Two hours: Peter, 2026-11-21 (backend MAX_TRANSCRIBED_SECONDS).
        XCTAssertTrue(RecordingLimits.untranscribedMessage("recording_too_long")?
            .contains("longer than two hours") == true)
        XCTAssertNil(RecordingLimits.untranscribedMessage(nil))
        XCTAssertNil(RecordingLimits.untranscribedMessage("init_parse_failed"))
        // The usage limit does not stop a recording's transcription (#341).
        XCTAssertNil(RecordingLimits.untranscribedMessage("monthly_spend_limit_reached"))
    }

    func testPastTheLengthLimitTheDictationSaysItOnce() {
        let dictation = DictationController(app: app)

        for _ in 0..<20 { dictation.noticeUntranscribed("recording_too_long") }

        XCTAssertEqual(app.toasts.toasts.map(\.message),
                       [RecordingLimits.untranscribedMessage("recording_too_long")!])
        XCTAssertFalse(app.spendCapped)
    }

    // #736: in Voice mode the length messages stay until the person dismisses
    // them (the app's toasts, with no time limit and a dismiss button). The
    // same message is not shown twice; the two-hour one and the four-hour stop
    // stack, oldest first. Sign-out clears them.
    func testALastingMessageStaysUntilDismissed() async throws {
        let stop = ChunkUploader.longestRecordingMessage
        let notices: VoiceNotices = app.audio
        notices.lastingToast(RecordingLimits.tooLongMessage)
        app.toasts.show("A short one", duration: 0.05)
        try await Task.sleep(nanoseconds: 300_000_000)
        XCTAssertEqual(app.toasts.toasts.map(\.message), [RecordingLimits.tooLongMessage],
                       "the short toast went; the lasting one stays")
        XCTAssertEqual(app.toasts.toasts.map(\.lasting), [true])

        notices.lastingToast(stop)
        notices.lastingToast(stop)
        notices.lastingToast(RecordingLimits.tooLongMessage)
        XCTAssertEqual(app.toasts.toasts.map(\.message), [RecordingLimits.tooLongMessage, stop])

        app.toasts.dismiss(app.toasts.toasts[0].id)
        XCTAssertEqual(app.toasts.toasts.map(\.message), [stop])
        app.toasts.clear()
        XCTAssertTrue(app.toasts.toasts.isEmpty)
    }

    // The notification at the four-hour stop (#736) has the same words as the
    // screen: the server's, or Loore's own when its answer carried none.
    func testTheStopNotification() {
        XCTAssertEqual(LocalNotice.recordingStopped.title, "Your recording has stopped")
        XCTAssertEqual(LocalNotice.recordingStopped.body, ChunkUploader.longestRecordingMessage)
        XCTAssertNotEqual(LocalNotice.recordingStopped.rawValue, LocalNotice.longRecording.rawValue,
                          "it does not replace the 59-minute one")
    }

    func testAFailedChunkSaysNothingHere() {
        let dictation = DictationController(app: app)

        dictation.noticeUntranscribed(nil)

        XCTAssertTrue(app.toasts.toasts.isEmpty)
    }

    func testARefusedRecordingIsSaidOnceAndKeptOnThePhone() async throws {
        // A recording that held no audio for too long, refused as a new start
        // would be (the usage limit 402, the account's open recordings 429):
        // not retried now, said once in the server's words, kept on disk.
        let cases: [(Int, String, String)] = [
            (402, #"{"error":"monthly_spend_limit_reached","message":"You've reached your monthly usage limit."}"#,
             "You've reached your monthly usage limit."),
            (429, #"{"error":"You have several recordings that are not finished.","code":"too_many_recordings"}"#,
             "You have several recordings that are not finished."),
        ]
        for (status, body, words) in cases {
            let root = FileManager.default.temporaryDirectory.appendingPathComponent("uploads-\(UUID().uuidString)")
            defer { try? FileManager.default.removeItem(at: root) }
            let uploader = ChunkUploader(root: root, useBackgroundSession: false)
            uploader.delay = { _ in 0.001 }
            uploader.cookieHeader = { _ in [:] }
            var said: [String] = []
            uploader.onRefused = { _, message in said.append(message) }
            var attempts = 0
            uploader.transport = { request, _ in
                attempts += 1
                return (Data(body.utf8),
                        HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!)
            }
            uploader.open(sessionId: "s", uploadURL: URL(string: "http://x/c")!)
            uploader.enqueue(sessionId: "s", chunk: RecordedChunk(index: 3, data: Data(repeating: 3, count: 32), duration: 15))
            uploader.enqueue(sessionId: "s", chunk: RecordedChunk(index: 4, data: Data(repeating: 4, count: 32), duration: 15))
            let outcome = await uploader.settle(sessionId: "s")
            XCTAssertEqual(outcome.failed.sorted(), [3, 4], "status \(status)")
            XCTAssertLessThanOrEqual(attempts, 4, "status \(status): one attempt each, one more at Stop")
            // The server's words name only the reason; the audio is kept (#755).
            let sentence = words + " What you recorded is kept on this phone, and Loore tries again later."
            XCTAssertEqual(said, [sentence], "status \(status)")
            XCTAssertEqual(outcome.refusal, sentence, "status \(status): what Stop says (#755)")
            let kept = try FileManager.default.contentsOfDirectory(atPath: root.appendingPathComponent("s").path)
            XCTAssertTrue(kept.count > 1, "the audio stays on the phone")
        }
    }

    func testARefusedStartShowsTheServersWords() {
        let text = "You have several recordings that are not finished. Save, finish or discard one of them, then start a new one."
        let error = APIError.from(status: 429, contentType: "application/json",
                                  data: Data(#"{"error":"\#(text)","code":"too_many_recordings"}"#.utf8))
        XCTAssertEqual(error.userMessage(fallback: "Could not start recording."), text)
        XCTAssertEqual(error.code, "too_many_recordings")
    }

    func testAStartRefusedWhileLooreCatchesUpIsNotTheUsageLimit() {
        // 503 usage_catching_up: shown in the server's words, never as the
        // monthly limit (which sets the app's capped state).
        let text = "Loore is still working through your earlier recordings. Try again in a minute."
        let error = APIError.from(status: 503, contentType: "application/json",
                                  data: Data(#"{"error":"\#(text)","code":"usage_catching_up"}"#.utf8))
        if case .spendCap = error { XCTFail("shown as the usage limit") }
        XCTAssertEqual(error.userMessage(fallback: "Could not start recording."), text)
        XCTAssertEqual(error.code, "usage_catching_up")
    }

    func testAChunkRefusedWhileLooreCatchesUpIsSentAgain() async throws {
        // The same answer to a chunk: retried, not given up or said as a
        // refusal; it goes through once the queue has caught up.
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("uploads-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        let uploader = ChunkUploader(root: root, useBackgroundSession: false)
        uploader.delay = { _ in 0.001 }
        uploader.cookieHeader = { _ in [:] }
        var said: [String] = []
        uploader.onRefused = { _, message in said.append(message) }
        var attempts = 0
        uploader.transport = { request, _ in
            attempts += 1
            if attempts < 3 {
                let body = #"{"error":"Loore is still working through your earlier recordings. Try again in a minute.","code":"usage_catching_up"}"#
                return (Data(body.utf8),
                        HTTPURLResponse(url: request.url!, statusCode: 503, httpVersion: nil, headerFields: nil)!)
            }
            return (Data(#"{"status":"stored"}"#.utf8),
                    HTTPURLResponse(url: request.url!, statusCode: 202, httpVersion: nil, headerFields: nil)!)
        }
        uploader.open(sessionId: "s", uploadURL: URL(string: "http://x/c")!)
        uploader.enqueue(sessionId: "s", chunk: RecordedChunk(index: 0, data: Data(repeating: 0, count: 32), duration: 15))
        let outcome = await uploader.settle(sessionId: "s")
        XCTAssertEqual(outcome.failed, [])
        XCTAssertEqual(said, [])
        XCTAssertGreaterThanOrEqual(attempts, 3)
    }
}
