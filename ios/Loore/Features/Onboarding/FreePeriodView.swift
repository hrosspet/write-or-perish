import SwiftUI

/// First letters (#849; Peter, 2026-12-10): an invited person's free period
/// starts when they start it, in a dialog. Until then the server opens only
/// their letter and their first reflection, which the app does not have
/// (both are on the web, at the link in the letter). Opening the app shows the
/// dialog at once; "Not now" (or a tap beside it) leaves this plain screen:
/// where the first reflection continues (or that it is complete), "Open your
/// letter" (in Safari), a button that starts the period at once (Peter,
/// 2026-12-22: "Only one click should be needed"), and what every account can
/// always do (sign out, download its data, delete itself).
/// The app names no price, whatever the server's `price` says (the App Store
/// rule `NoSubscriptionView` keeps): the design's variant without the price.
/// A person who signed up uninvited (Peter, 2026-12-11) has no letter and no
/// first reflection before the start: the same dialog right after sign-up, in
/// words without them; once they start, Home, which asks them their first
/// question (`HomeView`), as on the web.
struct FreePeriodView: View {
    @Environment(AppState.self) private var app
    @Environment(\.openURL) private var openURL
    @Environment(\.scenePhase) private var scenePhase
    @State private var dialogShown = true
    @State private var starting = false
    @State private var startError: String?
    @State private var deleteModel: DeleteAccountModel?
    @State private var screen: FreePeriodScreenModel?
    @State private var exporting = false
    @State private var exportFile: ExportFile?
    @State private var signOutQuestion = false

    private var days: Int { app.user?.freePeriod?.days ?? 14 }
    /// Signed up uninvited: the words without a letter.
    private var uninvited: Bool { app.user?.freePeriod?.uninvited == true }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 0) {
                    LooreLogo(size: 40)
                        .opacity(0.6)
                        .padding(.bottom, 32)
                    Text(uninvited ? FreePeriodText.screenMessageUninvited
                         : (screen?.title ?? FreePeriodText.screenMessage))
                        .font(LooreFont.serif(28, .light, relativeTo: .title))
                        .foregroundStyle(LooreColor.textPrimary)
                        .multilineTextAlignment(.center)
                        .lineSpacing(4)
                        .padding(.bottom, 16)
                        .accessibilityAddTraits(.isHeader)
                        .accessibilityIdentifier("freePeriod.screenMessage")
                    Text(uninvited ? FreePeriodText.screenBodyUninvited(days: days)
                         : (screen?.body ?? FreePeriodText.screenBody(days: days)))
                        .font(LooreFont.body)
                        .foregroundStyle(LooreColor.textSecondary)
                        .multilineTextAlignment(.center)
                        .lineSpacing(5)
                        .padding(.bottom, 28)
                    // Starts the period, without the dialog again.
                    Button(FreePeriodText.startButton(days: days, starting: starting), action: start)
                        .buttonStyle(.looreFilled)
                        .disabled(starting)
                        .accessibilityIdentifier("freePeriod.screenStart")
                    Text(FreePeriodText.startNote(days: days))
                        .font(LooreFont.meta)
                        .foregroundStyle(LooreColor.textMuted)
                        .multilineTextAlignment(.center)
                        .lineSpacing(4)
                        .padding(.top, 14)
                        .accessibilityIdentifier("freePeriod.startNote")
                    // The letter is on the web (the app has no letter page and
                    // takes over no loore.org link): Safari, where the person
                    // read it, opens it.
                    if let url = screen?.letterURL {
                        Button(FreePeriodText.openLetterLabel) { openURL(url) }
                            .buttonStyle(.looreOutline)
                            .padding(.top, 12)
                            .accessibilityIdentifier("freePeriod.openLetter")
                    }
                    if let startError, !dialogShown {
                        Text(startError)
                            .font(LooreFont.meta)
                            .foregroundStyle(LooreColor.error)
                            .padding(.top, 12)
                            .accessibilityIdentifier("freePeriod.screenError")
                    }
                    Button("Sign out") { app.requestSignOut(question: $signOutQuestion) }
                        .buttonStyle(.looreLink)
                        .padding(.top, 40)
                        .accessibilityIdentifier("freePeriod.signOut")
                    Button(exporting ? "Preparing your data…" : NoSubscriptionView.downloadLabel) { download() }
                        .buttonStyle(.looreLink)
                        .disabled(exporting)
                        .padding(.top, 20)
                        .accessibilityIdentifier("freePeriod.export")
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
        // A tap beside the card is "Not now": the dialog closes, this screen stays.
        .looreDialog(isPresented: $dialogShown) {
            FreePeriodDialog(days: days, starting: starting, error: startError, uninvited: uninvited,
                             note: uninvited ? FreePeriodText.notNowNoteUninvited
                                : (screen?.note ?? FreePeriodText.notNowNote),
                             onStart: start, onNotNow: { dialogShown = false })
        }
        .onAppear {
            if deleteModel == nil { deleteModel = DeleteAccountModel(app: app) }
            if screen == nil {
                let model = FreePeriodScreenModel(app: app)
                screen = model
                Task { await model.load() }
            }
        }
        // Back from Safari, where the reflection may have reached its limit.
        .onChange(of: scenePhase) { _, phase in
            if phase == .active, let screen { Task { await screen.load() } }
        }
        .sheet(item: $exportFile) { file in
            ShareSheet(items: [file.url]) {
                try? FileManager.default.removeItem(at: file.url)
            }
        }
    }

    private func start() {
        guard !starting else { return }
        starting = true
        startError = nil
        Task {
            defer { starting = false }
            do {
                try await app.startFreePeriod()
                // Started: the user read again opens the app (RootView); the
                // dialog closes with it. Still not started: the user could not
                // be read, and a second press reads them (the web's own line).
                if app.user?.freePeriodNotStarted == true {
                    startError = FreePeriodText.startFailed
                } else {
                    dialogShown = false
                }
            } catch {
                startError = FreePeriodText.startFailed
            }
        }
    }

    private func download() {
        guard !exporting else { return }
        exporting = true
        Task {
            defer { exporting = false }
            do {
                guard let file = try await DataExport.download(app) else { return }
                exportFile = ExportFile(url: file)
            } catch {
                app.toasts.show(DataExport.failedMessage)
            }
        }
    }
}

/// The dialog that starts the free period (the design of 2026-12-10, its
/// variant without the price): N free days, a row of N marks from today to
/// the end date, what follows them, Start and Not now.
struct FreePeriodDialog: View {
    let days: Int
    var starting = false
    var error: String?
    /// An uninvited person: the words without a letter.
    var uninvited = false
    /// The line under "Not now" (it changes once the reflection is complete,
    /// and has no letter for an uninvited person).
    var note = FreePeriodText.notNowNote
    let onStart: () -> Void
    let onNotNow: () -> Void

    var body: some View {
        LooreDialogCard(title: FreePeriodText.title(days: days)) {
            DialogBodyText(attributed: AttributedString(FreePeriodText.introLead(uninvited: uninvited))
                           + DialogBodyText.strong(FreePeriodText.introStrong(days: days)))
            VStack(spacing: 6) {
                HStack(spacing: 5) {
                    ForEach(0..<max(days, 1), id: \.self) { index in
                        RoundedRectangle(cornerRadius: 3)
                            .fill(index == 0 ? LooreColor.accent : LooreColor.borderHover)
                            .frame(maxWidth: .infinity)
                            .frame(height: 6)
                    }
                }
                HStack {
                    Text(FreePeriodText.today)
                    Spacer()
                    Text(FreePeriodText.endText(days: days))
                }
                .font(LooreFont.meta)
                .foregroundStyle(LooreColor.textMuted)
            }
            .accessibilityElement(children: .combine)
            .padding(.vertical, 4)
            DialogBodyText(text: FreePeriodText.afterwards)
            VStack(spacing: 8) {
                ChoiceButton(title: FreePeriodText.startButton(days: days, starting: starting),
                             tone: .accent, action: onStart)
                    .disabled(starting)
                    .accessibilityIdentifier("freePeriod.start")
                ChoiceButton(title: FreePeriodText.notNowLabel, action: onNotNow)
                    .disabled(starting)
                    .accessibilityIdentifier("freePeriod.notNow")
            }
            .padding(.top, 4)
            if let error {
                Text(error)
                    .font(LooreFont.meta)
                    .foregroundStyle(LooreColor.error)
                    .accessibilityIdentifier("freePeriod.error")
            }
            Text(note)
                .font(LooreFont.meta)
                .foregroundStyle(LooreColor.textMuted)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// What the plain screen says, from the user and `GET /api/free-period`
/// (the Beta walk of 2026-12-12: it pointed at "the link in your letter"
/// with no link, and said "continues" after the reflection was complete).
@MainActor
@Observable
final class FreePeriodScreenModel {
    private let app: AppState
    /// The server says the first reflection reached its limit before the start.
    private(set) var reflectionComplete = false
    /// The letter's path from `GET /api/free-period`, when the user lacks it.
    private(set) var serverLetterPath: String?

    init(app: AppState) {
        self.app = app
    }

    private var days: Int { app.user?.freePeriod?.days ?? 14 }

    var title: String { reflectionComplete ? FreePeriodText.screenMessageComplete : FreePeriodText.screenMessage }
    var body: String {
        reflectionComplete ? FreePeriodText.screenBodyComplete(days: days) : FreePeriodText.screenBody(days: days)
    }
    var note: String { reflectionComplete ? FreePeriodText.notNowNoteComplete : FreePeriodText.notNowNote }

    /// The person's own letter on Loore's site; nil without one.
    var letterURL: URL? {
        Self.letterURL(path: app.user?.freePeriod?.letterPath ?? serverLetterPath, environment: app.environment)
    }

    /// Only a letter's path (`/invitation/<code>`) on this environment's site:
    /// anything else the server might send opens nothing.
    static func letterURL(path: String?, environment: AppEnvironment) -> URL? {
        let prefix = "/invitation/"
        guard let path, path.hasPrefix(prefix), path.count > prefix.count,
              !path.contains("//"), !path.contains("\\") else { return nil }
        let url = environment.frontendURL(path: path)
        guard url.host == environment.frontendURL(path: "/").host else { return nil }
        return url
    }

    /// Reads the first reflection's state; a failure keeps what was shown.
    func load() async {
        guard let info: FreePeriodInfo = try? await app.api.get(APIPath.freePeriod) else { return }
        reflectionComplete = info.reflectionComplete
        serverLetterPath = info.letterPath
    }
}
