import SwiftUI

/// Text mode (`/textmode`, web `WritePage`): "What's on your mind?" (from the
/// Glean card, Glean's own question and its line) and the writing form. A typed entry starts an agentic thread (`/textmode/start`);
/// with AI usage off it is saved as a plain entry, with the web's toast.
/// Opened from the Glean card (`glean`, #435), the new thread is marked as a
/// Glean thread, so every turn of it offers the Glean button.
struct TextModeView: View {
    var glean = false

    @Environment(AppState.self) private var app
    @State private var formToken = 0
    /// The form's action row above the keyboard while its text has focus.
    @State private var pinnedActions = PinnedFormActions()

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(spacing: 0) {
                    let fromGleanCard = glean && app.capabilities.gleanEnabled
                    Text(fromGleanCard ? GleanSources.question : CurrentUser.everydayQuestion)
                        .font(LooreFont.serif(25.6, .light, relativeTo: .largeTitle))
                        .foregroundStyle(LooreColor.textPrimary)
                        .multilineTextAlignment(.center)
                        .padding(.bottom, fromGleanCard ? 12 : 32)
                        .accessibilityAddTraits(.isHeader)
                    if fromGleanCard {
                        GleanLine(source: app.capabilities.gleanSource).padding(.bottom, 32)
                    }
                    NodeFormView(config: config) { result in
                        formToken += 1
                        Self.open(result, app: app)
                    }
                    .id("\(formToken)-\(app.capabilities.craftMode)")
                }
                .padding(.horizontal, LooreSpacing.gutter)
                .padding(.top, 60)
                .padding(.bottom, 40)
                .looreReadableWidth(1170)
            }
            .scrollDismissesKeyboard(.interactively)
            .pinsNodeFormActions(pinnedActions, proxy: proxy, horizontalPadding: LooreSpacing.gutter,
                                 readableWidth: 1170, background: LooreColor.bgDeep)
        }
        .background {
            ZStack {
                LooreColor.bgDeep
                RadialGradient(colors: [LooreColor.pageGlow.opacity(0.83), .clear], center: UnitPoint(x: 0.5, y: 0.3),
                               startRadius: 0, endRadius: 420)
            }
            .ignoresSafeArea()
        }
        .navigationBarTitleDisplayMode(.inline)
    }

    private var config: NodeFormConfig {
        let craft = app.capabilities.craftMode
        var config = NodeFormConfig(parentId: nil, hidePowerFeatures: !craft, hideAudioUpload: !craft,
                                    placeholder: "Type what's on your mind…")
        let fromGleanCard = glean
        config.submitOverride = { [app] submission in
            try await Self.submit(submission, app: app, glean: fromGleanCard)
        }
        return config
    }

    /// The page's own submit (web `WritePage.handleSubmit`). `glean` (the Glean
    /// card's flag) sends `entry: "glean"` with the entry that starts the thread
    /// (typed or dictated) while the user gleans, read when it is sent: a copied
    /// link does nothing for a user without Glean, and Glean turned off in Account
    /// after the screen opened sends a plain entry.
    /// A public or circles entry asks for no automatic reply, whatever the stored
    /// auto-generate choice (which stays as it is).
    static func submit(_ s: NodeFormSubmission, app: AppState, glean: Bool = false,
                       defaults: UserDefaults = .standard) async throws -> NodeFormResult {
        let glean = glean && app.capabilities.gleanEnabled
        if !s.aiUsage.allowsAI || AccountAI.off(app.user?.defaultAIUsage) {
            app.toasts.show(AccountAI.off(app.user?.defaultAIUsage) ? AccountAI.offMessage
                            : "Turning off auto-generate. AI usage on some nodes is turned off.", duration: 8)
            if let sid = s.streamingSessionId {
                let answer: SaveAsNodeResponse = try await app.api.post(APIPath.streamingSaveAsNode(sid), json: .object([
                    "content": .string(s.content), "privacy_level": .string(s.privacy.rawString),
                    "ai_usage": .string(s.aiUsage.rawString), "send_key": .optional(s.sendKey),
                    "form_key": .optional(s.formKey), "revision": .optional(s.revision),
                ]))
                return NodeFormResult(id: answer.id, audienceSet: answer.audienceSet)
            }
            let created: NodeCreateResponse = try await app.api.post(APIPath.nodes, json: .object([
                "content": .string(s.content), "privacy_level": .string(s.privacy.rawString),
                "ai_usage": .string(s.aiUsage.rawString), "send_key": .optional(s.sendKey),
            ]))
            app.signals.post(.nodeCreated(created.id))
            return NodeFormResult(id: created.id, audienceSet: created.audienceSet ?? false)
        }
        let stored = defaults.object(forKey: DefaultsKey.autoGenerate)
        let autoGenerate = (stored == nil ? true : defaults.bool(forKey: DefaultsKey.autoGenerate))
            && !s.privacy.isSharedWithOthers
        if let sid = s.streamingSessionId {
            var body: [String: JSONValue] = [
                "content": .string(s.content), "privacy_level": .string(s.privacy.rawString),
                "ai_usage": .string(s.aiUsage.rawString), "agentic": .bool(true), "auto_generate": .bool(autoGenerate),
                "send_key": .optional(s.sendKey), "form_key": .optional(s.formKey), "revision": .optional(s.revision),
            ]
            if glean { body["entry"] = .string("glean") }
            let answer: SaveAsNodeResponse = try await app.api.post(APIPath.streamingSaveAsNode(sid),
                                                                    json: .object(body))
            return NodeFormResult(id: answer.id, userNodeId: answer.userNodeId, llmNodeId: answer.llmNodeId,
                                  spendCapped: answer.spendCapped,
                                  spendCapLiftsWithPayment: answer.spendCapLiftsWithPayment,
                                  spendCapLiftsOn: answer.spendCapLiftsOn,
                                  spendCapFreePeriodMessage: answer.freePeriodCapMessage, llmError: answer.llmError,
                                  subscriptionMessage: answer.subscriptionNotice,
                                  llmErrorCode: answer.llmErrorCode, audienceSet: answer.audienceSet)
        }
        var body: [String: JSONValue] = [
            "content": .string(s.content), "privacy_level": .string(s.privacy.rawString),
            "ai_usage": .string(s.aiUsage.rawString), "auto_generate": .bool(autoGenerate),
            "send_key": .optional(s.sendKey),
        ]
        if glean { body["entry"] = .string("glean") }
        let answer: TextmodeStartResponse = try await app.api.post(APIPath.textmodeStart, json: .object(body))
        app.signals.post(.nodeCreated(answer.userNodeId))
        return NodeFormResult(id: answer.userNodeId, userNodeId: answer.userNodeId, llmNodeId: answer.llmNodeId,
                              spendCapped: answer.spendCapped,
                                  spendCapLiftsWithPayment: answer.spendCapLiftsWithPayment,
                                  spendCapLiftsOn: answer.spendCapLiftsOn,
                                  spendCapFreePeriodMessage: answer.freePeriodCapMessage, llmError: answer.llmError,
                              subscriptionMessage: answer.subscriptionNotice,
                              llmErrorCode: answer.llmErrorCode, audienceSet: answer.audienceSet)
    }

    /// Where a Text-mode send lands (web `WritePage.handleSuccess`). The entry's
    /// page opens once its node is in, with the spinner over this screen meanwhile
    /// (NodePrefetch), not on a loading page.
    static func open(_ result: NodeFormResult, app: AppState) {
        let prefetch = NodePrefetch.shared
        if let llm = result.llmNodeId, let user = result.userNodeId {
            prefetch.openThread(user, awaitLLM: llm, app: app)
        } else if let llm = result.llmNodeId {
            prefetch.openThread(llm, awaitLLM: llm, app: app)
        } else if let user = result.userNodeId {
            prefetch.openThread(user, app: app)
        } else if let id = result.id {
            prefetch.openThread(id, app: app)
        }
    }
}

/// The small, quiet line under Glean's question, on Text and Voice: what a glean
/// looks through and when to press Glean.
struct GleanLine: View {
    let source: String?

    var body: some View {
        Text(GleanSources.line(source))
            .font(LooreFont.sans(13.6, .light))
            .foregroundStyle(LooreColor.textMuted)
            .multilineTextAlignment(.center)
            .lineSpacing(4)
            .frame(maxWidth: 340)
            .accessibilityIdentifier("glean.line")
    }
}

/// "Write New Entry" (web `NodeFormModal` with `allowAgenticPrompt`): the Log's
/// "+" for everyone, and Welcome's first-entry prompt. It was a craft item of
/// More until 2026-12-11 (Peter: "the same looking plus icon, which would do
/// what the Write new entry in the kebab menu does now").
/// With `craftMode` the form is the one More opened; without it (Peter: "a
/// simplified view without the privacy, ai usage, agentic reply, and
/// auto-generate … The choices should be prefilled as they are prefilled now")
/// those four controls are hidden and the entry is sent with the values they
/// would show: the same `NodeFormModel` fills them in either way. Privacy and
/// AI usage are the account's defaults in both (Peter, 2026-12-14), never the
/// last values used. A draft that brings one of the two shows both selectors
/// without craft mode too (A.245, `NodeFormModel.showsSelectors`).
struct WriteNewEntrySheet: View {
    var craftMode = true
    @Environment(AppState.self) private var app
    @Environment(\.dismiss) private var dismiss

    /// The form's settings: only `hidePowerFeatures` differs between the two.
    static func config(craftMode: Bool) -> NodeFormConfig {
        NodeFormConfig(parentId: nil, hidePowerFeatures: !craftMode, allowAgenticPrompt: true)
    }

    var body: some View {
        NodeFormSheet(title: "Write New Entry", config: Self.config(craftMode: craftMode), onSavedMeanwhile: { result in
            if let id = result.entryId ?? result.id { app.signals.post(.nodeCreated(id)) }
        }) { result in
            dismiss()
            guard let id = result.id else { return }
            app.signals.post(.nodeCreated(id))
            // The entry opens once its node is in, with the spinner over the screen
            // under the sheet meanwhile (NodePrefetch), not on a loading page.
            NodePrefetch.shared.openThread(id, awaitLLM: result.awaitLLM, app: app)
        } onClose: {
            dismiss()
        }
    }
}
