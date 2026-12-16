import XCTest
@testable import Loore

// Peter, 2026-12-14: "account ai usage None means no AI requests go out". While the
// account's Default AI usage is None the writing form offers no Chat or Train, a new
// entry is None, an entry already marked Chat or Train keeps and shows its mark, and
// nothing that would start a request is on. An account that allows AI is unchanged.

@MainActor
final class AccountAIOffTests: StubbedAppTestCase {
    private func signIn(aiUsage: String) throws {
        let json = """
        {"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"plan":"alpha","craft_mode":true,
         "default_privacy_level":"private","default_ai_usage":"\(aiUsage)","voice_mode_enabled":true,"timezone":"UTC"}
        """
        app.useForTesting(api: app.api, user: try decode(CurrentUser.self, json))
    }

    private func newEntry() -> NodeFormModel {
        NodeFormModel(config: NodeFormConfig(parentId: nil, allowAgenticPrompt: true), app: app, defaults: defaults)
    }

    func testTheSentenceIsTheServers() {
        XCTAssertEqual(AccountAI.offMessage,
                       "Your account's AI usage is set to None, so nothing is sent to an AI. "
                       + "You can change this on your Account page.")
        XCTAssertTrue(AccountAI.off(.off))
        XCTAssertFalse(AccountAI.off(.chat))
        XCTAssertFalse(AccountAI.off(.train))
        XCTAssertFalse(AccountAI.off(nil))
    }

    func testTheSelectorOffersNoChatOrTrainButKeepsAMark() {
        let values = { (current: AIUsage) in
            PrivacySelectorView.offeredAIOptions(trainRefused: false, accountAIOff: true, current: current).map(\.0)
        }
        XCTAssertEqual(values(.off), [.off])
        XCTAssertEqual(values(.chat), [.off, .chat])
        XCTAssertEqual(values(.train), [.off, .train])
        XCTAssertEqual(PrivacySelectorView.offeredAIOptions(trainRefused: false).map(\.0), [.off, .chat, .train])
    }

    func testANewEntryIsNoneAndNothingStartsARequest() throws {
        try signIn(aiUsage: "none")
        // Nothing is remembered from an earlier entry any more (PR 912): the
        // account's None alone decides.
        let model = newEntry()
        XCTAssertTrue(model.accountAIOff)
        XCTAssertEqual(model.aiUsage, .off)
        XCTAssertFalse(model.aiOn)
        XCTAssertFalse(model.showsAgenticToggles)
        XCTAssertEqual(model.audioDisabledReason, NodeFormModel.aiOffReasonAccount)
    }

    func testAnEntryMarkedChatKeepsItsMarkAndSendsNothing() throws {
        try signIn(aiUsage: "none")
        var config = NodeFormConfig(parentId: nil)
        config.edit = .init(nodeId: 7, initialContent: "older entry", initialPrivacy: .private, initialAIUsage: .chat)
        let model = NodeFormModel(config: config, app: app, defaults: defaults)
        XCTAssertEqual(model.aiUsage, .chat)
        XCTAssertFalse(model.aiOn)
        XCTAssertEqual(model.audioDisabledReason, NodeFormModel.aiOffReasonAccount)
    }

    /// A reply keeps its thread's setting while the account is None (nothing is
    /// sent then), so the thread works again once the account allows AI.
    func testAReplyKeepsItsThreadsSetting() async throws {
        try signIn(aiUsage: "none")
        StubURLProtocol.install { request in
            switch (request.httpMethod ?? "", request.url?.path(percentEncoded: true) ?? "") {
            case ("GET", "/api/nodes/7"):
                return .json(200, #"{"id":7,"content":"p","privacy_level":"private","ai_usage":"chat","reply_ai_usage":"chat"}"#)
            case ("GET", "/api/drafts/"): return .json(404, #"{"error":"No draft"}"#)
            default: return .json(200, "{}")
            }
        }
        let model = NodeFormModel(config: NodeFormConfig(parentId: 7), app: app, defaults: defaults)
        await model.start()
        XCTAssertEqual(model.aiUsage, .chat)
        XCTAssertFalse(model.aiOn, "nothing is sent while the account is None")
    }

    func testAnAccountThatAllowsAIIsUnchanged() throws {
        try signIn(aiUsage: "chat")
        let model = newEntry()
        XCTAssertFalse(model.accountAIOff)
        XCTAssertEqual(model.aiUsage, .chat)
        XCTAssertTrue(model.aiOn)
        XCTAssertTrue(model.showsAgenticToggles)
    }
}
