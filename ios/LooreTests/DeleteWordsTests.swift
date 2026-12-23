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
