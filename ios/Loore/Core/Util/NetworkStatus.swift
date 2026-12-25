import Foundation
import Network
import Observation

/// Online / offline, like the web's `useOnlineStatus` (`navigator.onLine`).
/// Forms disable Send while offline and say "You're offline".
@MainActor
@Observable
final class NetworkStatus {
    static let shared = NetworkStatus()
    /// Posted when the connection is back: what waits for it goes now.
    static let cameBack = Notification.Name("org.loore.app.NetworkStatus.cameBack")

    private(set) var isOnline = true {
        didSet { if isOnline && !oldValue { NotificationCenter.default.post(name: Self.cameBack, object: nil) } }
    }
    @ObservationIgnored private let monitor = NWPathMonitor()

    private init() {
        monitor.pathUpdateHandler = { [weak self] path in
            let online = path.status == .satisfied
            Task { @MainActor in self?.isOnline = online }
        }
        monitor.start(queue: DispatchQueue(label: "org.loore.app.network-status"))
    }
}
