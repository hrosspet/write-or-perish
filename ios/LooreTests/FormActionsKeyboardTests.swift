import XCTest
import UIKit
@testable import Loore

/// The Beta walk of 2026-12-12: in Write New Entry and a thread's reply form
/// the keyboard covered Send, Discard, Record and Upload. The form now moves
/// its row above the keyboard (KeyboardActions.swift); these are its sums. The
/// moves themselves were checked in the simulator (iPhone 17, iOS 26.3): Write
/// New Entry, a thread's reply form and Text mode.
final class FormActionsKeyboardTests: XCTestCase {
    /// The numbers seen in the simulator: the keyboard's top at 539 points, the
    /// row's bottom at 559 when the keyboard came up.
    func testTheRowMovesWhenTheKeyboardCoversIt() {
        XCTAssertTrue(FormActionsReveal.needed(actionsBottom: 559, keyboardTop: 539), "under the keyboard")
        XCTAssertTrue(FormActionsReveal.needed(actionsBottom: 538, keyboardTop: 539), "touching it")
        XCTAssertFalse(FormActionsReveal.needed(actionsBottom: 527, keyboardTop: 539), "above it, with room")
        XCTAssertFalse(FormActionsReveal.needed(actionsBottom: 559, keyboardTop: nil), "no keyboard")
        XCTAssertFalse(FormActionsReveal.needed(actionsBottom: 0, keyboardTop: 539), "not laid out yet")
    }

    /// The scroll view's own keyboard edge need not be the keyboard's drawn top
    /// (it lay 20 points lower): a scroll that left the row touching grows the
    /// room below the row by what was missing, so the next one leaves `space`.
    func testTheRoomBelowTheRowGrowsByWhatWasMissing() {
        let next = FormActionsReveal.nextStrip(current: FormActionsReveal.firstStrip, actionsBottom: 539, keyboardTop: 539)
        XCTAssertEqual(next, FormActionsReveal.firstStrip + FormActionsReveal.space, accuracy: 0.01)
        XCTAssertEqual(FormActionsReveal.nextStrip(current: 30, actionsBottom: 500, keyboardTop: 539), 30,
                       "never smaller")
        XCTAssertEqual(FormActionsReveal.nextStrip(current: 100, actionsBottom: 800, keyboardTop: 539),
                       FormActionsReveal.maxStrip, "a scroll view that cannot move further stops growing it")
    }

    func testTheKeyboardsTopComesFromItsNotification() {
        func note(_ frame: CGRect?) -> Notification {
            Notification(name: UIResponder.keyboardDidShowNotification, object: nil,
                         userInfo: frame.map { [UIResponder.keyboardFrameEndUserInfoKey: $0] })
        }
        XCTAssertEqual(FormActionsReveal.keyboardTop(note(CGRect(x: 0, y: 539, width: 402, height: 335)),
                                                     screenHeight: 874), 539)
        XCTAssertNil(FormActionsReveal.keyboardTop(note(CGRect(x: 0, y: 874, width: 402, height: 335)),
                                                   screenHeight: 874), "below the screen: hidden")
        XCTAssertNil(FormActionsReveal.keyboardTop(note(CGRect(x: 0, y: 874, width: 402, height: 0)),
                                                   screenHeight: 874))
        XCTAssertNil(FormActionsReveal.keyboardTop(note(nil), screenHeight: 874))
    }

    func testEachFormsRowHasItsOwnScrollTarget() {
        final class Form {}
        let a = Form(), b = Form()
        XCTAssertNotEqual(NodeFormActionsID(form: ObjectIdentifier(a)), NodeFormActionsID(form: ObjectIdentifier(b)))
        XCTAssertEqual(NodeFormActionsID(form: ObjectIdentifier(a)), NodeFormActionsID(form: ObjectIdentifier(a)))
    }
}
