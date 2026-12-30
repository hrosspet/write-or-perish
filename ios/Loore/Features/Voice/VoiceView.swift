import AVFoundation
import SwiftUI

/// Voice mode (web `VoicePage`, route `/voice?resume=&parent=`): record → Thinking →
/// the reply plays by itself, then Continue. The conversation lives in
/// `app.audio.voice`, so it survives tab switches; popping the screen ends it,
/// like the web page's unmount. Where AI usage is `none` (the account's default
/// for a fresh conversation, or the thread it would continue) the screen says
/// why instead of offering the record button (`VoiceAIBlock`).
///
/// Glean (#435, #475): a session opened from the Glean card, or continuing a
/// thread started there (`glean`), shows a labeled Glean button under the record
/// button once the thread has a recorded message. It waits for Loore's reply to
/// the last message, stops the reply, and starts a live glean; the gleaning then
/// opens in text mode and is never read aloud.
///
/// Where the account has it, a recording is a live conversation (docs/LIVE-CALL.md):
/// the same press on Record, and `LiveScreen` while it records.
///
/// Changes waiting for approval (Peter, 2026-11-12): when the thread holds a
/// write tool call waiting for the user (`VoiceApproval`), the record and
/// Continue buttons are off with a line saying why, and the thread screen's
/// approval dialog opens here once the reply's audio has ended (its last words
/// are the server's spoken announcement), without "Later".
struct VoiceView: View {
    let parentId: Int?
    let resumeLLMId: Int?
    var glean = false

    @Environment(AppState.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var interrupted: InterruptedDraft?
    @State private var recoveryChecked = false
    @State private var resumeAfterRecovery = false
    @State private var route: VoiceRouteParameters
    /// The server's answer for the route's thread (`GET /api/voice/availability`).
    @State private var threadAvailability: VoiceAvailability?
    @State private var availabilityChecked = false

    init(parentId: Int?, resumeLLMId: Int?, glean: Bool = false) {
        self.parentId = parentId
        self.resumeLLMId = resumeLLMId
        self.glean = glean
        _route = State(initialValue: VoiceRouteParameters(parentId: parentId, resumeLLMId: resumeLLMId,
                                                          glean: glean))
    }

    private var voice: VoiceTurnController { app.audio.voice }
    private var player: ChunkQueuePlayer { app.audio.player }
    private var online: Bool { NetworkStatus.shared.isOnline }

    /// The thread the route continues: `parent`, else the resumed reply.
    private var routeThreadId: Int? { parentId ?? resumeLLMId }

    /// Why Voice mode is closed here, or nil. Never while a turn runs.
    private var aiBlock: VoiceAIBlock? {
        guard !voice.isActive else { return nil }
        return voice.aiBlock ?? VoiceAIBlock.decide(threadId: routeThreadId,
                                                    accountAIUsage: app.user?.defaultAIUsage,
                                                    availability: threadAvailability)
    }

    var body: some View {
        ZStack(alignment: .topTrailing) {
            if showsLiveScreen {
                LiveScreen(voice: voice, call: app.audio.call,
                           question: Self.prompt(question: app.user?.freePeriod?.question, threadId: route.parentId))
            } else {
            GeometryReader { viewport in
                ScrollView {
                    if typeSize.isAccessibilitySize {
                        // Large text: the button scrolls with the page instead of covering its heading.
                        textModeButton
                            .frame(maxWidth: .infinity, alignment: .trailing)
                            .padding(.top, 12)
                            .padding(.trailing, 20)
                    }
                    // Centred when it fits; taller content (a long proposal card under
                    // the reply) scrolls instead of being cut to the screen's height.
                    LinePlace(height: viewport.size.height) {
                        content(height: viewport.size.height)
                            .frame(maxWidth: .infinity)
                            .padding(.horizontal, LooreSpacing.lg)
                            .padding(.vertical, 40)
                            .environment(\.voicePageHeight, viewport.size.height)
                    }
                }
                .scrollBounceBehavior(.basedOnSize)
            }
            }
            if !typeSize.isAccessibilitySize || showsLiveScreen {
                textModeButton
                    .padding(.top, 12)
                    .padding(.trailing, 20)
            }
        }
        .loorePageBackground(glow: true)
        .navigationBarTitleDisplayMode(.inline)
        // Write tool calls waiting for approval (Peter, 2026-11-12): the thread
        // screen's dialog, without "Later" and not dismissed by a tap outside,
        // since no new turn starts while a call waits.
        .looreDialog(isPresented: Binding(get: { approvalDialogShown }, set: { _ in }),
                     dismissOnBackdropTap: false) {
            if let model = app.audio.voiceApprovals, let group = model.shownGroup {
                ToolApprovalDialog(group: group, model: model, onOpenThread: openThreadForApprovals)
            }
        }
        .onChange(of: voice.approvalDialogDue) { _, due in
            if due { openDueApprovalDialog() }
        }
        // Something said in a live conversation is only in its recording: offered.
        .onChange(of: voice.interruptedLeft) { _, _ in Task { await checkInterrupted() } }
        .onAppear(perform: appear)
        .onDisappear(perform: disappear)
        .task {
            app.audio.unopened.send()
            await checkAvailability()
            await checkInterrupted()
        }
    }

    /// While it records, an account with the live conversation has its screen, also when
    /// the recording goes on without the conversation.
    private var showsLiveScreen: Bool {
        recoveryChecked && availabilityChecked && voice.phase == .recording && app.capabilities.liveCall
    }

    // MARK: Phases

    @ViewBuilder private func content(height: CGFloat) -> some View {
        if !recoveryChecked || !availabilityChecked {
            Color.clear.frame(height: 1)
        } else if let draft = interrupted, voice.phase != .recording {
            recoveryBanner(draft)
        } else {
            switch voice.phase {
            case .ready:
                VStack(spacing: 0) {
                    if let block = aiBlock { aiBlockView(block) } else { recordingPhase }
                    if !app.audio.unopened.waiting.isEmpty { keptOnThisPhone }
                }
            case .recording: recordingPhase
            case .processing: processingPhase
            case .playback: playbackPhase(height: height)
            }
        }
    }

    /// The question over the record button: "What's on your mind?", or, opened
    /// under the node that holds an uninvited person's first question (the web's
    /// `questionAt`), that question.
    static func prompt(question: FirstQuestion?, threadId: Int?) -> String {
        if let question, let node = question.nodeId, node == threadId, !question.text.isEmpty {
            return question.text
        }
        return "What's on your mind?"
    }

    private var recordingPhase: some View {
        let recording = voice.phase == .recording
        return VStack(spacing: 0) {
            if showsClosing {
                ClosingWords(isNoting: voice.isNoting, text: voice.closingText, above: .record).padding(.bottom, 20)
            } else {
                Text(Self.prompt(question: app.user?.freePeriod?.question, threadId: route.parentId))
                    .font(LooreFont.serif(19.2, .light, italic: true, relativeTo: .title2))
                    .foregroundStyle(LooreColor.textMuted)
                    .padding(.bottom, 40)
            }
            EcgView(active: recording && !voice.isPaused, showScanline: recording && !voice.isPaused,
                    dim: !recording)
                .id(recording)
                .liveLine(at: showsClosing ? EcgView.box.height / 2 : nil)
            if recording {
                WaveformBars(animated: !voice.isStopping && !voice.isPaused)
                Text(AudioTimeFormat.recording(voice.elapsed) + (voice.isPaused ? " · paused" : ""))
                    .font(LooreFont.sans(19.2, .light))
                    .tracking(1.9)
                    .foregroundStyle(LooreColor.textSecondary)
                    .monospacedDigit()
                    .padding(.top, 16)
                    .padding(.bottom, 32)
                    .accessibilityIdentifier("voice.elapsed")
                if voice.isInterrupted {
                    Text("Recording paused — another app took the microphone. Everything up to the interruption is saved.")
                        .font(LooreFont.sans(13.6, .light))
                        .foregroundStyle(LooreColor.error)
                        .multilineTextAlignment(.center)
                        .lineSpacing(4)
                        .frame(maxWidth: 320)
                        .padding(.bottom, 24)
                }
            } else {
                if voice.isClosing { proposals }
                OfflineNotice()
                if voice.lengthNotice { threadLengthNotice }
                if voice.hasError {
                    PulsingDot(color: LooreColor.error).padding(.bottom, 16)
                        // The web shows only the red dot; VoiceOver users get words for it.
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel("Something went wrong.")
                }
            }
            recordControl
        }
        .multilineTextAlignment(.center)
    }

    @ViewBuilder private var recordControl: some View {
        if voice.isHandingOver {
            // Stop was here a moment ago, and Record is as soon as it can record.
            VoiceRoundButton(enabled: false, dimmed: 0.5, action: {}) { ProgressView().tint(LooreColor.accent) }
                .accessibilityLabel("Stopping")
                .accessibilityIdentifier("voice.handingOver")
            // The recording has to say the last words, which may take a while.
            if voice.state == .transcribing { cancelButton }
        } else if voice.phase == .ready {
            VoiceRoundButton(enabled: online && !voice.isGleaning && !voice.approvalWaiting, action: startRecording) {
                RecordGlyph(enabled: online && !voice.approvalWaiting)
            }
            .accessibilityLabel("Record")
            .accessibilityIdentifier("voice.record")
            approvalLine
            gleanButton
        } else if voice.isPaused && !voice.isStopping {
            VoiceRoundButton(action: { voice.resumeRecording() }) {
                Image(systemName: "play.fill").font(.system(size: 22)).foregroundStyle(LooreColor.accent)
            }
            .accessibilityLabel("Resume recording")
            .accessibilityIdentifier("voice.resume")
        } else {
            VoiceRoundButton(dimmed: voice.isStopping ? 0.5 : 1, action: { if !voice.isStopping { voice.stop() } }) {
                if voice.isStopping {
                    ProgressView().tint(LooreColor.accent)
                } else {
                    RoundedRectangle(cornerRadius: 2).fill(LooreColor.accent).frame(width: 14, height: 14)
                }
            }
            .accessibilityLabel("Stop and send")
            .accessibilityIdentifier("voice.stop")
        }
    }

    /// What was said into recordings the server hasn't opened yet. Opening Voice tries
    /// again, so there is no button for that.
    private var keptOnThisPhone: some View {
        VStack(spacing: 24) {
            Text(UnopenedRecordings.heading)
                .font(LooreFont.serif(16, .light, italic: true, relativeTo: .title3))
                .foregroundStyle(LooreColor.textSecondary)
                .accessibilityAddTraits(.isHeader)
            ForEach(app.audio.unopened.waiting) { kept in
                VStack(spacing: 6) {
                    Text(kept.line)
                        .monospacedDigit()
                        .foregroundStyle(LooreColor.textSecondary)
                    Text(kept.why)
                        .foregroundStyle(LooreColor.textMuted)
                        .lineSpacing(4)
                    Button("Discard") { app.audio.unopened.discard(kept.id) }
                        .buttonStyle(RecoveryButtonStyle(accent: false))
                        .padding(.top, 10)
                        .accessibilityLabel("Discard what you said, \(kept.line)")
                        .accessibilityIdentifier("voice.kept.discard")
                }
                .font(LooreFont.sans(13.6, .light))
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("voice.kept")
            }
        }
        .multilineTextAlignment(.center)
        .frame(maxWidth: 320)
        .padding(.top, 48)
    }

    private var processingPhase: some View {
        VStack(spacing: 0) {
            EcgView(active: true, showScanline: false)
            PulsingDot()
            Text("Thinking...")
                .font(LooreFont.sans(14.4, .light))
                .foregroundStyle(LooreColor.textMuted)
                .padding(.top, 16)
                .accessibilityIdentifier("voice.thinking")
            cancelButton
        }
    }

    private var cancelButton: some View {
        Button { voice.cancelProcessing() } label: {
            Text("✕")
                .font(LooreFont.sans(12.8, .regular))
                .foregroundStyle(LooreColor.textMuted)
                .padding(.horizontal, 16)
                .padding(.vertical, 8)
        }
        .buttonStyle(.plain)
        .opacity(0.5)
        .padding(.top, 32)
        .accessibilityLabel("Cancel")
        .accessibilityIdentifier("voice.cancel")
    }

    private func playbackPhase(height: CGFloat) -> some View {
        VStack(spacing: 0) {
            if showsClosing {
                ClosingWords(isNoting: voice.isNoting, text: voice.closingText, above: .player).padding(.bottom, 20)
            }
            ReplySound(player: player, isLive: app.capabilities.liveCall, isLow: height < 600,
                       isSeen: app.audio.voiceScreenVisible, read: app.audio.points(of:))
            VoicePlayerControls(player: player)
            VoiceChapterList(player: player)
            proposals
            Spacer().frame(height: voice.isClosing && height < 600 ? 16 : 32)
            OfflineNotice()
            if let block = voice.aiBlock, block.isThreadTooLong {
                // This reply took the thread to its limit (#648): no Continue; the
                // reply stays playable above. A change the reply proposed still
                // waits first: its line stays, and its dialog opens after the audio.
                Text(block.body)
                    .font(LooreFont.sans(14.4, .light))
                    .foregroundStyle(LooreColor.textSecondary)
                    .multilineTextAlignment(.center)
                    .lineSpacing(5)
                    .frame(maxWidth: 340)
                    .padding(.bottom, 24)
                    .accessibilityIdentifier("voice.aiBlock")
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 16) { aiBlockButtons(block) }
                    VStack(spacing: 12) { aiBlockButtons(block) }
                }
                approvalLine
            } else {
                if voice.lengthNotice { threadLengthNotice }
                VoiceRoundButton(size: 56, enabled: online && !voice.isGleaning && !voice.approvalWaiting, dimmed: 0.7,
                                 action: continueConversation) {
                    RecordGlyph(enabled: online && !voice.approvalWaiting).scaleEffect(0.84)
                }
                .accessibilityLabel(online ? "Continue" : "You're offline")
                .accessibilityIdentifier("voice.continue")
                approvalLine
                gleanButton
            }
        }
    }

    /// Loore closes the conversation that was just stopped, or has.
    private var showsClosing: Bool { voice.isNoting || voice.closingText != nil }

    private var proposals: some View {
        VoiceProposalSlot(content: voice.replyContent, nodeId: voice.lastReplyNodeId,
                          toolCallsMeta: voice.toolCallsMeta,
                          onContentChange: { voice.setReplyContent($0) },
                          currentContent: { voice.replyContent },
                          onApplied: { voice.updateToolMeta($0, $1) })
    }

    /// The thread is getting long (#648): AI replies will stop soon. Calm, muted,
    /// above the record (or Continue) button; no numbers.
    private var threadLengthNotice: some View {
        Text(ThreadLength.noticeText)
            .font(LooreFont.sans(13.6, .light))
            .foregroundStyle(LooreColor.textMuted)
            .multilineTextAlignment(.center)
            .lineSpacing(4)
            .frame(maxWidth: 320)
            .padding(.bottom, 20)
            .accessibilityIdentifier("voice.threadLengthNotice")
    }

    /// Under the record (or Continue) button while a change in the thread waits
    /// for approval: why it is off, and Review, which opens the dialog (the
    /// thread screen's waiting line).
    @ViewBuilder private var approvalLine: some View {
        if voice.approvalWaiting {
            let line = VoiceApproval.waitingLine(count: voice.waitingApprovals.count)
            Button(action: reviewApprovals) {
                // No-break spaces: "· Review" never starts a line on its own.
                (Text(line + "\u{00A0}·\u{00A0}").foregroundColor(LooreColor.textMuted)
                 + Text("Review").foregroundColor(LooreColor.accent))
                    .font(LooreFont.sans(13.6, .light))
                    .multilineTextAlignment(.center)
                    .lineSpacing(3)
                    .frame(maxWidth: 320, minHeight: 32)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .padding(.top, 14)
            .accessibilityLabel(line)
            .accessibilityHint("Opens the changes to approve or reject")
            .accessibilityIdentifier("voice.approvals.line")
        }
    }

    /// Under the record (or Continue) button in a Glean session, once the thread
    /// has a recorded message (web VoicePage): a labeled pill, so it never reads
    /// as a second record button. Disabled while the turn's reply is coming.
    @ViewBuilder private var gleanButton: some View {
        if voice.showsGleanButton {
            let enabled = voice.canGlean && online
            // It gleans the user's chosen source (NEWS_GLEAN_V1), named on the
            // button when they have more than one, as on the web's Voice page.
            let caps = app.capabilities
            Button(action: gleanPressed) {
                HStack(spacing: 8) {
                    if voice.isGleaning {
                        ProgressView().controlSize(.small).tint(LooreColor.accent)
                    }
                    Text(voice.isGleaning ? "Gleaning" : GleanSources.label(sources: caps.gleanSources,
                                                                            key: caps.gleanSource))
                }
                .font(LooreFont.sans(15.2, .regular))
                .foregroundStyle(LooreColor.accent)
                .padding(.horizontal, 24)
                .frame(minWidth: 150, minHeight: 44)
                .background(LooreColor.accentSubtle, in: Capsule())
                .overlay(Capsule().strokeBorder(LooreColor.accent))
                .contentShape(Capsule())
            }
            .buttonStyle(.plain)
            .disabled(!enabled)
            .opacity(enabled ? 1 : 0.5)
            .padding(.top, 22)
            .accessibilityHint(voice.gleanAnchor != nil || voice.isGleaning
                               ? GleanSources.voiceHints[caps.gleanSource ?? GleanSources.people]
                                   ?? GleanSources.voiceHints[GleanSources.people] ?? ""
                               : voice.lastEntryHasNoText ? "Glean needs a transcribed message. This one has no text."
                               : "Glean waits for Loore's reply to your last message")
            .accessibilityIdentifier("voice.glean")
            // No model picker here, as on the web (#473): a voice glean runs on the
            // server's default, the glean model set for the user's provider. The
            // picker is in the action row of a Glean-card thread.
        }
    }

    private func recoveryBanner(_ draft: InterruptedDraft) -> some View {
        VStack(spacing: 0) {
            EcgView(active: false, showScanline: false, dim: true)
            Text("Unfinished \(draft.label ?? "Voice") recording")
                .font(LooreFont.serif(16, .light, italic: true, relativeTo: .title3))
                .foregroundStyle(LooreColor.textSecondary)
                .multilineTextAlignment(.center)
                .padding(.bottom, 32)
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 16) { recoveryButtons(draft) }
                VStack(spacing: 12) { recoveryButtons(draft) }
            }
        }
    }

    @ViewBuilder private func recoveryButtons(_ draft: InterruptedDraft) -> some View {
        Button("Continue recording") {
            interrupted = nil
            Task {
                // Before the claim (#388): a continue whose microphone is off
                // leaves the recording to the device that has it.
                if !app.audio.usesDebugSound {
                    guard await ensureMicrophone() else { return }
                }
                voice.resumeInterrupted(draft)
            }
        }
        .buttonStyle(RecoveryButtonStyle(accent: true))
        .accessibilityIdentifier("voice.recovery.continue")
        Button("Discard") { discard(draft) }
            .buttonStyle(RecoveryButtonStyle(accent: false))
            .accessibilityIdentifier("voice.recovery.discard")
    }

    /// Instead of the record button where AI usage is `none`, or where the thread
    /// is too long for another reply (#648) (web `VoicePage`).
    private func aiBlockView(_ block: VoiceAIBlock) -> some View {
        VStack(spacing: 0) {
            // It took the thread to its limit.
            if showsClosing {
                ClosingWords(isNoting: voice.isNoting, text: voice.closingText).padding(.bottom, 40)
            }
            Text(block.heading)
                .font(LooreFont.serif(19.2, .light, italic: true, relativeTo: .title2))
                .foregroundStyle(LooreColor.textMuted)
                .padding(.bottom, 40)
                .accessibilityAddTraits(.isHeader)
            EcgView(active: false, showScanline: false, dim: true)
            Text(block.body)
                .font(LooreFont.sans(14.4, .light))
                .foregroundStyle(LooreColor.textSecondary)
                .lineSpacing(5)
                .frame(maxWidth: 340)
                .padding(.bottom, 32)
                .accessibilityIdentifier("voice.aiBlock")
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 16) { aiBlockButtons(block) }
                VStack(spacing: 12) { aiBlockButtons(block) }
            }
            // A change in the conversation's thread still waits for approval: it
            // is decided first, so its line (and Review) stays under the block.
            approvalLine
        }
        .multilineTextAlignment(.center)
    }

    @ViewBuilder private func aiBlockButtons(_ block: VoiceAIBlock) -> some View {
        if block.isThreadTooLong {
            Button(ThreadLength.newThreadLabel, action: startNewThread)
                .buttonStyle(RecoveryButtonStyle(accent: true))
                .accessibilityIdentifier("voice.aiBlock.newThread")
        } else {
            Button("Account settings") {
                app.open(.account(anchor: VoiceAIBlock.accountAnchor))
            }
            .buttonStyle(RecoveryButtonStyle(accent: true))
            .accessibilityIdentifier("voice.aiBlock.account")
        }
        // The thread the conversation reached (a session that grew to the limit),
        // else the one the screen opened on.
        if block.scope == .thread, let threadId = block.isThreadTooLong
            ? (voice.threadParentId ?? routeThreadId) : routeThreadId {
            Button("Back to the thread") {
                if VoiceAIBlock.backPops(previous: app.router.previousRoute) {
                    app.router.pop()
                } else {
                    // Opens once the node is in (NodePrefetch), not on a loading page.
                    NodePrefetch.shared.open(threadId, app: app) {
                        app.router.replaceTop(with: .thread(id: threadId, awaitLLM: nil))
                    }
                }
            }
            .buttonStyle(RecoveryButtonStyle(accent: false))
            .accessibilityIdentifier("voice.aiBlock.back")
        }
    }

    /// The conversation's place on its thread page (`textModeNodeId`: the reply
    /// being written or heard, the last reply, the thread), else a fresh Text mode.
    private var textModeButton: some View {
        Button {
            if let id = voice.textModeNodeId {
                NodePrefetch.shared.openThread(id, app: app)  // opens once the node is in
            } else {
                app.open(.textMode())
            }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: "keyboard").font(.system(size: 11)).accessibilityHidden(true)
                Text("Text Mode").font(LooreFont.sans(12.5, .light))
            }
            .foregroundStyle(LooreColor.textMuted)
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(LooreColor.border, lineWidth: 1))
        }
        .buttonStyle(.plain)
        .accessibilityHint("Continue in Text Mode")
    }

    // MARK: Actions

    /// "Start a new thread" where the thread is too long for another reply (#648):
    /// a fresh Voice conversation, as the Voice tab opens one.
    private func startNewThread() {
        voice.clearAIBlock()
        voice.startNewConversation(parentId: nil, glean: glean && app.capabilities.gleanEnabled)
        if routeThreadId != nil {
            // A new screen without the thread: its route check finds no block.
            app.router.replaceTop(with: .voice(parentId: nil, resumeLLMId: nil, glean: glean))
        }
    }

    private func appear() {
        app.audio.voiceScreenVisible = true
        // Before the first check the route waits: a blocked thread's reply is not resumed.
        if availabilityChecked && aiBlock == nil { applyRoute() }
        // Back from the thread screen or another tab: the dialog the conversation
        // wanted opens now, and a change still waiting brings it back.
        openDueApprovalDialog()
        if voice.approvalWaiting {
            Task { await voice.refreshApprovalsIfWaiting(openDialog: true) }
        }
    }

    // MARK: Changes waiting for approval (2026-11-12)

    /// The dialog is up: only on this screen, never over the screen pushed on top.
    private var approvalDialogShown: Bool {
        app.audio.voiceScreenVisible && app.audio.voiceApprovals?.shownGroup != nil
    }

    /// The conversation wants the dialog (the reply's audio ended, or the thread
    /// opened with calls waiting): the oldest reply's calls.
    private func openDueApprovalDialog() {
        guard voice.approvalDialogDue, app.audio.voiceScreenVisible,
              let model = app.audio.makeVoiceApprovals(), !model.pending.isEmpty else { return }
        voice.approvalDialogOpened()
        if model.shownTurnId == nil { model.review() }
    }

    /// The waiting line's Review.
    private func reviewApprovals() {
        app.audio.makeVoiceApprovals()?.review()
    }

    /// The dialog's "Open the thread": Voice gives way to the thread screen,
    /// where the calls wait with their line and dialog as before. Nothing is
    /// decided; back on Voice the dialog comes again.
    private func openThreadForApprovals() {
        app.audio.voiceApprovals?.later()
        guard let id = voice.lastReplyNodeId ?? voice.approvalsNodeId else {
            app.open(.textMode())
            return
        }
        Task {
            // Let the dialog's cover go before the push (as ThreadSheets does).
            try? await Task.sleep(nanoseconds: 450_000_000)
            NodePrefetch.shared.openThread(id, app: app)  // opens once the node is in
        }
    }

    /// The route's `parent` / `resume` / `glean`, once per screen.
    private func applyRoute() {
        route.applyOnce(to: voice, gleanEnabled: app.capabilities.gleanEnabled)
    }

    /// Whether Voice mode may run here, once per screen and again on every return
    /// while it is closed (the setting may have changed meanwhile). The account's
    /// default is read from the user; a thread asks the server. The route's
    /// `parent` / `resume` are applied only when Voice mode is open.
    private func checkAvailability() async {
        let firstCheck = !availabilityChecked
        defer {
            availabilityChecked = true
            if aiBlock == nil { applyRoute() }
            // The thread the screen opened on is getting long (#648): noted after
            // the route set up the conversation, which starts without the line.
            // Later replies bring their own (llm-status `thread_length`).
            if firstCheck, aiBlock == nil, threadAvailability?.showsNotice == true {
                voice.noteThreadLength(.notice)
            }
        }
        if availabilityChecked && aiBlock == nil { return }
        voice.clearAIBlock()
        guard let threadId = routeThreadId else { return }
        threadAvailability = try? await app.api.get(
            APIPath.voiceAvailability, query: [URLQueryItem(name: "parent", value: String(threadId))],
            as: VoiceAvailability.self)
    }

    private func disappear() {
        app.audio.voiceScreenVisible = false
        // Popped (not a tab switch): end the conversation, like the web's unmount.
        let stillOpen = app.router.paths.values.contains { path in
            path.contains { if case .voice = $0 { return true } else { return false } }
        }
        if !stillOpen { voice.tearDown() }
    }

    private func startRecording() {
        guard aiBlock == nil, !voice.hasJustStopped else { return }
        // The button is off while a change waits; the dialog is the way on.
        if voice.approvalWaiting {
            reviewApprovals()
            return
        }
        // Block before any recording starts: a long recording stopped only at
        // the end would be lost work (web #85).
        if app.spendCapped {
            app.notifySpendBlocked()
            app.toasts.show(SpendCap.toastMessage(.record), duration: 8)
            // ...and say it (#651): the user may not be looking.
            Task { await voice.announceUsageLimit() }
            return
        }
        // Payments on, no AI replies (#438): Voice mode is paused.
        if app.subscriptionRequired {
            app.notifySubscriptionRequired()
            return
        }
        Task {
            if !app.audio.usesDebugSound {
                guard await ensureMicrophone() else { return }
                await LocalNotifier.requestAuthorizationIfNeeded()
            }
            voice.start()
        }
    }

    /// The Glean button: the reply stops and the glean starts (a live call); the
    /// gleaning opens in text when it is in (`AudioCenter.openGleaning`).
    private func gleanPressed() {
        guard voice.canGlean, online else { return }
        if app.spendCapped {
            app.notifySpendBlocked()
            app.toasts.show(SpendCap.toastMessage(.glean), duration: 8)
            return
        }
        if app.subscriptionRequired {
            app.notifySubscriptionRequired()
            return
        }
        Task { await voice.glean() }
    }

    private func continueConversation() {
        if voice.approvalWaiting {
            reviewApprovals()
            return
        }
        if app.spendCapped {
            app.notifySpendBlocked()
            app.toasts.show(SpendCap.toastMessage(.record), duration: 8)
            // ...and say it (#651), the reply stopped first as Continue stops it.
            Task { await voice.announceUsageLimit() }
            return
        }
        // Payments on, no AI replies (#438): Voice mode is paused.
        if app.subscriptionRequired {
            app.notifySubscriptionRequired()
            return
        }
        voice.continueConversation()
    }

    private func ensureMicrophone() async -> Bool {
        switch AudioSessionController.recordPermission {
        case .granted: return true
        case .undetermined:
            if await AudioSessionController.requestRecordPermission() { return true }
        default: break
        }
        app.toasts.show("Microphone access is off for Loore. Turn it on in Settings → Loore → Microphone, then try again.",
                        duration: 8)
        return false
    }

    /// `GET /api/drafts/interrupted` once per visit (web `useInterruptedRecovery`).
    private func checkInterrupted() async {
        defer {
            recoveryChecked = true
            autoStartIfRequested()
        }
        guard voice.state == .idle, resumeLLMId == nil else { return }
        // Right after a relaunch: a recording the killed app left is listed only
        // once it is released.
        await app.audio.releasingAbandoned?.value
        if let drafts: [InterruptedDraft] = try? await app.api.get(APIPath.interruptedDrafts),
           let first = drafts.first {
            interrupted = first
            if player.isPlaying {
                player.pause()
                resumeAfterRecovery = true
            }
        }
    }

    private func discard(_ draft: InterruptedDraft) {
        interrupted = nil
        Task { _ = try? await app.api.data(for: APIRequest(.delete, APIPath.streamingDiscard(draft.sessionId))) }
        // Chunks of it still queued on this phone go too (M2).
        ChunkUploader.shared.forget(sessionId: draft.sessionId)
        if resumeAfterRecovery {
            resumeAfterRecovery = false
            player.play()
        }
    }

    /// Debug: `-LooreDebugVoiceAutoStart YES` with `-LooreDebugAudioFile` records at once.
    private func autoStartIfRequested() {
        #if DEBUG
        guard app.launch.debugAudioFile != nil, interrupted == nil, voice.state == .idle, aiBlock == nil,
              UserDefaults.standard.bool(forKey: "LooreDebugVoiceAutoStart") else { return }
        startRecording()
        #endif
    }
}

/// The route's `parent` / `resume`, applied once per Voice screen (the web reads
/// them from the URL at mount, M10). `onAppear` runs again after a tab switch or
/// after Text Mode is popped; re-applying would fork the conversation back to
/// the route's parent, or replay the resumed reply.
struct VoiceRouteParameters {
    let parentId: Int?
    let resumeLLMId: Int?
    /// `?glean=1`: a Glean session (#435). Only for a user who gleans (a copied
    /// link does nothing for a user without Glean).
    let glean: Bool
    private(set) var applied = false

    init(parentId: Int?, resumeLLMId: Int?, glean: Bool = false) {
        self.parentId = parentId
        self.resumeLLMId = resumeLLMId
        self.glean = glean
    }

    /// A new Voice screen is a new conversation, as a new page is on the web: the
    /// controller outlives screens, so a finished or still-playing turn is set
    /// aside first. Otherwise "Voice Mode" on an earlier node showed the old
    /// session instead of branching there, and a Voice screen without `parent`
    /// replied to the last thread (deleted since, in the device test). A
    /// recording in progress is kept: it is the user's live audio.
    @MainActor
    mutating func applyOnce(to voice: VoiceTurnController, gleanEnabled: Bool = false) {
        guard !applied else { return }
        applied = true
        guard voice.phase != .recording else { return }
        voice.startNewConversation(parentId: parentId, glean: glean && gleanEnabled)
        if let resumeLLMId {
            voice.resumeReply(nodeId: resumeLLMId, parentId: parentId)
        }
    }
}

struct RecoveryButtonStyle: ButtonStyle {
    var accent: Bool

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(LooreFont.sans(13.6, .regular))
            .foregroundStyle(accent ? LooreColor.accent : LooreColor.textMuted)
            .padding(.horizontal, 24)
            .padding(.vertical, 10)
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(accent ? LooreColor.accent : LooreColor.border, lineWidth: 1))
            .opacity(configuration.isPressed ? 0.7 : 1)
    }
}

/// Skip −10 s, play/pause (replay from 0 at the end), skip +10 s, progress bar
/// with chapter ticks, time and duration with the generating dot (web VoicePage).
struct VoicePlayerControls: View {
    let player: ChunkQueuePlayer

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 16) {
                Button { player.skip(by: -10) } label: {
                    Image(systemName: "gobackward.10").font(.system(size: 18)).foregroundStyle(LooreColor.accent)
                        .padding(8)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Skip back 10 seconds")
                Button {
                    if player.isPlaying {
                        player.pause()
                    } else if player.atEnd {
                        player.seek(to: 0)
                        player.play()
                    } else {
                        player.play()
                    }
                } label: {
                    Image(systemName: player.isPlaying ? "pause.fill" : "play.fill")
                        .font(.system(size: 18))
                        .foregroundStyle(LooreColor.accent)
                        .offset(x: player.isPlaying ? 0 : 2)
                        .frame(width: 48, height: 48)
                        .overlay(Circle().stroke(LooreColor.accent, lineWidth: 2))
                        .contentShape(Circle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(player.isPlaying ? "Pause" : "Play")
                .accessibilityIdentifier("voice.playPause")
                Button { player.skip(by: 10) } label: {
                    Image(systemName: "goforward.10").font(.system(size: 18)).foregroundStyle(LooreColor.accent)
                        .padding(8)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Skip forward 10 seconds")
            }
            .padding(.bottom, 16)

            AudioProgressBar(player: player, height: 6, showTicks: true)
                .frame(maxWidth: 300)
                .padding(.bottom, 4)
            HStack {
                Text(AudioTimeFormat.clock(player.cumulativeTime))
                Spacer()
                HStack(spacing: 4) {
                    Text(AudioTimeFormat.clock(player.totalDuration))
                    if player.generatingTTS { PulsingDot(size: 6) }
                }
                .accessibilityElement(children: .combine)
                .accessibilityValue(player.generatingTTS ? "Audio still generating" : "")
            }
            .font(LooreFont.sans(12, .light))
            .foregroundStyle(LooreColor.textMuted)
            .monospacedDigit()
            .frame(maxWidth: 300)
            .padding(.bottom, 8)
            .accessibilityIdentifier("voice.time")
        }
    }
}

/// A tappable progress bar with chapter ticks (Voice page; the mini-player uses it without ticks).
struct AudioProgressBar: View {
    let player: ChunkQueuePlayer
    var height: CGFloat = 6
    var showTicks = false
    var track: Color = LooreColor.bgCard

    var body: some View {
        GeometryReader { proxy in
            let total = player.totalDuration
            let fraction = total > 0 ? min(1, player.cumulativeTime / total) : 0
            ZStack(alignment: .leading) {
                Capsule().fill(track)
                Capsule().fill(LooreColor.accent).frame(width: proxy.size.width * fraction)
                if showTicks && total > 0 && player.chapters.count > 1 {
                    ForEach(Array(player.chapters.dropFirst().enumerated()), id: \.offset) { _, chapter in
                        Rectangle()
                            .fill(LooreColor.bgDeep)
                            .frame(width: 1)
                            .offset(x: proxy.size.width * player.math.chapterStart(chapter) / total)
                    }
                }
            }
            .clipShape(Capsule())
            .contentShape(Rectangle())
            .onTapGesture { location in
                guard total > 0 else { return }
                player.seek(to: max(0, min(1, location.x / proxy.size.width)) * total)
            }
        }
        .frame(height: height)
        .accessibilityElement()
        .accessibilityLabel("Playback position")
        .accessibilityValue("\(AudioTimeFormat.clock(player.cumulativeTime)) of \(AudioTimeFormat.clock(player.totalDuration))")
        .accessibilityAdjustableAction { direction in
            player.skip(by: direction == .increment ? 10 : -10)
        }
    }
}

/// One movement per chain node: Roman numeral + first words; the one under
/// the playhead is lit; tap to jump and play (web VoicePage chapters).
struct VoiceChapterList: View {
    @Environment(\.dynamicTypeSize) private var typeSize
    let player: ChunkQueuePlayer

    var body: some View {
        if player.chapters.count > 1 {
            let active = player.currentChapterIndex
            VStack(spacing: 3) {
                ForEach(Array(player.chapters.enumerated()), id: \.offset) { i, chapter in
                    Button {
                        player.seek(to: player.math.chapterStart(chapter))
                        if !player.isPlaying { player.play() }
                    } label: {
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            Text(ChapterTitle.numeral(i))
                                .foregroundStyle(active == i ? LooreColor.accent : LooreColor.textMuted)
                            Text(chapter.title)
                                .foregroundStyle(active == i ? LooreColor.textSecondary : LooreColor.textMuted)
                                .lineLimit(typeSize.isAccessibilitySize ? 3 : 1)
                                .truncationMode(.tail)
                                .frame(maxWidth: 280, alignment: .leading)
                        }
                        .font(LooreFont.sans(11.5, .light))
                        .tracking(0.2)
                        .padding(.vertical, 2)
                        .opacity(active == i ? 1 : 0.5)
                    }
                    .buttonStyle(.plain)
                }
            }
            .frame(maxWidth: 420)
            .padding(.top, 2)
            .padding(.bottom, 10)
        }
    }
}

/// The reply's proposal card (web `ProposalInline` with `tool_calls_meta`,
/// `size="roomy"` on the Voice page): M2's `ProposalCard` (roomy) under the
/// player when the final reply carries proposal sections.
/// After a live conversation: that Loore notes it down, and then its closing words
/// (docs/LIVE-CALL.md). They look like Loore's sentences during the conversation.
struct ClosingWords: View {
    let isNoting: Bool
    let text: String?
    /// What stands below them and the line: they keep to the room above it.
    enum Below { case record, player }
    var above: Below?
    @Environment(\.voicePageHeight) private var page

    var body: some View {
        VStack(spacing: 12) {
            if let text {
                if let above, let page {
                    WordsRoom(above: above, page: page, note: isNoting ? 30 : 0) { words(text) }
                } else {
                    words(text)
                }
            }
            if isNoting {
                Text(ClosingTurn.notingText)
                    .font(LooreFont.sans(14.4, .light))
                    .foregroundStyle(LooreColor.textMuted)
                    .accessibilityIdentifier("voice.noting")
            }
        }
        .multilineTextAlignment(.center)
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: 560)
        .onAppear {
            if isNoting { AccessibilityNotification.Announcement(ClosingTurn.notingText).post() }
        }
    }

    private func words(_ text: String) -> some View {
        Text(MarkdownEdits.stripInlineMarkdown(text))
            .font(LooreFont.serif(19.2, .regular, relativeTo: .body))
            .foregroundStyle(LooreColor.textPrimary)
            .lineSpacing(4)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityLabel("Loore: \(text)")
            .accessibilityIdentifier("voice.closing")
    }
}

struct VoiceProposalSlot: View {
    let content: String?
    let nodeId: Int?
    let toolCallsMeta: [ToolCallMeta]?
    var onContentChange: (String) -> Void = { _ in }
    /// The reply's text as the voice turn holds it now (#795).
    var currentContent: (() -> String?)?
    var onApplied: (String, [String: JSONValue]) -> Void = { _, _ in }

    var body: some View {
        if let content, let nodeId, ProposalParser.hasProposalSections(content) {
            ProposalCard(content: content, nodeId: nodeId, toolCallsMeta: toolCallsMeta,
                         roomy: true, onContentChange: onContentChange, currentContent: currentContent,
                         onApplied: onApplied)
                .frame(maxWidth: 620)
        }
    }
}
