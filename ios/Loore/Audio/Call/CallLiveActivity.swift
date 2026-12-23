import ActivityKit
import Foundation
import os

/// The live call as a Live Activity (the counterpart of `VoiceLiveActivity`
/// for a call, not a recording turn). Requested when a call starts, updated on
/// every change of state, ended with the call.
@MainActor
final class CallLiveActivity {
    typealias State = CallActivityAttributes.ContentState

    private var activity: Activity<CallActivityAttributes>?
    private var state: State?
    private var refreshing: Task<Void, Never>?
    private var updating: Task<Void, Never>?
    private let log = Logger(subsystem: "org.loore.app", category: "call-activity")

    // INTRODUCED HEURISTICS: an app that iOS has closed can't take its activity away.
    // It says "The call is over" when nothing has come from the app for this long.
    private static let staleAfter = 5.0 * 60
    private static let refreshEvery: UInt64 = 60
    /// Of the about five seconds a closing app has; the last words take up to three.
    private static let closingWait = 1.0

    private func content(_ state: State) -> ActivityContent<State> {
        ActivityContent(state: state, staleDate: Date().addingTimeInterval(Self.staleAfter))
    }

    func start(_ state: State) {
        guard #available(iOS 18.0, *), activity == nil,
              ActivityAuthorizationInfo().areActivitiesEnabled else { return }
        do {
            activity = try Activity.request(attributes: CallActivityAttributes(), content: content(state))
            self.state = state
            refreshing = Task { [weak self] in
                while true {
                    try? await Task.sleep(nanoseconds: Self.refreshEvery * 1_000_000_000)
                    guard !Task.isCancelled, let self else { return }
                    self.update()
                }
            }
        } catch {
            log.error("Live Activity request failed: \(String(describing: error), privacy: .public)")
        }
    }

    /// Only what has changed: iOS counts the updates.
    func sync(_ state: State) {
        guard activity != nil, state != self.state else { return }
        self.state = state
        update()
    }

    private func update() {
        guard #available(iOS 18.0, *), let activity, let state else { return }
        let content = content(state)
        updating = Task { await activity.update(content) }
    }

    /// Until the card shows what was said last: a button's intent waits for it, as
    /// iOS draws the card again when the intent returns.
    func isShown() async { await updating?.value }

    func end() {
        guard #available(iOS 18.0, *) else { return }
        guard let current = activity else { return }
        activity = nil
        refreshing?.cancel()
        Task { await current.end(nil, dismissalPolicy: .immediate) }
    }

    /// iOS closes the app: waited for here, on the main thread, as nothing runs once
    /// this returns.
    func endNow() {
        guard #available(iOS 18.0, *), let current = activity else { return }
        activity = nil
        refreshing?.cancel()
        let isGone = DispatchSemaphore(value: 0)
        Task.detached {
            await current.end(nil, dismissalPolicy: .immediate)
            isGone.signal()
        }
        _ = isGone.wait(timeout: .now() + Self.closingWait)
    }

    /// Activities a killed app left behind.
    func endLeftovers() {
        guard #available(iOS 18.0, *) else { return }
        let current = activity?.id
        Task {
            for leftover in Activity<CallActivityAttributes>.activities where leftover.id != current {
                await leftover.end(nil, dismissalPolicy: .immediate)
            }
        }
    }
}

/// Where the call's Live Activity buttons land (their `perform` runs here, in
/// the app). `CallController` sets the handler while a call is on; `AudioCenter`
/// sets a fallback that ends a call left over from a killed app.
@MainActor
enum CallActivityCommands {
    static var handler: ((CallActivityCommand) async -> Void)?

    static func run(_ command: CallActivityCommand) async {
        guard let handler else {
            if #available(iOS 18.0, *) {
                for leftover in Activity<CallActivityAttributes>.activities {
                    await leftover.end(nil, dismissalPolicy: .immediate)
                }
            }
            return
        }
        await handler(command)
    }
}
