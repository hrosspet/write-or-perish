import XCTest
@testable import Loore

/// The words around deleting (A.243), the same as the web's
/// `DeleteConfirmDialog.test.js`.
final class DeleteWordsTests: XCTestCase {
    func testAnEntryAndAReplyAreCalledByTheirNames() {
        XCTAssertEqual(DeleteWords.title(isReply: false), "Delete this entry?")
        XCTAssertEqual(DeleteWords.title(isReply: true), "Delete this reply?")
        XCTAssertEqual(DeleteWords.onlyThis(isReply: false),
                       "The replies stay, and they may repeat what it said. The entry shows as deleted.")
    }

    func testOtherPeopleAreNamedOnlyWhereTheyCanReadAlong() throws {
        XCTAssertEqual(DeleteWords.withReplies(othersReply: false), "Yours and Loore's.")
        XCTAssertEqual(DeleteWords.withReplies(othersReply: true), "Yours and Loore's. What other people wrote stays.")
        XCTAssertEqual(DeleteWords.threadBody(othersReply: false),
                       "Everything you wrote in it is deleted, and so are Loore's replies.")

        func tree(_ json: String) throws -> [TreeNode] {
            try JSONDecoder().decode([TreeNode].self, from: Data(json.utf8))
        }
        let loores = try tree(#"[{"id":2,"node_type":"llm","user_id":90,"children":[]}]"#)
        XCTAssertFalse(DeleteWords.othersMayReply(privacy: .private, replies: loores, me: 1))
        XCTAssertTrue(DeleteWords.othersMayReply(privacy: .public, me: 1))
        XCTAssertTrue(DeleteWords.othersMayReply(privacy: .circles, me: 1))
        // It was public once, and somebody answered below Loore's reply.
        let somebody = try tree(#"[{"id":2,"node_type":"llm","user_id":90,"children":[{"id":3,"node_type":"user","user_id":5}]}]"#)
        XCTAssertTrue(DeleteWords.othersMayReply(privacy: .private, replies: somebody, me: 1))
        // Under a private entry a reply of mine is public: others can answer it.
        let open = try tree(#"[{"id":2,"node_type":"llm","user_id":90,"children":[{"id":3,"node_type":"user","user_id":1,"privacy_level":"public"}]}]"#)
        XCTAssertTrue(DeleteWords.othersMayReply(privacy: .private, replies: open, me: 1))
    }

    /// An ancestor comes without its replies; the page holds the ones that lead
    /// to the entry it shows.
    func testAnAncestorIsJudgedByWhatThePageHoldsBelowIt() throws {
        func page(_ last: String) throws -> NodeDetail {
            try JSONDecoder().decode(NodeDetail.self, from: Data(#"""
            {"id":3,"content":"x","node_type":"user","user":{"id":1,"username":"ines"},"children":[],\#(last),
             "ancestors":[{"id":1,"node_type":"user","user_id":1,"privacy_level":"private"},
                          {"id":2,"node_type":"llm","llm_model":"m","user_id":90,"privacy_level":"private"}]}
            """#.utf8))
        }
        let shut = try page(#""privacy_level":"private""#)
        XCTAssertFalse(DeleteWords.othersMayReply(to: shut.ancestors[0], on: shut, me: 1))
        let open = try page(#""privacy_level":"public""#)
        XCTAssertTrue(DeleteWords.othersMayReply(to: open.ancestors[0], on: open, me: 1))
        XCTAssertFalse(DeleteWords.othersMayReply(to: open.ancestors[0], on: nil, me: 1))
    }

    func testTheLogsDialogs() throws {
        func card(_ json: String) throws -> LogCard { try JSONDecoder().decode(LogCard.self, from: Data(json.utf8)) }
        let own = try card(#"{"id":1,"thread_root_id":1,"preview":"","privacy_level":"private"}"#)
        let pinned = try card(#"{"id":5,"thread_root_id":1,"preview":"","privacy_level":"public"}"#)
        let elsewhere = try card(#"{"id":7,"thread_root_id":7,"preview":"","privacy_level":"public","can_rename":false}"#)
        XCTAssertEqual(DeleteWords.logMode(own, among: [own, elsewhere]), .thread(othersReply: false))
        XCTAssertEqual(DeleteWords.logMode(own, among: [own, pinned]), .thread(othersReply: true))
        XCTAssertEqual(DeleteWords.logMode(elsewhere, among: [own, elsewhere]), .pinned)
        XCTAssertEqual(DeleteWords.pinnedBody,
                       "This reply and everything below it is deleted, yours and Loore's. What other people wrote stays.")
    }

    func testTheNoteSaysWhatElseWent() {
        XCTAssertEqual(DeleteWords.note(scheduled: 1, promptDeleted: false), "Deleted.")
        XCTAssertEqual(DeleteWords.note(scheduled: 2, promptDeleted: false), "Deleted, with 1 reply.")
        XCTAssertEqual(DeleteWords.note(scheduled: 2, promptDeleted: true), "Deleted, with the system prompt.")
        XCTAssertEqual(DeleteWords.note(scheduled: 5, promptDeleted: true), "Deleted, with 3 replies and the system prompt.")
    }
}

/// An edit is saved, it goes to nobody (A.243).
@MainActor
final class SaveButtonTests: StubbedAppTestCase {
    func testAnEditIsSavedAndAReplyIsSent() {
        let edit = NodeFormModel(config: NodeFormConfig(edit: .init(nodeId: 9, initialContent: "Nets again tomorrow.")),
                                 app: app, defaults: defaults)
        XCTAssertEqual(edit.sendLabel, "Save")
        edit.loading = true
        XCTAssertEqual(edit.sendLabel, "Saving...")
        XCTAssertEqual(NodeFormModel(config: NodeFormConfig(parentId: 12), app: app, defaults: defaults).sendLabel, "Send")
    }
}
