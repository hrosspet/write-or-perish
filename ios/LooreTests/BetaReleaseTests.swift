import XCTest
@testable import Loore

final class BetaReleaseTests: XCTestCase {
    /// The waiting list's words (web PR 883, Peter, 2026-12-14): no date, no
    /// "It shouldn't be long", and for an account without an email address no
    /// promise to write.
    func testTheWaitingScreenSaysItIsTheWaitingList() {
        XCTAssertEqual(WaitingListText.title, "You are on the waiting list")
        XCTAssertEqual(WaitingListText.body(hasEmail: true),
                       "Loore is open by invitation for now. We will write to you when a place opens.")
        XCTAssertEqual(WaitingListText.body(hasEmail: false),
                       "Loore is open by invitation for now. Sign in again later to see whether a place has opened.")
        XCTAssertEqual(WaitingListText.nextSteps, [
            "You'll get a warm welcome with everything you need to begin.",
            "Start journaling — by text or voice — and let your lore unfold.",
        ])
        for text in [WaitingListText.title, WaitingListText.body(hasEmail: true), WaitingListText.body(hasEmail: false)]
            + WaitingListText.nextSteps {
            for gone in ["part of this now", "shouldn't be long", "opens on", "December"] {
                XCTAssertFalse(text.contains(gone), "\(text) says \(gone)")
            }
        }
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
