import Observation
import SwiftUI

/// One line on Home when the other person wrote in a thread of two (one that
/// Loore opened), until the thread has been opened (web `HomeThreadLine`). No
/// count, and nothing for an ordinary shared entry. The server marks the thread
/// as opened when its page is fetched, so nothing is sent from here.
struct HomeThreadLine: View {
    @Environment(AppState.self) private var app
    @Environment(\.scenePhase) private var scenePhase
    @State private var model = HomeThreadLineModel()

    var body: some View {
        let on = app.capabilities.circlesEnabled
        // A stack, so that there is a view to ask from while there is no line.
        VStack(spacing: 0) {
            if on, let line = model.line {
                // One line, or "Open" under the sentence when they do not fit
                // side by side (a long name, large text).
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 0) { content(line) }
                    VStack(spacing: 0) { content(line) }
                }
                .frame(maxWidth: 520)
                .padding(.bottom, 12)
            }
        }
        // When Home comes on the screen, and when the app comes back to it.
        .task(id: on && scenePhase == .active) {
            if on, scenePhase == .active { await model.load(app) }
        }
        .onDisappear { model.homeLeft() }
    }

    @ViewBuilder private func content(_ line: LineOnHomeAnswer.Line) -> some View {
        Text(CirclesWording.wroteToYou(line.username))
            .font(LooreFont.sans(15.2, .light))
            .foregroundStyle(LooreColor.textSecondary)
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityIdentifier("home.threadLine.text")
        Button { model.open(app) } label: {
            Text(CirclesWording.openLabel)
                .font(LooreFont.sans(15.2, .light))
                .foregroundStyle(LooreColor.accent)
                .padding(.horizontal, 8)
                .frame(minWidth: 44, minHeight: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("home.threadLine.open")
    }
}

@MainActor
@Observable
final class HomeThreadLineModel {
    private(set) var line: LineOnHomeAnswer.Line?
    @ObservationIgnored private var opened = false

    /// Without an answer Home stays as it is; the entry is still under "Shared
    /// with you". Circles off: the server has no such route, so it is not asked.
    func load(_ app: AppState) async {
        guard app.capabilities.circlesEnabled else { return }
        guard let answer = try? await app.api.get(APIPath.circlesLineOnHome, as: LineOnHomeAnswer.self),
              !Task.isCancelled else { return }
        line = answer.line
        opened = false
    }

    func open(_ app: AppState) {
        guard let line else { return }
        opened = true
        NodePrefetch.shared.openThread(line.nodeId, app: app)
    }

    /// Back from the thread, Home does not show the old line until the server's answer.
    func homeLeft() {
        if opened { line = nil }
    }
}
