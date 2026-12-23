import SwiftUI

/// A live call with Loore (the web's `CallPage`): what is said above, the
/// sound in the middle, the state in a word, and round buttons below — Mute,
/// End, and, new here, the place the sound goes to (`docs/LIVE-CALL.md`,
/// "iPhone"). Pressing "Start a call" elsewhere opens this screen; the first
/// time it explains a call instead of starting one.
struct CallView: View {
    let nodeId: Int?

    @Environment(AppState.self) private var app

    private var call: CallController { app.audio.call }

    var body: some View {
        ZStack {
            LooreColor.bgDeep.ignoresSafeArea()
            VStack(spacing: 0) {
                switch call.phase {
                case .before, .starting: Before(call: call, nodeId: nodeId)
                case .live, .ending: Live(call: call)
                case .over: Over(call: call, nodeId: nodeId)
                }
            }
            .padding(.horizontal, LooreSpacing.lg)
        }
        .navigationBarBackButtonHidden(call.phase == .live || call.phase == .ending)
        .toolbar(call.phase == .live || call.phase == .ending ? .hidden : .automatic, for: .tabBar)
        .statusBarHidden(call.phase == .live || call.phase == .ending)
        .onAppear { call.appeared(nodeId: nodeId) }
        .onDisappear { call.screenClosed() }
    }
}

private struct Round<Content: View>: View {
    var name: String
    var quiet = false
    var enabled = true
    var action: () -> Void
    @ViewBuilder var icon: () -> Content

    var body: some View {
        VStack(spacing: 8) {
            VoiceRoundButton(enabled: enabled, dimmed: quiet ? 0.6 : 1, action: action) { icon() }
            Text(name)
                .font(LooreFont.sans(13, .light))
                .foregroundStyle(LooreColor.textSecondary)
        }
    }
}

private struct Before: View {
    let call: CallController
    let nodeId: Int?
    @Environment(AppState.self) private var app

    private var question: String {
        nodeId != nil ? "What's on your mind?" : "What's on your mind?"
    }

    var body: some View {
        Spacer()
        VStack(spacing: 20) {
            if let problem = call.problem {
                Text("The call hasn't started")
                    .font(LooreFont.serif(22, .light, italic: true))
                    .foregroundStyle(LooreColor.textPrimary)
                Text(problem.text)
                    .font(LooreFont.sans(15, .light))
                    .foregroundStyle(LooreColor.textSecondary)
                    .multilineTextAlignment(.center)
                    .accessibilityIdentifier("call.problem")
                if problem.isAccountSettings {
                    Button("Account settings") { app.open(.account(anchor: "ai-usage")) }
                        .buttonStyle(RecoveryButtonStyle(accent: true))
                }
            } else {
                VStack(spacing: 10) {
                    Text("Speak as you would on the phone. When you pause, Loore answers aloud.")
                    Text("You can speak over it at any time: it stops and listens.")
                    Text("Headphones work best. What you both say is saved as a thread.")
                }
                .font(LooreFont.sans(14.5, .light))
                .foregroundStyle(LooreColor.textSecondary)
                .multilineTextAlignment(.center)
                .lineSpacing(4)
                .padding(.bottom, 8)
                Text(question)
                    .font(LooreFont.serif(22, .light, italic: true))
                    .foregroundStyle(LooreColor.textMuted)
            }
        }
        .frame(maxWidth: 420)
        Spacer()
        EcgView(active: call.phase == .starting, showScanline: false, dim: call.phase != .starting)
        Text(call.phase == .starting ? "Starting. Your phone may ask for the microphone." : "")
            .font(LooreFont.sans(13, .light))
            .foregroundStyle(LooreColor.textMuted)
            .frame(height: 18)
        Round(name: "Start the call", enabled: call.phase != .starting, action: { call.start(nodeId: nodeId) }) {
            RecordGlyph(enabled: call.phase != .starting).scaleEffect(0.7)
        }
        .padding(.bottom, 40)
        .accessibilityIdentifier("call.start")
        Spacer().frame(height: 20)
    }
}

private struct Live: View {
    let call: CallController

    private static let states: [CallPicture.State: String] = [
        .muted: "Muted", .listening: "Listening", .thinking: "Thinking", .speaking: "Speaking",
        .reconnecting: "Reconnecting", .noMicrophone: "No microphone", .ending: "Ending", .ended: "Ending",
    ]
    private static let explanations: [CallPicture.State: String] = [
        .reconnecting: "The connection is gone for the moment. Go on speaking: Loore keeps what you say "
            + "and answers when it is back.",
        .noMicrophone: CallController.microphoneBlockedText,
    ]

    var body: some View {
        let picture = call.picture
        let ending = call.phase == .ending
        VStack(spacing: 0) {
            Spacer()
            above(picture)
            Spacer()
            CallLine(wave: call.wave)
                .padding(.bottom, 6)
            Text(call.isHeld ? "No microphone" : Self.states[picture?.state ?? .listening] ?? "Listening")
                .font(LooreFont.sans(15, .light))
                .tracking(1.6)
                .foregroundStyle(LooreColor.textSecondary)
                .padding(.bottom, 28)
                .accessibilityIdentifier("call.state")
            HStack(spacing: 28) {
                if call.isHeld {
                    Round(name: "Continue", action: { call.systemInterruptionEnded(shouldResume: true) }) {
                        Image(systemName: "mic.fill").foregroundStyle(LooreColor.accent)
                    }
                    .accessibilityIdentifier("call.continue")
                } else {
                    Round(name: picture?.muted == true ? "Unmute" : "Mute", quiet: picture?.muted != true,
                          enabled: !ending, action: { call.mute(!(picture?.muted ?? false)) }) {
                        Image(systemName: picture?.muted == true ? "mic.slash.fill" : "mic.fill")
                            .foregroundStyle(LooreColor.accent)
                    }
                    .accessibilityIdentifier("call.mute")
                }
                Round(name: "End", enabled: !ending, action: { call.end() }) {
                    RoundedRectangle(cornerRadius: 2).fill(LooreColor.accent).frame(width: 14, height: 14)
                }
                .accessibilityIdentifier("call.end")
                placePicker
            }
            .padding(.bottom, 40)
        }
        .frame(maxWidth: 480)
    }

    @ViewBuilder private var placePicker: some View {
        if call.places.count > 1 {
            Menu {
                ForEach(call.places) { place in
                    Button { call.choosePlace(place) } label: {
                        Label(place.name, systemImage: place.symbol)
                        if place == call.place { Image(systemName: "checkmark") }
                    }
                }
            } label: {
                VStack(spacing: 8) {
                    VoiceRoundButton(size: 56, action: {}) {
                        Image(systemName: call.place.symbol).foregroundStyle(LooreColor.accent)
                    }
                    .allowsHitTesting(false)
                    Text(call.place.name)
                        .font(LooreFont.sans(13, .light))
                        .foregroundStyle(LooreColor.textSecondary)
                }
            }
            .accessibilityIdentifier("call.place")
        }
    }

    @ViewBuilder private func above(_ picture: CallPicture?) -> some View {
        let words = picture?.words
        let loore = picture?.loore
        let explanation = call.isHeld ? CallController.microphoneBlockedText
            : (picture?.blocked ?? picture.flatMap { Self.explanations[$0.state] } ?? picture?.note)
        VStack(spacing: 14) {
            if let words, !words.isEmpty {
                Text(tail(words, 280))
                    .font(LooreFont.sans(17, .regular))
                    .foregroundStyle(LooreColor.accentHover)
                    .multilineTextAlignment(.center)
            } else if let loore, !loore.isEmpty {
                Text(loore)
                    .font(LooreFont.sans(loore.count > 260 ? 15 : 17, .regular))
                    .foregroundStyle(LooreColor.textPrimary)
                    .multilineTextAlignment(.center)
            }
            if let explanation {
                Text(explanation)
                    .font(LooreFont.sans(13.5, .light))
                    .foregroundStyle(LooreColor.textMuted)
                    .multilineTextAlignment(.center)
            }
        }
        .frame(maxWidth: 460, minHeight: 120)
        .animation(.easeOut(duration: 0.2), value: words)
    }

    private func tail(_ text: String, _ count: Int) -> String {
        guard text.count > count else { return text }
        let start = text.index(text.endIndex, offsetBy: -count)
        return String(text[start...])
    }
}

private struct Over: View {
    let call: CallController
    let nodeId: Int?
    @Environment(AppState.self) private var app

    private static let why: [CallEndReason: String] = [
        .quiet: "The call ended because nobody spoke for three minutes.",
        .leave: "The call ended when you left.",
    ]

    var body: some View {
        let over = call.over
        Spacer()
        VStack(spacing: 16) {
            Text("The call is over")
                .font(LooreFont.serif(24, .light, italic: true))
                .foregroundStyle(LooreColor.textPrimary)
            if let message = over?.message ?? over.flatMap({ Self.why[$0.reason] }) {
                Text(message)
                    .font(LooreFont.sans(14.5, .light))
                    .foregroundStyle(LooreColor.textSecondary)
                    .multilineTextAlignment(.center)
            }
            if let unsaved = over?.unsaved {
                Text((over?.trying == true
                    ? "Your last words are not saved yet. Loore keeps trying while this page is open."
                    : "Your last words could not be saved.")
                    + (unsaved.isEmpty ? "" : " To be safe, copy them:"))
                    .font(LooreFont.sans(13.5, .light))
                    .foregroundStyle(LooreColor.textMuted)
                    .multilineTextAlignment(.center)
                if !unsaved.isEmpty {
                    Text(unsaved)
                        .font(LooreFont.sans(14, .regular))
                        .foregroundStyle(LooreColor.textPrimary)
                        .padding(14)
                        .background(RoundedRectangle(cornerRadius: LooreRadius.control).fill(LooreColor.bgCard))
                        .textSelection(.enabled)
                }
            } else if over != nil {
                Text("What you both said is in the thread.")
                    .font(LooreFont.sans(13.5, .light))
                    .foregroundStyle(LooreColor.textMuted)
            }
        }
        .frame(maxWidth: 420)
        Spacer()
        HStack(spacing: 16) {
            if let node = call.nodeId, over?.unsaved == nil {
                Button("Open the thread") { app.open(.thread(id: node, awaitLLM: nil)) }
                    .buttonStyle(RecoveryButtonStyle(accent: true))
                    .accessibilityIdentifier("call.openThread")
            }
            Button("Start again") { call.start(nodeId: call.nodeId ?? nodeId) }
                .buttonStyle(RecoveryButtonStyle(accent: false))
                .accessibilityIdentifier("call.startAgain")
        }
        .padding(.bottom, 60)
    }
}
