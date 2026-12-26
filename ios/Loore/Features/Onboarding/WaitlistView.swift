import SwiftUI

/// The waiting list's words (web `AlphaThankYouPage`, PR 883; Peter,
/// 2026-12-14). They name no opening date.
enum WaitingListText {
    static let title = "You are on the waiting list"
    static let openByInvitation = "Loore is open by invitation for now."
    static let weWillWrite = "We will write to you when a place opens."
    /// No address to write to (an X sign-in without one).
    static let signInAgain = "Sign in again later to see whether a place has opened."

    /// Web `waitingBody(hasEmail)`.
    static func body(hasEmail: Bool) -> String {
        "\(openByInvitation) \(hasEmail ? weWillWrite : signInAgain)"
    }

    /// "What happens next" (web: the first step, "We'll send you an email when
    /// your spot opens up. It shouldn't be long.", is gone).
    static let nextSteps = [
        "You'll get a warm welcome with everything you need to begin.",
        "Start journaling — by text or voice — and let your lore unfold.",
    ]
}

/// The waitlist screen for signed-in users who are not approved yet
/// (web `AlphaThankYouPage`, route `/beta-thank-you`). Every other API is 403
/// for them, so this screen is all they get, plus About and Logout in the ⋯ menu,
/// and "Delete my account" (#269): every account can delete itself.
struct WaitlistView: View {
    @Environment(AppState.self) private var app

    @State private var email = ""
    @State private var loading = false
    @State private var error: String?
    /// "Use a different address": the form again over a pending address.
    @State private var editing = false
    @State private var resent = false
    @State private var pastingConfirmation = false
    @State private var deleteModel: DeleteAccountModel?
    @FocusState private var emailFocused: Bool

    /// The only hint about an address that already belongs to another account
    /// (the server never says so, to prevent enumeration).
    static let pendingHint = "Nothing after a few minutes? Check the spelling. An address that already signs in to Loore can't be added here."

    private var user: CurrentUser? { app.user }
    private var hasEmail: Bool { !(user?.email ?? "").trimmingCharacters(in: .whitespaces).isEmpty }
    private var pending: String? { user?.pendingEmail }
    private var showForm: Bool { user != nil && (editing || (!hasEmail && pending == nil)) }
    private var showPending: Bool { pending != nil && !editing }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 0) {
                    LooreLogo(size: 40)
                        .opacity(0.6)
                        .padding(.bottom, 32)
                        .looreFadeIn()
                    Text(WaitingListText.title)
                        .font(LooreFont.serif(36, .light, relativeTo: .largeTitle))
                        .foregroundStyle(LooreColor.textPrimary)
                        .multilineTextAlignment(.center)
                        .padding(.bottom, 24)
                        .looreFadeIn(delay: 0.1)
                        .accessibilityAddTraits(.isHeader)
                    Text(WaitingListText.body(hasEmail: hasEmail))
                        .font(LooreFont.sans(16.8, .light))
                        .foregroundStyle(LooreColor.textSecondary)
                        .multilineTextAlignment(.center)
                        .lineSpacing(8)
                        .frame(maxWidth: 480)
                        .padding(.bottom, 48)
                        .looreFadeIn(delay: 0.2)

                    if showForm {
                        emailFormCard.padding(.bottom, 32).looreFadeIn(delay: 0.25)
                    }
                    if showPending {
                        pendingCard.padding(.bottom, 32).looreFadeIn(delay: 0.25)
                    }
                    PrefillConsentCard()
                        .padding(.bottom, 32)
                        .looreFadeIn(delay: 0.26)
                    nextStepsCard
                        .padding(.bottom, 48)
                        .looreFadeIn(delay: 0.28)
                    Text("In the meantime — you might notice yourself already paying closer attention to the story you're living. That's the process beginning.")
                        .font(LooreFont.serif(19.2, .light, italic: true))
                        .foregroundStyle(LooreColor.textMuted)
                        .multilineTextAlignment(.center)
                        .lineSpacing(4)
                        .frame(maxWidth: 420)
                        .padding(.bottom, 40)
                        .looreFadeIn(delay: 0.36)
                    VStack(spacing: 12) {
                        Text("You can learn more about where Loore is headed.")
                            .font(LooreFont.body)
                            .foregroundStyle(LooreColor.textSecondary)
                            .multilineTextAlignment(.center)
                        Button("Read the vision →") { app.open(.webPage(path: "/vision")) }
                            .accessibilityLabel("Read the vision")
                            .buttonStyle(.looreLink)
                    }
                    .looreFadeIn(delay: 0.42)
                    if let deleteModel, deleteModel.isAvailable {
                        DeleteAccountSection(model: deleteModel)
                            .frame(maxWidth: 420)
                            .padding(.top, 48)
                            .looreFadeIn(delay: 0.48)
                    }
                }
                .padding(.horizontal, LooreSpacing.lg)
                .padding(.vertical, 56)
                .frame(maxWidth: 520)
                .frame(maxWidth: .infinity)
            }
            .scrollDismissesKeyboard(.interactively)
            .background {
                ZStack {
                    LooreColor.bgDeep
                    RadialGradient(colors: [LooreColor.accentGlow.opacity(0.4), .clear],
                                   center: UnitPoint(x: 0.5, y: 0.3), startRadius: 0, endRadius: 250)
                }
                .ignoresSafeArea()
            }
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    AboutAndLogoutMenu()
                }
            }
            .toolbarBackground(.hidden, for: .navigationBar)
        }
        .onAppear {
            email = user?.email ?? ""
            if deleteModel == nil { deleteModel = DeleteAccountModel(app: app) }
        }
    }

    // MARK: Cards

    private var emailFormCard: some View {
        VStack(alignment: .leading, spacing: 0) {
            Eyebrow(text: "Get notified").padding(.bottom, 16)
            Text("Leave your email and we'll let you know when your spot opens up.")
                .font(LooreFont.body)
                .foregroundStyle(LooreColor.textSecondary)
                .lineSpacing(5)
                .padding(.bottom, 19)
            TextField("", text: $email, prompt: loorePrompt("your@email.com"))
                .textFieldStyle(LooreTextFieldStyle(isFocused: emailFocused))
                .keyboardType(.emailAddress)
                .textContentType(.emailAddress)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .submitLabel(.send)
                .focused($emailFocused)
                .onSubmit { send(email) }
                .padding(.bottom, 16)
                .accessibilityIdentifier("waitlist.email")
            if let error {
                Text(error)
                    .font(LooreFont.sans(14, .light))
                    .foregroundStyle(LooreColor.accent)
                    .padding(.bottom, 13)
            }
            HStack(spacing: 19) {
                Button(loading ? "Submitting..." : "Submit") { send(email) }
                    .buttonStyle(.loorePrimary)
                    .disabled(loading)
                    .accessibilityIdentifier("waitlist.submit")
                if editing, let pending {
                    Button("Keep \(pending)") {
                        error = nil
                        editing = false
                    }
                    .buttonStyle(.looreLink)
                    .disabled(loading)
                }
            }
        }
        .looreCard(padding: EdgeInsets(top: 32, leading: 30, bottom: 32, trailing: 30))
        .frame(maxWidth: 460)
    }

    private var pendingCard: some View {
        VStack(alignment: .leading, spacing: 0) {
            Group {
                if user?.pendingEmailExpired == true {
                    Text("The confirmation link we sent to ")
                    + Text(pending ?? "").foregroundColor(LooreColor.textPrimary)
                    + Text(" has expired. Until the address is confirmed we have no way to reach you.")
                } else {
                    Text("We sent a confirmation link to ")
                    + Text(pending ?? "").foregroundColor(LooreColor.textPrimary)
                    + Text(". Open it to finish — until then we have no way to reach you.")
                }
            }
            .font(LooreFont.body)
            .foregroundStyle(LooreColor.textSecondary)
            .lineSpacing(5)
            Text((resent ? "New link sent. The earlier one no longer works. " : "") + Self.pendingHint)
                .font(LooreFont.body)
                .foregroundStyle(LooreColor.textMuted)
                .lineSpacing(5)
                .padding(.top, 10)
            if let error {
                Text(error)
                    .font(LooreFont.sans(14, .light))
                    .foregroundStyle(LooreColor.accent)
                    .padding(.top, 10)
            }
            HStack(spacing: 19) {
                Button(loading ? "Sending..." : (user?.pendingEmailExpired == true ? "Send a new link" : "Send it again")) {
                    if let pending { send(pending, isResend: true) }
                }
                .buttonStyle(.looreLink)
                Button("Use a different address") {
                    email = pending ?? ""
                    error = nil
                    resent = false
                    editing = true
                }
                .buttonStyle(.looreLink)
            }
            .disabled(loading)
            .padding(.top, 14)
            // The app's own step (design doc §4.6): the mailed link only counts in this session.
            Button("I have the link: paste it") { pastingConfirmation = true }
                .buttonStyle(.looreLink)
                .padding(.top, 8)
                .accessibilityIdentifier("waitlist.pasteConfirmation")
                .sheet(isPresented: $pastingConfirmation) { ConfirmEmailPasteSheet() }
        }
        .looreCard(padding: EdgeInsets(top: 22, leading: 30, bottom: 22, trailing: 30))
        .frame(maxWidth: 460)
    }

    private var nextStepsCard: some View {
        VStack(alignment: .leading, spacing: 0) {
            Eyebrow(text: "What happens next").padding(.bottom, 19)
            VStack(alignment: .leading, spacing: 19) {
                ForEach(Array(WaitingListText.nextSteps.enumerated()), id: \.offset) { index, text in
                    step(String(format: "%02d", index + 1), text)
                }
            }
        }
        .looreCard(padding: EdgeInsets(top: 32, leading: 30, bottom: 32, trailing: 30))
        .frame(maxWidth: 460)
    }

    private func step(_ number: String, _ text: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 16) {
            Text(number)
                .font(LooreFont.serif(17.6, .light))
                .foregroundStyle(LooreColor.accent.opacity(0.5))
            Text(text)
                .font(LooreFont.body)
                .foregroundStyle(LooreColor.textSecondary)
                .lineSpacing(5)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    // MARK: Actions

    /// `POST /api/dashboard/email`, one request at a time: each mails a link
    /// that voids the one before.
    private func send(_ address: String, isResend: Bool = false) {
        guard !loading else { return }
        loading = true
        error = nil
        resent = false
        Task {
            do {
                let _: EmailState = try await app.forThisSignIn({
                    try await app.api.post(APIPath.email, json: ["email": .string(address)])
                }, take: app.applyEmailState)
                editing = false
                resent = isResend
            } catch let apiError as APIError {
                error = apiError.userMessage(fallback: "Error sending the confirmation link. Please try again.")
            } catch {
                self.error = "Error sending the confirmation link. Please try again."
            }
            loading = false
        }
    }
}

/// "Your public tweets are in the Community Archive" (web `PrefillConsentCard`,
/// A.202): asked only when Loore knows what it has for the person's X account
/// (the server's `prefill_offer`), never when it found nothing. Two equal-weight
/// buttons, nothing preselected. On the waitlist and welcome screens it is one
/// element the person can leave; in the no-invitation flow (`StepBeforeHomeView`,
/// `inFlow`) it is the step before Home, with no label, and `onDone` follows
/// the wait.
struct PrefillConsentCard: View {
    var eyebrow = "While you wait"
    var inFlow = false
    var onDone: (() -> Void)?
    @Environment(AppState.self) private var app
    @State private var busy: PrefillConsent?
    @State private var answered: PrefillConsent?
    @State private var error: String?

    var body: some View {
        if let user = app.user, let point = user.startingPoint, point.isUnderWay {
            // After a Yes the server brings the material in (#698, A.202);
            // while it looks or loads, the card follows it, also after a
            // relaunch.
            StartingPointCard(initial: point.status, kind: point.kind, noted: nil,
                              asked: true, onDone: onDone)
        } else if let user = app.user, let answered, let noted = AccountModel.tweetSeedNoted(user, answer: answered) {
            card {
                Text(noted)
                    .font(LooreFont.body)
                    .foregroundStyle(LooreColor.textSecondary)
                    .lineSpacing(5)
            }
        } else if let user = app.user, answered == nil, user.prefillOffer?.asks == true {
            card {
                Text(PrefillText.heading)
                    .font(LooreFont.serif(21.6, .light))
                    .foregroundStyle(LooreColor.textPrimary)
                    .padding(.bottom, 13)
                    .accessibilityAddTraits(.isHeader)
                    .accessibilityIdentifier("prefill.heading")
                Text(PrefillText.body(user.prefillOffer))
                    .font(LooreFont.body)
                    .foregroundStyle(LooreColor.textSecondary)
                    .lineSpacing(5)
                    .padding(.bottom, 22)
                    .accessibilityIdentifier("prefill.body")
                HStack(spacing: 11) {
                    Button(busy == .yes ? "Saving…" : PrefillText.yes) { answer(.yes) }
                        .buttonStyle(LooreButtonStyle(kind: .primary, fullWidth: true))
                        .accessibilityIdentifier("prefill.yes")
                    Button(busy == .no ? "Saving…" : PrefillText.notNow) { answer(.no) }
                        .buttonStyle(LooreButtonStyle(kind: .outline, fullWidth: true))
                        .accessibilityIdentifier("prefill.notNow")
                }
                .disabled(busy != nil)
                if let error {
                    Text(error)
                        .font(LooreFont.sans(13.6, .light))
                        .foregroundStyle(LooreColor.error)
                        .padding(.top, 13)
                }
                Text(PrefillText.later)
                    .font(LooreFont.sans(12.5, .light))
                    .foregroundStyle(LooreColor.textMuted)
                    .padding(.top, 16)
            }
        }
    }

    private func card<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            if !inFlow {
                Eyebrow(text: eyebrow).padding(.bottom, 16)
            }
            content()
        }
        .looreCard(padding: EdgeInsets(top: 32, leading: 30, bottom: 32, trailing: 30))
        .frame(maxWidth: 460)
    }

    private func answer(_ value: PrefillConsent) {
        busy = value
        error = nil
        Task {
            do {
                try await app.updateUser(["prefill_consent": .string(value.rawString)])
                answered = value
            } catch {
                self.error = "Couldn't save your answer. Please try again."
            }
            busy = nil
        }
    }
}

/// "Preparing your starting point…" (web `StartingPointProgress`, #698, A.202).
/// After a Yes the server brings in, in the background, the material Loore has
/// for the person's X account: a bundle (their public tweets and the profile
/// drafted from them) or their tweets alone from the Community Archive. While it
/// looks the card shows "Preparing…" when the Yes answered the question
/// (`asked`), else `noted` or nothing; while it loads, it says so; when a bundle
/// is ready the app reloads who the person is (now let in) and opens their
/// profile, without a relaunch. With `onDone` (the no-invitation flow) the wait
/// ends at ready, failure, nothing, or the server's limit, and the caller goes on.
struct StartingPointCard: View {
    let noted: String?
    @Environment(AppState.self) private var app
    @State private var model: StartingPointModel?
    private let initial: String
    private let kind: String?
    private let asked: Bool
    private let onDone: (() -> Void)?

    init(initial: String, kind: String? = nil, noted: String?, asked: Bool = false,
         onDone: (() -> Void)? = nil) {
        self.initial = initial
        self.kind = kind
        self.noted = noted
        self.asked = asked
        self.onDone = onDone
    }

    var body: some View {
        let status = model?.status ?? initial
        let kind = model?.kind ?? self.kind
        Group {
            if status == "none", let refused = PrefillText.refused(model?.refused) {
                cardText(refused)
            } else if (status == "checking" && !asked) || status == "none" {
                if let noted { cardText(noted) }
            } else {
                VStack(alignment: .leading, spacing: 0) {
                    Text(StartingPointModel.title(status))
                        .font(LooreFont.serif(21.6, .light))
                        .foregroundStyle(LooreColor.textPrimary)
                        .padding(.bottom, 13)
                    Text(StartingPointModel.text(status, kind: kind, profileLater: model?.profileLater ?? false,
                                                 inFlow: onDone != nil))
                        .font(LooreFont.body)
                        .foregroundStyle(LooreColor.textSecondary)
                        .lineSpacing(5)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .looreCard(padding: EdgeInsets(top: 32, leading: 30, bottom: 32, trailing: 30))
                .frame(maxWidth: 460)
                .accessibilityElement(children: .combine)
            }
        }
        .task {
            let watcher = StartingPointModel(app: app, initial: initial, kind: kind,
                                             endsWait: onDone != nil)
            model = watcher
            await watcher.run()
            if watcher.waitEnded { onDone?() }
        }
    }

    private func cardText(_ text: String) -> some View {
        Text(text)
            .font(LooreFont.body)
            .foregroundStyle(LooreColor.textSecondary)
            .lineSpacing(5)
            .frame(maxWidth: .infinity, alignment: .leading)
            .looreCard(padding: EdgeInsets(top: 32, leading: 30, bottom: 32, trailing: 30))
            .frame(maxWidth: 460)
    }
}

/// The polling behind `StartingPointCard`: `GET /api/dashboard/starting-point`
/// every few seconds until the material is ready (reload the user, open the
/// profile for a bundle), failed, or not there. With `endsWait` (the
/// no-invitation flow) it reloads the user and ends at anything but a wait still
/// to be waited for, and never opens the profile.
@MainActor
@Observable
final class StartingPointModel {
    /// How often the card asks (web `STARTING_POINT_POLL_MS`).
    static let pollSeconds: Double = 3

    private(set) var status: String
    private(set) var kind: String?
    private(set) var profileLater = false
    private(set) var refused: String?
    /// With `endsWait`: the wait is over and the caller goes on.
    private(set) var waitEnded = false
    private let app: AppState
    private let endsWait: Bool

    init(app: AppState, initial: String, kind: String? = nil, endsWait: Bool = false) {
        self.app = app
        status = initial
        self.kind = kind
        self.endsWait = endsWait
    }

    static func title(_ status: String) -> String {
        switch status {
        case "failed": return "Your starting point isn't ready yet."
        case "ready": return "Your starting point is ready."
        default: return "Preparing your starting point…"
        }
    }

    static func text(_ status: String, kind: String? = nil, profileLater: Bool = false,
                     inFlow: Bool = false) -> String {
        let tweets = kind == "tweets"
        switch status {
        case "failed":
            return "Something went wrong while bringing it in. We've been alerted and will set it up for you."
        case "ready":
            if tweets {
                return "Your public tweets are in your Loore." + (profileLater ? " " + PrefillText.profileLater : "")
            }
            return "Your public tweets and the profile drafted from them are in your Loore."
        default:
            if tweets {
                return "Your public tweets are on their way into your Loore. This can take a few minutes."
            }
            if inFlow {
                return "Your public tweets and the profile drafted from them are on their way into your Loore. "
                    + "This can take a few minutes."
            }
            return "Your public tweets and the profile drafted from them are on their way into your Loore. "
                + "This can take a few minutes; your profile opens here when it's ready."
        }
    }

    /// One check. False when there is nothing more to wait for.
    func checkOnce() async -> Bool {
        guard let answer: StartingPointResponse = try? await app.api.get(APIPath.startingPoint, poll: true) else {
            return true   // a missed check is retried on the next tick
        }
        let point = answer.startingPoint
        let next = point?.status ?? "none"
        if let kind = point?.kind { self.kind = kind }
        profileLater = point?.profileLater ?? false
        if endsWait {
            if point?.keepsWaiting == true {
                status = next
                return true
            }
            await app.loadUser()
            status = next
            waitEnded = true
            return false
        }
        if next == "ready" && answer.approved && point?.kind != "tweets" {
            status = "ready"
            // Who am I: the person is let in now, so the app leaves the
            // waitlist; then their profile (a bundle's; the tweets alone have
            // none yet).
            await app.loadUser()
            app.open(.profile)
            return false
        }
        if next == "none" { refused = answer.prefillRefused }
        status = next
        return next == "checking" || next == "preparing"
    }

    func run() async {
        while !Task.isCancelled {
            try? await Task.sleep(nanoseconds: UInt64(Self.pollSeconds * 1_000_000_000))
            if Task.isCancelled { return }
            let more = await checkOnce()
            if !more { return }
        }
    }
}

/// The ⋯ menu an unapproved user gets on the web: About links and Logout.
struct AboutAndLogoutMenu: View {
    @Environment(AppState.self) private var app
    @State private var signOutQuestion = false

    var body: some View {
        Menu {
            Section("About") {
                Button("Why Loore") { app.open(.webPage(path: "/why-loore")) }
                Button("Vision") { app.open(.webPage(path: "/vision")) }
                Button("How To") { app.open(.webPage(path: "/how-to")) }
            }
            Button("Logout") { app.requestSignOut(question: $signOutQuestion) }
        } label: {
            Image(systemName: "ellipsis")
                .font(.system(size: 17, weight: .regular))
                .foregroundStyle(LooreColor.textMuted)
                .frame(width: 36, height: 36)
                .contentShape(Rectangle())
        }
        .accessibilityLabel("Menu")
        .accessibilityIdentifier("waitlist.menu")
        .signOutQuestion($signOutQuestion, SignOutQuestion.logOut)
    }
}
