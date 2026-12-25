import SwiftUI
import UIKit

/// A live call with Loore (the web's `CallPage`, `docs/LIVE-CALL.md`): what is said
/// stands above the sound, what the call does and its round buttons below. The
/// words have their room whether they are there or not, so that neither the sound
/// nor the buttons move. Longer than their room, the words scroll: the buttons stay
/// in reach at every text size. On its side: the words left, the rest right.
struct CallView: View {
    let nodeId: Int?

    @Environment(AppState.self) private var app
    @Environment(\.verticalSizeClass) private var verticalSize
    @Environment(\.dynamicTypeSize) private var textSize

    private var call: CallController { app.audio.call }
    private var isLive: Bool { call.phase == .live || call.phase == .ending }
    /// Words that are not saved get the pulse's room, too.
    private var hasUnsaved: Bool { call.phase == .over && call.over?.unsaved?.isEmpty == false }
    private var showsEnd: Bool { isLive && call.picture?.words?.isEmpty == false }
    /// Written, also the first one: in a call Loore doesn't say it.
    private var question: String {
        VoiceView.prompt(question: app.user?.freePeriod?.question, threadId: nodeId, spoken: false)
            ?? CurrentUser.everydayQuestion
    }

    var body: some View {
        GeometryReader { screen in
            // The web's: a short screen gives the sound less.
            let isLow = verticalSize == .compact || screen.size.height < 600 || textSize.isAccessibilitySize
            let soundHeight: CGFloat = isLow ? 124 : EcgView.box.height
            if verticalSize == .compact {
                HStack(spacing: 40) {
                    CallAbove(alignment: .center, showsEnd: showsEnd) { above }
                    VStack(spacing: 0) {
                        if !hasUnsaved { sound(soundHeight) }
                        below
                    }
                    .frame(maxWidth: .infinity)
                }
            } else {
                VStack(spacing: 0) {
                    CallAbove(alignment: hasUnsaved ? .center : .bottom, showsEnd: showsEnd) { above }
                    if !hasUnsaved { sound(soundHeight) }
                    below.frame(maxHeight: hasUnsaved ? nil : .infinity, alignment: .top)
                }
            }
        }
        .padding(.horizontal, 24)
        .padding(.bottom, 8)
        .loorePageBackground(glow: true)
        .navigationBarBackButtonHidden(isLive)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            // Without its back button the bar would go, and everything would move up.
            ToolbarItem(placement: .principal) {
                Color.clear.frame(width: 1, height: 1).accessibilityHidden(true)
            }
        }
        .toolbar(.hidden, for: .tabBar)
        // The page's glow goes on under the bar, without an edge.
        .toolbarBackground(.hidden, for: .navigationBar)
        .onAppear { call.appeared(nodeId: nodeId) }
        .onDisappear { call.closed() }
    }

    @ViewBuilder private var above: some View {
        switch call.phase {
        case .before, .starting:
            CallBefore(call: call, question: question)
        case .live, .ending:
            CallSaid(call: call, question: question)
        case .over:
            CallOver(outcome: call.over)
        }
    }

    @ViewBuilder private func sound(_ height: CGFloat) -> some View {
        Group {
            if isLive {
                CallLine(wave: call.wave, state: call.picture?.state ?? .listening, room: height)
            } else {
                // It has a margin for the Voice screen.
                EcgView(active: call.phase == .starting, showScanline: false, dim: call.phase != .starting)
                    .padding(.bottom, -32)
            }
        }
        .frame(maxWidth: 440)
        .frame(height: height)
    }

    @ViewBuilder private var below: some View {
        switch call.phase {
        case .before, .starting: CallStartButtons(call: call)
        case .live, .ending: CallButtons(call: call)
        case .over: CallOverButtons(call: call)
        }
    }
}

// MARK: Above the sound

/// The words' room: they stand at its lower edge and grow upwards; only what is
/// longer than the room scrolls.
private struct CallAbove<Content: View>: View {
    var alignment: Alignment
    /// Of the person's own words the newest matter.
    var showsEnd: Bool
    @ViewBuilder var content: () -> Content

    var body: some View {
        ViewThatFits(in: .vertical) {
            words
            ScrollView { words }
                .defaultScrollAnchor(showsEnd ? .bottom : .top)
                // Words end in a haze where more of them follow, not in a cut line.
                .mask(VStack(spacing: 0) {
                    LinearGradient(colors: [.clear, .black], startPoint: .top, endPoint: .bottom).frame(height: 10)
                    Color.black
                    LinearGradient(colors: [.black, .clear], startPoint: .top, endPoint: .bottom).frame(height: 14)
                })
                .id(showsEnd)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: alignment)
    }

    private var words: some View {
        VStack(spacing: 16) { content() }
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true) // whole, or scrolled; never cut
            .frame(maxWidth: 560)
            .frame(maxWidth: .infinity)
            .padding(.top, 8)
            .padding(.bottom, 12)
    }
}

private extension Text {
    /// The question, and what has happened: the serif of the Voice screen's.
    func callTitle() -> some View {
        font(LooreFont.serif(19.2, .light, italic: true, relativeTo: .body))
            .foregroundStyle(LooreColor.textSecondary)
            .lineSpacing(4)
            .accessibilityAddTraits(.isHeader)
    }

    func callText() -> some View {
        font(LooreFont.sans(15.2, .light))
            .foregroundStyle(LooreColor.textSecondary)
            .lineSpacing(4)
    }
}

private struct CallBefore: View {
    let call: CallController
    let question: String
    @Environment(AppState.self) private var app
    @Environment(\.openURL) private var openURL

    var body: some View {
        if let problem = call.problem {
            Text("The call hasn't started").callTitle()
            Text(problem.text).callText()
                .accessibilityIdentifier("call.problem")
            if problem.isAccountSettings {
                Button("Account settings") { app.open(.account(anchor: "ai-usage")) }
                    .buttonStyle(CallLinkStyle())
            } else if problem.text == CallController.microphoneOffText {
                Button("Open Settings") {
                    if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) }
                }
                .buttonStyle(CallLinkStyle())
            }
        } else {
            VStack(spacing: 5) {
                Text("Speak as you would on the phone. When you pause, Loore answers aloud.").callText()
                Text("You can speak over it at any time: it stops and listens.").callText()
                Text("Headphones work best. What you both say is saved as a thread.").callText()
            }
            .padding(.bottom, 8)
            // It goes when the call starts, and leaves its room.
            .opacity(call.phase == .starting ? 0 : 1)
            .animation(.easeOut(duration: 0.4), value: call.phase)
            .accessibilityHidden(call.phase == .starting)
            Text(question).callTitle()
        }
    }
}

/// What is said now: the person's newest words, or Loore's sentence whole.
private struct CallSaid: View {
    let call: CallController
    let question: String
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    // INTRODUCED HEURISTICS (the web's): about six lines of the person's words, the
    // newest; a sentence of Loore's longer than this is set smaller.
    private static let shown = 280
    private static let longSentence = 260

    static let explanations: [CallPicture.State: String] = [
        .reconnecting: "The connection is gone for the moment. Go on speaking: Loore keeps what you say "
            + "and answers when it is back.",
        .noMicrophone: CallController.microphoneLostText,
    ]

    var body: some View {
        let picture = call.picture
        let state = picture?.state ?? .listening
        let words = picture?.words.flatMap { $0.isEmpty ? nil : $0 }
        let loore = words == nil ? picture?.loore.flatMap { $0.isEmpty ? nil : $0 } : nil
        let explanation = call.isHeld ? CallController.heldText
            : picture?.blocked ?? Self.explanations[state] ?? picture?.note
        if words == nil, loore == nil, explanation == nil {
            Text(question).callTitle()
        }
        if let words {
            Text(CallWords.tail(of: words, length: Self.shown))
                .font(LooreFont.serif(19.2, .regular, relativeTo: .body))
                .foregroundStyle(LooreColor.accentHover)
                .lineSpacing(4)
                .accessibilityLabel("You: \(words)")
                .accessibilityIdentifier("call.words")
        }
        if let loore {
            Text(loore)
                .font(LooreFont.serif(loore.count > Self.longSentence ? 16.8 : 19.2, .regular, relativeTo: .body))
                // Loore's last sentence once it was said: still there, no longer now.
                .foregroundStyle(state == .speaking ? LooreColor.textPrimary : LooreColor.textSecondary)
                .lineSpacing(4)
                .animation(reduceMotion ? nil : .easeOut(duration: 0.6), value: state)
                .accessibilityLabel("Loore: \(loore)")
                .accessibilityIdentifier("call.loore")
        }
        if let explanation {
            Text(explanation).callText()
                .accessibilityIdentifier("call.explanation")
        }
    }
}

private struct CallOver: View {
    let outcome: CallOutcome?

    private static let why: [CallEndReason: String] = [
        .quiet: "The call ended because nobody spoke for three minutes.",
        .leave: "The call ended when you left.",
    ]

    var body: some View {
        Text("The call is over").callTitle()
        if let outcome {
            if let message = outcome.message ?? Self.why[outcome.reason] {
                Text(message).callText().accessibilityIdentifier("call.why")
            }
            if let unsaved = outcome.unsaved {
                Text((outcome.trying
                    ? "Your last words are not saved yet. Loore keeps trying while this page is open."
                    : "Your last words could not be saved.")
                    + (unsaved.isEmpty ? "" : " To be safe, copy them:")).callText()
                    .accessibilityIdentifier("call.unsaved")
                if !unsaved.isEmpty { CallUnsavedWords(text: unsaved) }
            } else if outcome.node != nil {
                Text("What you both said is in the thread.").callText()
            }
        }
    }
}

private struct CallUnsavedWords: View {
    let text: String
    @State private var isCopied = false

    var body: some View {
        VStack(spacing: 10) {
            Text(text)
                .font(LooreFont.serif(19.2, .regular, relativeTo: .body))
                .foregroundStyle(LooreColor.textPrimary)
                .lineSpacing(4)
                .multilineTextAlignment(.leading)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 18)
                .padding(.vertical, 14)
                .overlay(RoundedRectangle(cornerRadius: LooreRadius.control).stroke(LooreColor.border, lineWidth: 1))
            Button(isCopied ? "Copied" : "Copy") {
                UIPasteboard.general.string = text
                isCopied = true
            }
            .buttonStyle(CallLinkStyle())
            .accessibilityIdentifier("call.copy")
        }
    }
}

// MARK: Below the sound

/// What the call does, in a word.
private struct CallStateText: View {
    var text: String
    var isWord = true

    var body: some View {
        Text(text.isEmpty ? " " : text)
            .font(LooreFont.sans(isWord ? 19.2 : 15.2, .light))
            .tracking(isWord ? 1.9 : 0)
            .foregroundStyle(LooreColor.textSecondary)
            .multilineTextAlignment(.center)
            .minimumScaleFactor(0.6)
            .lineLimit(isWord ? 1 : 2)
            .frame(minHeight: 40, alignment: .top)
            .padding(.bottom, 10)
    }
}

/// The Voice screen's round button, with its name under it.
private struct CallRing<Icon: View>: View {
    var name: String
    var isQuiet = false
    var width: CGFloat = 96
    @ViewBuilder var icon: () -> Icon

    var body: some View {
        VStack(spacing: 10) {
            icon()
                .font(.system(size: 22))
                .foregroundStyle(LooreColor.accent)
                .frame(width: 72, height: 72)
                .overlay(Circle().stroke(isQuiet ? LooreColor.borderHover : LooreColor.accent, lineWidth: 2))
            Text(name)
                .font(LooreFont.sans(13.6, .light))
                .foregroundStyle(LooreColor.textSecondary)
                .multilineTextAlignment(.center)
                .lineLimit(2) // a headset's name
                .minimumScaleFactor(0.8)
        }
        // Three stand side by side at every text size.
        .dynamicTypeSize(...DynamicTypeSize.accessibility1)
        .frame(width: width)
        .contentShape(Rectangle())
    }
}

private struct CallRingStyle: ButtonStyle {
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .background(alignment: .top) {
                Circle().fill(LooreColor.accentGlow).frame(width: 72, height: 72)
                    .opacity(configuration.isPressed ? 1 : 0)
            }
            .opacity(isEnabled ? 1 : 0.4)
    }
}

/// A quiet link on the call's screen.
private struct CallLinkStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(LooreFont.sans(14.4, .light))
            .foregroundStyle(LooreColor.accentHover)
            .underline(color: LooreColor.borderHover)
            .frame(minHeight: 44)
            .padding(.horizontal, 12)
            .contentShape(Rectangle())
            .opacity(configuration.isPressed ? 0.7 : 1)
    }
}

private struct CallStartButtons: View {
    let call: CallController

    var body: some View {
        let isStarting = call.phase == .starting
        VStack(spacing: 0) {
            CallStateText(text: !isStarting ? ""
                : call.asksForMicrophone ? "Starting. Your iPhone asks for the microphone." : "Starting", isWord: false)
                .accessibilityIdentifier("call.starting")
            Button { call.start() } label: {
                CallRing(name: "Start the call", width: 200) {
                    Circle().fill(LooreColor.accent).frame(width: 16, height: 16)
                }
            }
            .buttonStyle(CallRingStyle())
            .disabled(isStarting)
            .accessibilityLabel("Start the call")
            .accessibilityIdentifier("call.start")
        }
    }
}

private struct CallButtons: View {
    let call: CallController
    @State private var saidAloud: String?

    private static let states: [CallPicture.State: String] = [
        .muted: "Muted", .listening: "Listening", .thinking: "Thinking", .speaking: "Speaking",
        .reconnecting: "Reconnecting", .noMicrophone: "No microphone", .ending: "Ending", .ended: "Ending",
    ]
    /// Said by VoiceOver when it changes. Not that Loore thinks or speaks: that
    /// would be read out over Loore's voice, in every turn.
    private static let aloud: Set<CallPicture.State> = [.listening, .muted, .reconnecting, .noMicrophone, .ending]

    private var state: CallPicture.State {
        if call.phase == .ending { return .ending }
        return call.isHeld ? .noMicrophone : call.picture?.state ?? .listening
    }

    var body: some View {
        let isMuted = call.picture?.muted ?? false
        VStack(spacing: 0) {
            CallStateText(text: Self.states[state] ?? "")
                .accessibilityIdentifier("call.state")
            HStack(alignment: .top, spacing: 12) {
                if call.isHeld {
                    Button { call.goOn() } label: {
                        CallRing(name: "Continue") { Image(systemName: "mic.fill") }
                    }
                    .accessibilityLabel("Continue")
                    .accessibilityIdentifier("call.continue")
                } else {
                    Button { call.mute(!isMuted) } label: {
                        CallRing(name: isMuted ? "Unmute" : "Mute", isQuiet: !isMuted) {
                            Image(systemName: isMuted ? "mic.slash.fill" : "mic.fill")
                        }
                    }
                    .accessibilityLabel(isMuted ? "Unmute" : "Mute")
                    .accessibilityIdentifier("call.mute")
                }
                Button { call.end() } label: {
                    CallRing(name: "End") {
                        RoundedRectangle(cornerRadius: 2).fill(LooreColor.accent).frame(width: 14, height: 14)
                    }
                }
                .accessibilityLabel("End")
                .accessibilityIdentifier("call.end")
                placeMenu
            }
            .buttonStyle(CallRingStyle())
            .disabled(call.phase == .ending)
        }
        .onChange(of: state, initial: true) { _, state in
            guard Self.aloud.contains(state), let word = Self.states[state], word != saidAloud else { return }
            saidAloud = word
            UIAccessibility.post(notification: .announcement, argument: word)
        }
    }

    /// Where Loore's voice is heard.
    private var placeMenu: some View {
        Menu {
            Picker("Sound", selection: Binding(get: { call.place }, set: { call.choose($0) })) {
                ForEach(call.places) { Label($0.name, systemImage: $0.symbol).tag($0) }
            }
        } label: {
            CallRing(name: call.place.name, isQuiet: true) { Image(systemName: call.place.symbol) }
        }
        .accessibilityLabel("Sound: \(call.place.name)")
        .accessibilityIdentifier("call.place")
    }
}

private struct CallOverButtons: View {
    let call: CallController

    var body: some View {
        VStack(spacing: 8) {
            if let node = call.nodeId, !call.isSignedOut {
                Button("Open the thread") { call.openThread(node) }
                    .buttonStyle(RecoveryButtonStyle(accent: true))
                    .accessibilityIdentifier("call.openThread")
            }
            if call.isSignedOut {
                Button("Sign in") { call.openThread(nil) }
                    .buttonStyle(RecoveryButtonStyle(accent: true))
                    .accessibilityIdentifier("call.signIn")
            } else if call.over?.trying != true {
                Group {
                    if call.nodeId == nil {
                        Button("Start again") { call.start() }.buttonStyle(RecoveryButtonStyle(accent: true))
                    } else {
                        Button("Start again") { call.start() }.buttonStyle(CallLinkStyle())
                    }
                }
                .accessibilityIdentifier("call.startAgain")
            }
        }
        .padding(.top, 20)
    }
}
