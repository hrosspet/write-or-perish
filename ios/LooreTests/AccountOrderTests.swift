import XCTest
@testable import Loore

// The order of Account's settings (web AccountPage.order.test.js). Peter,
// 2026-12-15: "Privacy and AI usage settings should be together. There is
// now Glean settings in between". The rows are drawn in `AccountSetting.order`.

final class AccountOrderTests: XCTestCase {
    func testPrivacyAndAIUsageStandTogetherWithGleanAfterThem() {
        XCTAssertEqual(AccountSetting.order, [
            .model, .voice, .backgroundTasks, .privacy, .aiUsage, .circles, .glean, .externalReferences, .publicSharing,
            .tweetSeed, .craftMode, .aiPreferences,
        ])
    }

    func testEverySettingIsDrawnOnce() {
        XCTAssertEqual(Set(AccountSetting.order).count, AccountSetting.allCases.count)
        XCTAssertEqual(AccountSetting.order.count, AccountSetting.allCases.count)
    }
}
