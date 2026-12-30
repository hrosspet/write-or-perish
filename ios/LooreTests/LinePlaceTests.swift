import SwiftUI
import XCTest
@testable import Loore

/// After Stop the line stands where the live conversation had it.
@MainActor
final class LinePlaceTests: XCTestCase {
    func testTheLineStaysWhereTheConversationHadIt() {
        // The page of an iPhone 11: the conversation's line is in the middle between 44 and 8.
        let page: CGFloat = 690
        let live = 44 + (page - 44 - 8) / 2
        for above in [60.0, 130, 200] as [CGFloat] { // what Loore says grows upwards
            let line = above + 84
            let top = LinePlace.top(page: page, content: line + 84 + 220, line: line)
            XCTAssertEqual(top + line, live)
        }
    }

    func testRecordStaysInView() {
        // An iPhone SE: what is below the line needs a little more than half of the page.
        let top = LinePlace.top(page: 510, content: 500, line: 233)
        XCTAssertEqual(top + 500 - LinePlace.margin, 510)
        XCTAssertLessThan(top + 233, 273, "above the conversation's place")
        // Longer than the page: from its beginning, and it scrolls.
        XCTAssertEqual(LinePlace.top(page: 510, content: 800, line: 300), 0)
    }

    /// Loore's words come before the line's place: they push it down while Record stays in view.
    func testTheRoomForTheWords() {
        func page(_ page: CGFloat, _ words: CGFloat) -> (line: CGFloat, recordEnds: CGFloat) {
            let isLow = page < 600
            let line = 40 + words + 20 + (isLow ? 62 : 84)
            let record = line + (isLow ? 62 + 8 + 97 + 16 : 84 + 8 + 97 + 32) + 56
            let top = LinePlace.top(page: page, content: record + 40, line: line)
            return (top + line, top + record)
        }
        // iPhone 11: six lines and the note leave the line where the conversation had it.
        XCTAssertEqual(page(690, 6 * 27 + 30).line, 363)
        // More push it down, and at most so far that Record is in view.
        let full = WordsRoom<EmptyView>.height(page: 690, above: .player)
        XCTAssertGreaterThan(page(690, full).line, 363)
        XCTAssertEqual(page(690, full).recordEnds, 690 - 12)
        XCTAssertEqual(page(510, WordsRoom<EmptyView>.height(page: 510, above: .player)).recordEnds, 510 - 12)
        // On its side there is no such room: three lines, and the page scrolls.
        XCTAssertEqual(WordsRoom<EmptyView>.height(page: 260, above: .player), 82)
    }

    /// The smallest iPhone with the largest text: the words stand there whole.
    func testTheLargestTextIsNotCut() {
        let text = String(repeating: "I'm noting how it began. ", count: 8)
        func height(_ size: DynamicTypeSize, limited: Bool) -> CGFloat {
            let words = ClosingWords(isNoting: true, text: text, above: limited ? .player : nil)
                .environment(\.voicePageHeight, 510).environment(\.dynamicTypeSize, size)
            let host = UIHostingController(rootView: words)
            return host.sizeThatFits(in: CGSize(width: 327, height: 10_000)).height
        }
        XCTAssertEqual(height(.accessibility5, limited: true), height(.accessibility5, limited: false), accuracy: 1)
        XCTAssertGreaterThan(height(.accessibility5, limited: true), 510)
        XCTAssertLessThanOrEqual(height(.large, limited: true), 138, "else they scroll, and Record stays")
    }

    func testWithoutTheLineItIsInTheMiddle() {
        XCTAssertEqual(LinePlace.top(page: 600, content: 400, line: nil), 100)
        XCTAssertEqual(LinePlace.top(page: 600, content: 700, line: nil), 0)
    }

    /// The page itself: the line's place reaches the layout through the content around it.
    func testThePlaceReachesThePage() {
        var line: CGFloat = 0
        let page = LinePlace(height: 690) {
            VStack(spacing: 0) {
                Text("Loore is noting this down.").padding(.bottom, 20)
                Color.clear.frame(height: 168).liveLine(at: 84)
                    .background(GeometryReader { place in
                        Color.clear.onAppear { line = place.frame(in: .named("page")).midY }
                    })
                Color.clear.frame(height: 150)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 40)
        }
        .coordinateSpace(name: "page")
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 414, height: 690))
        window.rootViewController = UIHostingController(rootView: page.ignoresSafeArea())
        window.isHidden = false
        window.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.2))
        XCTAssertEqual(line, 363, accuracy: 0.5)
        window.isHidden = true
    }
}
