import XCTest
@testable import Loore

/// The issue card says, before "Create issue" is pressed, that the issue is
/// filed in the public repository and shows the person's Loore username.
final class IssueCardNoticeTests: XCTestCase {
    func testTheNoticeSaysPublicUsernameAndCheckTheText() {
        let notice = ProposalCard.issuePublicNotice
        XCTAssertEqual(notice, "This issue will be public on GitHub and will show your Loore username. Check that the text has nothing private in it.")
    }
}
