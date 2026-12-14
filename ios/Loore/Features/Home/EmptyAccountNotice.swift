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
        .task { await decide() }
    }

    private func decide() async {
        guard open == nil else { return }
        let shows = await Self.shows(app)
        open = shows
        if shows { Self.tellServer(app) }
    }

    /// Whether Home shows it now; when it does, it is marked seen on this
    /// phone. While the user the app holds says the account is empty, the
    /// user is read again first: it may be older than an entry written since
    /// (an answer to the first question, a reply, a Voice turn), and the
    /// server's "no entries" is the one that holds now (review of PR 920). A
    /// read that fails keeps what the app had.
    static func shows(_ app: AppState, defaults: UserDefaults = .standard) async -> Bool {
        guard let before = app.user, before.emptyAccountNotice, !seenHere(before.id, defaults: defaults) else {
            return false
        }
        await app.loadUser()
        guard let user = app.user, user.id == before.id, user.emptyAccountNotice,
              !seenHere(user.id, defaults: defaults) else { return false }
        markSeen(user.id, defaults: defaults)
        return true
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
