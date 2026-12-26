import SwiftUI

/// Record into the writing form (web `StreamingMicButton`): Record → `m:ss` (stop)
/// → Finalizing… → the transcript lands in the form. After an interruption the
/// button becomes Resume and a "Stop & save" button appears. "Save audio" shares
/// the recording so far. Apart from the running clock and "Retry" the buttons
/// are icons with spoken labels (#398: the words broke over two lines on a phone).
struct StreamingMicButton: View {
    let model: NodeFormModel
    /// The form's dictation: the button can move (into the row pinned above
    /// the keyboard and back) without ending it.
    let slot: DictationSlot

    @Environment(AppState.self) private var app

    private var online: Bool { NetworkStatus.shared.isOnline }
    private var dictation: DictationController? { slot.controller }

    var body: some View {
        let controller = dictation
        let state = controller?.state ?? .idle
        let interrupted = controller?.isInterrupted == true
        let idleOffline = !online && state == .idle
        let locked = Self.isLocked(state, model: model, online: online)
        let blocked = locked || state == .initializing || state == .finalizing

        VStack(alignment: .leading, spacing: 4) {
            if !online && state == .recording {
                notice("Offline — recording continues, uploads will retry when connection returns", color: LooreColor.accent)
            }
            if interrupted && state == .recording {
                notice("Recording paused — another app took the microphone. Audio up to the interruption is saved.",
                       color: LooreColor.error)
            }
            HStack(spacing: 8) {
                Button { press(state: state, interrupted: interrupted) } label: {
                    HStack(spacing: 6) { label(state: state, interrupted: interrupted, idleOffline: idleOffline) }
                }
                .buttonStyle(LooreButtonStyle(kind: .outline, iconOnly: !showsWords(state: state, interrupted: interrupted)))
                .disabled(blocked)
                .opacity(locked ? 0.35 : 1)
                .accessibilityLabel(spokenLabel(state: state, interrupted: interrupted, idleOffline: idleOffline))
                .accessibilityValue(state == .recording && !interrupted ? AudioTimeFormat.clock(dictation?.elapsed ?? 0) : "")
                .accessibilityHint(state != .idle ? "" : model.audioDisabledReason ?? (idleOffline ? "You're offline — reconnect to record audio." : ""))
                .accessibilityIdentifier("nodeForm.record")

                if interrupted && state == .recording {
                    Button { controller?.stop() } label: { ButtonIcon(systemName: "stop.fill") }
                        .buttonStyle(.looreIcon)
                        .accessibilityLabel("Stop & save")
                        .accessibilityHint("Stop and save what was recorded so far")
                }
                if controller?.hasRecording == true {
                    Button {
                        slot.sharedFile = controller?.writeRecordingFile()
                        slot.sharing = slot.sharedFile != nil
                    } label: {
                        ButtonIcon(systemName: "arrow.down.circle")
                    }
                    .buttonStyle(.looreIcon)
                    .accessibilityLabel("Save audio")
                    .accessibilityIdentifier("nodeForm.saveAudio")
                }
            }
        }
        // "Save audio" is presented by the form (`slot.sharing`), which stays
        // while this button moves.
    }

    /// Only starting can be locked (offline, a form that is sending or has sent, holds a file, waits
    /// for another recording's text or may not use AI). A recording can always be stopped or resumed
    /// and a failed one cleared, also when None is chosen while it runs (A.245).
    static func isLocked(_ state: DictationController.State, model: NodeFormModel, online: Bool) -> Bool {
        state == .idle && (model.loading || model.isGone || model.uploadedFile != nil || model.isRecordingBusy
            || !model.aiOn || !online)
    }

    /// What VoiceOver says for the record button (its icons are hidden; the
    /// recording state shows only a clock).
    private func spokenLabel(state: DictationController.State, interrupted: Bool, idleOffline: Bool) -> String {
        switch state {
        case .idle, .initializing: return idleOffline ? "Offline" : "Record"
        case .recording: return interrupted ? "Resume recording" : "Stop recording"
        case .finalizing: return "Finalizing"
        case .error: return "Error. Retry recording"
        }
    }

    /// The running clock and "Retry" are words; every other state is an icon.
    private func showsWords(state: DictationController.State, interrupted: Bool) -> Bool {
        (state == .recording && !interrupted) || state == .error
    }

    @ViewBuilder
    private func label(state: DictationController.State, interrupted: Bool, idleOffline: Bool) -> some View {
        switch state {
        case .idle, .initializing:
            ButtonIcon(systemName: idleOffline ? "mic.slash" : "mic")
        case .recording:
            if interrupted {
                ButtonIcon(systemName: "play.fill")
            } else {
                Image(systemName: "stop.fill").font(.system(size: 12)).accessibilityHidden(true)
                Text(AudioTimeFormat.clock(dictation?.elapsed ?? 0)).monospacedDigit()
            }
        case .finalizing:
            ZStack {
                ButtonIcon(systemName: "mic").hidden()
                ProgressView().controlSize(.mini)
            }
        case .error:
            Image(systemName: "exclamationmark.circle").font(.system(size: 13)).accessibilityHidden(true)
            Text("Retry")
        }
    }

    private func notice(_ text: String, color: Color) -> some View {
        Text(text)
            .font(LooreFont.sans(12, .light))
            .foregroundStyle(color)
            .lineSpacing(3)
            .padding(.horizontal, 10)
            .padding(.vertical, 4)
            .background(RoundedRectangle(cornerRadius: 6).fill(LooreColor.bgCard))
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(color, lineWidth: 1))
            .fixedSize(horizontal: false, vertical: true)
    }

    private func press(state: DictationController.State, interrupted: Bool) {
        switch state {
        case .idle:
            let controller = dictation ?? makeController()
            controller.start(parentId: model.config.parentId, privacy: model.privacy.rawString,
                             aiUsage: model.aiUsage.rawString)
        case .recording:
            interrupted ? dictation?.resume() : dictation?.stop()
        case .error:
            dictation?.clearError()
        case .initializing, .finalizing:
            break
        }
    }

    private func makeController() -> DictationController {
        let controller = Self.controller(app: app, model: model)
        slot.controller = controller
        slot.lifetime = DictationLifetime { controller.leave() }
        return controller
    }

    /// A dictation into the form of `model` (`uploader`: tests pass their own).
    static func controller(app: AppState, model: NodeFormModel, uploader: ChunkUploader? = nil) -> DictationController {
        let controller = DictationController(app: app, uploader: uploader)
        controller.callbacks = .init(
            started: { model.dictationStarted() },
            session: { model.dictationSession($0) },
            transcript: { model.dictationTranscript($0) },
            finished: { model.dictationFinished(sessionId: $0, transcript: $1) },
            over: { model.dictationOver() },
            failed: { message, capped in
                if message == nil && !capped { model.dictationLeft() } else { model.dictationFailed(message, spendCapped: capped) }
            },
            left: { await app.recordingSettings.arrived() })
        return controller
    }
}

/// A writing form's dictation, kept in the form's state rather than in its
/// Record button, so the button can move between the form and the row pinned
/// above the keyboard (`PinnedFormActions`) in the middle of a recording. The
/// form releases it when it goes away for good, and then the dictation leaves
/// (#753, `DictationLifetime`).
@MainActor
@Observable
final class DictationSlot {
    var controller: DictationController?
    /// Ends the dictation when the form goes away for good (#753).
    @ObservationIgnored var lifetime: DictationLifetime?
    /// "Save audio": the copy being shared, presented by the form.
    var sharing = false
    var sharedFile: URL?

    /// The saved copy is deleted once the share sheet closes (M2).
    func removeSharedFile() {
        if let sharedFile { PrivateFiles.remove(sharedFile) }
        sharedFile = nil
    }
}
