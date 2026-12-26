import SwiftUI

/// The speaker icon on nodes, profiles and saved references (web `SpeakerIcon`).
/// Shown when the user has voice mode or the node is public; where no new speech
/// may be made and nothing is stored (`speechOff`) it shows at 35 % and does
/// nothing. The audio plays in the global player (the mini-player above the tab bar).
struct SpeakerButton: View {
    let target: ListenTarget
    var content: String?
    var isPublic = false
    var aiUsage: AIUsage?
    /// The user's own recording (#438): playable without voice mode, while
    /// payments are on, so a lapsed account keeps listening to what it said.
    var ownRecording = false
    /// Speech of it is stored (`has_tts`): it plays whatever the AI usage, as
    /// playing a file sends nothing to a provider (Peter, 2026-12-14).
    var hasTTS = false
    /// A recording of it is stored (`has_original_audio`, nodes): it plays too.
    var hasRecording = false
    /// Called once new TTS finished generating (the edit dialog then knows the node has audio).
    var onTtsGenerated: (() -> Void)?

    @Environment(AppState.self) private var app

    private var refusal: String? {
        ListenFailure.newSpeechRefusal(target, aiUsage: aiUsage, accountAIUsage: app.user?.defaultAIUsage)
    }

    private var noAIAccess: Bool {
        Self.speechOff(target: target, aiUsage: aiUsage, accountAIUsage: app.user?.defaultAIUsage,
                       hasTTS: hasTTS, hasRecording: hasRecording)
    }

    /// Off only where no new speech may be made (`ListenFailure.newSpeechRefusal`,
    /// the server's `speech_allowed`) and nothing is stored to play. Peter,
    /// 2026-12-14: "account ai usage None means no AI requests go out. Already
    /// created AI content should be able to be viewed / heard".
    static func speechOff(target: ListenTarget, aiUsage: AIUsage?, accountAIUsage: AIUsage? = nil,
                          hasTTS: Bool = false, hasRecording: Bool = false) -> Bool {
        guard !hasTTS, !hasRecording else { return false }
        return ListenFailure.newSpeechRefusal(target, aiUsage: aiUsage, accountAIUsage: accountAIUsage) != nil
    }

    var body: some View {
        if app.user?.voiceModeEnabled == true || isPublic || ownRecording {
            let loading = app.audio.isLoading(target)
            let playing = app.audio.isPlaying(target)
            Button {
                guard !noAIAccess, !loading else { return }
                app.audio.listen(to: target, content: content, refusal: refusal, onTtsGenerated: onTtsGenerated)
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
/// TTS, handed to the share sheet (save to Files, AirDrop, …). It only fetches
/// stored files, so with AI usage None it is off only where nothing is stored.
struct DownloadAudioButton: View {
    let nodeId: Int
    var isPublic = false
    var aiUsage: AIUsage?
    /// Speech or a recording of it is stored (`has_tts`, `has_original_audio`).
    var hasTTS = false
    var hasRecording = false
    /// The user's own recording (#438), as for SpeakerButton.
    var ownRecording = false

    static func downloadOff(aiUsage: AIUsage?, hasTTS: Bool, hasRecording: Bool) -> Bool {
        aiUsage == .off && !hasTTS && !hasRecording
    }

    @Environment(AppState.self) private var app
    @State private var loading = false
    @State private var file: URL?
    /// The downloaded file, deleted when the share sheet closes (M2).
    @State private var shown: URL?

    var body: some View {
        if app.user?.voiceModeEnabled == true || isPublic || ownRecording {
            let noAIAccess = Self.downloadOff(aiUsage: aiUsage, hasTTS: hasTTS, hasRecording: hasRecording)
            Button {
                guard !noAIAccess, !loading else { return }
                loading = true
                Task {
                    defer { loading = false }
                    file = try? await app.fileOfThisSignIn { try await AudioDownloader.download(nodeId: nodeId, api: app.api) }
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
