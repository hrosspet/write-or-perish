import XCTest
@testable import Loore

final class BetaReleaseTests: XCTestCase {
    func testWaitingTextSaysBetaAndNamesNoDate() {
        let text = BetaRelease.waitingText
        XCTAssertTrue(text.hasPrefix("Thank you for signing up for the Loore Beta."))
        XCTAssertTrue(text.hasSuffix("they deserve as they begin."))
        XCTAssertFalse(text.contains("Alpha"))
        XCTAssertFalse(text.contains("opens on"))
        XCTAssertFalse(text.contains("December"))
    }

    /// The Welcome screen's sentence (BETA_WORDING, the user's `beta_wording`):
    /// unchanged while the setting is off, Beta once it is on.
    func testWelcomeSentenceSaysAlphaWhileTheSettingIsOff() {
        XCTAssertEqual(
            WelcomeView.introText(betaWording: false),
            "You're one of the first people here. This is an alpha — things are raw, evolving, alive. Your experience and your feedback shape what Loore becomes.")
    }

    func testWelcomeSentenceSaysBetaWhenTheSettingIsOn() {
        XCTAssertEqual(
            WelcomeView.introText(betaWording: true),
            "You're one of the first people here. Loore is in Beta — still changing. Your experience and your feedback shape what Loore becomes.")
    }

    func testTheUserCarriesTheSettingAndAnOlderServerMeansOff() throws {
        XCTAssertTrue(try decode(CurrentUser.self, #"{"id": 1, "beta_wording": true}"#).betaWording)
        XCTAssertFalse(try decode(CurrentUser.self, #"{"id": 1, "beta_wording": false}"#).betaWording)
        XCTAssertFalse(try decode(CurrentUser.self, #"{"id": 1}"#).betaWording)
        XCTAssertFalse(try decode(CurrentUser.self, #"{"id": 1, "beta_wording": null}"#).betaWording)
    }
}
