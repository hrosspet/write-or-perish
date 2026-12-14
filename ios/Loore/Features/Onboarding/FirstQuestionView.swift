import SwiftUI

/// The question Loore prepares for a person who signed up uninvited, once their
/// free period runs (Peter, 2026-12-11; "we want the phone apps to mirror the
/// web apps"): the web's `/first-reflection` page on the iPhone. `RootView`
/// shows it in place of the app while the server says the question is pending
/// (`free_period.question.pending`: not answered, not skipped, AI allowed on
/// the account), so the person lands on it after Start and comes back to it
/// until they answer or skip it. "Answer by voice" / "Answer in text" make the
/// thread through the web's route (the question as Loore's first message, no
/// model call) and open it on the app's own Voice or thread screen; "Not now"
/// skips it for good. Account, sign-out and the data download stay on it
/// (deletion is in Account). The question's words are the server's; its audio
/// is the one file made for everyone, never a speech request.
struct FirstQuestionView: View {
    @Environment(AppState.self) private var app
    /// What is under way: "voice", "text" or "skip".
    @State private var busy: String?
    @State private var error: String?
    @State private var playing = false
    @State private var exporting = false
    @State private var exportFile: ExportFile?
    @State private var signOutQuestion = false

    private var question: FirstQuestion? { app.user?.freePeriod?.question }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 0) {
                    Text(FirstQuestionText.eyebrow.uppercased())
                        .font(LooreFont.sans(11.5, .regular))
                        .tracking(2)
                        .foregroundStyle(LooreColor.accent)
                        .padding(.bottom, 20)
                    Text(question?.text ?? "")
                        .font(LooreFont.serif(28, .light, relativeTo: .title))
                        .foregroundStyle(LooreColor.textPrimary)
                        .multilineTextAlignment(.center)
                        .lineSpacing(4)
                        .padding(.bottom, 20)
                        .accessibilityAddTraits(.isHeader)
                        .accessibilityIdentifier("firstQuestion.question")
                    if question?.hasAudio == true {
                        Button(playing ? FirstQuestionText.stopListening : FirstQuestionText.listen) {
                            toggleListening()
                        }
                        .buttonStyle(.looreLink)
                        .padding(.bottom, 24)
                        .accessibilityIdentifier("firstQuestion.listen")
                    }
                    VStack(spacing: 10) {
                        if app.user?.voiceModeEnabled == true {
                            Button(busy == "voice" ? "Opening…" : FirstQuestionText.answerByVoice) {
                                answer(byVoice: true)
                            }
                            .buttonStyle(.looreFilled)
                            .accessibilityIdentifier("firstQuestion.voice")
                        }
                        Button(busy == "text" ? "Opening…" : FirstQuestionText.answerInText) {
                            answer(byVoice: false)
                        }
                        .buttonStyle(.looreFilled)
                        .accessibilityIdentifier("firstQuestion.text")
                    }
                    .disabled(busy != nil)
                    Text(FirstQuestionText.privateNote)
                        .font(LooreFont.meta)
                        .foregroundStyle(LooreColor.textMuted)
                        .multilineTextAlignment(.center)
                        .padding(.top, 16)
                    Button(FirstQuestionText.notNow) { skip() }
                        .buttonStyle(.looreLink)
                        .disabled(busy != nil)
                        .padding(.top, 20)
                        .accessibilityIdentifier("firstQuestion.notNow")
                    if let error {
                        Text(error)
                            .font(LooreFont.meta)
                            .foregroundStyle(LooreColor.error)
                            .multilineTextAlignment(.center)
                            .padding(.top, 12)
                            .accessibilityIdentifier("firstQuestion.error")
                    }
                    NavigationLink(FirstQuestionText.account) { AccountView() }
                        .buttonStyle(.looreLink)
                        .padding(.top, 48)
                        .accessibilityIdentifier("firstQuestion.account")
                    Button("Sign out") { app.requestSignOut(question: $signOutQuestion) }
                        .buttonStyle(.looreLink)
                        .padding(.top, 20)
                        .accessibilityIdentifier("firstQuestion.signOut")
                    Button(exporting ? "Preparing your data…" : NoSubscriptionView.downloadLabel) { download() }
                        .buttonStyle(.looreLink)
                        .disabled(exporting)
                        .padding(.top, 20)
                        .accessibilityIdentifier("firstQuestion.export")
                }
                .padding(.horizontal, LooreSpacing.lg)
                .padding(.vertical, 72)
                .frame(maxWidth: 520)
                .frame(maxWidth: .infinity)
            }
            .background(LooreColor.bgDeep.ignoresSafeArea())
        }
        .signOutQuestion($signOutQuestion)
        .onDisappear { app.audio.stopFirstQuestion() }
        .sheet(item: $exportFile) { file in
            ShareSheet(items: [file.url]) {
                try? FileManager.default.removeItem(at: file.url)
            }
        }
    }

    private func answer(byVoice: Bool) {
        guard busy == nil else { return }
        busy = byVoice ? "voice" : "text"
        error = nil
        app.audio.stopFirstQuestion()
        Task {
            defer { busy = nil }
            do {
                try await app.answerFirstQuestion(byVoice: byVoice)
            } catch {
                self.error = Self.refusal(error)
            }
        }
    }

    private func skip() {
        guard busy == nil else { return }
        busy = "skip"
        error = nil
        app.audio.stopFirstQuestion()
        Task {
            defer { busy = nil }
            do {
                try await app.skipFirstQuestion()
            } catch {
                self.error = FirstQuestionText.openFailed
            }
        }
    }

    /// The server's sentence for a refusal (No AI, say), else the page's own.
    static func refusal(_ error: Error) -> String {
        if let apiError = error as? APIError, let said = apiError.serverMessage, !said.isEmpty {
            return said
        }
        return FirstQuestionText.openFailed
    }

    private func toggleListening() {
        if playing {
            app.audio.stopFirstQuestion()
            playing = false
            return
        }
        playing = true
        Task {
            _ = await app.audio.playFirstQuestion()
            playing = false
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
