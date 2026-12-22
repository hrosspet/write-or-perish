import SwiftUI

/// "Your Loore is new and empty." (web `EmptyAccountNotice`, A.202; Peter, 14
/// December 2026: "We should just inform them that their account is fresh new
/// and invite them to import their ChatGPT / Claude archives, twitter archives,
/// etc."). Home shows it to an account the server says has no entries at all
/// (`empty_account_notice`), once: the phone is marked and the server told when the dialog is on screen, and the
/// person can close it. "Import" opens the app's Import screen (More → Import
/// data). Nothing about prices or buying.
///
/// A dialog since 17 December 2026 (Peter: "the card's text is good, but it
/// should be a modal, instead"), the app's dialog card (`LooreDialogCard`, as
/// the free period's dialog): the card's first sentence as its title, the rest
/// as its text, "Import" and "Not now"; a tap beside the card is "Not now". It
/// waits while another modal of the app is on screen (`waits`). Applied to
/// Home with `.modifier(EmptyAccountNotice())`.
@MainActor
struct EmptyAccountNotice: ViewModifier {
    @Environment(AppState.self) private var app
    /// Decided when Home first shows (after the start, at the next visit): the
    /// server stops saying so once it is shown.
    @State private var open: Bool?
    /// No other modal for a moment (`clearDelay`): a cover presented while a
    /// sheet is still closing does not show.
    @State private var clear = false
    /// "Import" was chosen: the Import screen opens once the dialog is gone.
    @State private var importChosen = false

    /// How long the dialog waits after the last other modal went (a sheet's
    /// closing animation is about 0.35 s), and at first.
    static let clearDelay: Duration = .milliseconds(450)

    func body(content: Content) -> some View {
        let waiting = Self.waits(app)
        let shown = open == true && clear && !waiting
        return content
            .task { await decide() }
            // Marked and told only now that the dialog is on screen: closing the
            // app while the Terms wait must not use the notice up.
            .task(id: shown) { if shown { Self.present(app) } }
            .task(id: waiting) {
                guard !waiting else {
                    clear = false
                    return
                }
                try? await Task.sleep(for: Self.clearDelay)
                if !Task.isCancelled { clear = true }
            }
            .looreDialog(isPresented: Binding(get: { shown }, set: { if !$0 { open = false } })) {
                EmptyAccountDialog(
                    onImport: {
                        importChosen = true
                        open = false
                    },
                    onNotNow: { open = false }
                )
                .onDisappear {
                    guard importChosen else { return }
                    importChosen = false
                    app.open(.importData)
                }
            }
    }

    private func decide() async {
        guard open == nil else { return }
        open = await Self.decide(app)
    }

    /// Nil: not over the Home an uninvited person lands on right after starting
    /// their free days, which asks them their first question (as on the web).
    /// The next visit to Home decides, if they still have no entries.
    static func decide(_ app: AppState, defaults: UserDefaults = .standard) async -> Bool? {
        if app.takeHomeAfterStart() { return nil }
        return await shows(app, defaults: defaults)
    }

    /// The dialog is on screen: marked seen on this phone, and the server is
    /// told, once (a dialog that goes and comes back does not tell again).
    static func present(_ app: AppState, defaults: UserDefaults = .standard) {
        let account = app.user?.id
        guard !seenHere(account, defaults: defaults) else { return }
        markSeen(account, defaults: defaults)
        tellServer(app)
    }

    /// Another modal of the app is on screen: the Terms (drawn over the tabs,
    /// which a cover would hide), the Updates sheet, or a web page's sheet (a
    /// cover is not presented while a sheet is). The dialog shows after them.
    static func waits(_ app: AppState) -> Bool {
        app.needsTerms || app.pendingUpdates != nil || app.router.presentedWeb != nil
    }

    /// Whether Home shows it now (not yet marked: `present` does that once the
    /// dialog is on screen). While the user the app holds says the account is empty, the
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

/// The dialog's card: the title, the text, "Import" (accent) and "Not now",
/// as the free period's dialog lays out its two choices.
struct EmptyAccountDialog: View {
    let onImport: () -> Void
    let onNotNow: () -> Void

    var body: some View {
        LooreDialogCard(title: PrefillText.emptyNoticeTitle) {
            DialogBodyText(text: PrefillText.emptyNoticeBody)
                .accessibilityIdentifier("home.emptyNotice.text")
            VStack(spacing: 8) {
                ChoiceButton(title: PrefillText.emptyNoticeLink, tone: .accent, action: onImport)
                    .accessibilityIdentifier("home.emptyNotice.import")
                ChoiceButton(title: PrefillText.emptyNoticeNotNow, action: onNotNow)
                    .accessibilityIdentifier("home.emptyNotice.notNow")
            }
            .padding(.top, 4)
        }
    }
}
