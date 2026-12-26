import XCTest
import SwiftUI
@testable import Loore

/// The page asks for its entry again when it is shown again. An answer that was asked for before a
/// change saved on the page can hold the entry as it was before that: the page keeps what it shows
/// and asks once more.
@MainActor
final class LateAnswerTests: StubbedAppTestCase {
    /// What the server holds.
    private final class Server: @unchecked Sendable {
        var content = "- [ ] deploy"
        var settings = #""privacy_level":"circles","ai_usage":"chat","reply_ai_usage":"chat","pinned_at":null"#
        var replies = #"{"id":11,"content":"a reply","node_type":"user","user_id":5,"username":"seowriter","privacy_level":"private","ai_usage":"chat"}"#
        var waiting = #"{"id":31,"turn_node_id":10,"tool":"update_artifact","title":"Change your Memory"}"#
        /// Holds back the next answer for the entry, written before it waits.
        var lateAnswer: DispatchSemaphore?
        /// Holds back the answer to a save, which the test then stores itself.
        var slowSave: DispatchSemaphore?

        func answer(_ request: URLRequest) -> StubResponse {
            switch "\(request.httpMethod ?? "") \(request.url?.path(percentEncoded: true) ?? "")" {
            case "GET /api/nodes/10":
                var entry = StubResponse.json(200, """
                    {"id":10,"content":"\(content)","node_type":"user","user":{"id":5,"username":"seowriter"},\(settings),
                     "child_count":0,"children":[\(replies)],"ancestors":[],"pending_approvals":[\(waiting)]}
                    """)
                entry.held = lateAnswer
                lateAnswer = nil
                return entry
            case "PUT /api/nodes/10":
                let sent = (try? JSONSerialization.jsonObject(with: request.httpBody ?? Data())) as? [String: Any]
                let text = sent?["content"] as? String ?? ""
                var saved = StubResponse.json(200, #"{"node":{"id":10,"content":"\#(text)"}}"#)
                saved.held = slowSave
                if slowSave == nil { content = text }
                return saved
            case "POST /api/nodes/10/pin":
                settings = settings.replacingOccurrences(of: "null", with: #""2026-12-01T10:00:00Z""#)
                return .json(200, #"{"pinned_at":"2026-12-01T10:00:00Z"}"#)
            case "DELETE /api/nodes/11":
                replies = ""
                return .json(200, #"{"scheduled":1}"#)
            case "POST /api/tool-approvals/31/reject":
                waiting = ""
                return .json(200, #"{"outcome":"rejected","pending":[]}"#)
            default:
                return .json(200, "{}")
            }
        }
    }

    private let server = Server()
    private let deploy = MarkdownEdits.LineRef(key: "deploy", occurrence: 0, count: 1)

    private var timesAsked: Int { calls.filter { $0 == "GET /api/nodes/10" }.count }

    private func eventually(_ condition: @escaping () -> Bool) async -> Bool {
        for _ in 0..<100 {
            if condition() { return true }
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        return condition()
    }

    private func opened() async -> ThreadModel {
        StubURLProtocol.install { [server] in server.answer($0) }
        let model = ThreadModel(nodeId: 10, awaitLLM: nil, app: app)
        await model.load()
        model.approvals.stop()
        return model
    }

    /// The page is shown again, `change` is made and saved, and only then the answer from before it arrives.
    private func afterALateAnswer(_ change: (ThreadModel) async throws -> Void) async throws -> ThreadModel {
        let model = await opened()
        let answer = DispatchSemaphore(value: 0)
        server.lateAnswer = answer
        let shownAgain = Task { await model.reload() }
        let asked = await eventually { self.timesAsked == 2 }
        XCTAssertTrue(asked)
        try await change(model)
        let before = timesAsked
        answer.signal()
        await shownAgain.value
        XCTAssertEqual(timesAsked, before + 1, "asked once more")
        return model
    }

    func testAnEditStays() async throws {
        let model = try await afterALateAnswer { model in
            server.content = "rewritten"
            server.settings = #""privacy_level":"private","ai_usage":"none","reply_ai_usage":"none""#
            let entry = try XCTUnwrap(model.node)
            model.beginEdit(model.target(focal: entry))
            let edited = try decode(NodeDetail.self, #"{"id":10,"content":"rewritten","node_type":"user",\#(server.settings)}"#)
            await model.editSaved(NodeFormResult(id: 10, editedNode: edited, privacy: .private), autoGenerate: .constant(false))
        }
        XCTAssertEqual(model.node?.content, "rewritten")
        XCTAssertEqual(model.node?.privacyLevel, .private)
        XCTAssertEqual(model.node?.aiUsage, .off)
        XCTAssertEqual(model.node?.replyAIUsage, .off, "what the reply form below starts with")
    }

    func testAnEditOfAReplyStays() async throws {
        let model = try await afterALateAnswer { model in
            server.replies = server.replies.replacingOccurrences(of: "a reply", with: "a better reply")
            let reply = try XCTUnwrap(model.node?.children.first)
            model.beginEdit(model.target(reply))
            await model.editSaved(NodeFormResult(id: 11), autoGenerate: .constant(false))
        }
        XCTAssertEqual(model.node?.children.map(\.content), ["a better reply"])
    }

    func testATickStays() async throws {
        let model = try await afterALateAnswer { model in
            model.toggleCheckbox(deploy, checked: false)
            await model.checklistEdits.settled()
        }
        XCTAssertEqual(model.node?.content, "- [x] deploy")
    }

    func testATickStaysWhenTheAnswerComesDuringItsSave() async { await askedWhileATickIsSaved(answeredAfterTheSave: false) }

    func testATickStaysWhenTheAnswerComesAfterItsSave() async { await askedWhileATickIsSaved(answeredAfterTheSave: true) }

    private func askedWhileATickIsSaved(answeredAfterTheSave: Bool) async {
        let model = await opened()
        let save = DispatchSemaphore(value: 0)
        let answer = DispatchSemaphore(value: answeredAfterTheSave ? 0 : 1)
        server.slowSave = save
        server.lateAnswer = answer
        model.toggleCheckbox(deploy, checked: false)
        let shownAgain = Task { await model.reload() }
        let asked = await eventually { self.timesAsked == 2 }
        XCTAssertTrue(asked)
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertEqual(model.node?.content, "- [x] deploy")
        server.content = "- [x] deploy"
        save.signal()
        await model.checklistEdits.settled()
        answer.signal()
        await shownAgain.value
        XCTAssertEqual(model.node?.content, "- [x] deploy")
        XCTAssertEqual(timesAsked, 3, "asked once more")
    }

    func testAPinStays() async throws {
        let model = try await afterALateAnswer { model in
            model.togglePin()
            let pinned = await eventually { !model.pinLoading }
            XCTAssertTrue(pinned)
        }
        XCTAssertNotNil(model.node?.pinnedAt)
    }

    func testADeletedReplyStaysDeleted() async throws {
        let model = try await afterALateAnswer { model in
            let reply = try XCTUnwrap(model.node?.children.first)
            model.beginDelete(model.target(reply))
            model.confirmDelete(withDescendants: false)
            let deleted = await eventually { model.node?.children.isEmpty == true }
            XCTAssertTrue(deleted)
        }
        XCTAssertEqual(model.node?.children.map(\.id), [])
    }

    func testADecidedCallStaysDecided() async throws {
        let model = try await afterALateAnswer { model in
            let call = try XCTUnwrap(model.approvals.pending.first)
            await model.approvals.decide(call, approve: false)
        }
        XCTAssertEqual(model.approvals.pending.map(\.id), [])
    }
}
