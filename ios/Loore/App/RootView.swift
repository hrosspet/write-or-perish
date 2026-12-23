import SwiftUI

/// Chooses the top-level screen from the auth phase and runs the gating
/// sequence after sign-in (design doc §4.5, map B §3.6):
/// signed out → sign-in; not approved → waitlist; terms out of date → the
/// blocking Terms screen over whichever of those is underneath; then the app,
/// with the Updates sheet once per launch. Account deletion (#269) adds the
/// restore question after a sign-in into a deleted account, and the page
/// shown after the user's own deletion.
struct RootView: View {
    @Environment(AppState.self) private var app
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        @Bindable var router = app.router
        ZStack {
            LooreColor.bgDeep.ignoresSafeArea()
            content
            if app.phase == .signedIn, app.needsTerms {
                TermsView()
                    .transition(.opacity)
                    .zIndex(10)
            }
        }
        .overlay(alignment: .bottom) {
            BottomNotices()
        }
        .sheet(item: $router.presentedWeb) { presentation in
            WebPresentationView(presentation: presentation, cookies: app.api.backendCookies(),
                                environment: app.environment)
        }
        .sheet(isPresented: updatesBinding) {
            if let payload = app.pendingUpdates {
                UpdatesSheet(payload: payload)
            }
        }
        .animation(LooreMotion.quick, value: app.phase)
        .animation(LooreMotion.quick, value: app.needsTerms)
        .task { await app.start() }
        // Payments (#438): a subscription started or ended on the web shows
        // when the app comes back, not only at the next launch.
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                Task { await app.refreshPayments() }
                // A deletion of the content may have reached its date or finished (#268).
                Task { await app.refreshDataDeletionIfPending() }
                // The share sheet may have found its token refused (A.171).
                app.keepShareSignIn()
            }
        }
    }

    @ViewBuilder private var content: some View {
        switch app.phase {
        case .launching:
            LaunchView()
        case .signedOut:
            SignInView()
        case .unreachable(let message):
            UnreachableView(message: message)
        case .restoreOffer:
            AccountRestoreView()
        case .accountDeleted(let deleteOn):
            AccountDeletedView(deleteOn: deleteOn)
        case .signedIn:
            if app.isApproved, Self.showsFreePeriodStart(user: app.user) {
                // First letters (#849): the free period has not started; only
                // the letter and the first reflection (on the web) are open.
                FreePeriodView()
            } else if app.isApproved, Self.showsNoSubscription(user: app.user,
                                                        recordingInProgress: app.audio.recordingInProgress) {
                // Payments on, no subscription yet (#438).
                NoSubscriptionView()
            } else if app.isApproved, Self.showsFirstQuestion(user: app.user) {
                // An uninvited person whose free period runs: the question
                // Loore prepares for them first, until they answer or skip it
                // (Peter, 2026-12-11; the web's /first-reflection).
                FirstQuestionView()
            } else if app.isApproved {
                MainTabView()
            } else if app.user?.accountBlocked == true {
                // Payments on: the admin blocked it (#697); nobody else waits.
                AccountNotActiveView()
            } else {
                WaitlistView()
            }
        }
    }

    /// Payments on (#438): the not-let-in screen, except while a recording is in
    /// progress. When the account stops being let in during a recording (a trial
    /// whose first payment fails), the server still takes that recording's chunks
    /// and finalize; the screen it is made on stays until its transcript is in
    /// (or the upload is finalized), so nothing recorded is lost. Then the
    /// not-let-in screen shows.
    static func showsNoSubscription(user: CurrentUser?, recordingInProgress: Bool) -> Bool {
        user?.notLetIn == true && !recordingInProgress
    }

    /// First letters (#849): an account offered a free period that has not
    /// started it gets the dialog that starts it, and its screen. Before the
    /// not-let-in check: such an account is in the subscription state "none"
    /// too, but the server keeps its letter and first reflection open.
    static func showsFreePeriodStart(user: CurrentUser?) -> Bool {
        user?.approved == true && user?.freePeriodNotStarted == true
    }

    /// An uninvited person whose free period runs and whose question is still
    /// to be shown (the server's `question.pending`: not answered, not skipped,
    /// AI allowed on the account) gets the question's screen before the app.
    static func showsFirstQuestion(user: CurrentUser?) -> Bool {
        user?.approved == true && user?.freePeriod?.questionPending == true
    }

    /// The Updates sheet shows only when nothing blocks it. Over the Terms
    /// screen only with the changelog asked for before the terms (A.226): the
    /// announcement first, and the Terms screen, still underneath, when it closes.
    private var updatesBinding: Binding<Bool> {
        Binding(
            get: { Self.showsUpdates(app) },
            set: { if !$0 { app.updatesClosed() } }
        )
    }

    static func showsUpdates(_ app: AppState) -> Bool {
        app.pendingUpdates != nil && app.phase == .signedIn && app.isApproved
            && (!app.needsTerms || app.updatesBeforeTerms)
    }
}

/// Toasts and the spend-cap banner, bottom centre above the tab bar and, while it
/// shows, above the mini-player (web `--floating-player-offset`).
private struct BottomNotices: View {
    @Environment(AppState.self) private var app

    private var bottomOffset: CGFloat {
        guard app.phase == .signedIn && app.isApproved else { return 24 }
        return 64 + (app.audio.showsMiniPlayer ? app.audio.miniPlayerHeight : 0)
    }

    var body: some View {
        VStack(spacing: 8) {
            ToastStack(center: app.toasts)
            if let message = app.spendCapBannerMessage {
                SpendCapBanner(message: message) { app.spendCapBannerMessage = nil }
            }
            // Payments on, no AI replies (#438): the server's message, no link.
            if let message = app.subscriptionBannerMessage {
                SpendCapBanner(message: message, eyebrow: "REPLIES PAUSED") { app.subscriptionBannerMessage = nil }
            }
        }
        .padding(.bottom, bottomOffset)
        .animation(LooreMotion.quick, value: app.spendCapBannerMessage)
        .animation(LooreMotion.quick, value: app.subscriptionBannerMessage)
    }
}

/// Shown while cookies are restored and the user loads.
struct LaunchView: View {
    var body: some View {
        VStack(spacing: 18) {
            LooreLogo(size: 40)
                .opacity(0.7)
            Text("LOORE")
                .font(LooreFont.wordmark)
                .tracking(6)
                .foregroundStyle(LooreColor.textMuted)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .loorePageBackground()
        .accessibilityElement(children: .combine)
        .accessibilityLabel("Loore is loading")
    }
}

/// Cookies exist but the backend could not be reached.
struct UnreachableView: View {
    let message: String
    @Environment(AppState.self) private var app
    @State private var retrying = false
    @State private var signOutQuestion = false

    var body: some View {
        VStack(spacing: 20) {
            LooreLogo(size: 32).opacity(0.6)
            Text(message)
                .font(LooreFont.bodyLarge)
                .foregroundStyle(LooreColor.textSecondary)
                .multilineTextAlignment(.center)
            Button(retrying ? "Trying..." : "Try again") {
                Task {
                    retrying = true
                    await app.loadUser()
                    retrying = false
                }
            }
            .buttonStyle(.loorePrimary)
            .disabled(retrying)
            Button("Sign out") {
                app.requestSignOut(question: $signOutQuestion)
            }
            .buttonStyle(.looreQuiet)
        }
        .padding(LooreSpacing.xl)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .loorePageBackground()
        // The user could not be loaded, so the sign-out deletes every account's
        // unsent audio (`signOutDeletesUnsentAudio`), and the question says so.
        .signOutQuestion($signOutQuestion, app.user == nil ? .everyAccount : .signOut)
    }
}
