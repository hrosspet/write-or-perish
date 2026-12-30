import SwiftUI
import UIKit

/// The Voice screen while it records, for an account with the live conversation (the
/// web's `CallScreen`, `docs/LIVE-CALL.md`): what is said stands above the sound, what
/// happens and Stop below it. The words have their room whether they are there or not,
/// so that neither the sound nor the buttons move. Longer than their room, the words
/// scroll: the buttons stay in reach at every text size. On its side: the words left,
/// the rest right. When the recording goes on without the conversation, the same
/// screen says so.
struct LiveScreen: View {
    let voice: VoiceTurnController
    let call: CallController
    /// What the screen asked, until somebody speaks; nil where Loore said it aloud.
    let question: String?

    @Environment(\.verticalSizeClass) private var verticalSize
    @Environment(\.dynamicTypeSize) private var textSize

    private var state: LiveState {
        LiveState.of(phase: call.phase, alone: call.alone, picture: call.picture?.state, isHeld: call.isHeld,
                     isStarting: voice.state == .starting, isStopping: voice.isStopping,
                     isInterrupted: voice.isInterrupted, isMuted: voice.isMuted)
    }

    var body: some View {
        let state = state
        GeometryReader { screen in
            // The web's: a short screen gives the sound less.
            let isLow = verticalSize == .compact || screen.size.height < 600 || textSize.isAccessibilitySize
            let soundHeight: CGFloat = isLow ? 124 : EcgView.box.height
            if verticalSize == .compact {
                HStack(spacing: 40) {
                    LiveRoom(alignment: .center, showsEnd: hasWords || explains(state)) { said(state) }
                    VStack(spacing: 0) {
                        // The sound gives way, never the buttons: they stand above the tab bar.
                        GeometryReader { left in
                            sound(state, left.size.height).frame(width: left.size.width)
                        }
                        .frame(maxHeight: soundHeight)
                        LiveButtons(voice: voice, call: call, state: state)
                            // INTRODUCED HEURISTIC: larger, the word above Stop would push it
                            // below the edge of a small phone.
                            .dynamicTypeSize(...DynamicTypeSize.accessibility1)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .frame(maxWidth: .infinity)
                }
            } else {
                VStack(spacing: 0) {
                    LiveRoom(alignment: .bottom, showsEnd: hasWords || explains(state)) { said(state) }
                    sound(state, soundHeight)
                    LiveButtons(voice: voice, call: call, state: state)
                        .frame(maxHeight: .infinity, alignment: .top)
                }
            }
        }
        .padding(.horizontal, 24)
        .padding(.top, 44) // "Text Mode" stands there
        .padding(.bottom, 8)
    }

    private var hasWords: Bool { call.picture?.words?.isEmpty == false }
    /// Why nothing goes on stands below Loore's last sentence: with large text the room is
    /// too small for both. Not where Loore's voice is missing: that answer is read from its
    /// beginning.
    private func explains(_ state: LiveState) -> Bool {
        if state.explanation(call.alone) != nil { return true }
        guard call.isOn, let picture = call.picture else { return false }
        return picture.blocked != nil || picture.note.map { $0 != CallRules.silentReplyText } ?? false
    }

    private func said(_ state: LiveState) -> some View {
        LiveSaid(picture: call.isOn ? call.picture : nil, state: state,
                 explanation: state.explanation(call.alone), question: question)
    }

    @ViewBuilder private func sound(_ state: LiveState, _ height: CGFloat) -> some View {
        Group {
            if call.isOn, let wave = call.wave {
                CallLine(wave: wave, state: state.line, room: height)
            } else {
                // It has a margin for the Voice screen.
                EcgView(active: !voice.isPaused, showScanline: !voice.isPaused)
                    .id(voice.isPaused)
                    .padding(.bottom, -32)
                    .scaleEffect(min(1, height / 110))
            }
        }
        .frame(maxWidth: 440)
        .frame(height: height)
    }
}

/// What happens, in a word.
enum LiveState: String, CaseIterable {
    case starting = "Starting"
    case listening = "Listening"
    case thinking = "Thinking"
    case speaking = "Speaking"
    case muted = "Muted"
    case reconnecting = "Reconnecting"
    case noMicrophone = "No microphone"
    case stopping = "Stopping"
    case untilStop = "Listening until you press Stop"
    case recording = "Recording"
    case paused = "Paused"

    static func of(phase: CallController.Phase?, alone: CallPlainReason?, picture: CallPicture.State?,
                   isHeld: Bool, isStarting: Bool, isStopping: Bool, isInterrupted: Bool, isMuted: Bool) -> LiveState {
        if isStopping || phase == .stopping { return .stopping }
        if isHeld { return .noMicrophone }
        if phase == .starting || isStarting { return .starting }
        if phase == .live {
            switch picture {
            case .thinking?: return .thinking
            case .speaking?: return .speaking
            case .muted?: return .muted
            case .reconnecting?: return .reconnecting
            case .noMicrophone?: return .noMicrophone
            case .ending?, .ended?: return .stopping
            case .listening?, nil: return .listening
            }
        }
        if isInterrupted { return .paused }
        if isMuted { return .muted }
        return alone == .untilStop ? .untilStop : .recording
    }

    /// Said by VoiceOver when it changes. Not that Loore thinks or speaks: that would be
    /// read out over Loore's voice, in every turn.
    var isSaidAloud: Bool { self != .thinking && self != .speaking }

    func explanation(_ alone: CallPlainReason? = nil) -> String? {
        switch self {
        case .reconnecting:
            return "The connection is gone for the moment. Go on speaking: Loore keeps what you say "
                + "and answers when it is back."
        case .noMicrophone: return CallController.microphoneLostText
        case .recording: return alone == .slow ? CallRules.slowStartText : "Loore answers when you press Stop."
        case .paused: return "Recording paused: another app took the microphone. Everything up to then is saved."
        default: return nil
        }
    }

    /// For the line, which shows whose turn it is.
    var line: CallPicture.State {
        switch self {
        case .listening, .untilStop, .recording: return .listening
        case .thinking: return .thinking
        case .speaking: return .speaking
        case .muted, .paused: return .muted
        case .noMicrophone: return .noMicrophone
        case .starting, .reconnecting: return .reconnecting
        case .stopping: return .ending
        }
    }
}

// MARK: Above the sound

/// The words' room: they stand at its lower edge and grow upwards; only what is
/// longer than the room scrolls.
private struct LiveRoom<Content: View>: View {
    var alignment: Alignment
    /// Of the person's own words the newest matter, and why nothing goes on.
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

/// What is said now: the person's newest words, or Loore's sentence whole.
private struct LiveSaid: View {
    let picture: CallPicture?
    let state: LiveState
    let explanation: String?
    let question: String?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    // INTRODUCED HEURISTICS (the web's): about six lines of the person's words, the
    // newest; a sentence of Loore's longer than this is set smaller.
    private static let shown = 280
    private static let longSentence = 260

    var body: some View {
        let words = picture?.words.flatMap { $0.isEmpty ? nil : $0 }
        let loore = words == nil ? picture?.loore.flatMap { $0.isEmpty ? nil : $0 } : nil
        if words == nil, loore == nil, let question {
            Text(question)
                .font(LooreFont.serif(19.2, .light, italic: true, relativeTo: .title2))
                .foregroundStyle(LooreColor.textMuted)
                .lineSpacing(4)
                .accessibilityAddTraits(.isHeader)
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
        if let explanation = picture?.blocked ?? explanation ?? picture?.note {
            Text(explanation)
                .font(LooreFont.sans(15.2, .light))
                .foregroundStyle(LooreColor.textSecondary)
                .lineSpacing(4)
                .accessibilityIdentifier("call.explanation")
        }
    }
}

// MARK: Below the sound

/// What happens, and Stop, where Record was. Beside it, quieter: the microphone, and
/// where Loore is heard.
private struct LiveButtons: View {
    let voice: VoiceTurnController
    let call: CallController
    let state: LiveState
    @State private var saidAloud: LiveState?
    /// Stop stands where Record was: the second tap of a double tap on Record is no
    /// Stop, as on the web. INTRODUCED HEURISTIC: 0.4 s.
    @State private var isFresh = true

    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 2) {
                Text(state.rawValue)
                    .font(LooreFont.sans(19.2, .light))
                    .tracking(1.9)
                    .foregroundStyle(LooreColor.textSecondary)
                    .multilineTextAlignment(.center)
                    .minimumScaleFactor(0.6)
                    .lineLimit(1)
                    .accessibilityIdentifier("call.state")
                if !call.isOn, state != .starting { Elapsed(voice: voice) }
            }
            .frame(minHeight: 50, alignment: .top)
            .padding(.bottom, 6)
            HStack(spacing: 24) {
                if call.hasSound, state != .paused { PlaceMenu(call: call) } else { side }
                middle
                if state == .paused { side } else { beside }
            }
            // Three stand side by side at every text size.
            .dynamicTypeSize(...DynamicTypeSize.accessibility1)
        }
        .task {
            try? await Task.sleep(for: .milliseconds(400))
            isFresh = false
        }
        .onChange(of: state, initial: true) { _, state in
            guard state.isSaidAloud, state != saidAloud else { return }
            saidAloud = state
            UIAccessibility.post(notification: .announcement, argument: state.rawValue)
        }
    }

    /// The room of a side button: Stop stays in the middle.
    private var side: some View { Color.clear.frame(width: 44, height: 44) }

    @ViewBuilder private var middle: some View {
        if state == .paused || call.isHeld && !voice.isStopping {
            VoiceRoundButton(action: { voice.resumeRecording() }) {
                Image(systemName: "play.fill").font(.system(size: 22)).foregroundStyle(LooreColor.accent)
            }
            .accessibilityLabel(call.isHeld ? "Continue" : "Resume recording")
            .accessibilityIdentifier("voice.resume")
        } else {
            VoiceRoundButton(dimmed: voice.isStopping ? 0.5 : 1, action: { if !voice.isStopping, !isFresh { voice.stop() } }) {
                if voice.isStopping {
                    ProgressView().tint(LooreColor.accent)
                } else {
                    stopGlyph(14)
                }
            }
            .accessibilityLabel("Stop and send")
            .accessibilityIdentifier("voice.stop")
        }
    }

    private func stopGlyph(_ size: CGFloat) -> some View {
        RoundedRectangle(cornerRadius: 2).fill(LooreColor.accent).frame(width: size, height: size)
    }

    /// The microphone's button; while another app has the sound, Stop.
    @ViewBuilder private var beside: some View {
        if call.isHeld {
            Button { voice.stop() } label: { quiet { stopGlyph(12) } }
                .buttonStyle(.plain)
                .disabled(voice.isStopping)
                .accessibilityLabel("Stop and send")
                .accessibilityIdentifier("voice.stop")
        } else {
            let isMuted = voice.isMuted
            Button { if isMuted { voice.resumeRecording() } else { voice.pauseRecording() } } label: {
                quiet { Image(systemName: isMuted ? "mic.slash.fill" : "mic.fill") }
            }
            .buttonStyle(.plain)
            .disabled(voice.isStopping || call.picture?.last == true)
            .opacity(voice.isStopping || call.picture?.last == true ? 0.4 : 1)
            .accessibilityLabel(isMuted ? "Unmute" : "Mute")
            .accessibilityIdentifier("call.mute")
        }
    }

}

/// The recording's time. A view of its own, as only it is drawn anew several times a
/// second: with the rest of the screen the open menu was, and a tap on it could be lost.
private struct Elapsed: View {
    let voice: VoiceTurnController

    var body: some View {
        Text(AudioTimeFormat.recording(voice.elapsed))
            .font(LooreFont.sans(15.2, .light))
            .foregroundStyle(LooreColor.textMuted)
            .monospacedDigit()
            .accessibilityIdentifier("voice.elapsed")
    }
}

/// Where Loore's voice is heard. A view of its own too: what the person hears and says
/// changes the buttons beside it.
private struct PlaceMenu: View {
    let call: CallController

    var body: some View {
        Menu {
            Picker("Sound", selection: Binding(get: { call.place }, set: { call.choose($0) })) {
                ForEach(call.places) { Label($0.name, systemImage: $0.symbol).tag($0) }
            }
        } label: {
            quiet { Image(systemName: call.place.symbol) }
        }
        .accessibilityLabel("Sound: \(call.place.name)")
        .accessibilityIdentifier("call.place")
    }
}

/// The look of the two beside Stop.
@MainActor private func quiet<Icon: View>(@ViewBuilder _ icon: () -> Icon) -> some View {
    icon()
        .font(.system(size: 16))
        .foregroundStyle(LooreColor.textSecondary)
        .frame(width: 44, height: 44)
        .overlay(Circle().stroke(LooreColor.borderHover, lineWidth: 1))
        .contentShape(Circle())
}
