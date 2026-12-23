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
    private let log = Logger(subsystem: "org.loore.app", category: "call-activity")

    var isShowing: Bool { activity != nil }

    func start(_ state: State) {
        guard #available(iOS 18.0, *), activity == nil,
              ActivityAuthorizationInfo().areActivitiesEnabled else { return }
        do {
            activity = try Activity.request(attributes: CallActivityAttributes(),
                                            content: ActivityContent(state: state, staleDate: nil))
        } catch {
            log.error("Live Activity request failed: \(String(describing: error), privacy: .public)")
        }
    }

    func sync(_ state: State) {
        guard #available(iOS 18.0, *), let activity else { return }
        Task { await activity.update(ActivityContent(state: state, staleDate: nil)) }
    }

    func end() {
        guard #available(iOS 18.0, *) else { return }
        guard let current = activity else { return }
        activity = nil
        Task { await current.end(nil, dismissalPolicy: .immediate) }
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
