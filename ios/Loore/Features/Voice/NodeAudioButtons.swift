import SwiftUI

/// The speaker icon on nodes, profiles and saved references (web `SpeakerIcon`).
/// Shown when the user has voice mode or the node is public; where AI usage does
/// not let AI read (`speechOff`) it shows at 35 % and does nothing. The audio
/// plays in the global player (the mini-player above the tab bar).
struct SpeakerButton: View {
    let target: ListenTarget
    var content: String?
    var isPublic = false
    var aiUsage: AIUsage?
    /// The user's own recording (#438): playable without voice mode, while
    /// payments are on, so a lapsed account keeps listening to what it said.
    var ownRecording = false
    /// A saved reference whose speech is stored (`has_tts`): it plays whatever
    /// the account's AI usage, as playing a file sends nothing to a model.
    var hasTTS = false
    /// Called once new TTS finished generating (the edit dialog then knows the node has audio).
    var onTtsGenerated: (() -> Void)?

    @Environment(AppState.self) private var app

    private var noAIAccess: Bool {
        Self.speechOff(target: target, aiUsage: aiUsage,
                       accountAIUsage: app.user?.defaultAIUsage, hasTTS: hasTTS)
    }

    /// Speech sends the text to a speech model, so the server generates it only
    /// where AI may read (`speech_allowed`): nodes, model replies included, and
    /// profile versions whose `ai_usage` is chat or train. A saved reference has
    /// no AI usage of its own: the account's Default AI usage decides, and its
    /// stored speech still plays. An unknown `aiUsage` (nil) does not turn the
    /// icon off.
    static func speechOff(target: ListenTarget, aiUsage: AIUsage?,
                          accountAIUsage: AIUsage? = nil, hasTTS: Bool = false) -> Bool {
        switch target {
        case .node, .profile:
            guard let aiUsage else { return false }
            return !aiUsage.allowsAI
        case .item:
            guard let accountAIUsage, !hasTTS else { return false }
            return !accountAIUsage.allowsAI
        }
    }

    var body: some View {
        if app.user?.voiceModeEnabled == true || isPublic || ownRecording {
            let loading = app.audio.isLoading(target)
            let playing = app.audio.isPlaying(target)
            Button {
                guard !noAIAccess, !loading else { return }
                app.audio.listen(to: target, content: content, onTtsGenerated: onTtsGenerated)
            } label: {
                Group {
                    if loading {
                        ProgressView().controlSize(.mini).tint(LooreColor.textSecondary)
                    } else {
                        Image(systemName: "speaker.wave.2.fill")
                            .font(.system(size: 13))
                            .foregroundStyle(playing ? LooreColor.accent : LooreColor.textSecondary)
                    }
                }
                .frame(width: 28, height: 28)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .opacity(noAIAccess ? 0.35 : 1)
            .disabled(noAIAccess)
            .accessibilityLabel(noAIAccess ? "Audio off — No AI access" : loading ? "Generating audio" : "Play audio")
            .accessibilityIdentifier("speaker.\(target.id)")
        }
    }
}

/// Download a node's audio (web `DownloadAudioIcon`): recording, merged MP3, or
/// TTS, handed to the share sheet (save to Files, AirDrop, …).
struct DownloadAudioButton: View {
    let nodeId: Int
    var isPublic = false
    var aiUsage: AIUsage?
    /// The user's own recording (#438), as for SpeakerButton.
    var ownRecording = false

    @Environment(AppState.self) private var app
    @State private var loading = false
    @State private var file: URL?
    /// The downloaded file, deleted when the share sheet closes (M2).
    @State private var shown: URL?

    var body: some View {
        if app.user?.voiceModeEnabled == true || isPublic || ownRecording {
            let noAIAccess = aiUsage == .off
            Button {
                guard !noAIAccess, !loading else { return }
                loading = true
                Task {
                    defer { loading = false }
                    file = try? await AudioDownloader.download(nodeId: nodeId, api: app.api)
                    shown = file
                }
            } label: {
                Group {
                    if loading {
                        ProgressView().controlSize(.mini).tint(LooreColor.textSecondary)
                    } else {
                        Image(systemName: "arrow.down.circle")
                            .font(.system(size: 13))
                            .foregroundStyle(LooreColor.textSecondary)
                    }
                }
                .frame(width: 28, height: 28)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .opacity(noAIAccess ? 0.35 : 1)
            .disabled(noAIAccess)
            .accessibilityLabel(noAIAccess ? "Download off — No AI access" : "Download audio")
            .accessibilityIdentifier("download.\(nodeId)")
            .sheet(isPresented: Binding(get: { file != nil }, set: { if !$0 { file = nil } }),
                   onDismiss: { if let shown { PrivateFiles.remove(shown) }; shown = nil }) {
                if let file { ShareSheet(items: [file]) { try? FileManager.default.removeItem(at: file) } }
            }
        }
    }
}
