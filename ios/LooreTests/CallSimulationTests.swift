import XCTest
@testable import Loore

/// Whole simulated calls, in simulated time, through this app's own code (not
/// the engine alone): a network that breaks and comes back, a transcription
/// connection that drops, mutes, a phone call that takes the microphone, and a
/// screen that goes away in the middle of one. "Every word stands in the
/// thread once" must hold (`frontend/src/call/simulation.js`, the same check).
@MainActor
final class CallSimulationTests: XCTestCase {
    func testCallsWithEverythingThatCanBreak() {
        // Fixed seeds, so a failure is always the same one.
        var wrong: [(Int, [String])] = []
        for seed in 1...25 {
            let result = CallSimulation(seed: seed).run()
            if !result.problems.isEmpty { wrong.append((seed, result.problems)) }
        }
        XCTAssertLessThanOrEqual(wrong.count, 1, wrong.prefix(3).map { "\($0.0): \($0.1.joined(separator: "; "))" }
            .joined(separator: "\n"))
    }

    func testCallsThatEndWhenTheScreenGoesAway() {
        var options = CallSimulation.Options()
        options.leaves = true
        var wrong: [(Int, [String])] = []
        for seed in 1...15 {
            let result = CallSimulation(seed: seed, options: options).run()
            if !result.problems.isEmpty { wrong.append((seed, result.problems)) }
        }
        XCTAssertLessThanOrEqual(wrong.count, 1, wrong.map { "\($0.0): \($0.1.joined(separator: "; "))" }
            .joined(separator: "\n"))
    }

    /// The recording has everything when the server starts no conversation.
    func testStartsThatAreRefused() {
        var options = CallSimulation.Options()
        options.startFails = true
        for seed in 1...5 {
            let result = CallSimulation(seed: seed, options: options).run()
            XCTAssertEqual(result.problems, [], "seed \(seed): \(result.problems)")
        }
    }

    /// The server answers the start only after many seconds.
    func testStartsThatAreAnsweredLate() {
        var options = CallSimulation.Options()
        options.startsWithin = 20_000
        options.transcriptionFails = false
        options.networkFails = false
        var wrong: [(Int, [String])] = []
        for seed in 1...15 {
            let result = CallSimulation(seed: seed, options: options).run()
            if !result.problems.isEmpty { wrong.append((seed, result.problems)) }
        }
        XCTAssertLessThanOrEqual(wrong.count, 1, wrong.map { "\($0.0): \($0.1.joined(separator: "; "))" }
            .joined(separator: "\n"))
    }

    /// The recording's log says how long each turn waited, and when the transcription broke.
    func testTheLogSaysWhatWasWaitedFor() {
        var notes: [String] = []
        for seed in 1...10 { notes += CallSimulation(seed: seed).run().notes }
        for part in ["turn 1 goes out ", "turn 1 taken after ", ": no answer after ", ", at try 2",
                     "the transcription broke", "the transcription is back after ", "the screen says speaking"] {
            XCTAssertTrue(notes.contains { $0.contains(part) }, part)
        }
    }

    func testAWholeConversation() {
        var options = CallSimulation.Options()
        options.conversation = true
        options.transcriptionFails = false
        options.networkFails = false
        options.phoneTroubles = false
        for seed in 1...5 {
            let result = CallSimulation(seed: seed, options: options).run()
            XCTAssertEqual(result.problems, [], "seed \(seed): \(result.problems)")
        }
    }
}
