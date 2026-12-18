import XCTest
@testable import Loore

/// The Prompts page's `editable` (the web's `PromptDetailPage`): the first
/// letters' reflection prompt is read only for the founder, who reads its
/// template, and editable for the invited person, whose own filled prompt it
/// is (Peter, 2026-12-18). Loore's version of it ("cohort") is the person's
/// default.
final class PromptEditableTests: XCTestCase {
    private let decoder = APIClient.makeDecoder()

    private func envelope(_ json: String) throws -> PromptEnvelope {
        try decoder.decode(PromptEnvelope.self, from: Data(json.utf8))
    }

    func testEditableIsReadAndAbsentMeansEditable() throws {
        let readOnly = try envelope(#"{"prompt": {"id": 3, "prompt_key": "cohort_first_reflection", "title": "First reflection", "content": "The template.", "generated_by": "cohort", "version_number": 1, "editable": false}}"#)
        XCTAssertFalse(readOnly.prompt.editable)
        let hers = try envelope(#"{"prompt": {"id": 4, "prompt_key": "cohort_first_reflection", "title": "First reflection", "content": "Her prompt.", "generated_by": "user", "version_number": 2, "editable": true}}"#)
        XCTAssertTrue(hers.prompt.editable)
        // A server from before the field: every prompt is editable, as before.
        let older = try envelope(#"{"prompt": {"prompt_key": "textmode", "content": "Text mode."}}"#)
        XCTAssertTrue(older.prompt.editable)
    }

    func testLooresVersionOfTheReflectionPromptReadsAsDefault() {
        XCTAssertEqual(PromptDetailView.label("cohort"), "default")
        XCTAssertEqual(PromptDetailView.label("default"), "default")
        XCTAssertEqual(PromptDetailView.label("user"), "edited manually")
        XCTAssertEqual(PromptDetailView.label("revert"), "reverted")
    }
}
