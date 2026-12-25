import SwiftUI

/// The step between Start and Home for a person who signed up uninvited (web
/// `FirstReflectionPage`, A.202; Peter, 2026-12-14: "opting in to prefill
/// shouldn't let the users in until the prefill is done"). When Loore knows it
/// has the person's public tweets (the server's `prefill_offer`), the screen
/// asks whether to fill the account with them (`PrefillConsentCard`); while
/// Loore is still looking, "Looking for your public tweets…" for a few seconds.
/// After a Yes the person stays on "Preparing your starting point…" until the
/// material is in (or the server's wait limit passed), so the thread they open
/// from Home is made after the load. `RootView` shows it while
/// `CurrentUser.stepBeforeHome` holds, then Home, which asks the first question
/// (Peter, 2026-12-22; `HomeView`). Account and sign-out stay on it.
struct StepBeforeHomeView: View {
    @Environment(AppState.self) private var app
    @State private var signOutQuestion = false

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 0) {
                    if app.user?.asksOrFillsFromTweets == true {
                        PrefillConsentCard(inFlow: true, onDone: {})
                    } else {
                        LookingForTweets()
                    }
                    wayOut
                }
                .padding(.horizontal, LooreSpacing.lg)
                .padding(.vertical, 72)
                .frame(maxWidth: 520)
                .frame(maxWidth: .infinity)
            }
            .background(LooreColor.bgDeep.ignoresSafeArea())
        }
        .signOutQuestion($signOutQuestion)
        // Home comes next, also when the app was opened again on this step.
        .onAppear { app.landsOnHomeAfterStart() }
    }

    /// The web's Account page and Sign out stay open there too.
    private var wayOut: some View {
        VStack(spacing: 0) {
            NavigationLink("Account") { AccountView() }
                .buttonStyle(.looreLink)
                .padding(.top, 48)
                .accessibilityIdentifier("prefill.account")
            Button("Sign out") { app.requestSignOut(question: $signOutQuestion) }
                .buttonStyle(.looreLink)
                .padding(.top, 20)
                .accessibilityIdentifier("prefill.signOut")
        }
    }
}

/// "Looking for your public tweets…" (web `LookingForTweets`, A.202): while the
/// server's check runs, a few seconds at most (it stops saying "checking" after
/// them), the screen reads who the person is again until the question about the
/// tweets or Home can follow.
struct LookingForTweets: View {
    @Environment(AppState.self) private var app
    /// How often it reads the user again (web `LOOKING_POLL_MS`).
    static let pollSeconds: Double = 2

    var body: some View {
        Text(PrefillText.looking)
            .font(LooreFont.body)
            .foregroundStyle(LooreColor.textSecondary)
            .multilineTextAlignment(.center)
            .accessibilityIdentifier("prefill.looking")
            .task {
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: UInt64(Self.pollSeconds * 1_000_000_000))
                    if Task.isCancelled { return }
                    await app.loadUser()
                    if app.user?.prefillOffer?.checking != true { return }
                }
            }
    }
}
