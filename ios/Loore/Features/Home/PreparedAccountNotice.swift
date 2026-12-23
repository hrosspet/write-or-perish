import SwiftUI

/// "Loore started your account from your public tweets…" (web
/// `PreparedAccountNotice`; Peter, 15 December 2026: "yes pls" to "one sentence
/// shown once to such a person, saying that Loore started their account from
/// their public tweets and that they can remove them on the Account page").
/// Home shows it to an account Loore prepared ahead of its owner, whose owner
/// got no letter (an invited person "was already told in the invitation
/// letter"), once, as it shows `EmptyAccountNotice`: the server's
/// `prepared_account_notice` says whether, and what Loore drafted, which picks
/// the sentence; the server is told when it is shown, this phone keeps the same
/// mark, and "Got it" closes it. "Account" opens the Account screen, where
/// "Delete all my content" is. The two notices never come together: this one
/// needs pre-filled entries, the other no entries at all.
struct PreparedAccountNotice: View {
    @Environment(AppState.self) private var app
    /// Decided when Home first shows: the server stops saying so once it is
    /// shown, and the note stays until Home goes or the person closes it.
    @State private var notice: PreparedNotice?
    @State private var decided = false

    var body: some View {
        Group {
            if let notice {
                VStack(alignment: .leading, spacing: 12) {
                    Text(PrefillText.preparedNotice(notice))
                        .font(LooreFont.body)
                        .foregroundStyle(LooreColor.textSecondary)
                        .lineSpacing(4)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("home.preparedNotice.text")
                    HStack(spacing: 24) {
                        Button(PrefillText.preparedLink) { app.open(.account(anchor: nil)) }
                            .buttonStyle(.looreLink)
                            .accessibilityIdentifier("home.preparedNotice.account")
                        Button(PrefillText.preparedDismiss) { self.notice = nil }
                            .buttonStyle(.looreLink)
                            .accessibilityIdentifier("home.preparedNotice.dismiss")
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .looreCard(padding: 16)
                .frame(maxWidth: 560)
                .padding(.bottom, 24)
                .accessibilityIdentifier("home.preparedNotice")
            }
        }
        .onAppear { decide() }
    }

    private func decide() {
        guard !decided else { return }
        decided = true
        guard let shown = Self.shows(app) else { return }
        notice = shown
        Self.tellServer(app)
    }

    /// What Home shows now, or nil; when it shows, it is marked seen on this
    /// phone.
    static func shows(_ app: AppState, defaults: UserDefaults = .standard) -> PreparedNotice? {
        guard let user = app.user, let notice = user.preparedAccountNotice,
              !seenHere(user.id, defaults: defaults) else { return nil }
        markSeen(user.id, defaults: defaults)
        return notice
    }

    /// Shown once on this phone too (the web keeps the same mark), so Home
    /// built again before the user is read again does not bring it back.
    static func seenKey(_ account: Int?) -> String { "preparedNoticeSeen.\(account ?? 0)" }

    static func seenHere(_ account: Int?, defaults: UserDefaults = .standard) -> Bool {
        defaults.bool(forKey: seenKey(account))
    }

    static func markSeen(_ account: Int?, defaults: UserDefaults = .standard) {
        defaults.set(true, forKey: seenKey(account))
    }

    /// Shown once: `POST /api/dashboard/prepared-notice`. Not recorded
    /// (offline): this phone's mark holds.
    static func tellServer(_ app: AppState) {
        let api = app.api
        Task { let _: EmptyResponse? = try? await api.post(APIPath.preparedNotice) }
    }
}
