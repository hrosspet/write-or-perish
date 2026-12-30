import XCTest
@testable import Loore

/// An answer that the person spoke over (docs/LIVE-CALL.md): the server's two parts,
/// and what the cards make of them.
final class InterruptedAnswerTests: XCTestCase {
    private let parts = #"{"said":"You could tell her","line":"You spoke here. Loore didn't say the rest:","rest":"on *Sunday*."}"#

    func testEveryShapeOfAnEntryCarriesIt() throws {
        let node = try decode(NodeDetail.self, #"""
            {"id":3,"content":"You could tell her on *Sunday*.","node_type":"llm","interrupted":\#(parts),
             "ancestors":[{"id":1,"content":"Hm.","node_type":"llm","interrupted":\#(parts)},
                          {"id":2,"content":"Hello.","node_type":"user"}],
             "children":[{"id":4,"content":"Hm.","node_type":"llm","interrupted":\#(parts)}]}
            """#)
        XCTAssertEqual(node.interrupted?.said, "You could tell her")
        XCTAssertEqual(node.interrupted?.rest, "on *Sunday*.")
        XCTAssertEqual(node.content, "You could tell her on *Sunday*.", "for copying, editing and reading aloud")
        XCTAssertNotNil(node.ancestors[0].interrupted)
        XCTAssertNil(node.ancestors[1].interrupted)
        XCTAssertNotNil(node.children[0].interrupted)
        let status = try decode(LLMStatus.self, #"{"node_id":3,"status":"completed","content":"Hm.","interrupted":\#(parts)}"#)
        XCTAssertEqual(status.interrupted, node.interrupted)
        // Any other answer has none, or null.
        XCTAssertNil(try decode(LLMStatus.self, #"{"node_id":3,"status":"completed","interrupted":null}"#).interrupted)
    }

    func testAQuoteCarriesIt() throws {
        let quotes = try decode(ResolvedQuotes.self, #"""
            {"has_quotes":true,"external_quotes":{},"quotes":{"4":{"id":4,"content":"Hm.","interrupted":\#(parts)}}}
            """#)
        XCTAssertEqual(quotes.quotes[4]?.interrupted?.said, "You could tell her")
    }

    func testACardShowsWhatWasSaidAndOpensToTheRest() {
        let said = InterruptedAnswer(said: "You could tell her", line: "You spoke here. Loore didn't say the rest:",
                                     rest: "on Sunday.")
        var card = BubbleData(id: 3, content: "You could tell her on Sunday.", interrupted: said)
        XCTAssertEqual(card.text, "You could tell her")
        XCTAssertTrue(card.canExpand)
        XCTAssertEqual(said.name, "You spoke here. Loore didn't say the rest")

        card.interrupted = InterruptedAnswer(said: "", line: "You spoke before Loore did. It would have said:",
                                             rest: "You could tell her on Sunday.")
        XCTAssertEqual(card.text, "You spoke before Loore did.")
        card.interrupted = InterruptedAnswer(said: "", line: "Loore didn't say this:", rest: "On Sunday.")
        XCTAssertEqual(card.text, "Loore didn't say this.")
        card.interrupted = nil
        XCTAssertEqual(card.text, "You could tell her on Sunday.")
        XCTAssertFalse(card.canExpand)
    }
}
