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

@MainActor
extension CallTime {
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
