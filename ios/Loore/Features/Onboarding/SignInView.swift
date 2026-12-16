import SwiftUI

/// Native sign-in (design doc §4; web `LoginPage.js`). Email magic link, with the
/// link pasted back into the app, and "Sign in with X" in a web view.
struct SignInView: View {
    @Environment(AppState.self) private var app

    private enum Step { case start, email, sent, paste }

    @State private var step: Step = .start
    @State private var email = ""
    @State private var sending = false
    @State private var emailError: String?
    @State private var pasted = ""
    @State private var verifying = false
    @State private var linkError: String?
    @State private var showXLogin = false
    @State private var xError: String?
    /// The help line's card is open ("Trouble signing in?").
    @State private var helpOpen: Bool
    /// A pasted link that came with an invite made for someone else (#439).
    @State private var inviteMismatch: AuthService.InviteMismatch?
    @FocusState private var focused: Field?

    private enum Field { case email, link }

    /// `helpOpen`: the help line's card starts open (the rendering test's picture).
    init(helpOpen: Bool = false) {
        _helpOpen = State(initialValue: helpOpen)
    }

    var body: some View {
        GeometryReader { proxy in
        ScrollView {
            VStack(spacing: 0) {
                Text("LOORE")
                    .font(LooreFont.wordmark)
                    .tracking(6.2)
                    .foregroundStyle(LooreColor.textMuted)
                    .padding(.bottom, 40)
                    .looreFadeIn(delay: 0.1, offset: 16)
                    .accessibilityAddTraits(.isHeader)

                card
                    .looreFadeIn(delay: 0.25, offset: 16)

                aboutLinks
                    .padding(.top, 28)
                    .looreFadeIn(delay: 0.4, offset: 16)

                termsLink
                    .padding(.top, 18)
                    .looreFadeIn(delay: 0.4, offset: 16)
            }
            .padding(.horizontal, LooreSpacing.lg)
            .padding(.vertical, 40)
            .frame(maxWidth: 440)
            // Centred vertically like the web's login page; scrolls when taller.
            .frame(maxWidth: .infinity, minHeight: proxy.size.height)
        }
        .scrollDismissesKeyboard(.interactively)
        }
        // The help line's card, over the whole screen so that a tap anywhere
        // else closes it, placed at the line wherever the line has scrolled.
        .overlayPreferenceValue(SignInHelpAnchor.self) { anchor in
            if helpOpen, let anchor {
                SignInHelpOverlay(anchor: anchor, notes: Self.helpNotes) {
                    withAnimation(LooreMotion.micro) { helpOpen = false }
                }
                .transition(.opacity)
            }
        }
        .background(SignInBackdrop())
        .sheet(isPresented: $showXLogin) {
            WebLoginSheet(environment: app.environment) { result in
                handleXLogin(result)
            }
        }
        // An invite made for someone else (#439; Peter, 2026-11-13): they are
        // told, and choose. Nothing was made until they continue.
        .alert("This invitation is for someone else",
               isPresented: Binding(get: { inviteMismatch != nil },
                                    set: { if !$0 { inviteMismatch = nil } }),
               presenting: inviteMismatch) { _ in
            Button("Sign in differently", role: .cancel) { signInDifferently() }
            Button("Continue without the invitation") { continueWithoutInvite() }
        } message: { mismatch in
            Text(mismatch.text)
        }
    }

    private func signInDifferently() {
        inviteMismatch = nil
        Task { await app.auth.cancelInviteChoice() }
        pasted = ""
        withAnimation(LooreMotion.quick) { step = .start }
    }

    private func continueWithoutInvite() {
        inviteMismatch = nil
        verifying = true
        Task {
            do {
                let landing = try await app.auth.continueWithoutInvite()
                await app.signInCompleted(landing: landing)
            } catch {
                linkError = (error as? AuthFailure)?.message ?? MagicLink.genericFailure
            }
            verifying = false
        }
    }

    /// The web NavBar's "About" dropdown for signed-out visitors (Why Loore, Vision,
    /// How To), opened as web pages.
    private var aboutLinks: some View {
        HStack(spacing: 20) {
            Button("Why Loore") { app.open(.webPage(path: "/why-loore")) }
            Button("Vision") { app.open(.webPage(path: "/vision")) }
            Button("How To") { app.open(.webPage(path: "/how-to")) }
        }
        .buttonStyle(.plain)
        .font(LooreFont.sans(13.6, .light))
        .foregroundStyle(LooreColor.textMuted)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("signIn.about")
    }

    /// The web login card's "Terms & privacy" (`LoginPage.js`, a link to
    /// `/terms`, the public terms and privacy page), in the sheet the About
    /// links open.
    static let termsLabel = "Terms & privacy"
    static let termsPath = "/terms"

    private var termsLink: some View {
        Button(Self.termsLabel) { app.open(.webPage(path: Self.termsPath)) }
            .buttonStyle(.plain)
            .font(LooreFont.sans(12.5, .light))
            .foregroundStyle(LooreColor.textMuted)
            .underline()
            .accessibilityIdentifier("signIn.terms")
    }

    /// The card's heading and sub-line, the web login card's (PR 910, the
    /// first-visit stories, 2026-12-14): a newcomer arriving from a letter is
    /// not coming back, and email signs in with a link, not a password.
    static let heading = "Sign in to Loore"
    static let subline = "With X, or with a link sent to your email."
    /// Under the X button (Peter, 2026-12-15): one line, which opens a small card
    /// with the notes, as the web's login card does with the letter's note card
    /// (`LinkPreviews`).
    static let helpLine = "Trouble signing in?"
    /// The card's notes: the new-account note, then a line on the ways X's own
    /// sign-in page offers that do not finish inside the app (2026-12-14).
    static let xNewAccountNote = "Sign in with X makes a new account unless your X is already connected to one. "
        + "To add X to an email account, sign in with email, then use Connect X under Account."
    static let xProvidersNote = "Signing in to X with Apple or Google does not work inside the app yet."
    static let helpNotes = [xNewAccountNote, xProvidersNote]

    private var card: some View {
        VStack(spacing: 0) {
            Text(Self.heading)
                .font(LooreFont.serif(28.8, .light, relativeTo: .largeTitle))
                .foregroundStyle(LooreColor.textPrimary)
                .padding(.bottom, 8)
            Text(Self.subline)
                .font(LooreFont.sans(15.2, .light))
                .foregroundStyle(LooreColor.textMuted)
                .multilineTextAlignment(.center)
                .padding(.bottom, 32)

            if let xError {
                errorText(xError).padding(.bottom, 16)
            }

            switch step {
            case .start, .email:
                xButton
                helpLineButton
                if step == .start {
                    divider
                    Button {
                        withAnimation(LooreMotion.quick) { step = .email }
                        focused = .email
                    } label: {
                        Label {
                            Text("Sign in with Email")
                        } icon: {
                            Image(systemName: "envelope.fill")
                        }
                        .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(SignInButtonStyle(emphasis: .secondary))
                    .accessibilityIdentifier("signin.email")

                    Button("I already have a sign-in link") {
                        withAnimation(LooreMotion.quick) { step = .paste }
                    }
                    .buttonStyle(.looreQuiet)
                    .padding(.top, 14)
                    .accessibilityIdentifier("signin.haveLink")
                } else {
                    emailForm
                }
            case .sent:
                sentConfirmation
                pasteSection
            case .paste:
                pasteSection
                Button("Send me a new link") {
                    withAnimation(LooreMotion.quick) { step = .email }
                }
                .buttonStyle(.looreQuiet)
                .padding(.top, 14)
            }
        }
        .padding(EdgeInsets(top: 40, leading: 28, bottom: 32, trailing: 28))
        .frame(maxWidth: .infinity)
        .background(LooreColor.bgCard, in: RoundedRectangle(cornerRadius: LooreRadius.large))
        .overlay(RoundedRectangle(cornerRadius: LooreRadius.large).strokeBorder(LooreColor.border))
        .shadow(color: LooreColor.shadow.opacity(0.3), radius: 30, y: 16)
    }

    // MARK: Pieces

    private var xButton: some View {
        Button {
            xError = nil
            showXLogin = true
        } label: {
            HStack(spacing: 10) {
                XLogo(size: 18)
                Text("Sign in with X")
            }
            .frame(maxWidth: .infinity)
        }
        .buttonStyle(SignInButtonStyle(emphasis: .primary))
        .padding(.bottom, 12)
        .accessibilityIdentifier("signin.x")
    }

    /// "Trouble signing in?": the web's help line (the letter's note look, a dotted
    /// accent underline under muted words). A tap opens the card with the notes.
    private var helpLineButton: some View {
        Button {
            withAnimation(LooreMotion.micro) { helpOpen = true }
        } label: {
            Text(Self.helpLine)
                .font(LooreFont.sans(12.5, .light))
                .foregroundStyle(LooreColor.textMuted)
                .underline(pattern: .dot, color: LooreColor.accent)
                .padding(.vertical, 6)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .anchorPreference(key: SignInHelpAnchor.self, value: .bounds) { $0 }
        .padding(.bottom, 4)
        .accessibilityIdentifier("signin.help")
    }

    private var divider: some View {
        HStack(spacing: 12) {
            HairlineDivider()
            Text("or")
                .font(LooreFont.sans(12, .regular))
                .tracking(1)
                .foregroundStyle(LooreColor.textMuted)
            HairlineDivider()
        }
        .padding(.vertical, 16)
    }

    private var emailForm: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("EMAIL ADDRESS")
                .font(LooreFont.sans(11.2, .regular))
                .tracking(1.7)
                .foregroundStyle(LooreColor.textMuted)
                .padding(.bottom, 8)
            TextField("", text: $email, prompt: loorePrompt("you@example.com"))
                .textFieldStyle(LooreTextFieldStyle(isFocused: focused == .email))
                .keyboardType(.emailAddress)
                .textContentType(.emailAddress)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .submitLabel(.send)
                .focused($focused, equals: .email)
                .onSubmit(sendLink)
                .padding(.bottom, 12)
                .accessibilityIdentifier("signin.emailField")
            if let emailError {
                errorText(emailError).padding(.bottom, 12)
            }
            Button(sending ? "Sending..." : "Send Sign-in Link", action: sendLink)
                .buttonStyle(SignInButtonStyle(emphasis: .submit))
                .disabled(sending || email.trimmingCharacters(in: .whitespaces).isEmpty)
                .accessibilityIdentifier("signin.send")
        }
        .padding(.top, 16)
    }

    private var sentConfirmation: some View {
        VStack(spacing: 8) {
            Text("Check your inbox")
                .font(LooreFont.serif(19.2, .light))
                .foregroundStyle(LooreColor.accent)
            (Text("We sent a sign-in link to ")
             + Text(email.trimmingCharacters(in: .whitespaces)).foregroundColor(LooreColor.textPrimary)
             + Text(".\nIt expires in 15 minutes."))
                .font(LooreFont.sans(14.4, .light))
                .foregroundStyle(LooreColor.textMuted)
                .multilineTextAlignment(.center)
                .lineSpacing(4)
        }
        .padding(.bottom, 24)
    }

    private var pasteSection: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("PASTE THE LINK FROM THE EMAIL")
                .font(LooreFont.sans(11.2, .regular))
                .tracking(1.7)
                .foregroundStyle(LooreColor.textMuted)
                .padding(.bottom, 8)
            Text("In the email, touch and hold the sign-in button, choose Copy Link, then paste it here.")
                .font(LooreFont.sans(13.6, .light))
                .foregroundStyle(LooreColor.textSecondary)
                .lineSpacing(3)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 12)
            HStack(spacing: 8) {
                TextField("", text: $pasted, prompt: loorePrompt("Sign-in link"), axis: .vertical)
                    .lineLimit(1...3)
                    .textFieldStyle(LooreTextFieldStyle(isFocused: focused == .link))
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .keyboardType(.URL)
                    .focused($focused, equals: .link)
                    .accessibilityIdentifier("signin.linkField")
                PasteButton(payloadType: String.self) { strings in
                    guard let first = strings.first else { return }
                    Task { @MainActor in
                        pasted = first
                        verify()
                    }
                }
                .labelStyle(.iconOnly)
                .buttonBorderShape(.roundedRectangle(radius: LooreRadius.small))
                .tint(LooreColor.accent)
                .accessibilityIdentifier("signin.paste")
            }
            .padding(.bottom, 12)
            if let linkError {
                errorText(linkError).padding(.bottom, 12)
            }
            Button(verifying ? "Signing in..." : "Sign in", action: verify)
                .buttonStyle(SignInButtonStyle(emphasis: .submit))
                .disabled(verifying || pasted.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                .accessibilityIdentifier("signin.submitLink")
            Text("A link that creates a new account works once. If you already opened it in Safari, send yourself a new one.")
                .font(LooreFont.sans(12, .light))
                .foregroundStyle(LooreColor.textMuted)
                .lineSpacing(3)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 14)
        }
    }

    private func errorText(_ text: String) -> some View {
        Text(text)
            .font(LooreFont.sans(13.6, .light))
            .foregroundStyle(LooreColor.accent)
            .lineSpacing(3)
            .multilineTextAlignment(.center)
            .frame(maxWidth: .infinity)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityIdentifier("signin.error")
    }

    // MARK: Actions

    private func sendLink() {
        let address = email.trimmingCharacters(in: .whitespaces)
        guard !sending, !address.isEmpty else { return }
        sending = true
        emailError = nil
        Task {
            do {
                _ = try await app.auth.sendMagicLink(email: address)
                withAnimation(LooreMotion.quick) { step = .sent }
            } catch {
                emailError = (error as? AuthFailure)?.message ?? "Something went wrong. Please try again."
            }
            sending = false
        }
    }

    private func verify() {
        let text = pasted
        guard !verifying, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        verifying = true
        linkError = nil
        focused = nil
        Task {
            do {
                let landing = try await app.auth.verifyMagicLink(pasted: text)
                await app.signInCompleted(landing: landing)
            } catch let mismatch as AuthService.InviteMismatch {
                inviteMismatch = mismatch
            } catch {
                linkError = (error as? AuthFailure)?.message ?? MagicLink.genericFailure
            }
            verifying = false
        }
    }

    private func handleXLogin(_ result: Result<WebLoginResult, AuthFailure>) {
        switch result {
        case .success(let login):
            do {
                try app.auth.adoptWebLoginCookies(login.cookies, landing: login.landing)
                let landing = WebLoginRouting.appLanding(login.landing)
                Task { await app.signInCompleted(landing: landing) }
            } catch {
                xError = (error as? AuthFailure)?.message
            }
        case .failure(let failure):
            xError = failure.message
        }
    }
}

/// Where the help line is, for its card (resolved in the screen's own space).
private struct SignInHelpAnchor: PreferenceKey {
    static var defaultValue: Anchor<CGRect>? { nil }
    static func reduce(value: inout Anchor<CGRect>?, nextValue: () -> Anchor<CGRect>?) {
        value = value ?? nextValue()
    }
}

/// The help line's card on the screen, placed as the web's `LinkPreviews` places
/// it: below the line, or above it when there is less room below; its left edge
/// at the line's, kept 8 pt inside the screen. A tap anywhere else (the card
/// included) closes it. For VoiceOver the card is read first, as one element,
/// with a Close element after it; the escape gesture closes it too.
private struct SignInHelpOverlay: View {
    let anchor: Anchor<CGRect>
    let notes: [String]
    let close: () -> Void
    @State private var cardHeight: CGFloat = 0
    @AccessibilityFocusState private var cardFocused: Bool

    /// The web's `GAP` and `EDGE` (`LinkPreviews.js`), and a note card's widest
    /// (`.loore-link-preview[data-kind="note"]`: 19rem).
    private static let gap: CGFloat = 8
    private static let edge: CGFloat = 8
    private static let maxWidth: CGFloat = LooreFont.rem(19)

    var body: some View {
        GeometryReader { proxy in
            let line = proxy[anchor]
            let size = proxy.size
            let width = min(Self.maxWidth, size.width - 2 * Self.edge)
            let left = max(Self.edge, min(line.minX, size.width - width - Self.edge))
            let roomBelow = size.height - line.maxY - Self.gap - Self.edge
            let roomAbove = line.minY - Self.gap - Self.edge
            let below = roomBelow >= cardHeight || roomBelow >= roomAbove
            let wanted = below ? line.maxY + Self.gap : line.minY - Self.gap - cardHeight
            let top = max(Self.edge, min(wanted, size.height - cardHeight - Self.edge))
            ZStack(alignment: .topLeading) {
                Color.clear
                    .contentShape(Rectangle())
                    .onTapGesture(perform: close)
                    .accessibilityElement()
                    .accessibilityLabel("Close")
                    .accessibilityAddTraits(.isButton)
                    .accessibilityAction { close() }
                SignInHelpCard(notes: notes)
                    .frame(width: width)
                    .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { cardHeight = $0 }
                    .offset(x: left, y: top)
                    .allowsHitTesting(false)
                    .accessibilitySortPriority(1)
                    .accessibilityFocused($cardFocused)
            }
            .frame(width: size.width, height: size.height, alignment: .topLeading)
        }
        .accessibilityElement(children: .contain)
        .accessibilityAddTraits(.isModal)
        .accessibilityAction(.escape) { close() }
        .onAppear { cardFocused = true }
    }
}

/// The web letter's note card (`.loore-link-preview`, a note's): the card surface
/// with a hairline border, radius 8 and the shadow `0 10px 36px rgba(0,0,0,.35)`,
/// padding .75rem .95rem .7rem, and the notes in the reading serif at 1rem in the
/// text colour, line height 1.5, .3rem apart.
private struct SignInHelpCard: View {
    let notes: [String]

    private static let size = LooreFont.rem(1)

    var body: some View {
        VStack(alignment: .leading, spacing: LooreFont.rem(0.3)) {
            ForEach(notes, id: \.self) { note in
                Text(note)
                    .font(LooreFont.reading(Self.size))
                    .foregroundStyle(LooreColor.textPrimary)
                    .lineSpacing(max(0, Self.size * (1.5 - LooreFont.readingLineHeight)))
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .padding(EdgeInsets(top: LooreFont.rem(0.75), leading: LooreFont.rem(0.95),
                            bottom: LooreFont.rem(0.7), trailing: LooreFont.rem(0.95)))
        .background(LooreColor.bgCard, in: RoundedRectangle(cornerRadius: LooreRadius.small))
        .overlay(RoundedRectangle(cornerRadius: LooreRadius.small).strokeBorder(LooreColor.border))
        .shadow(color: LooreColor.shadow.opacity(0.35), radius: 18, y: 10)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("signin.helpCard")
    }
}

/// The login page's backdrop: two soft radial gradients on `bg-deep`.
private struct SignInBackdrop: View {
    var body: some View {
        GeometryReader { proxy in
            ZStack {
                LooreColor.bgDeep
                RadialGradient(colors: [LooreColor.gradientOverlay1, .clear],
                               center: UnitPoint(x: 0.5, y: 0), startRadius: 0,
                               endRadius: proxy.size.height * 0.6)
                RadialGradient(colors: [LooreColor.gradientOverlay2, .clear],
                               center: UnitPoint(x: 0.8, y: 0.2), startRadius: 0,
                               endRadius: proxy.size.width * 0.5)
            }
        }
        .ignoresSafeArea()
    }
}

/// The login page's buttons (`.loore-login-btn-*`): full width, radius 8.
private struct SignInButtonStyle: ButtonStyle {
    enum Emphasis { case primary, secondary, submit }
    let emphasis: Emphasis
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(LooreFont.sans(15, emphasis == .secondary ? .light : .regular))
            .foregroundStyle(foreground(configuration.isPressed))
            .padding(.vertical, 13)
            .padding(.horizontal, 20)
            .frame(maxWidth: .infinity)
            .background(configuration.isPressed ? LooreColor.accentSubtle : Color.clear,
                        in: RoundedRectangle(cornerRadius: LooreRadius.small))
            .overlay(RoundedRectangle(cornerRadius: LooreRadius.small)
                .strokeBorder(emphasis == .submit ? LooreColor.accent : LooreColor.border, lineWidth: 1))
            .contentShape(RoundedRectangle(cornerRadius: LooreRadius.small))
            .opacity(isEnabled ? 1 : 0.5)
    }

    private func foreground(_ pressed: Bool) -> Color {
        switch emphasis {
        case .primary: return LooreColor.textPrimary
        case .secondary: return pressed ? LooreColor.textPrimary : LooreColor.textSecondary
        case .submit: return LooreColor.accent
        }
    }
}
