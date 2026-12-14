import SwiftUI

/// "Your Loore is new and empty." (web `EmptyAccountNotice`, A.202; Peter, 14
/// December 2026: "We should just inform them that their account is fresh new
/// and invite them to import their ChatGPT / Claude archives, twitter archives,
/// etc."). Home shows it to an account the server says has no entries at all
/// (`empty_account_notice`), once: the server is told when it is shown, and the
/// person can close it. "Import" opens the app's Import screen (More → Import
/// data). Nothing about prices or buying.
struct EmptyAccountNotice: View {
    @Environment(AppState.self) private var app
    /// Decided when Home first shows: the server stops saying so once it is shown.
    @State private var open: Bool?

    var body: some View {
        Group {
            if open == true {
                HStack(alignment: .top, spacing: 10) {
                    VStack(alignment: .leading, spacing: 10) {
                        Text(PrefillText.emptyNotice)
                            .font(LooreFont.body)
                            .foregroundStyle(LooreColor.textSecondary)
                            .lineSpacing(4)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("home.emptyNotice.text")
                        Button(PrefillText.emptyNoticeLink) { app.open(.importData) }
                            .buttonStyle(.looreLink)
                            .accessibilityIdentifier("home.emptyNotice.import")
                    }
                    Spacer(minLength: 0)
                    Button {
                        open = false
                    } label: {
                        Image(systemName: "xmark")
                            .font(.system(size: 13, weight: .regular))
                            .foregroundStyle(LooreColor.textMuted)
                            .frame(width: 28, height: 28)
                            .contentShape(Rectangle())
                    }
                    .accessibilityLabel("Close")
                    .accessibilityIdentifier("home.emptyNotice.close")
                }
                .looreCard(padding: 16)
                .frame(maxWidth: 560)
                .padding(.bottom, 24)
                .accessibilityIdentifier("home.emptyNotice")
            }
        }
        .onAppear { decide() }
    }

    private func decide() {
        guard open == nil else { return }
        let account = app.user?.id
        let shows = app.user?.emptyAccountNotice == true && !Self.seenHere(account)
        open = shows
        if shows {
            Self.markSeen(account)
            Self.tellServer(app)
        }
    }

    /// Shown once on this phone too (the web keeps the same mark), so Home
    /// built again before the user is read again does not bring it back.
    static func seenKey(_ account: Int?) -> String { "emptyNoticeSeen.\(account ?? 0)" }

    static func seenHere(_ account: Int?, defaults: UserDefaults = .standard) -> Bool {
        defaults.bool(forKey: seenKey(account))
    }

    static func markSeen(_ account: Int?, defaults: UserDefaults = .standard) {
        defaults.set(true, forKey: seenKey(account))
    }

    /// Shown once: `POST /api/dashboard/empty-notice`. Not recorded (offline):
    /// shown again at the next visit, which is harmless.
    static func tellServer(_ app: AppState) {
        let api = app.api
        Task { let _: EmptyResponse? = try? await api.post(APIPath.emptyNotice) }
    }
}
