import XCTest
import SwiftUI
@testable import Loore

/// Shared setup: an `AppState` whose API goes through `StubURLProtocol`.
@MainActor
class StubbedAppTestCase: XCTestCase {
    var app: AppState! { didSet { apps.append(Used(app: app)) } }
    var defaults: UserDefaults!
    private struct Used { weak var app: AppState? }
    /// Those of this test, also one that was ended in it and is still there.
    private var apps: [Used] = []

    static let userJSON = """
    {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha","craft_mode":true,
     "preferred_model":"gpt-6-luna","default_privacy_level":"private","default_ai_usage":"chat",
     "share_v1_enabled":true,"voice_mode_enabled":true,"timezone":"UTC"}
    """

    override func setUp() async throws {
        StubURLProtocol.reset()
        NodePrefetch.shared.resetForTesting()
        defaults = UserDefaults(suiteName: "loore-tests-\(UUID().uuidString)")
        app = AppState(launch: LaunchOptions(), secureStore: InMemorySecureStore(), defaults: defaults)
        let user = try decode(CurrentUser.self, Self.userJSON)
        app.useForTesting(api: makeStubbedClient(environment: .local), user: user)
    }

    override func tearDown() async throws {
        for used in apps { if let app = used.app { Self.end(app) } }
        StubURLProtocol.reset()
    }

    /// What an app still wants to save it goes on trying to: that would come to the next test's server.
    static func end(_ app: AppState) {
        app.writings.signedIn(account: nil, api: app.api)
        app.recordingSettings.forget()
    }

    /// Requests seen so far as "METHOD /path".
    var calls: [String] {
        StubURLProtocol.requests.map { "\($0.httpMethod ?? "") \($0.url?.path(percentEncoded: true) ?? "")" }
    }

    /// As the text field does it.
    func write(_ text: String, in model: NodeFormModel) {
        let old = model.content
        model.content = text
        model.contentChanged(from: old, to: text)
    }

    /// What the queries of the requests to delete drafts say, without the form's key.
    var deletedDrafts: [String] {
        StubURLProtocol.requests.filter { $0.httpMethod == "DELETE" && $0.url?.path(percentEncoded: true) == "/api/drafts/" }
            .map { request in
                (URLComponents(url: request.url!, resolvingAgainstBaseURL: false)?.queryItems ?? [])
                    .filter { $0.name != "form_key" }.map { "\($0.name)=\($0.value ?? "")" }.joined(separator: "&")
            }
    }

    func body(of call: String) -> [String: Any]? {
        guard let request = StubURLProtocol.requests.last(where: { "\($0.httpMethod ?? "") \($0.url?.path(percentEncoded: true) ?? "")" == call }),
              let data = request.httpBody else { return nil }
        return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }
}

/// `NodeForm.handleSubmit` (map D §4.5), against a stubbed backend.
@MainActor
final class NodeFormModelTests: StubbedAppTestCase {
    private func form(_ config: NodeFormConfig) -> (NodeFormModel, () -> NodeFormResult?) {
        let model = NodeFormModel(config: config, app: app, defaults: defaults)
        var captured: NodeFormResult?
        model.onSuccess = { captured = $0 }
        return (model, { captured })
    }

    func testEmptyContentIsRequired() async {
        let (model, _) = form(NodeFormConfig(parentId: 7))
        model.content = "   "
        await model.submit()
        XCTAssertEqual(model.error, "Content is required.")
        XCTAssertTrue(calls.isEmpty)
    }

    func testPlainReplyPostsTheNodeAndDeletesTheDraft() async {
        StubURLProtocol.install { request in
            if request.httpMethod == "POST" && request.url?.path(percentEncoded: true) == "/api/nodes/" {
                return .json(201, #"{"id":42,"content":"hi","node_type":"user","parent_id":7}"#)
            }
            return .json(200, "{}")
        }
        let (model, result) = form(NodeFormConfig(parentId: 7))
        write("hi", in: model)
        await model.submit()
        XCTAssertEqual(result()?.id, 42)
        XCTAssertNil(result()?.awaitLLM)
        XCTAssertEqual(body(of: "POST /api/nodes/")?["parent_id"] as? Int, 7)
        XCTAssertEqual(body(of: "POST /api/nodes/")?["content"] as? String, "hi")
        await app.writings.arrived(at: .reply(7))
        XCTAssertEqual(deletedDrafts, ["parent_id=7&revision=1&entry_id=42"])
    }

    func testEditWithGeneratedAudioAsksFirstThenSavesTheChoice() async {
        StubURLProtocol.install { _ in .json(200, #"{"node":{"id":9,"content":"new"},"descendants_updated":0}"#) }
        let (model, result) = form(NodeFormConfig(edit: .init(nodeId: 9, initialContent: "old", initialPrivacy: .private,
                                                               initialAIUsage: .chat, hasGeneratedTTS: true)))
        model.content = "new"
        await model.submit()
        XCTAssertTrue(model.showTtsDialog)
        XCTAssertTrue(calls.isEmpty)
        model.cancelDialog()
        await model.submit(regenerateTts: true)
        XCTAssertEqual(result()?.editedNode?.content, "new")
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["regenerate_tts"] as? Bool, true)
        XCTAssertNil(body(of: "PUT /api/nodes/9")?["apply_to_descendants"])
    }

    func testEditChangingAIUsageOnANodeWithRepliesAsksForScope() async {
        StubURLProtocol.install { _ in .json(200, #"{"node":{"id":9,"content":"same"},"descendants_updated":3}"#) }
        let (model, result) = form(NodeFormConfig(edit: .init(nodeId: 9, initialContent: "same", initialPrivacy: .private,
                                                               initialAIUsage: .chat, hasChildren: true)))
        model.chooseAIUsage(.off)
        await model.submit()
        XCTAssertTrue(model.showScopeDialog)
        model.answerScope(true)
        await model.dialogSubmit?.value
        XCTAssertEqual(result()?.descendantsUpdated, 3)
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["apply_to_descendants"] as? Bool, true)
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["ai_usage"] as? String, "none")
    }

    func testEditAboveTheCapIsAnErrorNotASplit() async {
        let (model, _) = form(NodeFormConfig(edit: .init(nodeId: 9, initialContent: "x")))
        model.content = String(repeating: "a", count: nodeCharCap + 1)
        await model.submit()
        XCTAssertEqual(model.error, "This entry is 100,001 characters — above the 100,000-character limit. Please move part of it into separate entries.")
        XCTAssertFalse(model.showSplitDialog)
    }

    func testANewEntryAboveTheCapAsksToSplitOnce() async {
        StubURLProtocol.install { _ in .json(201, #"{"id":1,"tip_id":3,"split_into":2}"#) }
        let (model, result) = form(NodeFormConfig(parentId: nil))
        model.content = String(repeating: "a", count: nodeCharCap + 5)
        await model.submit()
        XCTAssertTrue(model.showSplitDialog)
        model.confirmSplit()
        await model.dialogSubmit?.value
        XCTAssertEqual(result()?.id, 1)
        XCTAssertEqual(result()?.tipId, 3)
        XCTAssertEqual(SplitContentDialog.parts(250_001), 3)
        XCTAssertEqual(SplitContentDialog.parts(100_001), 2)
    }

    func testAPasteOverTheCapIsHeldForTheSplitDialog() {
        let (model, _) = form(NodeFormConfig(parentId: nil))
        let pasted = String(repeating: "b", count: nodeCharCap + 10)
        model.content = pasted
        model.contentChanged(from: "", to: pasted)
        XCTAssertEqual(model.content, "")
        XCTAssertTrue(model.showSplitDialog)
        model.confirmSplit()
        XCTAssertEqual(model.content, pasted)
    }

    func testReplyUnderAPublicNodeAsksOnceAndIsPublic() async {
        StubURLProtocol.install { request in
            switch (request.httpMethod ?? "", request.url?.path(percentEncoded: true) ?? "") {
            case ("GET", "/api/nodes/7"):
                return .json(200, #"{"id":7,"content":"p","privacy_level":"public","ai_usage":"chat","reply_ai_usage":"chat"}"#)
            case ("GET", "/api/drafts/"): return .json(404, #"{"error":"No draft"}"#)
            case ("POST", "/api/nodes/"): return .json(201, #"{"id":8}"#)
            default: return .json(200, "{}")
            }
        }
        let (model, result) = form(NodeFormConfig(parentId: 7))
        await model.start()
        XCTAssertTrue(model.lockPrivacy)
        model.content = "reply"
        await model.submit()
        XCTAssertTrue(model.showPublicReplyDialog)
        model.answerPublicReply()
        await model.dialogSubmit?.value
        XCTAssertEqual(result()?.id, 8)
        XCTAssertEqual(body(of: "POST /api/nodes/")?["privacy_level"] as? String, "public")
    }

    /// Peter, 2026-11-24: a Private reply under one's own Public entry "shouldn't be
    /// refused, they should adhere to the form's selection". The parent is the
    /// user's (id 5): an entry they wrote, or an AI reply they asked for.
    private func stubParent(_ json: String) {
        StubURLProtocol.install { request in
            switch (request.httpMethod ?? "", request.url?.path(percentEncoded: true) ?? "") {
            case ("GET", "/api/nodes/7"): return .json(200, json)
            case ("GET", "/api/drafts/"): return .json(404, #"{"error":"No draft"}"#)
            case ("POST", "/api/nodes/"): return .json(201, #"{"id":8}"#)
            default: return .json(200, "{}")
            }
        }
    }

    private static let ownPublicParents = [
        #"{"id":7,"content":"p","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"public","ai_usage":"chat"}"#,
        #"{"id":7,"content":"p","node_type":"llm","user":{"id":99,"username":"gpt-5"},"parent_user_id":5,"privacy_level":"public","ai_usage":"chat"}"#,
    ]

    func testAPrivateReplyUnderOnesOwnPublicNodeIsSentPrivate() async {
        for parent in Self.ownPublicParents {
            StubURLProtocol.reset()
            stubParent(parent)
            defaults.removeObject(forKey: DefaultsKey.publicReplyAck)
            let (model, result) = form(NodeFormConfig(parentId: 7))
            await model.start()
            XCTAssertFalse(model.lockPrivacy)
            XCTAssertEqual(model.privacy, .public)
            model.choosePrivacy(.private)
            XCTAssertFalse(model.autoGenerateLocked)
            model.content = "for me only"
            await model.submit()
            XCTAssertFalse(model.showPublicReplyDialog)
            XCTAssertEqual(result()?.id, 8)
            XCTAssertEqual(body(of: "POST /api/nodes/")?["privacy_level"] as? String, "private")
        }
    }

    func testAPublicReplyUnderOnesOwnPublicNodeStillAsks() async {
        stubParent(Self.ownPublicParents[0])
        defaults.removeObject(forKey: DefaultsKey.publicReplyAck)
        let (model, result) = form(NodeFormConfig(parentId: 7))
        await model.start()
        model.content = "for everyone"
        await model.submit()
        XCTAssertTrue(model.showPublicReplyDialog)
        XCTAssertFalse(calls.contains("POST /api/nodes/"))
        model.answerPublicReply()
        await model.dialogSubmit?.value
        XCTAssertEqual(result()?.id, 8)
        XCTAssertEqual(body(of: "POST /api/nodes/")?["privacy_level"] as? String, "public")
    }

    func testUnderSomeoneElsesPublicNodeTheReplyStaysLockedEvenIfTheHostGuessedOwn() async {
        stubParent(#"{"id":7,"content":"p","node_type":"user","user":{"id":6,"username":"anna"},"privacy_level":"public","ai_usage":"chat"}"#)
        var config = NodeFormConfig(parentId: 7)
        config.parentOwned = true
        let (model, _) = form(config)
        await model.start()
        XCTAssertTrue(model.lockPrivacy)
        model.choosePrivacy(.private)
        XCTAssertEqual(model.effectivePrivacy, .public)
    }

    /// The user's edit wins: a Private and a None picked while the form's request
    /// for the parent is still open stay when it answers, and are sent.
    func testChoicesMadeBeforeTheParentLoadsAreKept() async {
        let gate = DispatchSemaphore(value: 0)
        let parent = Self.ownPublicParents[0]
        StubURLProtocol.install { request in
            switch (request.httpMethod ?? "", request.url?.path(percentEncoded: true) ?? "") {
            case ("GET", "/api/nodes/7"):
                gate.wait()
                return .json(200, parent)
            case ("GET", "/api/drafts/"): return .json(404, #"{"error":"No draft"}"#)
            case ("POST", "/api/nodes/"): return .json(201, #"{"id":8}"#)
            default: return .json(200, "{}")
            }
        }
        defaults.set("true", forKey: DefaultsKey.publicReplyAck)
        var config = NodeFormConfig(parentId: 7)
        config.parentPrivacy = .public
        config.parentOwned = true
        let (model, result) = form(config)
        let starting = Task { await model.start() }
        for _ in 0..<100 where model.parentPrivacy != .public { await Task.yield() }
        XCTAssertFalse(model.lockPrivacy)
        model.choosePrivacy(.private)
        model.chooseAIUsage(.off)
        gate.signal()
        await starting.value
        XCTAssertEqual(model.privacy, .private)
        XCTAssertEqual(model.aiUsage, .off)
        model.content = "for me only"
        await model.submit()
        XCTAssertEqual(result()?.id, 8)
        XCTAssertEqual(body(of: "POST /api/nodes/")?["privacy_level"] as? String, "private")
        XCTAssertEqual(body(of: "POST /api/nodes/")?["ai_usage"] as? String, "none")
    }

    /// Untouched selectors still take the parent's settings, and someone else's
    /// public parent still pins the reply to public whatever was picked.
    func testTheParentsSettingsStillApplyWhereNothingWasChosenOrItIsLocked() async {
        stubParent(#"{"id":7,"content":"p","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"private","ai_usage":"none"}"#)
        let (untouched, _) = form(NodeFormConfig(parentId: 7))
        await untouched.start()
        XCTAssertEqual(untouched.privacy, .private)
        XCTAssertEqual(untouched.aiUsage, .off)

        stubParent(#"{"id":7,"content":"p","node_type":"user","user":{"id":6,"username":"anna"},"privacy_level":"public","ai_usage":"chat"}"#)
        let (theirs, _) = form(NodeFormConfig(parentId: 7))
        theirs.choosePrivacy(.private)
        await theirs.start()
        XCTAssertTrue(theirs.lockPrivacy)
        XCTAssertEqual(theirs.effectivePrivacy, .public)
    }

    /// The form's request for the parent failed: the host's knowledge decides.
    func testWhenTheParentCannotBeLoadedTheHostsOwnershipDecides() async {
        StubURLProtocol.install { request in
            request.url?.path(percentEncoded: true) == "/api/nodes/7"
                ? .json(500, #"{"error":"boom"}"#) : .json(404, #"{"error":"No draft"}"#)
        }
        for owned in [true, false] {
            var config = NodeFormConfig(parentId: 7)
            config.parentPrivacy = .public
            config.parentOwned = owned
            let (model, _) = form(config)
            await model.start()
            XCTAssertEqual(model.lockPrivacy, !owned)
        }
    }

    func testWriteNewEntryAgenticStartsATextmodeThread() async {
        StubURLProtocol.install { _ in .json(202, #"{"conversation_id":1,"user_node_id":2,"llm_node_id":3}"#) }
        defaults.set(true, forKey: DefaultsKey.agenticReply)
        defaults.set(false, forKey: DefaultsKey.autoGenerate)
        let (model, result) = form(NodeFormConfig(parentId: nil, allowAgenticPrompt: true))
        model.chooseAIUsage(.chat)
        model.content = "hello"
        await model.submit()
        XCTAssertEqual(result()?.id, 2)
        XCTAssertEqual(result()?.awaitLLM, 3)
        XCTAssertEqual(body(of: "POST /api/textmode/start")?["auto_generate"] as? Bool, false)
    }

    /// An agentic entry above the cap goes to /textmode/start too, which splits it and
    /// replies under its last part. It used to go to the plain path and get no reply.
    func testWriteNewEntryAgenticAboveTheCapStartsATextmodeThreadWithAReply() async {
        StubURLProtocol.install { request in
            if request.url?.path(percentEncoded: true) == "/api/textmode/start" {
                return .json(202, #"{"conversation_id":1,"user_node_id":2,"tip_id":4,"llm_node_id":5}"#)
            }
            return .json(200, "{}")
        }
        defaults.set(true, forKey: DefaultsKey.agenticReply)
        defaults.set(true, forKey: DefaultsKey.autoGenerate)
        let (model, result) = form(NodeFormConfig(parentId: nil, allowAgenticPrompt: true))
        model.chooseAIUsage(.chat)
        let long = String(repeating: "line\n", count: nodeCharCap / 2)
        model.content = long
        await model.submit()
        XCTAssertTrue(model.showSplitDialog)
        model.confirmSplit()
        await model.dialogSubmit?.value
        XCTAssertEqual(result()?.id, 2)
        XCTAssertEqual(result()?.awaitLLM, 5)
        XCTAssertEqual(result()?.tipId, 4)
        XCTAssertEqual(body(of: "POST /api/textmode/start")?["content"] as? String, long)
        XCTAssertEqual(body(of: "POST /api/textmode/start")?["auto_generate"] as? Bool, true)
        XCTAssertFalse(calls.contains("POST /api/nodes/"))
    }

    func testWriteNewEntryWithoutAgenticButAutoGenerateRequestsAReply() async {
        StubURLProtocol.install { request in
            if request.url?.path(percentEncoded: true) == "/api/nodes/" { return .json(201, #"{"id":20}"#) }
            if request.url?.path(percentEncoded: true) == "/api/nodes/20/llm" { return .json(202, #"{"node_id":21,"status":"pending"}"#) }
            return .json(200, "{}")
        }
        defaults.set(false, forKey: DefaultsKey.agenticReply)
        defaults.set(true, forKey: DefaultsKey.autoGenerate)
        let (model, result) = form(NodeFormConfig(parentId: nil, allowAgenticPrompt: true))
        model.chooseAIUsage(.chat)
        model.content = "hello"
        await model.submit()
        XCTAssertEqual(result()?.id, 21)
        XCTAssertEqual(result()?.awaitLLM, 21)
        XCTAssertEqual(body(of: "POST /api/nodes/20/llm")?["source_mode"] as? String, "textmode")
    }

    func testWriteNewEntryAboveTheCapAsksForTheReplyUnderItsLastPart() async {
        StubURLProtocol.install { request in
            if request.url?.path(percentEncoded: true) == "/api/nodes/" { return .json(201, #"{"id":20,"tip_id":22,"split_into":3}"#) }
            if request.url?.path(percentEncoded: true) == "/api/nodes/22/llm" { return .json(202, #"{"node_id":23,"status":"pending"}"#) }
            return .json(200, "{}")
        }
        defaults.set(false, forKey: DefaultsKey.agenticReply)
        defaults.set(true, forKey: DefaultsKey.autoGenerate)
        let (model, result) = form(NodeFormConfig(parentId: nil, allowAgenticPrompt: true))
        model.chooseAIUsage(.chat)
        model.content = String(repeating: "line\n", count: nodeCharCap / 2)
        await model.submit()
        model.confirmSplit()
        await model.dialogSubmit?.value
        XCTAssertEqual(result()?.id, 23)
        XCTAssertEqual(result()?.awaitLLM, 23)
        XCTAssertNotNil(body(of: "POST /api/nodes/22/llm"))
        XCTAssertFalse(calls.contains("POST /api/nodes/20/llm"))
    }

    func testAPlainFormNeverAutoGenerates() async {
        StubURLProtocol.install { _ in .json(201, #"{"id":20}"#) }
        defaults.set(true, forKey: DefaultsKey.autoGenerate)
        let (model, result) = form(NodeFormConfig(parentId: nil))
        XCTAssertFalse(model.useAutoGenerate)
        model.content = "hello"
        await model.submit()
        XCTAssertEqual(result()?.id, 20)
        XCTAssertFalse(calls.contains { $0.hasSuffix("/llm") })
    }

    func testCustomSubmitTakesOverAndDeletesTheDraft() async {
        var got: NodeFormSubmission?
        var config = NodeFormConfig(parentId: nil)
        config.submitOverride = { submission in
            got = submission
            return NodeFormResult(id: 5, userNodeId: 5, llmNodeId: 6, llmError: "refused")
        }
        StubURLProtocol.install { _ in .json(200, "{}") }
        let (model, result) = form(config)
        XCTAssertEqual(model.aiUsage, .chat) // the account default
        write("typed", in: model)
        await model.submit()
        XCTAssertEqual(got?.content, "typed")
        XCTAssertEqual(got?.formKey, model.writing.key)
        XCTAssertEqual(got?.revision, 1)
        XCTAssertEqual(result()?.llmNodeId, 6)
        await app.writings.arrived(at: .newEntry)
        XCTAssertEqual(deletedDrafts, ["revision=1&entry_id=5"])
        XCTAssertEqual(app.toasts.toasts.last?.message, "refused")
    }

    /// Review M7: the size is read inside the file's security-scoped access.
    func testAPickedFilesSizeIsReadWhileItsAccessIsOpen() throws {
        var events: [String] = []
        var open = false
        let size = NodeFormModel.pickedFileSize(URL(fileURLWithPath: "/elsewhere/talk.m4a"),
                                                startAccess: { _ in events.append("start"); open = true; return true },
                                                stopAccess: { _ in events.append("stop"); open = false },
                                                readSize: { _ in events.append(open ? "size (open)" : "size (closed)"); return 150 << 20 })
        XCTAssertEqual(events, ["start", "size (open)", "stop"])
        XCTAssertEqual(size, 150 << 20)

        let file = FileManager.default.temporaryDirectory.appendingPathComponent("pick-\(UUID().uuidString).m4a")
        try Data(count: 12_345).write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        let (model, _) = form(NodeFormConfig(parentId: nil))
        model.pickFile(file)
        XCTAssertEqual(model.uploadedFile?.size, 12_345)
    }

    /// A new entry starts from the account's defaults every time (Peter,
    /// 2026-12-14, as the web): a choice made in one form is not the next one's
    /// start, nothing is stored, and what an earlier build stored is not read.
    func testANewEntryStartsFromTheAccountDefaultsEveryTime() {
        let (model, _) = form(NodeFormConfig(parentId: nil))
        model.choosePrivacy(.public)
        model.chooseAIUsage(.train)
        for key in DeviceChoices.retiredKeys { XCTAssertNil(defaults.object(forKey: key), key) }
        let (again, _) = form(NodeFormConfig(parentId: nil))
        XCTAssertEqual(again.privacy, .private)
        XCTAssertEqual(again.aiUsage, .chat)
        defaults.set("public", forKey: "loore_last_privacy_level")
        defaults.set("train", forKey: "loore_last_ai_usage")
        let (fresh, _) = form(NodeFormConfig(parentId: nil))
        XCTAssertEqual(fresh.privacy, .private)
        XCTAssertEqual(fresh.aiUsage, .chat)
        let (reply, _) = form(NodeFormConfig(parentId: 3))
        XCTAssertEqual(reply.privacy, .private) // replies take the parent's
    }

    func testDraftTimeAgo() {
        let now = Date()
        XCTAssertEqual(Writing.timeAgo(now.addingTimeInterval(-10), now: now), "just now")
        XCTAssertEqual(Writing.timeAgo(now.addingTimeInterval(-600), now: now), "10m ago")
        XCTAssertEqual(Writing.timeAgo(now.addingTimeInterval(-7300), now: now), "2h ago")
    }

    // MARK: An edit draft older than the entry's last change (#761)

    private static let olderDraft = #"{"id":3,"content":"- [ ] milk\n- [ ] eggs","node_id":9,"updated_at":"2026-11-20T14:03:00Z","older_than_entry":true,"entry_updated_at":"2026-11-21T09:12:00Z"}"#

    /// The entry as the thread page shows it: the checkbox ticked after the edit was left.
    private func editForm(_ draftJSON: String, entry: String = "- [x] milk") -> NodeFormModel {
        let node = String(data: try! JSONSerialization.data(withJSONObject: [
            "id": 9, "content": entry, "node_type": "user", "user": ["id": 5, "username": "seowriter"],
            "privacy_level": "private", "ai_usage": "chat", "child_count": 0, "children": [], "ancestors": [],
        ] as [String: Any]), encoding: .utf8)!
        StubURLProtocol.install { request in
            let path = request.url?.path(percentEncoded: true)
            if request.httpMethod == "GET" && path == "/api/drafts/" { return .json(200, draftJSON) }
            // The form reads the entry when it opens (#799 review): as the page has it.
            if request.httpMethod == "GET" && path == "/api/nodes/9" { return .json(200, node) }
            if request.httpMethod == "PUT" {
                return .json(200, #"{"node":{"id":9,"content":"saved"},"descendants_updated":0}"#)
            }
            return .json(200, #"{"id":5,"content":"saved","updated_at":"2026-11-22T10:00:00Z"}"#)
        }
        return NodeFormModel(config: NodeFormConfig(edit: .init(nodeId: 9, initialContent: entry, initialPrivacy: .private,
                                                                initialAIUsage: .chat)),
                             app: app, defaults: defaults)
    }

    private func eventually(_ condition: () -> Bool) async -> Bool {
        for _ in 0..<60 {
            if condition() { return true }
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        return condition()
    }

    func testAnEditDraftOlderThanTheEntryIsOfferedNotLoaded() async {
        let model = editForm(Self.olderDraft)
        await model.start()
        XCTAssertEqual(model.content, "- [x] milk", "the entry's newer text")
        XCTAssertEqual(model.olderDraft?.content, "- [ ] milk\n- [ ] eggs")
        XCTAssertFalse(model.hasDraft)
        XCTAssertTrue(model.canUseOlderDraft)
        XCTAssertFalse(calls.contains { $0.hasPrefix("DELETE") }, "the person's text stays on the server")
    }

    func testUsingTheOlderEditMakesItTheFormsText() async {
        let model = editForm(Self.olderDraft)
        await model.start()
        model.useOlderDraft()
        XCTAssertEqual(model.content, "- [ ] milk\n- [ ] eggs")
        XCTAssertNil(model.olderDraft)
        XCTAssertTrue(model.hasDraft)
        // Saved as the newest draft first, then its older row goes.
        let deleted = await eventually { self.deletedDrafts == ["node_id=9&draft_id=3"] }
        XCTAssertTrue(deleted, "\(deletedDrafts)")
        XCTAssertEqual(body(of: "POST /api/drafts/")?["content"] as? String, "- [ ] milk\n- [ ] eggs")
        let post = StubURLProtocol.requests.firstIndex { $0.httpMethod == "POST" }
        let delete = StubURLProtocol.requests.firstIndex { $0.httpMethod == "DELETE" }
        XCTAssertLessThan(post ?? .max, delete ?? .max)
    }

    func testDiscardingTheOlderEditDeletesOnlyItsRow() async {
        let model = editForm(Self.olderDraft)
        await model.start()
        model.discardOlderDraft()
        XCTAssertNil(model.olderDraft)
        let deleted = await eventually { self.deletedDrafts == ["node_id=9&draft_id=3"] }
        XCTAssertTrue(deleted, "\(deletedDrafts)")
        XCTAssertEqual(model.content, "- [x] milk")
    }

    /// What the server answers after the person typed next to the older edit
    /// (#766): the typing is the newest draft, the older edit is kept beside it.
    private static let typedNextToOlder = #"{"id":4,"content":"- [x] milk\n- [x] bread","node_id":9,"updated_at":"2026-11-22T10:00:00Z","older_draft":{"id":3,"content":"- [ ] milk\n- [ ] eggs","updated_at":"2026-11-20T14:03:00Z"},"entry_updated_at":"2026-11-21T09:12:00Z"}"#

    // #766 review: typing in the entry's text, then closing the form, keeps
    // the older edit: nothing deletes it, and on the next open the typed text
    // loads with the older edit offered beside it.
    func testTheOlderEditSurvivesTypingClosingAndReopening() async throws {
        let model = editForm(Self.olderDraft)
        await model.start()
        model.content = "- [x] milk\n- [x] bread"
        model.contentChanged(from: "- [x] milk", to: model.content)
        XCTAssertFalse(model.canUseOlderDraft)
        model.useOlderDraft()
        XCTAssertEqual(model.content, "- [x] milk\n- [x] bread", "typed text is never replaced")
        XCTAssertNotNil(model.olderDraft)
        model.closed()
        await app.writings.arrived(at: .edit(9))
        XCTAssertEqual(body(of: "POST /api/drafts/")?["content"] as? String, "- [x] milk\n- [x] bread")
        XCTAssertTrue(deletedDrafts.isEmpty, "nothing deletes the older edit")

        let reopened = editForm(Self.typedNextToOlder)
        await reopened.start()
        XCTAssertEqual(reopened.content, "- [x] milk\n- [x] bread", "the typed text loads")
        XCTAssertTrue(reopened.hasDraft)
        XCTAssertEqual(reopened.olderDraft?.id, 3)
        XCTAssertEqual(reopened.olderDraft?.content, "- [ ] milk\n- [ ] eggs")
        XCTAssertFalse(reopened.canUseOlderDraft, "never replaces the typed text")
    }

    // The Share screen lists drafts above what is published (A.241).
    func testShareDraftsStandFirstInTheServersOrder() {
        let shares = [ShareItem(id: 4, content: "newer draft"),
                      ShareItem(id: 3, content: "published", status: "published"),
                      ShareItem(id: 2, content: "older draft"),
                      ShareItem(id: 1, content: "taken back", status: "revoked")]
        let groups = ShareView.groups(shares)
        XCTAssertEqual(groups.map(\.title), ["Drafts", "Published", "Revoked"])
        XCTAssertEqual(groups.map { $0.items.map(\.id) }, [[4, 2], [3], [1]])
    }

    // "Discard draft" next to a kept older edit deletes only the typed text.
    func testDiscardingTheTypedDraftKeepsTheOlderEdit() async {
        let model = editForm(Self.typedNextToOlder)
        await model.start()
        model.discardDraft()
        XCTAssertEqual(model.content, "- [x] milk")
        XCTAssertNotNil(model.olderDraft)
        XCTAssertTrue(model.canUseOlderDraft)
        let deleted = await eventually { self.deletedDrafts == ["node_id=9&revision=0&draft_id=4"] }
        XCTAssertTrue(deleted, "\(deletedDrafts)")
    }

    // "Discard draft" asks first for a text of more than 200 characters (A.241).
    func testDiscardingAsksOnlyForALongText() async {
        let model = editForm(Self.typedNextToOlder)
        await model.start()
        let long = String(repeating: "x", count: NodeFormModel.askBeforeDiscardChars + 1)
        model.content = long
        model.discardPressed()
        XCTAssertEqual(model.dialog, .discard)
        model.cancelDialog()  // "Keep it"
        XCTAssertEqual(model.content, long)
        XCTAssertTrue(deletedDrafts.isEmpty)
        model.discardPressed()
        model.answerDiscard()
        XCTAssertNil(model.dialog)
        XCTAssertEqual(model.content, "- [x] milk")
        // Deleted before this test goes on, and not while the next one runs.
        let deleted = await eventually {
            self.deletedDrafts == ["node_id=9&revision=0&draft_id=4"] && model.writing.savedId == nil
        }
        XCTAssertTrue(deleted, "\(deletedDrafts)")

        model.content = String(repeating: "x", count: NodeFormModel.askBeforeDiscardChars)
        model.discardPressed()
        XCTAssertNil(model.dialog)
        XCTAssertEqual(model.content, "- [x] milk")
    }

    func testADraftNewerThanTheEntryLoadsAsBefore() async {
        let model = editForm(#"{"id":3,"content":"- [x] milk\n- [ ] eggs","node_id":9,"updated_at":"2026-11-22T09:00:00Z"}"#)
        await model.start()
        XCTAssertEqual(model.content, "- [x] milk\n- [ ] eggs")
        XCTAssertTrue(model.hasDraft)
        XCTAssertNil(model.olderDraft)
    }

    func testAnOlderDraftWithTheEntrysOwnTextIsNotOffered() async {
        let model = editForm(#"{"id":3,"content":"- [x] milk","node_id":9,"updated_at":"2026-11-20T14:03:00Z","older_than_entry":true}"#)
        await model.start()
        XCTAssertNil(model.olderDraft)
        XCTAssertFalse(model.hasDraft)
        XCTAssertEqual(model.content, "- [x] milk")
    }

    // Save with the older edit on screen keeps the entry's text, and the
    // successful save clears the drafts the form showed, the older edit
    // included (#799 review: only those; another device's stays).
    func testSavingTheEditClearsTheEntrysDraft() async {
        let model = editForm(Self.olderDraft)
        await model.start()
        await model.submit()
        XCTAssertEqual(body(of: "PUT /api/nodes/9")?["content"] as? String, "- [x] milk")
        XCTAssertNil(model.olderDraft)
        await app.writings.arrived(at: .edit(9))
        XCTAssertEqual(deletedDrafts, ["node_id=9&draft_id=3"])
    }

    func testTheOlderEditsNoticeSaysWhenEachWasMade() throws {
        let utc = TimeZone(identifier: "UTC")!
        let draft = try decode(Draft.self, Self.olderDraft)
        XCTAssertTrue(draft.olderThanEntry)
        XCTAssertEqual(NodeFormModel.olderDraftNotice(Draft.OlderEdit(draft), isEdit: true, entryChangedAt: draft.entryUpdatedAt,
                                                      formShowsNewerText: false, timeZone: utc),
                       "Your unsaved edit from 2026/11/20 14:03. The entry changed after it (2026/11/21 09:12), "
                       + "so the form shows the entry as it is now.")
        let typed = try decode(Draft.self, Self.typedNextToOlder)
        XCTAssertFalse(typed.olderThanEntry)
        let kept = try XCTUnwrap(typed.olderDraft)
        XCTAssertEqual(NodeFormModel.olderDraftNotice(kept, isEdit: true, entryChangedAt: typed.entryUpdatedAt,
                                                      formShowsNewerText: true, timeZone: utc),
                       "Your unsaved edit from 2026/11/20 14:03. The entry changed after it (2026/11/21 09:12), "
                       + "so the form shows what you typed since.")
        // Of another form (#1014): on the entry's present text, and outside an edit.
        let other = try XCTUnwrap(try decode(Draft.self, #"""
        {"id":4,"content":"x","version":"4-a","older_draft":{"id":3,"content":"y","version":"3-b","updated_at":"2026-11-20T14:03:00Z"}}
        """#).olderDraft)
        XCTAssertFalse(other.olderThanEntry)
        XCTAssertEqual(NodeFormModel.olderDraftNotice(other, isEdit: true, entryChangedAt: nil, formShowsNewerText: true, timeZone: utc),
                       "Another unsaved edit from 2026/11/20 14:03. Copy what you need into the form.")
        XCTAssertEqual(NodeFormModel.olderDraftNotice(other, isEdit: false, entryChangedAt: nil, formShowsNewerText: true, timeZone: utc),
                       "An older draft from 2026/11/20 14:03, not sent. Copy what you need into the form.")
        // A text copied from it gets the form's settings (A.246): it says which stricter ones it had.
        func said(_ privacy: PrivacyLevel?, _ aiUsage: AIUsage?) -> String {
            var older = other
            older.chosen = ChosenSettings(privacy: privacy, aiUsage: aiUsage)
            return NodeFormModel.olderDraftSettings(older, formShows: ChosenSettings(privacy: .public, aiUsage: .chat))
        }
        XCTAssertEqual(said(.private, .train), " It was set to Private.")
        XCTAssertEqual(said(nil, .off), " It was set to AI usage None.")
        XCTAssertEqual(said(.private, .off), " It was set to Private and AI usage None.")
        XCTAssertEqual(said(.public, .chat) + said(nil, nil), "")
        // A recording's text has the recording's own settings (A.247), whatever was chosen for the draft.
        let spoken = try XCTUnwrap(try decode(Draft.self, #"""
        {"id":4,"content":"x","version":"4-a","older_draft":{"id":3,"content":"y","version":"3-b","session_id":"s1",
         "privacy_level":null,"ai_usage":null,"recorded":{"privacy_level":"private","ai_usage":"chat"}}}
        """#).olderDraft)
        XCTAssertEqual(NodeFormModel.olderDraftSettings(spoken, formShows: ChosenSettings(privacy: .public, aiUsage: .chat)),
                       " It was set to Private.")
        let plain = try decode(Draft.self, #"{"id":4,"content":"x"}"#)
        XCTAssertFalse(plain.olderThanEntry)
        XCTAssertNil(plain.entryUpdatedAt)
        XCTAssertNil(plain.olderDraft)
    }
}

/// How a form's text is saved (`Writing`), also when the form leaves the screen (review M5).
@MainActor
final class WritingSaveTests: StubbedAppTestCase {
    private var postedContents: [String] {
        StubURLProtocol.requests.filter { $0.httpMethod == "POST" }.compactMap { request in
            let object = (try? JSONSerialization.jsonObject(with: request.httpBody ?? Data())) as? [String: Any]
            return object?["content"] as? String
        }
    }

    /// A text of the account that is signed in, saved only when the test says so.
    private func text(at place: WritingPlace = .reply(7)) -> Writing {
        Writing(at: place, account: 5, api: app.api, in: app.writings, saveDelay: 60)
    }

    private func eventually(_ condition: () -> Bool) async -> Bool {
        for _ in 0..<60 {
            if condition() { return true }
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        return condition()
    }

    func testLeavingTheScreenSavesTheTextStillInItsPause() async {
        StubURLProtocol.install { _ in .json(200, #"{"id":1,"content":"typed"}"#) }
        let writing = text()
        writing.save("typed")
        XCTAssertTrue(writing.isUnsaved)
        await writing.suspend()
        XCTAssertEqual(postedContents, ["typed"])
        XCTAssertFalse(writing.isUnsaved)
    }

    /// Also when the form is gone by then.
    func testAFailedSaveIsTriedAgain() async {
        final class Box: @unchecked Sendable { var fail = true }
        let box = Box()
        StubURLProtocol.install { _ in box.fail ? .json(500, #"{"error":"down"}"#) : .json(200, #"{"id":1,"content":"typed"}"#) }
        app.writings.again = 0.1
        let writing = text()
        writing.save("typed")
        await writing.suspend()
        XCTAssertTrue(writing.isUnsaved, "kept for another try")
        box.fail = false
        let saved = await eventually { !writing.isUnsaved }
        XCTAssertTrue(saved)
        XCTAssertEqual(postedContents.last, "typed")
        let count = postedContents.count
        try? await Task.sleep(nanoseconds: 300_000_000)
        XCTAssertEqual(postedContents.count, count, "once it is there, no more")
    }

    func testAFlushDuringASaveAlsoSavesTheNewerText() async {
        StubURLProtocol.install { _ in
            StubResponse(status: 200, headers: ["Content-Type": "application/json"],
                         chunks: [Data(#"{"id":1,"content":"x"}"#.utf8)], chunkDelay: 0.2)
        }
        let writing = text()
        writing.save("first")
        let first = Task { await writing.flush() }
        let onItsWay = await eventually { !postedContents.isEmpty }
        XCTAssertTrue(onItsWay)
        writing.save("first and more")
        await writing.suspend()
        await first.value
        XCTAssertEqual(postedContents, ["first", "first and more"])
        XCTAssertFalse(writing.isUnsaved)
    }

    /// A send deletes the draft while a save may still be on its way: the DELETE goes out only
    /// after that save is answered, or the save would bring the sent text back as a draft.
    func testDeletingWaitsForASaveAlreadyOnItsWay() async throws {
        final class Clock: @unchecked Sendable { var postStarted: Date?; var deleteStarted: Date? }
        let clock = Clock()
        StubURLProtocol.install { request in
            if request.httpMethod == "DELETE" {
                clock.deleteStarted = Date()
                return .json(200, #"{"message":"Draft deleted"}"#)
            }
            clock.postStarted = Date()
            return StubResponse(status: 200, headers: ["Content-Type": "application/json"],
                                chunks: [Data(#"{"id":1,"content":"sent"}"#.utf8)], chunkDelay: 0.3)
        }
        let writing = text(at: .newEntry)
        writing.save("sent")
        let save = Task { await writing.flush() }
        let onItsWay = await eventually { clock.postStarted != nil }
        XCTAssertTrue(onItsWay)
        await writing.delete(writing.state)?.value
        await save.value
        let posted = try XCTUnwrap(clock.postStarted)
        let deleted = try XCTUnwrap(clock.deleteStarted)
        XCTAssertGreaterThanOrEqual(deleted.timeIntervalSince(posted), 0.25)
        XCTAssertFalse(writing.isUnsaved)
        XCTAssertNil(writing.version)
        XCTAssertNil(writing.lastSaved, "its draft is gone")
    }
}

/// Reply rules of the thread screen (map D §4.5 "After success", §5.5–5.8).
@MainActor
final class ThreadModelTests: StubbedAppTestCase {
    private let focalJSON = """
    {"id":10,"content":"entry","node_type":"user","user":{"id":5,"username":"seowriter"},"privacy_level":"private",
     "ai_usage":"chat","child_count":0,"children":[],
     "ancestors":[{"id":9,"content":"root","node_type":"user","user_id":5,"ai_usage":"chat","privacy_level":"private"}]}
    """

    private func loadedModel(_ json: String? = nil, awaitLLM: Int? = nil, id: Int = 10) async -> ThreadModel {
        let focal = json ?? focalJSON
        StubURLProtocol.install { request in
            if request.url?.path(percentEncoded: true) == "/api/nodes/\(id)" { return .json(200, focal) }
            if request.url?.path(percentEncoded: true).hasSuffix("/llm") == true { return .json(202, #"{"node_id":77,"status":"pending"}"#) }
            return .json(200, "{}")
        }
        let model = ThreadModel(nodeId: id, awaitLLM: awaitLLM, app: app)
        await model.load()
        return model
    }

    func testOwnershipAndCraftBarRules() async {
        let model = await loadedModel()
        XCTAssertTrue(model.isOwner)
        XCTAssertTrue(model.showCraftBar(craftMode: true, autoGenerate: false))
        XCTAssertFalse(model.showCraftBar(craftMode: true, autoGenerate: true))
        XCTAssertFalse(model.showCraftBar(craftMode: false, autoGenerate: false))
        XCTAssertEqual(model.tabTitle, "entry")
    }

    func testInlineReplyAutoGeneratesWhenTheChainAllowsAI() async {
        let model = await loadedModel()
        var auto = true
        let binding = Binding(get: { auto }, set: { auto = $0 })
        await model.inlineReplySent(NodeFormResult(id: 11), autoGenerate: binding)
        // No model, so the server continues on the thread's (#791).
        XCTAssertEqual(body(of: "POST /api/nodes/11/llm")?["auto_generate"] as? Bool, true)
        XCTAssertNil(body(of: "POST /api/nodes/11/llm")?["model"])
        // The entry's page opens once its node is fetched (NodePrefetch).
        let opened = await eventually { self.app.router.path(for: self.app.router.selectedTab).last == .thread(id: 11, awaitLLM: 77) }
        XCTAssertTrue(opened)
        XCTAssertTrue(calls.contains("GET /api/nodes/11"))
        XCTAssertTrue(auto)
    }

    func testInlineReplyToASplitEntryIsAskedUnderItsLastPart() async {
        let model = await loadedModel()
        var auto = true
        let binding = Binding(get: { auto }, set: { auto = $0 })
        await model.inlineReplySent(NodeFormResult(id: 11, tipId: 13), autoGenerate: binding)
        XCTAssertNotNil(body(of: "POST /api/nodes/13/llm"))
        XCTAssertFalse(calls.contains("POST /api/nodes/11/llm"))
        let opened = await eventually { self.app.router.path(for: self.app.router.selectedTab).last == .thread(id: 13, awaitLLM: 77) }
        XCTAssertTrue(opened)
    }

    func testAChainWithAIOffTurnsAutoGenerateOff() async {
        let json = focalJSON.replacingOccurrences(of: #""ai_usage":"chat","privacy_level":"private"}"#,
                                                  with: #""ai_usage":"none","privacy_level":"private"}"#)
        let model = await loadedModel(json)
        var auto = true
        let binding = Binding(get: { auto }, set: { auto = $0 })
        await model.inlineReplySent(NodeFormResult(id: 11), autoGenerate: binding)
        XCTAssertFalse(auto)
        XCTAssertFalse(calls.contains { $0.hasSuffix("/llm") })
        XCTAssertEqual(app.toasts.toasts.last?.message, "Turning off auto-generate. AI usage on some nodes is turned off.")
        let opened = await eventually { self.app.router.path(for: self.app.router.selectedTab).last == .thread(id: 11, awaitLLM: nil) }
        XCTAssertTrue(opened)
    }

    func testPublicThreadsForceAutoGenerateOff() async {
        let json = focalJSON.replacingOccurrences(of: #""privacy_level":"private","#, with: #""privacy_level":"public","#)
        let model = await loadedModel(json)
        XCTAssertTrue(model.isPublicThread)
        XCTAssertFalse(model.autoGenerateActive(true))
        XCTAssertTrue(model.showCraftBar(craftMode: false, autoGenerate: true))
    }

    func testAnEntryAwaitingAnotherNodesReplyHandsOffToIt() async {
        app.router.setPath([.thread(id: 10, awaitLLM: 55)], for: app.router.selectedTab)
        let model = await loadedModel(awaitLLM: 55)
        await model.start()
        // The entry stays (with the spinner) until the reply's node is fetched.
        XCTAssertEqual(app.router.path(for: app.router.selectedTab), [.thread(id: 10, awaitLLM: nil)])
        XCTAssertTrue(NodePrefetch.shared.isPending)
        let opened = await eventually {
            self.app.router.path(for: self.app.router.selectedTab) == [.thread(id: 10, awaitLLM: nil), .thread(id: 55, awaitLLM: 55)]
        }
        XCTAssertTrue(opened)
        XCTAssertFalse(NodePrefetch.shared.isPending)
        model.stop()
    }

    func testLLMResponseWaitsWhileAnotherNodeLoads() async {
        let model = await loadedModel()
        StubURLProtocol.install { request in
            var stub = StubResponse.json(200, "{}")
            if request.url?.path(percentEncoded: true) == "/api/nodes/9" { stub.chunkDelay = 0.5 }
            return stub
        }
        NodePrefetch.shared.open(9, app: app) {}
        XCTAssertTrue(NodePrefetch.shared.isPending)
        model.llmResponsePressed()
        try? await Task.sleep(nanoseconds: 200_000_000)
        XCTAssertFalse(calls.contains("POST /api/nodes/10/llm"), "a second reply started while another node loaded")
        XCTAssertFalse(model.llmRequesting)
    }

    func testPinRulesAndTitles() async {
        let model = await loadedModel()
        XCTAssertFalse(model.canPin)
        XCTAssertEqual(model.pinTitle, "Cannot pin a private node")
    }

    func testAudioGeneratedFromTheSpeakerMakesAnEditAskAboutRegenerating() async {
        let model = await loadedModel()
        let before = try? XCTUnwrap(model.node)
        XCTAssertEqual(before.map { model.target(focal: $0).hasTTS }, false)
        model.ttsGenerated()
        let after = try? XCTUnwrap(model.node)
        XCTAssertEqual(after.map { model.target(focal: $0).hasTTS }, true)
    }

    // MARK: Watching a pending reply (map D §5.5–5.6)

    private let pendingJSON = """
    {"id":77,"content":"[LLM response generation pending...]","node_type":"llm","llm_model":"gpt-6-luna",
     "llm_task_status":"pending","user":{"id":99,"username":"gpt-6-luna"},"parent_user_id":5,
     "privacy_level":"private","ai_usage":"chat","streaming_content":"So far",
     "ancestors":[{"id":10,"content":"entry","node_type":"user","user_id":5,"ai_usage":"chat","privacy_level":"private"}]}
    """

    private func watch(status: String) async -> ThreadModel {
        let pending = pendingJSON
        StubURLProtocol.install { request in
            switch request.url?.path(percentEncoded: true) ?? "" {
            case "/api/nodes/77": return .json(200, pending)
            case "/api/nodes/77/llm-status": return .json(200, status)
            default: return .json(200, "{}")
            }
        }
        let tab = app.router.selectedTab
        app.router.setPath([.thread(id: 10, awaitLLM: nil), .thread(id: 77, awaitLLM: 77)], for: tab)
        let model = ThreadModel(nodeId: 77, awaitLLM: 77, app: app)
        await model.start()
        return model
    }

    private func eventually(_ condition: @escaping () -> Bool) async -> Bool {
        for _ in 0..<40 {
            if condition() { return true }
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        return condition()
    }

    func testAPendingReplyShowsItsTextSoFar() async {
        let model = await watch(status: #"{"node_id":77,"status":"processing"}"#)
        XCTAssertTrue(model.isLLMPending)
        XCTAssertEqual(model.streamText, "So far")
        XCTAssertEqual(model.tabTitle, "Thinking…")
        model.stop()
    }

    func testACompletedReplyIsPatchedInPlace() async {
        let model = await watch(status: #"{"node_id":77,"status":"completed","content":"Final text","tool_calls_meta":[]}"#)
        let done = await eventually { model.node?.llmTaskStatus == .completed }
        XCTAssertTrue(done)
        XCTAssertEqual(model.node?.content, "Final text")
        XCTAssertEqual(app.router.path(for: app.router.selectedTab).count, 2)
        model.stop()
    }

    func testAReplyThatContinuesOpensTheNextNodeWithItsDataInHand() async {
        let next = pendingJSON.replacingOccurrences(of: #""id":77,"#, with: #""id":78,"#)
        let pending = pendingJSON
        StubURLProtocol.install { request in
            switch request.url?.path(percentEncoded: true) ?? "" {
            case "/api/nodes/77": return .json(200, pending)
            case "/api/nodes/78": return .json(200, next)
            case "/api/nodes/77/llm-status":
                return .json(200, #"{"node_id":77,"status":"completed","content":"Let me look.","continuation_node_id":78}"#)
            default: return .json(200, "{}")
            }
        }
        let tab = app.router.selectedTab
        app.router.setPath([.thread(id: 10, awaitLLM: nil), .thread(id: 77, awaitLLM: 77)], for: tab)
        let model = ThreadModel(nodeId: 77, awaitLLM: 77, app: app)
        await model.start()
        let opened = await eventually { self.app.router.path(for: tab).last == .thread(id: 78, awaitLLM: 78) }
        XCTAssertTrue(opened)
        model.stop()

        // The continuation's page takes the fetched node: no second request.
        let nextModel = ThreadModel(nodeId: 78, awaitLLM: 78, app: app)
        await nextModel.load()
        XCTAssertEqual(nextModel.node?.id, 78)
        XCTAssertEqual(calls.filter { $0 == "GET /api/nodes/78" }.count, 1)
        nextModel.stop()
    }

    func testAContinuationIsFollowed() async {
        let model = await watch(status: #"{"node_id":77,"status":"completed","continuation_node_id":78}"#)
        let followed = await eventually {
            self.app.router.path(for: self.app.router.selectedTab).last == .thread(id: 78, awaitLLM: 78)
        }
        XCTAssertTrue(followed)
        model.stop()
    }

    func testAFailedReplyToastsAndGoesBackToItsEntry() async {
        let model = await watch(status: #"{"node_id":77,"status":"failed","error":"Provider overloaded"}"#)
        let back = await eventually { self.app.router.path(for: self.app.router.selectedTab) == [.thread(id: 10, awaitLLM: nil)] }
        XCTAssertTrue(back)
        XCTAssertEqual(app.toasts.toasts.last?.message, "Provider overloaded")
        model.stop()
    }

    func testAFailedReplyWithoutTextSaysTaskFailed() async {
        let model = await watch(status: #"{"node_id":77,"status":"failed"}"#)
        let toasted = await eventually { self.app.toasts.toasts.last?.message == "Task failed" }
        XCTAssertTrue(toasted)
        model.stop()
    }

    /// Review M6: a node with 300 levels of replies below it opens.
    func testADeepThreadOpens() async {
        let model = await loadedModel(ModelDecodingTests.chain(depth: 300), id: 1)
        XCTAssertNil(model.pageError)
        XCTAssertEqual(model.node?.children.first?.id, 2)
    }

    func testChildRowsIndentOnlyWhenThereAreSiblings() throws {
        let children = try decode([TreeNode].self, """
        [{"id":1,"children":[{"id":2,"children":[]},{"id":3,"children":[{"id":4,"children":[]}]}]}]
        """)
        let rows = ChildRow.flatten(children)
        XCTAssertEqual(rows.map(\.id), ["n1", "n2", "s2", "n3", "n4"])
        XCTAssertEqual(rows.map(\.guides), [[false], [false, true], [false, true], [false, true], [false, true, false]])
    }
}

/// Port of `ModelSelector.test.js` `pickerOptions` plus the default rule.
final class ModelPickerTests: XCTestCase {
    private func models() throws -> [ModelInfo] {
        try decode([ModelInfo].self, """
        [{"id":"gpt-6-astra","name":"GPT-6 Astra","provider":"openai","featured":true,"read":false},
         {"id":"gpt-6-luna","name":"GPT-6 Luna","provider":"openai","featured":false,"read":true},
         {"id":"gpt-5.6-luna","name":"GPT-5.6 Luna","provider":"openai","featured":false,"read":true},
         {"id":"claude-opus-5.5","name":"Opus 5.5","provider":"anthropic","featured":true,"read":false},
         {"id":"claude-fable-5.1","name":"Fable 5.1","provider":"anthropic","featured":false,"read":false},
         {"id":"claude-opus-4.6","name":"Opus 4.6","provider":"anthropic","featured":true,"read":false}]
        """)
    }

    private func ids(_ options: ModelPickerOptions) -> [String] { options.allModels.map(\.id) }

    func testFeaturedModelsAnthropicFirstThenMore() throws {
        let o = ModelPickerOptions.make(models: try models(), selectedId: "claude-opus-4.6", purpose: .chat, expanded: false)
        XCTAssertEqual(ids(o), ["claude-opus-5.5", "claude-opus-4.6", "gpt-6-astra"])
        guard case .flat(_, let more) = o else { return XCTFail() }
        XCTAssertTrue(more)
    }

    func testANonFeaturedSelectionComesFirstOnce() throws {
        let o = ModelPickerOptions.make(models: try models(), selectedId: "claude-fable-5.1", purpose: .chat, expanded: false)
        XCTAssertEqual(ids(o), ["claude-fable-5.1", "claude-opus-5.5", "claude-opus-4.6", "gpt-6-astra"])
    }

    func testExpandedGroupsByProvider() throws {
        guard case .grouped(let groups) = ModelPickerOptions.make(models: try models(), selectedId: "claude-opus-4.6",
                                                                   purpose: .chat, expanded: true) else { return XCTFail() }
        XCTAssertEqual(groups.map(\.label), ["Anthropic", "OpenAI"])
        XCTAssertEqual(groups[1].models.map(\.id), ["gpt-6-astra", "gpt-6-luna", "gpt-5.6-luna"])
    }

    func testReadOffersOnlyReadModelsWithoutMore() throws {
        let o = ModelPickerOptions.make(models: try models(), selectedId: "gpt-6-luna", purpose: .read, expanded: false)
        XCTAssertEqual(ids(o), ["gpt-6-luna", "gpt-5.6-luna"])
        guard case .flat(_, let more) = o else { return XCTFail() }
        XCTAssertFalse(more)
    }

    func testSuggestionRules() throws {
        let all = try models()
        func suggestion(_ id: String, _ source: String) throws -> SuggestedModel {
            try decode(SuggestedModel.self, #"{"suggested_model":"\#(id)","source":"\#(source)"}"#)
        }
        // A read picker replaces a chat model with the read default.
        XCTAssertEqual(ModelPickerOptions.appliedSuggestion(models: all, suggestion: try suggestion("gpt-6-luna", "default"),
                                                            selected: "claude-opus-4.6", purpose: .read), "gpt-6-luna")
        // A deprecated preference is replaced.
        XCTAssertEqual(ModelPickerOptions.appliedSuggestion(models: all, suggestion: try suggestion("claude-opus-4.6", "default"),
                                                            selected: "claude-opus-5", purpose: .chat), "claude-opus-4.6")
        // An offered selection is kept over a non-thread default.
        XCTAssertNil(ModelPickerOptions.appliedSuggestion(models: all, suggestion: try suggestion("claude-opus-4.6", "user_preference"),
                                                          selected: "gpt-6-astra", purpose: .chat))
        // A thread predecessor always wins.
        XCTAssertEqual(ModelPickerOptions.appliedSuggestion(models: all, suggestion: try suggestion("claude-opus-4.6", "predecessor"),
                                                            selected: "gpt-6-astra", purpose: .chat), "claude-opus-4.6")
    }

    // MARK: Read-only models (`chat: false`, PR #404)

    /// `models()` plus the two read-only Read models, newest first within each provider.
    private func modelsWithReadOnly() throws -> [ModelInfo] {
        try decode([ModelInfo].self, """
        [{"id":"gpt-6.1-sol","name":"GPT-6.1 Sol","provider":"openai","featured":false,"read":true,"chat":false},
         {"id":"gpt-6-astra","name":"GPT-6 Astra","provider":"openai","featured":true,"read":false,"chat":true},
         {"id":"gpt-6-luna","name":"GPT-6 Luna","provider":"openai","featured":false,"read":true,"chat":true},
         {"id":"gpt-5.6-luna","name":"GPT-5.6 Luna","provider":"openai","featured":false,"read":true,"chat":true},
         {"id":"claude-sonnet-5.5","name":"Sonnet 5.5","provider":"anthropic","featured":false,"read":true,"chat":false},
         {"id":"claude-opus-5.5","name":"Opus 5.5","provider":"anthropic","featured":true,"read":false,"chat":true},
         {"id":"claude-fable-5.1","name":"Fable 5.1","provider":"anthropic","featured":false,"read":false,"chat":true},
         {"id":"claude-opus-4.6","name":"Opus 4.6","provider":"anthropic","featured":true,"read":false,"chat":true}]
        """)
    }

    func testOfferedModelsPerPurpose() throws {
        let all = try modelsWithReadOnly()
        XCTAssertEqual(ModelPickerOptions.offered(all, purpose: .read).map(\.id),
                       ["gpt-6.1-sol", "gpt-6-luna", "gpt-5.6-luna", "claude-sonnet-5.5"])
        XCTAssertEqual(ModelPickerOptions.offered(all, purpose: .chat).map(\.id),
                       ["gpt-6-astra", "gpt-6-luna", "gpt-5.6-luna", "claude-opus-5.5", "claude-fable-5.1", "claude-opus-4.6"])
        // A server without the flag: every model is a chat model.
        XCTAssertEqual(ModelPickerOptions.offered(try models(), purpose: .chat).count, try models().count)
    }

    func testChatPickerLeavesOutReadOnlyModelsEvenWhenSelected() throws {
        let all = try modelsWithReadOnly()
        let collapsed = ModelPickerOptions.make(models: all, selectedId: "claude-sonnet-5.5", purpose: .chat, expanded: false)
        XCTAssertEqual(ids(collapsed), ["claude-opus-5.5", "claude-opus-4.6", "gpt-6-astra"])
        guard case .grouped(let groups) = ModelPickerOptions.make(models: all, selectedId: "gpt-6.1-sol",
                                                                   purpose: .chat, expanded: true) else { return XCTFail() }
        XCTAssertEqual(groups.map(\.label), ["Anthropic", "OpenAI"])
        XCTAssertEqual(groups[0].models.map(\.id), ["claude-opus-5.5", "claude-fable-5.1", "claude-opus-4.6"])
        XCTAssertEqual(groups[1].models.map(\.id), ["gpt-6-astra", "gpt-6-luna", "gpt-5.6-luna"])
    }

    func testMoreModelsCountsOnlyChatModels() throws {
        // Every chat model is featured; the read-only ones must not add "More models…".
        let all = try decode([ModelInfo].self, """
        [{"id":"gpt-6.1-sol","name":"GPT-6.1 Sol","provider":"openai","featured":false,"read":true,"chat":false},
         {"id":"gpt-6-astra","name":"GPT-6 Astra","provider":"openai","featured":true,"read":false,"chat":true},
         {"id":"claude-sonnet-5.5","name":"Sonnet 5.5","provider":"anthropic","featured":false,"read":true,"chat":false},
         {"id":"claude-opus-5.5","name":"Opus 5.5","provider":"anthropic","featured":true,"read":false,"chat":true}]
        """)
        let o = ModelPickerOptions.make(models: all, selectedId: "claude-opus-5.5", purpose: .chat, expanded: false)
        XCTAssertEqual(ids(o), ["claude-opus-5.5", "gpt-6-astra"])
        guard case .flat(_, let more) = o else { return XCTFail() }
        XCTAssertFalse(more)
    }

    func testReadPickerOffersReadOnlyModels() throws {
        let o = ModelPickerOptions.make(models: try modelsWithReadOnly(), selectedId: "claude-sonnet-5.5",
                                        purpose: .read, expanded: false)
        XCTAssertEqual(ids(o), ["gpt-6.1-sol", "gpt-6-luna", "gpt-5.6-luna", "claude-sonnet-5.5"])
    }

    func testSuggestionRulesForReadOnlyModels() throws {
        let all = try modelsWithReadOnly()
        func suggestion(_ id: String, _ source: String) throws -> SuggestedModel {
            try decode(SuggestedModel.self, #"{"suggested_model":"\#(id)","source":"\#(source)"}"#)
        }
        // A chat picker (LLM Response, or the Account default with no node) replaces a
        // read-only selection with the server's suggestion, whatever its source.
        XCTAssertEqual(ModelPickerOptions.appliedSuggestion(models: all, suggestion: try suggestion("claude-opus-5.5", "default"),
                                                            selected: "claude-sonnet-5.5", purpose: .chat), "claude-opus-5.5")
        XCTAssertEqual(ModelPickerOptions.appliedSuggestion(models: all, suggestion: try suggestion("gpt-6-astra", "user_preference"),
                                                            selected: "gpt-6.1-sol", purpose: .chat), "gpt-6-astra")
        // The Read picker keeps a read-only selection the person picked there over a
        // non-thread default; one it did not pick follows the default, which is what a
        // Glean without a pick runs on (second review of PR 960).
        XCTAssertNil(ModelPickerOptions.appliedSuggestion(models: all, suggestion: try suggestion("gpt-6-luna", "default"),
                                                          selected: "gpt-6.1-sol", purpose: .read, picked: "gpt-6.1-sol"))
        XCTAssertEqual(ModelPickerOptions.appliedSuggestion(models: all, suggestion: try suggestion("gpt-6-luna", "default"),
                                                            selected: "gpt-6.1-sol", purpose: .read), "gpt-6-luna")
        // A chat model is still replaced in the Read picker.
        XCTAssertEqual(ModelPickerOptions.appliedSuggestion(models: all, suggestion: try suggestion("claude-sonnet-5.5", "default"),
                                                            selected: "claude-opus-5.5", purpose: .read), "claude-sonnet-5.5")
    }
}

final class SearchSnippetTests: XCTestCase {
    func testMarkRunsAreHighlightedAndOtherTagsDropped() {
        XCTAssertEqual(SearchSnippet.runs("the <mark>river</mark> bends <b>slowly</b> &amp; wide"), [
            .init(text: "the ", marked: false), .init(text: "river", marked: true),
            .init(text: " bends slowly & wide", marked: false),
        ])
        XCTAssertEqual(SearchSnippet.runs("a < b"), [.init(text: "a < b", marked: false)])
    }

    func testSearchResultDecodesNodesAndReferences() throws {
        let answer = try decode(SearchResponse.self, """
        {"results":[{"id":1,"preview":"p","node_type":"user","child_count":2,"score":0.83},
                    {"kind":"external","id":4,"source":"web_clip","author_handle":"Ann","title":"T"}],
         "total":2,"mode":"semantic"}
        """)
        XCTAssertEqual(answer.results.map(\.id), ["node-1", "external-4"])
        XCTAssertEqual(answer.results[1].sourceLabel, "Page")
        XCTAssertEqual(answer.results[1].authorLabel, "Ann")
    }
}
