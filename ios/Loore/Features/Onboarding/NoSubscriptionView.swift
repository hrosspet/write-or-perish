import SwiftUI

/// Payments on (#438; Peter, 2026-11-12): an account that never had a
/// subscription is not let in, and the server refuses it every other route.
/// The app has one calm screen for it: what the state is, signing out,
/// downloading its data (Peter, 2026-11-13: "yes, Ben should be able to
/// export"; the More menu's export, `DataExport`) and "Delete my account"
/// (every account can delete itself). No price, no link, no button and no
/// hint where to subscribe. When a subscription starts, the next refresh
/// (foreground, or a refused call) lets the account in. After the free days
/// of a letter (#849) it says they have ended, in the web's words, and opens
/// the person's letter in Safari as the free period's start screen does: the
/// letter and the first reflection stay readable on the web.
struct NoSubscriptionView: View {
    @Environment(AppState.self) private var app
    @Environment(\.openURL) private var openURL
    @State private var deleteModel: DeleteAccountModel?
    /// After the free days: the letter's address, built as `FreePeriodView`'s
    /// (the user's path, else `GET /api/free-period`'s).
    @State private var letterScreen: FreePeriodScreenModel?
    @State private var exporting = false
    @State private var exportFile: ExportFile?
    @State private var signOutQuestion = false

    static let message = "Your account has no active subscription yet."
    static let downloadLabel = "Download your data"

    /// The heading, and the line under it after the free days (#849): the web's
    /// subscribe page says "Your free days have ended" then, with its line
    /// (no price, no way to buy); any other account reads `message`.
    static func texts(user: CurrentUser?) -> (title: String, line: String?) {
        if user?.freePeriod?.state == "ended" { return (FreePeriodText.endedTitle, FreePeriodText.endedLine) }
        return (message, nil)
    }

    /// "Open your letter" shows only after the free days, and only when the
    /// person has a letter (the start screen's condition: a letter's URL).
    static func showsLetter(user: CurrentUser?) -> Bool {
        user?.freePeriod?.state == "ended"
    }

    private var letterURL: URL? {
        Self.showsLetter(user: app.user) ? letterScreen?.letterURL : nil
    }

    var body: some View {
        let texts = Self.texts(user: app.user)
        NavigationStack {
            ScrollView {
                VStack(spacing: 0) {
                    LooreLogo(size: 40)
                        .opacity(0.6)
                        .padding(.bottom, 32)
                    Text(texts.title)
                        .font(LooreFont.serif(28, .light, relativeTo: .title))
                        .foregroundStyle(LooreColor.textPrimary)
                        .multilineTextAlignment(.center)
                        .lineSpacing(4)
                        .padding(.bottom, texts.line == nil ? 40 : 16)
                        .accessibilityAddTraits(.isHeader)
                        .accessibilityIdentifier("noSubscription.message")
                    if let line = texts.line {
                        Text(line)
                            .font(LooreFont.body)
                            .foregroundStyle(LooreColor.textSecondary)
                            .multilineTextAlignment(.center)
                            .lineSpacing(5)
                            .padding(.bottom, letterURL == nil ? 40 : 24)
                            .accessibilityIdentifier("noSubscription.line")
                    }
                    // The letter is on the web; Safari opens it, as on the
                    // free period's start screen.
                    if let url = letterURL {
                        VStack(spacing: 10) {
                            Button(FreePeriodText.openLetterLabel) { openURL(url) }
                                .buttonStyle(.looreOutline)
                                .accessibilityIdentifier("noSubscription.openLetter")
                            Text(FreePeriodText.letterStaysReadable)
                                .font(LooreFont.meta)
                                .foregroundStyle(LooreColor.textMuted)
                                .multilineTextAlignment(.center)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(.bottom, 40)
                    }
                    // "Start from your tweets?" (#697): with payments on, a new
                    // account comes here, not to the waitlist that asked it before.
                    PrefillConsentCard(eyebrow: "Already on X?")
                        .padding(.bottom, 40)
                    Button("Sign out") { app.requestSignOut(question: $signOutQuestion) }
                        .buttonStyle(.looreLink)
                        .accessibilityIdentifier("noSubscription.signOut")
                    Button(exporting ? "Preparing your data…" : Self.downloadLabel) { download() }
                        .buttonStyle(.looreLink)
                        .disabled(exporting)
                        .padding(.top, 20)
                        .accessibilityIdentifier("noSubscription.export")
                    if let deleteModel, deleteModel.isAvailable {
                        DeleteAccountSection(model: deleteModel)
                            .frame(maxWidth: 420)
                            .padding(.top, 48)
                    }
                }
                .padding(.horizontal, LooreSpacing.lg)
                .padding(.vertical, 72)
                .frame(maxWidth: 520)
                .frame(maxWidth: .infinity)
            }
            .background(LooreColor.bgDeep.ignoresSafeArea())
        }
        .signOutQuestion($signOutQuestion)
        .onAppear {
            if deleteModel == nil { deleteModel = DeleteAccountModel(app: app) }
            if letterScreen == nil, Self.showsLetter(user: app.user) {
                let model = FreePeriodScreenModel(app: app)
                letterScreen = model
                Task { await model.load() }
            }
        }
        .sheet(item: $exportFile) { file in
            // The file goes when the sheet closes, shared or not.
            ShareSheet(items: [file.url]) {
                try? FileManager.default.removeItem(at: file.url)
            }
        }
    }

    private func download() {
        guard !exporting else { return }
        exporting = true
        Task {
            defer { exporting = false }
            do {
                exportFile = ExportFile(url: try await DataExport.download(app.api))
            } catch {
                app.toasts.show(DataExport.failedMessage)
            }
        }
    }
}
