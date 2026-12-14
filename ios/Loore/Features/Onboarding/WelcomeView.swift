import SwiftUI

/// First visit after approval (web `WelcomePage`, map E §11.2): the hero, the
/// first-entry prompt (opens Write New Entry), the prefill consent card, the
/// import card (opens the import picker), the How-to link and closing lines.
struct WelcomeView: View {
    @Environment(AppState.self) private var app
    @State private var writing = false
    @State private var importing = false

    static let welcomeQuestion = "What brought you to Loore — and what are you hoping to find here?"

    /// The first-entry card's question: for a person who signed up uninvited
    /// (Peter, 2026-12-11), the question Loore asks them first once their free
    /// period runs, the server's words; else the welcome question.
    static func firstEntryPrompt(_ freePeriod: FreePeriodState?) -> String {
        guard let freePeriod, freePeriod.uninvited else { return welcomeQuestion }
        let text = (freePeriod.question?.text ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? welcomeQuestion : text
    }

    /// The greeting's sentence (web `welcomeIntro`); with the Beta's wording
    /// (the user's `beta_wording`) it says Beta instead of alpha.
    static func introText(betaWording: Bool) -> String {
        betaWording
            ? "You're one of the first people here. Loore is in Beta — still changing. Your experience and your feedback shape what Loore becomes."
            : "You're one of the first people here. This is an alpha — things are raw, evolving, alive. Your experience and your feedback shape what Loore becomes."
    }

    var body: some View {
        ScrollView {
            VStack(spacing: 0) {
                hero
                card(eyebrow: "Your first entry",
                     prompt: Self.firstEntryPrompt(app.user?.freePeriod)) {
                    CTAButton(title: "Start writing") { writing = true }
                        .accessibilityIdentifier("welcome.startWriting")
                    Text("You can type or record a voice note — whatever feels natural.")
                        .font(LooreFont.sans(12.5, .light))
                        .foregroundStyle(LooreColor.textMuted)
                        .multilineTextAlignment(.center)
                        .padding(.top, 16)
                }
                .padding(.top, 16)
                .padding(.bottom, 64)
                .looreFadeIn()

                PrefillConsentCard(eyebrow: "Already on X?")
                    .padding(.bottom, 40)
                    .looreFadeIn()

                card(eyebrow: "Already have a journal?",
                     prompt: "Import your Obsidian journals, markdown files, or exported tweets. Your lore doesn't start from zero.") {
                    CTAButton(title: "Import data") { importing = true }
                        .accessibilityIdentifier("welcome.import")
                }
                .padding(.bottom, 40)
                .looreFadeIn()

                Button { app.open(.webPage(path: "/how-to")) } label: {
                    Text("See practical tips & workflows →")
                        .accessibilityLabel("See practical tips & workflows")
                        .font(LooreFont.sans(14.1, .light))
                        .foregroundStyle(LooreColor.accent)
                        .padding(.bottom, 2)
                        .overlay(alignment: .bottom) { Rectangle().fill(LooreColor.accentGlow).frame(height: 1) }
                }
                .buttonStyle(.plain)
                .looreFadeIn(delay: 0.08)

                closing
            }
            .padding(.horizontal, 32)
            .frame(maxWidth: 580)
            .frame(maxWidth: .infinity)
        }
        .loorePageBackground(glow: true)
        .navigationBarTitleDisplayMode(.inline)
        .sheet(isPresented: $writing) { WriteNewEntrySheet() }
        .sheet(isPresented: $importing) {
            NavigationStack {
                ScrollView {
                    // A link in it (the PDF sentence's References) closes this sheet first.
                    ImportDataSection(compact: true) { importing = false }
                        .padding(LooreSpacing.gutter)
                }
                .background(LooreColor.bgCard)
                .navigationTitle("Import Data")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Close") { importing = false } }
                }
            }
            .presentationBackground(LooreColor.bgCard)
        }
    }

    private var hero: some View {
        VStack(spacing: 0) {
            LooreLogo(size: 32).opacity(0.5).padding(.bottom, 24).looreFadeIn()
            (Text("Welcome to ")
             + Text("Loore").font(LooreFont.serif(32, .light, italic: true, relativeTo: .largeTitle)).foregroundColor(LooreColor.accent)
             + Text("."))
                .font(LooreFont.serif(32, .light, relativeTo: .largeTitle))
                .foregroundStyle(LooreColor.textPrimary)
                .multilineTextAlignment(.center)
                .padding(.bottom, 19)
                .looreFadeIn(delay: 0.1)
                .accessibilityAddTraits(.isHeader)
            Text(Self.introText(betaWording: app.user?.betaWording ?? false))
                .font(LooreFont.bodyLarge)
                .foregroundStyle(LooreColor.textSecondary)
                .lineSpacing(6.3)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .looreFadeIn(delay: 0.18)
        }
        .frame(minHeight: UIScreen.main.bounds.height * 0.55)
        .padding(.top, 64)
        .padding(.bottom, 32)
    }

    private func card<Content: View>(eyebrow: String, prompt: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(spacing: 0) {
            Text(eyebrow.uppercased())
                .font(LooreFont.sans(10.9, .regular))
                .tracking(1.96)
                .foregroundStyle(LooreColor.accent.opacity(0.6))
                .padding(.bottom, 19)
            Text(prompt)
                .font(LooreFont.sans(17.6, .light))
                .foregroundStyle(LooreColor.textPrimary)
                .lineSpacing(8)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 29)
            content()
        }
        .padding(.vertical, 35.2)
        .padding(.horizontal, 32)
        .frame(maxWidth: .infinity)
        .background {
            ZStack {
                LooreColor.bgCard
                RadialGradient(colors: [LooreColor.accentGlow, .clear], center: UnitPoint(x: 0.5, y: 0), startRadius: 0,
                               endRadius: 150)
                    .opacity(0.5)
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(LooreColor.border))
    }

    private var closing: some View {
        VStack(spacing: 0) {
            AccentRule().opacity(0.6).padding(.bottom, 40)
            Text("There's no wrong way to do this.")
                .font(LooreFont.serif(19.2, .light, relativeTo: .title3))
                .foregroundStyle(LooreColor.textSecondary)
                .padding(.bottom, 13)
            Text("Write about today. Talk about a dream. Process something that's been sitting in you. Loore will meet you wherever you are.")
                .font(LooreFont.sans(15.2, .light))
                .foregroundStyle(LooreColor.textMuted)
                .lineSpacing(6.3)
                .padding(.bottom, 24)
            Text("If something's broken or feels wrong, tell us.\nThis is ours to shape together.")
                .font(LooreFont.sans(13.6, .light))
                .foregroundStyle(LooreColor.textMuted.opacity(0.7))
        }
        .multilineTextAlignment(.center)
        .fixedSize(horizontal: false, vertical: true)
        .padding(.top, 32)
        .padding(.bottom, 80)
        .looreFadeIn()
    }
}
