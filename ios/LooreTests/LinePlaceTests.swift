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
        let top = LinePlace.top(page: 510, content: 490, line: 233)
        XCTAssertEqual(top + 490 - LinePlace.margin, 510)
        // Longer than the page: from its beginning, and it scrolls.
        XCTAssertEqual(LinePlace.top(page: 510, content: 800, line: 300), 0)
    }

    /// Longer words scroll in the room above the line.
    func testTheRoomForTheWords() {
        // iPhone SE, playing: with the words' room full, Record's lower edge is at the page's.
        let words = WordsRoom<EmptyView>.height(page: 510, above: .player)
        let content = 40 + words + 20 + 124 + 8 + 97 + 16 + 56 + 40
        XCTAssertEqual(LinePlace.top(page: 510, content: content, line: 40 + words + 20 + 62) + content - 28, 510, accuracy: 0.5)
        // Larger phones: the line stays in its place under full words.
        for below in [ClosingWords.Below.record, .player] {
            let words = WordsRoom<EmptyView>.height(page: 690, above: below)
            XCTAssertEqual(LinePlace.top(page: 690, content: 600, line: 40 + words + 20 + 84) + 40 + words + 20 + 84, 363)
        }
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
