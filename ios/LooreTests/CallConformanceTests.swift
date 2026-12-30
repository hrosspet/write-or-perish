import XCTest
@testable import Loore

/// The web's rules of a live call, replayed against this app's port of them
/// (`frontend/src/call/conformance/*.json`, recorded by `recorder.js`). When
/// the web's rules change, its own recording test fails until it is made
/// again; when it changes and this app isn't updated, these fail.
final class CallConformanceTests: XCTestCase {
    private func recorded(_ name: String) throws -> Data { try fixture(name) }

    func testTheRules() throws {
        let json = try CallConformance.json(recorded("rules"))
        XCTAssertEqual(json["slowStartText"] as? String, CallRules.slowStartText)
        let different = CallConformance.rules(json["rules"] as? CallConformance.JSON ?? [:])
        XCTAssertEqual(different, [], different.prefix(5).joined(separator: "\n"))
        // The web's own tests of its rules, one call each.
        let calls = json["calls"] as? [CallConformance.JSON] ?? []
        XCTAssertGreaterThan(calls.count, 100)
        let wrong = CallConformance.engine(calls)
        XCTAssertEqual(wrong, [], wrong.prefix(5).joined(separator: "\n"))
    }

    func testTheWords() throws {
        let (compared, different) = CallConformance.words(try CallConformance.json(recorded("words")))
        XCTAssertGreaterThan(compared, 800)
        XCTAssertEqual(different, [], different.prefix(5).joined(separator: "\n"))
    }

    func testTheVoice() throws {
        let different = CallConformance.voice(try CallConformance.json(recorded("voice")))
        XCTAssertEqual(different, [], different.prefix(5).joined(separator: "\n"))
    }

    func testAfterStop() throws {
        let cases = try CallConformance.json(recorded("closing"))["closings"] as? [CallConformance.JSON] ?? []
        XCTAssertGreaterThan(cases.count, 9)
        let different = CallConformance.closings(cases)
        XCTAssertEqual(different, [], different.prefix(5).joined(separator: "\n"))
    }

    func testTheEngine() throws {
        let json = try CallConformance.json(recorded("calls"))
        let calls = json["calls"] as? [CallConformance.JSON] ?? []
        XCTAssertGreaterThan(calls.count, 15)
        let different = CallConformance.engine(calls)
        XCTAssertEqual(different, [], different.prefix(5).joined(separator: "\n"))
    }
}
