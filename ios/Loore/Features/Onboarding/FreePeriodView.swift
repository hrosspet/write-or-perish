import SwiftUI

/// First letters (#849; Peter, 2026-12-10): an invited person's free period
/// starts when they start it, in a dialog. Until then the server opens only
/// their letter and their first reflection, which the app does not have
/// (both are on the web, at the link in the letter). Opening the app shows the
/// dialog at once; "Not now" (or a tap beside it) leaves this plain screen:
/// where the first reflection continues, the way back to the dialog, and what
/// every account can always do (sign out, download its data, delete itself).
/// The app names no price, whatever the server's `price` says (the App Store
/// rule `NoSubscriptionView` keeps): the design's variant without the price.
/// A person who signed up uninvited (Peter, 2026-12-11) has no letter: the
/// screen shows the question their first reflection opens with (the server's
/// words, with its one audio file when it is there) and the words without a
/// letter.
struct FreePeriodView: View {
    @Environment(AppState.self) private var app
    @State private var dialogShown = true
    @State private var starting = false
    @State private var startError: String?
    @State private var deleteModel: DeleteAccountModel?
    @State private var exporting = false
    @State private var exportFile: ExportFile?
    @State private var signOutQuestion = false

    @State private var playingQuestion = false

    private var days: Int { app.user?.freePeriod?.days ?? 14 }
    /// Signed up uninvited (Peter, 2026-12-11): no letter; the screen shows the
    /// question their first reflection opens with, the server's words.
    private var uninvited: Bool { app.user?.freePeriod?.uninvited == true }
    private var question: FirstQuestion? { app.user?.freePeriod?.question }
    /// Set to No AI with no first reflection: the dialog says why there is none.
    private var aiOff: Bool { app.user?.freePeriod?.aiOff == true }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 0) {
                    LooreLogo(size: 40)
                        .opacity(0.6)
                        .padding(.bottom, 32)
                    if uninvited, !aiOff {
                        Text(FreePeriodText.questionEyebrow.uppercased())
                            .font(LooreFont.sans(11.5, .regular))
                            .tracking(2)
                            .foregroundStyle(LooreColor.accent)
                            .padding(.bottom, 14)
                    }
                    Text(Self.screenMessage(uninvited: uninvited, question: question, aiOff: aiOff))
                        .font(LooreFont.serif(28, .light, relativeTo: .title))
                        .foregroundStyle(LooreColor.textPrimary)
                        .multilineTextAlignment(.center)
                        .lineSpacing(4)
                        .padding(.bottom, 16)
                        .accessibilityAddTraits(.isHeader)
                        .accessibilityIdentifier("freePeriod.screenMessage")
                    if uninvited, !aiOff, question?.hasAudio == true {
                        // The one file made for everyone; never a speech request.
                        Button(playingQuestion ? "Stop" : FreePeriodText.listenLabel) { toggleQuestion() }
                            .buttonStyle(.looreLink)
                            .padding(.bottom, 20)
                            .accessibilityIdentifier("freePeriod.listen")
                    }
                    Text(aiOff ? FreePeriodText.screenBodyAiOff(days: days)
                         : uninvited ? FreePeriodText.screenBodyUninvited(days: days)
                         : FreePeriodText.screenBody(days: days))
                        .font(LooreFont.body)
                        .foregroundStyle(LooreColor.textSecondary)
                        .multilineTextAlignment(.center)
                        .lineSpacing(5)
                        .padding(.bottom, 28)
                    // Opens the dialog again: the period starts there (D1).
                    Button(FreePeriodText.startLabel(days: days)) { dialogShown = true }
                        .buttonStyle(.looreFilled)
                        .accessibilityIdentifier("freePeriod.screenStart")
                    if let startError, !dialogShown {
                        Text(startError)
                            .font(LooreFont.meta)
                            .foregroundStyle(LooreColor.error)
                            .padding(.top, 12)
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
                             aiOff: aiOff, onStart: start, onNotNow: { dialogShown = false })
        }
        .onAppear {
            if deleteModel == nil { deleteModel = DeleteAccountModel(app: app) }
        }
        .onDisappear { app.audio.stopFirstQuestion() }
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
                // dialog closes with it.
                if app.user?.freePeriodNotStarted != true { dialogShown = false }
            } catch {
                startError = FreePeriodText.startFailed
            }
        }
    }

    /// The screen's heading: the letter's sentence for an invited person; the
    /// question for an uninvited one (a fixed sentence when an older server
    /// sends none).
    static func screenMessage(uninvited: Bool, question: FirstQuestion?, aiOff: Bool = false) -> String {
        guard uninvited else { return FreePeriodText.screenMessage }
        if aiOff { return FreePeriodText.screenMessageAiOff }
        let text = (question?.text ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? FreePeriodText.screenMessageUninvited : text
    }

    private func toggleQuestion() {
        if playingQuestion {
            app.audio.stopFirstQuestion()
            playingQuestion = false
            return
        }
        playingQuestion = true
        Task {
            _ = await app.audio.playFirstQuestion()
            playingQuestion = false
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

/// The dialog that starts the free period (the design of 2026-12-10, its
/// variant without the price): N free days, a row of N marks from today to
/// the end date, what follows them, Start and Not now.
struct FreePeriodDialog: View {
    let days: Int
    var starting = false
    var error: String?
    /// An uninvited person: the words without a letter.
    var uninvited = false
    /// Set to No AI with no first reflection: the words say why there is none.
    var aiOff = false
    let onStart: () -> Void
    let onNotNow: () -> Void

    var body: some View {
        LooreDialogCard(title: FreePeriodText.title(days: days)) {
            DialogBodyText(attributed: AttributedString(FreePeriodText.introLead(uninvited: uninvited,
                                                                                 aiOff: aiOff))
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
                ChoiceButton(title: starting ? "Starting…" : FreePeriodText.startLabel(days: days),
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
            Text(FreePeriodText.notNowNote(uninvited: uninvited))
                .font(LooreFont.meta)
                .foregroundStyle(LooreColor.textMuted)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}
