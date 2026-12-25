import XCTest
@testable import Loore

/// The words of a recording come into a box that the person can already change (the web's
/// `lateWords.test.js`): what they changed stays, and nothing is lost, doubled or out of order.
final class SpokenTextTests: XCTestCase {
    private let heading = "# 2026-12-25 07:00:00 Voice note"
    private let had = "I walked to the river in the morning, before it rained.\n\n"
        + "Then I met an old friend, and we talked for an hour about the summer."
    private var first: String { had.components(separatedBy: "\n\n")[0] }
    private var second: String { had.components(separatedBy: "\n\n")[1] }
    /// `had` with a paragraph between its two.
    private var late: String { "\(first)\n\nNobody else was there.\n\n\(second)" }

    /// What the box has once `has` came in; `had` is what the recording had before the person made
    /// it `box`.
    private func put(_ has: String, into box: String, typed: String = "", had: String = "") -> (text: String, moved: Bool) {
        var spoken = SpokenText(after: typed)
        if !had.isEmpty { _ = spoken.put(had, into: typed) }
        let text = spoken.put(has, into: box)
        return (text, spoken.isMoved)
    }

    private func check(_ has: String, into box: String, typed: String = "", had: String = "", becomes text: String,
                       moved: Bool = false, _ what: String = "", line: UInt = #line) {
        let now = put(has, into: box, typed: typed, had: had)
        XCTAssertEqual(now.text, text, what, line: line)
        XCTAssertEqual(now.moved, moved, what, line: line)
    }

    func testNothingWasChangedInTheBox() {
        for (what, typed, had, has, becomes) in [
            ("the first words", "", "", "one", "one"),
            ("the first words, after a typed text", "Typed.", "", "one", "Typed.\n\none"),
            ("after a typed line that was ended", "Typed.\n", "", "one", "Typed.\n\none"),
            ("after a typed text with an empty line", "Typed.\n\n", "", "one", "Typed.\n\none"),
            ("the next words", "Typed.", "one", "one\n\ntwo", "Typed.\n\none\n\ntwo"),
            ("words between two others", "Typed.", "one\n\nthree", "one\n\ntwo\n\nthree", "Typed.\n\none\n\ntwo\n\nthree"),
            ("words before the first ones", "Typed.", "two", "one\n\ntwo", "Typed.\n\none\n\ntwo"),
            ("the same words again", "Typed.", "one", "one", "Typed.\n\none"),
            ("said twice", "", "Yes.\n\nYes.", "Yes.\n\nNo.\n\nYes.\n\nYes.", "Yes.\n\nNo.\n\nYes.\n\nYes."),
            ("the finished text with its heading", "Typed.", "one", "\(heading)\n\none\n\ntwo",
             "Typed.\n\n\(heading)\n\none\n\ntwo"),
            ("nothing was said", "", "", "\(heading)\n\n", "\(heading)\n\n"),
            ("another text than before", "Typed.", "one", "won\n\ntwo", "Typed.\n\nwon\n\ntwo"),
            ("no text at all any more", "Typed.", "one", "", "Typed.\n\none"),
        ] {
            let box = had.isEmpty ? typed : put(had, into: typed, typed: typed).text
            check(has, into: box, typed: typed, had: had, becomes: becomes, what)
        }
    }

    // MARK: The person changed the text

    func testACorrectionStaysAndTheNextWordsComeAfterTheText() {
        let box = had.replacingOccurrences(of: "river", with: "lake")
        check("\(had)\n\nIt was good.", into: box, had: had, becomes: "\(box)\n\nIt was good.")
        // Typed at the end, and before the first words came.
        check("\(had)\n\nNext.", into: "\(had) Typed on.\n", had: had, becomes: "\(had) Typed on.\n\nNext.")
        check("one", into: "Typed while I spoke.", becomes: "Typed while I spoke.\n\none")
        check("one", into: "Typed. And on.", typed: "Typed.", becomes: "Typed. And on.\n\none")
    }

    func testWordsBetweenTwoOthersComeToTheirPlace() {
        let changes: [(String, (String) -> String)] = [
            ("changed elsewhere", { "Before. \($0.replacingOccurrences(of: "summer", with: "winter")) After." }),
            ("changed right before it", { $0.replacingOccurrences(of: "before it rained", with: "before the rain") }),
            ("changed right after it", { $0.replacingOccurrences(of: "Then I met", with: "I met") }),
            ("typed right after it", { [second] in $0.replacingOccurrences(of: second, with: "And this. \(second)") }),
        ]
        for (what, change) in changes { check(late, into: change(had), had: had, becomes: change(late), what) }
    }

    func testTheyComeToTheEndWhenTheirPlaceCanNotBeTold() {
        for (what, box) in [
            ("changed on both sides", had.replacingOccurrences(of: "it rained", with: "the rain")
                .replacingOccurrences(of: "Then I", with: "I")),
            ("the empty line is gone", had.replacingOccurrences(of: "\n\n", with: " ")),
            ("a paragraph is gone", second), ("the place is there twice", "\(had)\n\n\(had)"),
        ] {
            check(late, into: box, had: had, becomes: "\(box)\n\nNobody else was there.", moved: true, what)
        }
        // Those for the end come after them.
        check("\(late)\n\nLast.", into: second, had: had, becomes: "\(second)\n\nNobody else was there.\n\nLast.", moved: true)
    }

    func testWordsBeforeTheFirstOnesComeAfterWhatWasTypedBefore() {
        let early = "Early.\n\n\(had)", corrected = had.replacingOccurrences(of: "I walked", with: "We walked")
        check(early, into: "Typed.\n\n\(corrected)", typed: "Typed.", had: had, becomes: "Typed.\n\nEarly.\n\n\(corrected)")
        // Also when that was changed, or they were; not both.
        check(early, into: "Typed again.\n\n\(had)", typed: "Typed.", had: had, becomes: "Typed again.\n\nEarly.\n\n\(had)")
        check(early, into: "Typed again.\n\nSo \(had)", typed: "Typed.", had: had,
              becomes: "Typed again.\n\nSo \(had)\n\nEarly.", moved: true)
    }

    func testAnEmptiedBoxGetsOnlyWhatComes() {
        check(late, into: "", typed: "Typed.", had: had, becomes: "Nobody else was there.")
        check("\(had)\n\nNext.", into: "Anew.", typed: "Typed.", had: had, becomes: "Anew.\n\nNext.")
    }

    func testTheHeadingStandsAboveItsWordsOrNowhere() {
        let has = "\(heading)\n\n\(had)", corrected = had.replacingOccurrences(of: "I walked", with: "We walked")
        check(has, into: corrected, had: had, becomes: "\(heading)\n\n\(corrected)")
        check(has, into: "Typed!\n\n\(corrected)", typed: "Typed.", had: had, becomes: "Typed!\n\n\(corrected)")
        check(has, into: "Typed.\n\n", typed: "Typed.", had: had, becomes: "Typed.\n\n")
        check(has, into: "", had: had, becomes: "")
    }

    func testATextThatIsAnotherOneIsOnlyAddedTo() {
        check("\(second)\n\nOther words.", into: "\(first) Typed.", had: had, becomes: "\(first) Typed.\n\nOther words.",
              moved: true)
    }

    /// Characters of several scalars, and a line break that becomes one with the next.
    func testLettersThatAreJoinedOnesAreCountedTheSame() {
        for (typed, gap) in [("Žluťoučký kůň 👩‍👩‍👧 e\u{301}.", "\n\n"), ("A line.\r", "\n\n"), ("A line.\r\n", "\n")] {
            let one = "Dítě 👍🏽 bylo rádo\r", three = "třetí 🇨🇿"
            var spoken = SpokenText(after: typed)
            let box = spoken.put("\(one)\n\n\(three)", into: typed)
            let text = spoken.put("\(one)\n\ndruhý\n\n\(three)\n\nčtvrtý", into: "👍🏽 \(box)!")
            let wanted = "👍🏽 \(typed)\(gap)\(one)\n\ndruhý\n\n\(three)!\n\nčtvrtý"
            XCTAssertEqual(Array(text.unicodeScalars), Array(wanted.unicodeScalars))
            XCTAssertFalse(spoken.isMoved)
        }
    }

    /// The recording goes on elsewhere after all: the box is as the person last left it.
    func testTheBoxWithoutTheRecording() {
        var text = SpokenText(after: "Typed.")
        XCTAssertFalse(text.hasWords)
        XCTAssertEqual(text.without(in: "Typed."), "Typed.")
        _ = text.put("One.", into: "Typed.")
        XCTAssertTrue(text.hasWords)
        XCTAssertEqual(text.without(in: "Typed.\n\nOne."), "Typed.")
        // Written on in it: nothing of that goes.
        XCTAssertEqual(text.without(in: "Typed.\n\nOne. Ask Jana."), "Typed.\n\nOne. Ask Jana.")
        XCTAssertTrue(text.isIn("Typed.\n\nOne. Ask Jana."))
        XCTAssertFalse(text.isIn("Typed."))
    }

    func testTheCaretStaysAtItsLetter() {
        let had = "jedna 👍🏽\n\ntři", box = "Typed.\n\n\(had)"
        var spoken = SpokenText(after: "Typed.")
        XCTAssertEqual(spoken.put(had, into: "Typed."), box)
        XCTAssertEqual(spoken.caret(3), 3, "before what came")
        let whole = spoken.put("nula\n\njedna 👍🏽\n\ndvě\n\ntři\n\nčtyři", into: box) as NSString
        for words in ["Typ", "jed", "👍🏽", "tř", "tři"] {
            let place = NSMaxRange((box as NSString).range(of: words))
            XCTAssertTrue(whole.substring(to: spoken.caret(place)).hasSuffix(words), words)
        }
        // At the end of the text it is before what comes.
        XCTAssertEqual(spoken.caret((box as NSString).length), whole.range(of: "\n\nčtyři").location)
    }

    /// Paragraphs come in any order, and the person changes the box in between.
    func testWhateverComesWhenNothingIsLostDoubledOrOutOfOrder() {
        var changedRuns = 0, placed = 0
        for seed in 1...600 as ClosedRange<UInt64> {
            var random = SomeNumbers(seed: seed)
            func upTo(_ count: Int) -> Int { Int.random(in: 0..<count, using: &random) }
            func chance(_ of: Double) -> Bool { Double.random(in: 0..<1, using: &random) < of }
            let typed = ["", "Typed before.", "Typed before.\n", "Typed\n\n"][upTo(4)]
            let said = (0..<(2 + upTo(6))).map { "[\($0)] \(String(repeating: "some words said here ", count: upTo(4)))\($0)." }
            var there: Set<Int> = []
            var spoken = SpokenText(after: typed)
            var box = typed
            var changes = 0
            while there.count < said.count {
                if !box.isEmpty, chance(0.5) {
                    // The person types something, or puts it over a piece of the text.
                    let at = upTo(box.count + 1), end = chance(0.7) ? at : min(box.count, at + upTo(60))
                    box = "\(box.prefix(at))<\(changes)>\(box.dropFirst(end))"
                    changes += 1
                    continue
                }
                let come = said.indices.filter { !there.contains($0) && chance(0.4) }
                there.formUnion(come)
                let wasMoved = spoken.isMoved
                let whole = spoken.put(said.indices.filter(there.contains).map { said[$0] }.joined(separator: "\n\n"), into: box)
                // Each letter of the box is there, in the same order.
                let letters = Array(whole.utf16)
                XCTAssertTrue(box.utf16.enumerated().allSatisfy { letters[spoken.caret($0 + 1) - 1] == $1 }, "\(seed)")
                for one in come { XCTAssertEqual(whole.components(separatedBy: "[\(one)]").count, 2, "\(seed): \(one)") }
                if let first = come.first, first < there.max()!, changes > 0, !spoken.isMoved || wasMoved { placed += 1 }
                box = whole
            }
            if changes > 0 { changedRuns += 1 } else {
                let start = typed.isEmpty ? "" : typed.trimmingCharacters(in: .newlines) + "\n\n"
                XCTAssertEqual(box, start + said.joined(separator: "\n\n"), "\(seed)")
            }
            if !spoken.isMoved {
                // Those that the person typed nothing over.
                let order = said.indices.compactMap { box.range(of: "[\($0)]")?.lowerBound }
                XCTAssertEqual(order, order.sorted(), "\(seed)")
            }
        }
        // The runs were of the kind that is asked about.
        XCTAssertGreaterThan(changedRuns, 300)
        XCTAssertGreaterThan(placed, 50)
    }
}

/// The same numbers each time (SplitMix64).
private struct SomeNumbers: RandomNumberGenerator {
    var seed: UInt64

    mutating func next() -> UInt64 {
        seed &+= 0x9E37_79B9_7F4A_7C15
        var number = seed
        number = (number ^ (number >> 30)) &* 0xBF58_476D_1CE4_E5B9
        number = (number ^ (number >> 27)) &* 0x94D0_49BB_1331_11EB
        return number ^ (number >> 31)
    }
}
