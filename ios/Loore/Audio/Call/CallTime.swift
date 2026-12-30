import Foundation

/// The time of a live call, and what waits for it. One clock for all of its
/// parts, so that the tests can run whole calls in simulated time.
@MainActor
protocol CallTime: AnyObject {
    /// Milliseconds since 1970, never going back.
    var now: Double { get }
    @discardableResult
    func after(_ ms: Double, _ then: @escaping @MainActor () -> Void) -> CallTimer
}

@MainActor
final class CallTimer {
    private(set) var isCancelled = false
    func cancel() { isCancelled = true }
}

/// Something that is known later (a request's answer, a cut of the recording).
/// Who asks when it is known already gets it at once.
@MainActor
final class CallLater<Value> {
    private var value: Value?
    private var waiting: [@MainActor (Value) -> Void] = []

    init() {}
    init(_ value: Value) { self.value = value }
    var isKnown: Bool { value != nil }

    /// The first value counts.
    func set(_ new: Value) {
        guard value == nil else { return }
        value = new
        let told = waiting
        waiting = []
        told.forEach { $0(new) }
    }

    func then(_ take: @escaping @MainActor (Value) -> Void) {
        if let value { take(value) } else { waiting.append(take) }
    }
}

@MainActor
extension CallTime {
    /// `then`, when all of them are known, or after `ms`.
    func within(_ ms: Double, _ all: [CallLater<Bool>], _ then: @escaping @MainActor () -> Void) {
        let isDone = CallLater<Bool>()
        isDone.then { _ in then() }
        var left = all.count
        if left == 0 { return isDone.set(true) }
        let timer = after(ms) { isDone.set(false) }
        for one in all {
            one.then { _ in
                left -= 1
                guard left == 0 else { return }
                timer.cancel()
                isDone.set(true)
            }
        }
    }

    /// Again and again until cancelled.
    func every(_ ms: Double, _ act: @escaping @MainActor () -> Void) -> CallTimer {
        let timer = CallTimer()
        func next() {
            after(ms) {
                guard !timer.isCancelled else { return }
                act()
                if !timer.isCancelled { next() }
            }
        }
        next()
        return timer
    }
}

@MainActor
final class RealCallTime: CallTime {
    /// Goes on while the phone sleeps, and doesn't jump when its date is set.
    private let start = Date().timeIntervalSince1970 * 1000 - RealCallTime.uptime

    private static var uptime: Double { Double(clock_gettime_nsec_np(CLOCK_MONOTONIC)) / 1_000_000 }

    var now: Double { (start + Self.uptime).rounded(.down) }

    func after(_ ms: Double, _ then: @escaping @MainActor () -> Void) -> CallTimer {
        let timer = CallTimer()
        DispatchQueue.main.asyncAfter(deadline: .now() + ms / 1000) {
            MainActor.assumeIsolated {
                if !timer.isCancelled { then() }
            }
        }
        return timer
    }
}
