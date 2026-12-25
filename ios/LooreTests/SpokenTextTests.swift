import XCTest
@testable import Loore

/// What a person writes in the box while a recording's text comes in stays; the recording's goes after it.
final class SpokenTextTests: XCTestCase {
    func testTheRecordingsTextFollowsWhatStoodInTheBox() {
        var empty = SpokenText(after: "")
        XCTAssertEqual(empty.put("One.", into: ""), "One.")
        XCTAssertEqual(empty.put("One. Two.", into: "One."), "One. Two.")

        var typed = SpokenText(after: "Typed.")
        XCTAssertEqual(typed.put("", into: "Typed."), "Typed.")
        XCTAssertEqual(typed.put("One.", into: "Typed."), "Typed.\n\nOne.")
        XCTAssertEqual(typed.put("One. Two.", into: "Typed.\n\nOne."), "Typed.\n\nOne. Two.")
    }

    /// Untouched, the box shows the newest text, whatever changed in it.
    func testAnUntouchedBoxShowsTheTextAsItIsNow() {
        var text = SpokenText(after: "")
        XCTAssertEqual(text.put("One three", into: ""), "One three")
        XCTAssertEqual(text.put("One two three", into: "One three"), "One two three")
        XCTAssertEqual(text.put("Another", into: "One two three"), "Another")
    }

    func testWhatIsTypedMeanwhileStaysAndTheNextPieceComesAfterIt() {
        var text = SpokenText(after: "")
        _ = text.put("One.", into: "")
        let typed = "One. Ask Jana."
        XCTAssertEqual(text.put("One. Two.", into: typed), "One. Ask Jana.\n\nTwo.")
        XCTAssertEqual(text.put("One. Two. Three.", into: "One. Ask Jana.\n\nTwo."), "One. Ask Jana.\n\nTwo. Three.")
        // And once more.
        XCTAssertEqual(text.put("One. Two. Three. Four.", into: "One. Ask Jana.\n\nTwo. Three. Tomorrow. "),
                       "One. Ask Jana.\n\nTwo. Three. Tomorrow.\n\nFour.")
    }

    func testTypedBeforeTheFirstPiece() {
        var text = SpokenText(after: "")
        XCTAssertEqual(text.put("One.", into: "Typed."), "Typed.\n\nOne.")
        XCTAssertEqual(text.put("One. Two.", into: "Typed.\n\nOne."), "Typed.\n\nOne. Two.")
    }

    /// A word corrected further up: the sentence goes on without a break.
    func testACorrectedWordStays() {
        var text = SpokenText(after: "")
        _ = text.put("I met Yana at the old mill and", into: "")
        XCTAssertEqual(text.put("I met Yana at the old mill and we talked", into: "I met Jana at the old mill and"),
                       "I met Jana at the old mill and we talked")
        XCTAssertEqual(text.put("I met Yana at the old mill and we talked.\nLater", into: "I met Jana at the old mill and we talked"),
                       "I met Jana at the old mill and we talked.\nLater")
    }

    /// Emptied, by hand or with "Discard draft": only what comes from then on.
    func testAnEmptiedBoxGetsOnlyWhatIsNew() {
        var text = SpokenText(after: "Typed.")
        _ = text.put("One.", into: "Typed.")
        XCTAssertEqual(text.put("One. Two.", into: ""), "Two.")
    }

    /// The last answer has nothing new.
    func testNothingNewLeavesTheBoxAsItIs() {
        var text = SpokenText(after: "")
        _ = text.put("One.", into: "")
        XCTAssertEqual(text.put("One.", into: "One. Typed.  "), "One. Typed.  ")
    }

    /// A piece from the middle that came late goes after a changed box, and nothing is there twice.
    func testALatePieceComesAfterAChangedBox() {
        var text = SpokenText(after: "")
        _ = text.put("One. Three.", into: "")
        XCTAssertEqual(text.put("One. Two. Three.", into: "One. Three. Typed."), "One. Three. Typed.\n\nTwo.")
        XCTAssertEqual(text.put("One. Two. Three. Four.", into: "One. Three. Typed.\n\nTwo."),
                       "One. Three. Typed.\n\nTwo. Four.")
    }

    /// Words in the place of a note that they were missing, or put differently: rather twice than lost.
    func testWordsInThePlaceOfOthersAreAdded() {
        var noted = SpokenText(after: "")
        _ = noted.put("One. [missing] Three.", into: "")
        XCTAssertEqual(noted.put("One. Two. Three.", into: "One. [missing] Three. Typed."),
                       "One. [missing] Three. Typed.\n\nTwo.")
        var changed = SpokenText(after: "")
        _ = changed.put("One. To. Three.", into: "")
        XCTAssertEqual(changed.put("One. Two. Three. Four.", into: "One. To. Three. Typed."),
                       "One. To. Three. Typed.\n\nTwo. Three. Four.")
    }

    /// The recording goes on elsewhere after all: the box is as the person last left it.
    func testTheBoxWithoutTheRecording() {
        var text = SpokenText(after: "Typed.")
        XCTAssertEqual(text.without(in: "Typed."), "Typed.")
        _ = text.put("One.", into: "Typed.")
        XCTAssertEqual(text.without(in: "Typed.\n\nOne."), "Typed.")
        // Written on in it: nothing of that goes.
        XCTAssertEqual(text.without(in: "Typed.\n\nOne. Ask Jana."), "Typed.\n\nOne. Ask Jana.")
        _ = text.put("One. Two.", into: "Typed.\n\nOne. Ask Jana.")
        XCTAssertEqual(text.without(in: "Typed.\n\nOne. Ask Jana.\n\nTwo."), "Typed.\n\nOne. Ask Jana.")
    }
}
