import SwiftUI

/// Account (web `AccountPage`, map E §6): username, email (verification flow,
/// pasted confirmation link), X, Sign out everywhere (A.153), plan, the settings
/// that save on change (Background tasks among them, #599), Voice (M3), "Delete
/// all my content" (#268), "Delete my account" (#269), the app version and, in
/// Debug builds, the hidden environment switcher (long-press the version line).
/// `anchor` is the web hash (`email`, `x`, `sign-out-everywhere`, `subscription`,
/// `model`, `voice`, `background-tasks`, `glean`, `references`, `tweets`, `craft`,
/// `delete-data`, `delete-account`).
struct AccountView: View {
    var anchor: String?

    @Environment(AppState.self) private var app
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var model: AccountModel?
    @State private var deleteModel: DeleteAccountModel?
    @State private var deleteContentModel: DeleteContentModel?
    @State private var showEnvironmentSwitcher = false
    @State private var connectingX = false
    @State private var pastingConfirmation = false

    /// `model`: a model to show instead of a new one (tests draw a failed save).
    init(anchor: String? = nil, model: AccountModel? = nil) {
        self.anchor = anchor
        _model = State(initialValue: model)
    }

    static var versionText: String {
        let info = Bundle.main.infoDictionary
        let version = info?["CFBundleShortVersionString"] as? String ?? "?"
        let build = info?["CFBundleVersion"] as? String ?? "?"
        return "Loore \(version) (\(build))"
    }

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    Text("Account")
                        .font(LooreFont.serif(22.4, .light, relativeTo: .title))
                        .foregroundStyle(LooreColor.textPrimary)
                        .accessibilityAddTraits(.isHeader)
                        .padding(.bottom, 24)
                    if let model, let user = app.user {
                        AccountForm(model: model, user: user, connectX: { connectingX = true },
                                    pasteConfirmation: { pastingConfirmation = true })
                    }
                    VoiceSettingsSection()
                        .padding(.top, 32)
                    if let deleteContentModel, deleteContentModel.isAvailable {
                        DeleteContentSection(model: deleteContentModel)
                            .padding(.top, 40)
                            .id("delete-data")
                    }
                    if let deleteModel, deleteModel.isAvailable {
                        DeleteAccountSection(model: deleteModel)
                            .padding(.top, 40)
                            .id("delete-account")
                    }
                    versionLabel
                        .padding(.top, 32)
                }
                .padding(.horizontal, LooreSpacing.gutter)
                .padding(.top, 24)
                .padding(.bottom, 48)
                .looreReadableWidth(600)
            }
            .scrollDismissesKeyboard(.interactively)
            .onAppear {
                if model == nil { model = AccountModel(app: app) }
                Task { await model?.loadVoice() }
                if deleteModel == nil { deleteModel = DeleteAccountModel(app: app) }
                if deleteContentModel == nil {
                    // The deletion state is read again when the page opens (web).
                    let contentModel = DeleteContentModel(app: app)
                    deleteContentModel = contentModel
                    Task { await contentModel.refresh() }
                }
                if let anchor {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
                        withAnimation(reduceMotion ? nil : .default) { proxy.scrollTo(anchor, anchor: .top) }
                    }
                }
            }
        }
        .loorePageBackground()
        .navigationBarTitleDisplayMode(.inline)
        // Back from the voices page: another voice may be in use now.
        .onChange(of: app.router.presentedWeb == nil) { _, closed in
            if closed { Task { await model?.loadVoice() } }
        }
        .sheet(isPresented: $connectingX) {
            CookieWebFlowSheet(flow: .xConnect) { url in
                Task { await model?.xLoginReturned(AccountModel.xConnectOutcome(url)) }
            }
        }
        .sheet(isPresented: $pastingConfirmation) {
            ConfirmEmailPasteSheet()
        }
        .sheet(isPresented: $showEnvironmentSwitcher) {
            #if DEBUG
            EnvironmentSwitcher()
            #endif
        }
    }

    @ViewBuilder private var versionLabel: some View {
        let label = Text(Self.versionText + environmentSuffix)
            .font(LooreFont.meta)
            .foregroundStyle(LooreColor.textMuted)
            .accessibilityIdentifier("account.version")
        #if DEBUG
        label
            .onLongPressGesture(minimumDuration: 0.6) { showEnvironmentSwitcher = true }
            .accessibilityAction(named: "Switch environment") { showEnvironmentSwitcher = true }
        #else
        label
        #endif
    }

    private var environmentSuffix: String {
        #if DEBUG
        return " · \(app.environment.displayName)"
        #else
        return ""
        #endif
    }
}

/// The settings under "Settings", in the order they stand (the web's
/// AccountPage). Peter, 2026-12-15: "Privacy and AI usage settings should be
/// together. There is now Glean settings in between": Default AI usage right
/// under Default privacy, Glean right after it; the others kept their order.
/// A setting the account does not have shows nothing in its place.
enum AccountSetting: CaseIterable {
    case model, voice, backgroundTasks, privacy, aiUsage, circles, glean, externalReferences, publicSharing, tweetSeed,
         craftMode, aiPreferences

    static let order: [AccountSetting] = allCases
}

/// The rows, in the web's order.
private struct AccountForm: View {
    @Bindable var model: AccountModel
    let user: CurrentUser
    let connectX: () -> Void
    let pasteConfirmation: () -> Void

    @Environment(AppState.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var preferredModel: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            usernameRow
            emailRow.id("email")
            xRow.id("x")
            signOutEverywhereRow.id("sign-out-everywhere")
            if user.paymentsEnabled, let subscription = user.subscription {
                // Payments on (#438): the state only. No price, no button and
                // no link: nothing is sold in the app (Peter, 2026-11-12).
                AccountRow(label: "Subscription") {
                    Text(subscription.statusText(plan: user.plan.rawString, freePeriod: user.freePeriod,
                                                 paymentsOpen: user.paymentsOpen))
                        .modifier(AccountFieldStyle(plain: true))
                        .accessibilityIdentifier("account.subscription")
                }
                .id("subscription") // the free period notice's link (web `/account#subscription`)
            } else {
                AccountRow(label: "Plan") {
                    Text(user.plan.rawString.isEmpty ? "Free" : user.plan.rawString.capitalized)
                        .modifier(AccountFieldStyle(plain: true))
                }
            }

            Text("Settings")
                .font(LooreFont.serif(18.4, .light, relativeTo: .title3))
                .foregroundStyle(LooreColor.textPrimary)
                .accessibilityAddTraits(.isHeader)
                .padding(.top, 12)
                .padding(.bottom, 20)

            ForEach(AccountSetting.order, id: \.self) { setting in
                settingRow(setting)
            }
        }
    }

    /// One setting's row (`AccountSetting.order` sets where it stands).
    @ViewBuilder
    private func settingRow(_ setting: AccountSetting) -> some View {
        switch setting {
        case .model:
            AccountRow(label: "Default model", helper: "Used for profile generation and LLM responses.") {
                ModelPicker(nodeId: nil, selectedModel: $preferredModel)
                    .onChange(of: preferredModel) { old, new in
                        guard let new, new != user.preferredModel, old != nil || user.preferredModel != nil else { return }
                        Task { await model.saveField("preferred_model", .string(new)) }
                    }
            }
            .id("model")
            .onAppear { if preferredModel == nil { preferredModel = user.preferredModel } }
        case .voice:
            if let voice = model.voiceName {
                AccountRow(label: VoiceChoice.title, helper: VoiceChoice.helper) {
                    Button { app.open(.voiceChoice) } label: {
                        HStack {
                            Text(voice).foregroundStyle(LooreColor.textPrimary)
                            Spacer()
                            Text("Change").foregroundStyle(LooreColor.accent)
                        }
                        .modifier(AccountFieldStyle())
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("\(VoiceChoice.title), \(voice)")
                    .accessibilityHint("Opens the voices to choose from")
                    .accessibilityIdentifier("account.voice")
                }
                .id("voice")
            }
        case .backgroundTasks:
            backgroundTasksRow.id("background-tasks")
        case .privacy:
            selectRow("Default privacy", field: "default_privacy_level", helper: "Default visibility for new entries.",
                      options: [("private", "Private"), ("public", "Public")],
                      value: user.defaultPrivacyLevel.rawString) { .string($0) }
        case .aiUsage:
            selectRow("Default AI usage", field: "default_ai_usage", helper: "Controls how AI can use your new entries by default.",
                      options: [("none", "None"), ("chat", "Chat"), ("train", "Train")],
                      value: user.defaultAIUsage.rawString) { .string($0) }
                .id(VoiceAIBlock.accountAnchor)
        case .circles:
            // Circles: the user's lists of people, and what others share with
            // them. Shown only where Circles is on for the account.
            if user.circlesEnabled {
                AccountRow(label: "Circles",
                           helper: "Share an entry with people you choose, under \"Who can read this\" when you write or edit it.") {
                    HStack(spacing: 18) {
                        Button("Your circles") { app.open(.circles) }
                            .accessibilityIdentifier("account.circles")
                        Button("Shared with you") { app.open(.sharedWithYou) }
                            .accessibilityIdentifier("account.sharedWithYou")
                    }
                    .buttonStyle(.plain)
                    .font(LooreFont.sans(14.4, .light))
                    .foregroundStyle(LooreColor.accent)
                    .frame(minHeight: 36)
                }
                .id("circles")
            }
        case .glean:
            if model.showsGlean {
                Group {
                    if let choices = model.gleanSourceChoices {
                        gleanPanel(choices)
                    } else {
                        gleanRow
                    }
                }
                .id("glean")
            }
        case .externalReferences:
            if model.shows(.externalReferences) {
                switchRow(.externalReferences) { externalHelper }
                    .id("references")
            }
        case .publicSharing:
            if model.shows(.publicSharing) {
                switchRow(.publicSharing)
            }
        case .tweetSeed:
            if model.showsTweetSeed {
                tweetSeedRow.id("tweets")
            }
        case .craftMode:
            switchRow(.craftMode)
                .id("craft")
        case .aiPreferences:
            AccountRow(label: "AI Preferences", helper: "Tone, style, boundaries. Updated automatically during Voice sessions.") {
                Button { app.open(.artifacts(kind: "ai_preferences")) } label: {
                    HStack {
                        Text("How AI interacts with you").foregroundStyle(LooreColor.textPrimary)
                        Spacer()
                        Text("View").foregroundStyle(LooreColor.accent)
                    }
                    .modifier(AccountFieldStyle())
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("account.aiPreferences")
            }
        }
    }

    // MARK: Rows

    private var usernameRow: some View {
        AccountRow(label: "Username", helper: "Letters, numbers, and underscores only.", message: model.usernameMessage) {
            AdaptiveStack(spacing: 8) {
                TextField("", text: $model.username)
                    .accessibilityLabel("Username")
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.done)
                    .onSubmit { Task { await model.saveUsername() } }
                    .onChange(of: model.username) { _, _ in model.usernameMessage = nil }
                    .modifier(AccountFieldStyle())
                    .accessibilityIdentifier("account.username")
                Button(model.usernameSaving ? "Saving..." : "Save") { Task { await model.saveUsername() } }
                    .buttonStyle(.loorePrimary)
                    .disabled(model.usernameSaving || model.usernameUnchanged)
                    .keyboardShortcut(.return, modifiers: .command)
            }
        }
    }

    private var emailRow: some View {
        AccountRow(label: "Email", message: model.emailMessage) {
            VStack(alignment: .leading, spacing: 4) {
                AdaptiveStack(spacing: 8) {
                    TextField("", text: $model.emailInput,
                              prompt: loorePrompt(user.email ?? "Add an email to sign in with"))
                        .keyboardType(.emailAddress)
                        .textContentType(.emailAddress)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .submitLabel(.send)
                        .onSubmit { Task { await model.sendEmailLink(model.emailInput) } }
                        .onChange(of: model.emailInput) { _, _ in model.emailMessage = nil }
                        .modifier(AccountFieldStyle())
                        .accessibilityLabel(user.email.map { "New email address (current: \($0))" } ?? "Email address")
                        .accessibilityIdentifier("account.email")
                    Button(model.emailSaving ? "Sending..." : "Send confirmation link") {
                        Task { await model.sendEmailLink(model.emailInput) }
                    }
                    .buttonStyle(.loorePrimary)
                    .disabled(model.emailSaving || model.emailInput.jsTrimmed.isEmpty)
                    .fixedSize(horizontal: !typeSize.isAccessibilitySize, vertical: true)
                }
                if let notice = model.pendingNotice, let pending = user.pendingEmail {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(notice)
                        FlowLayout(spacing: 4, lineSpacing: 2) {
                            inlineAction(model.resendTitle) { Task { await model.sendEmailLink(pending, resend: true) } }
                            Text("·")
                            inlineAction("Cancel") { Task { await model.cancelPendingEmail() } }
                            Text("·")
                            inlineAction("Paste the link") { pasteConfirmation() }
                                .accessibilityIdentifier("account.pasteConfirmation")
                        }
                    }
                    .helperStyle()
                }
            }
        } footer: {
            FlowLayout(spacing: 4, lineSpacing: 2) {
                Text(model.emailHelper)
                if model.showsRemoveEmail {
                    inlineAction("Remove email") { Task { await model.removeEmail() } }
                }
            }
            .helperStyle()
        }
    }

    private var xRow: some View {
        AccountRow(label: "X", message: model.xMessage) {
            if let connected = model.xConnectedText {
                Text(connected).modifier(AccountFieldStyle(plain: true))
            } else {
                Button("Connect X", action: connectX)
                    .buttonStyle(.loorePrimary)
                    .accessibilityIdentifier("account.connectX")
            }
        } footer: {
            FlowLayout(spacing: 4, lineSpacing: 2) {
                Text(model.xHelper)
                if model.showsDisconnectX {
                    inlineAction("Disconnect X") { Task { await model.startDisconnectX() } }
                        .disabled(model.xSaving)
                        .accessibilityIdentifier("account.disconnectX")
                }
            }
            .helperStyle()
        }
        .looreDialog(isPresented: $model.disconnectXAsked) {
            DisconnectXDialog(busy: model.xSaving,
                              onChoose: { end in Task { await model.disconnectX(endBookmarkSync: end) } },
                              onCancel: { model.disconnectXAsked = false })
        }
    }

    /// "Signed-in devices" (A.153, web `AccountPage` `#sign-out-everywhere`), beside the
    /// ways to sign in: the button asks first (`SignOutEverywhereDialog`); confirmed,
    /// every sign-in of the account ends and this phone shows the sign-in screen.
    private var signOutEverywhereRow: some View {
        AccountRow(label: "Signed-in devices", helper: AccountModel.signOutEverywhereHelper) {
            Button { model.askSignOutEverywhere() } label: {
                Text("Sign out everywhere…").foregroundStyle(LooreColor.textPrimary)
            }
            .buttonStyle(.looreOutline)
            .accessibilityIdentifier("account.signOutEverywhere")
        }
        .looreDialog(isPresented: $model.signOutEverywhereAsked) {
            SignOutEverywhereDialog(busy: model.signOutEverywhereBusy, error: model.signOutEverywhereError,
                                    onConfirm: { Task { await model.signOutEverywhere() } },
                                    onCancel: { model.closeSignOutEverywhere() })
        }
    }

    /// "Background tasks" (#599, web `AccountPage` `#background-tasks`): the answer to
    /// the both-providers question, changed both ways. Until the user answers no option
    /// is selected (no answer is not a no), and "Not answered yet" cannot be chosen.
    private var backgroundTasksRow: some View {
        let current = model.backgroundTasksChoice
        return AccountRow(label: "Background tasks", helper: ([AccountModel.backgroundTasksHelper(user), AccountModel.backgroundTasksNote(user)].compactMap { $0 }).joined(separator: "\n\n"),
                          message: model.backgroundTasksError.map { AccountModel.Message(kind: .error, text: $0) }) {
            SelectField(options: model.backgroundTasksOptions,
                        selection: Binding(get: { current }, set: { new in
                            guard new != current, !new.isEmpty else { return }
                            Task { await model.saveBackgroundTasks(both: new == "both") }
                        }),
                        disabled: model.isSaving("profile_both_providers"),
                        placeholder: "Not answered yet")
                .accessibilityLabel("Background tasks")
                .accessibilityIdentifier("account.backgroundTasks")
        }
    }

    /// "Fill your account from your tweets" (#662, A.202, web `AccountPage` `#tweets`):
    /// the answer to the card's question, changed both ways. Until the user answers no
    /// option is selected (no answer is not a no), and "Not answered yet" cannot be
    /// chosen. A Yes that brought nothing in says why (`prefill_refused`).
    private var tweetSeedRow: some View {
        let current = user.prefillConsent?.rawString ?? ""
        let refused = user.prefillConsent == .yes ? PrefillText.refused(user.prefillRefused) : nil
        let message = model.tweetSeedError.map { AccountModel.Message(kind: .error, text: $0) }
            ?? refused.map { AccountModel.Message(kind: .info, text: $0) }
        return AccountRow(label: PrefillText.accountLabel, helper: AccountModel.tweetSeedHelp(user),
                          message: message) {
            SelectField(options: [("yes", "Yes"), ("no", "No")],
                        selection: Binding(get: { current }, set: { new in
                            guard new != current else { return }
                            Task { await model.saveTweetSeed(PrefillConsent(rawString: new)) }
                        }),
                        disabled: model.isSaving("prefill_consent"),
                        placeholder: "Not answered yet")
                .accessibilityLabel(PrefillText.accountLabel)
                .accessibilityIdentifier("account.tweetSeed")
        }
    }

    /// Glean (#435, web AccountPage "Glean"): the user's own switch, for accounts
    /// inside Glean's rollout gate. Off, the app shows no Glean card, button or menu
    /// entry and no "What Glean reads". It saves on change and says why a save
    /// failed, as the source switches do; the label sits beside the switch.
    private func gleanSwitch(inPanel: Bool) -> some View {
        SettingSwitch(isOn: { model.gleanOn }, disabled: model.gleanSaving, identifier: "account.glean",
                      inPanel: inPanel, set: { on in Task { await model.saveGlean(on: on) } }) {
            Text("Glean")
        }
    }

    private var gleanMessage: AccountModel.Message? {
        model.gleanError.map { AccountModel.Message(kind: .error, text: $0) }
    }

    /// Glean without its source list (Glean off, or an account outside the sources
    /// experiment): a plain row, like the other switches.
    private var gleanRow: some View {
        AccountRow(helper: AccountModel.gleanHelper, message: gleanMessage) {
            gleanSwitch(inPanel: false)
        }
    }

    /// Glean with "What Glean reads" (Peter, 2026-12-04, as on the web's Account
    /// page): one setting in two parts, so both stand in one panel with the look of
    /// the screen's input boxes. The Glean row, its failed-save line and helper; a
    /// hairline across the panel with the caption "What Glean reads" at its left
    /// end; then the source rows and their failed-save line. The panel's inner
    /// inset is the one every switch outside it keeps on its right, so all the
    /// switches stand in one column.
    private func gleanPanel(_ choices: [GleanSourceChoice]) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            gleanSwitch(inPanel: true)
            if let gleanMessage {
                AccountMessageLine(message: gleanMessage)
            }
            Text(AccountModel.gleanSourcesHelper).helperStyle()
            HStack(spacing: 8) {
                Text("What Glean reads")
                    .font(LooreFont.sans(12.5, .regular))
                    .foregroundStyle(LooreColor.textMuted)
                    .fixedSize(horizontal: false, vertical: true)
                    .layoutPriority(1)
                    .accessibilityIdentifier("account.gleanSources")
                Rectangle()
                    .fill(LooreColor.border)
                    .frame(height: 1)
                    .accessibilityHidden(true)
            }
            .padding(.top, 10)
            .padding(.bottom, 4)
            gleanSourceList(choices)
            if let error = model.gleanSourcesError {
                AccountMessageLine(message: AccountModel.Message(kind: .error, text: error))
            }
        }
        .padding(.horizontal, AccountLayout.panelInset)
        .padding(.vertical, 12)
        .background(LooreColor.bgInput, in: RoundedRectangle(cornerRadius: LooreRadius.control))
        .overlay(RoundedRectangle(cornerRadius: LooreRadius.control).strokeBorder(LooreColor.border))
        .accessibilityElement(children: .contain)
        .padding(.bottom, 20)
    }

    /// An on/off setting other than Glean (External references, Public sharing,
    /// Craft mode): the Glean row's layout, with the setting's failed-save line under
    /// the switch, then `footer` and the web's helper text.
    private func switchRow<Footer: View>(_ setting: AccountModel.Switch,
                                         @ViewBuilder footer: @escaping () -> Footer) -> some View {
        AccountRow(helper: setting.helper,
                   message: model.switchError(setting).map { AccountModel.Message(kind: .error, text: $0) }) {
            SettingSwitch(isOn: { model.isOn(setting) }, disabled: model.isSaving(setting.field),
                          identifier: setting.identifier,
                          set: { on in Task { await model.saveSwitch(setting, on: on) } }) {
                HStack(spacing: 6) {
                    if setting == .craftMode { CraftIcon(size: 13) }
                    Text(setting.name)
                }
            }
        } footer: {
            footer()
        }
    }

    private func switchRow(_ setting: AccountModel.Switch) -> some View {
        switchRow(setting) { EmptyView() }
    }

    /// "What Glean reads" (NEWS_GLEAN_V1, web AccountPage), inside the Glean panel:
    /// a switch per source, each with what it is. Off, a source is absent from every
    /// Glean menu. One Loore cannot offer yet is dimmed, with the server's reason.
    /// The last one on stays on while Glean is on (the server refuses an empty
    /// list); its line, under it, points to the Glean switch above.
    private func gleanSourceList(_ choices: [GleanSourceChoice]) -> some View {
        let saving = model.gleanSaving
        return VStack(alignment: .leading, spacing: 10) {
            ForEach(choices, id: \.key) { choice in
                let last = model.isLastGleanSource(choice)
                VStack(alignment: .leading, spacing: 2) {
                    Toggle(isOn: Binding(get: { choice.ticked }, set: { on in
                        guard on != choice.ticked else { return }
                        Task { await model.saveGleanSources(switching: choice.key, on: on) }
                    })) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(choice.name)
                                .font(LooreFont.sans(15.2, .light))
                                .foregroundStyle(choice.available ? LooreColor.textPrimary : LooreColor.textMuted)
                            if let about = GleanSources.about[choice.key] {
                                Text(about).helperStyle()
                            }
                        }
                    }
                    .toggleStyle(.loorePill)
                    .disabled(!choice.available || saving || last)
                    .opacity(choice.available ? 1 : 0.5)
                    .accessibilityHint(last ? AccountModel.lastGleanSourceHint : "")
                    .accessibilityIdentifier("account.gleanSource.\(choice.key)")
                    if let note = choice.note {
                        Text(note).helperStyle()
                    }
                    if last {
                        Text(AccountModel.lastGleanSourceHint).helperStyle()
                    }
                }
            }
        }
    }

    private var externalHelper: some View {
        (Text(AccountModel.externalReferencesHelperLead(shareSheet: ShareKeychain.buildHasShareExtension()))
         + Text("[References page](loore-app://references)").foregroundColor(LooreColor.accent)
         + Text(AccountModel.externalReferencesHelperEnd))
            .helperStyle()
            .environment(\.openURL, OpenURLAction { _ in
                app.open(.references(anchor: "sources"))
                return .handled
            })
    }

    private func selectRow(_ label: String, field: String, helper: String, options: [(String, String)], value: String,
                           encode: @escaping (String) -> JSONValue) -> some View {
        AccountRow(label: label, helper: helper) {
            SelectField(options: options, selection: Binding(get: { value }, set: { new in
                guard new != value else { return }
                Task { await model.saveField(field, encode(new)) }
            }), disabled: model.isSaving(field))
        }
    }

    private func inlineAction(_ title: String, action: @escaping () -> Void) -> some View {
        Button(title, action: action)
            .buttonStyle(.plain)
            .foregroundStyle(LooreColor.accent)
            .disabled(model.emailSaving)
    }
}

/// Disconnect X's question for an account whose X bookmarks also sync to Loore
/// (web `DisconnectXDialog`, #494): that connection is separate and Loore can't
/// know whether it should end too, so both choices are shown, stopping the sync
/// first in the accent colour. `onChoose(endBookmarkSync)` disconnects; the X row
/// says what happened. Cancel and a tap outside change nothing.
struct DisconnectXDialog: View {
    let busy: Bool
    let onChoose: (Bool) -> Void
    let onCancel: () -> Void

    var body: some View {
        LooreDialogCard(title: "Disconnect X?") {
            DialogBodyText(text: "Sign in with X will no longer open this account. You sign in with email.")
            DialogBodyText(text: "Your X bookmarks also sync to Loore. Stop that too? Bookmarks already in Loore stay either way.")
            VStack(spacing: 8) {
                ChoiceButton(title: busy ? "One moment…" : "Disconnect X and stop bookmark sync",
                             subtitle: "Loore removes all its access on X.", tone: .accent) { onChoose(true) }
                    .disabled(busy)
                    .opacity(busy ? 0.45 : 1)
                    .accessibilityIdentifier("disconnectX.stopSync")
                ChoiceButton(title: "Disconnect X, keep bookmark sync",
                             subtitle: "New bookmarks keep arriving every night, so X still lists Loore as an app with access to your account.",
                             tone: .primary) { onChoose(false) }
                    .disabled(busy)
                    .opacity(busy ? 0.45 : 1)
                    .accessibilityIdentifier("disconnectX.keepSync")
                ChoiceButton(title: "Cancel", action: onCancel)
                    .accessibilityIdentifier("disconnectX.cancel")
            }
        }
    }
}

/// Asked before Sign out everywhere (web `SignOutEverywhereDialog`, A.153): it
/// ends every sign-in of the account, this phone's too, so it is confirmed first.
/// `error` is the server's refusal; Cancel and a tap outside change nothing.
struct SignOutEverywhereDialog: View {
    let busy: Bool
    let error: String?
    let onConfirm: () -> Void
    let onCancel: () -> Void

    static let paragraphs = [
        "Every browser and phone signed in to this account is signed out, this one too. To use Loore there again, "
            + "sign in again.",
        "The Chrome clipper's token keeps working. You can revoke it on the References page.",
    ]

    var body: some View {
        LooreDialogCard(title: "Sign out everywhere?") {
            ForEach(Self.paragraphs, id: \.self) { DialogBodyText(text: $0) }
            if let error {
                Text(error)
                    .font(LooreFont.body)
                    .foregroundStyle(LooreColor.error)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("signOutEverywhere.error")
            }
            VStack(spacing: 8) {
                ChoiceButton(title: busy ? "One moment…" : "Sign out everywhere", tone: .accent, action: onConfirm)
                    .disabled(busy)
                    .opacity(busy ? 0.45 : 1)
                    .accessibilityIdentifier("signOutEverywhere.confirm")
                ChoiceButton(title: "Cancel", action: onCancel)
                    .accessibilityIdentifier("signOutEverywhere.cancel")
            }
        }
    }
}

private enum AccountLayout {
    /// The Glean panel's inner inset (the select fields' 14 pt). Every switch
    /// outside the panel keeps the same space on its right, so the switches inside
    /// and outside stand in one column (under the selects' chevrons).
    static let panelInset: CGFloat = 14
}

/// The switch of an on/off setting on this screen (Glean, External references,
/// Public sharing, Craft mode): the setting's name in the row-label style on the
/// left, the pill switch (`LoorePillToggleStyle`, as "What Glean reads") on the
/// right, `AccountLayout.panelInset` in from the edge outside the Glean panel, so
/// every switch sits in one column. The name wraps at large text sizes; the switch
/// keeps its size. VoiceOver reads the name and "On" / "Off". The switch shows
/// `isOn` (the saved value) and calls `set` only for a change.
private struct SettingSwitch<Name: View>: View {
    let isOn: () -> Bool
    var disabled = false
    let identifier: String
    /// Inside the Glean panel, whose padding already gives the inset.
    var inPanel = false
    let set: (Bool) -> Void
    @ViewBuilder var name: () -> Name

    var body: some View {
        Toggle(isOn: Binding(get: isOn, set: { on in
            guard on != isOn() else { return }
            set(on)
        })) {
            name()
                .font(LooreFont.sans(13.6, .regular))
                .foregroundStyle(LooreColor.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .toggleStyle(.loorePill)
        .disabled(disabled)
        .accessibilityIdentifier(identifier)
        .padding(.trailing, inPanel ? 0 : AccountLayout.panelInset)
    }
}

/// A row's message line: a failed save in the accent colour, else muted.
private struct AccountMessageLine: View {
    let message: AccountModel.Message

    var body: some View {
        Text(message.text)
            .helperStyle(color: message.kind == .error ? LooreColor.accent : LooreColor.textMuted)
            .accessibilityIdentifier("account.message")
    }
}

/// Label, control, optional message and helper (web `rowStyle`, 1.25rem apart).
/// Without a label the control carries its own (the on/off switches).
private struct AccountRow<Content: View, Footer: View>: View {
    var label: String = ""
    var helper: String?
    var message: AccountModel.Message?
    @ViewBuilder var content: () -> Content
    @ViewBuilder var footer: () -> Footer

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            if !label.isEmpty {
                Text(label)
                    .font(LooreFont.sans(13.6, .regular))
                    .foregroundStyle(LooreColor.textSecondary)
            }
            content()
            if let message {
                AccountMessageLine(message: message)
            }
            footer()
            if let helper {
                Text(helper).helperStyle()
            }
        }
        .padding(.bottom, 20)
    }
}

extension AccountRow where Footer == EmptyView {
    init(label: String = "", helper: String? = nil, message: AccountModel.Message? = nil,
         @ViewBuilder content: @escaping () -> Content) {
        self.init(label: label, helper: helper, message: message, content: content, footer: { EmptyView() })
    }
}

/// The web's `inputStyle` (bg-input, 1px border, radius 6, sans .95rem 300).
private struct AccountFieldStyle: ViewModifier {
    var plain = false

    func body(content: Content) -> some View {
        content
            .font(LooreFont.sans(15.2, .light))
            .foregroundStyle(LooreColor.textPrimary)
            .padding(.vertical, 10)
            .padding(.horizontal, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(plain ? Color.clear : LooreColor.bgInput, in: RoundedRectangle(cornerRadius: LooreRadius.control))
            .overlay(RoundedRectangle(cornerRadius: LooreRadius.control).strokeBorder(LooreColor.border))
    }
}

private extension View {
    /// `helperStyle`: sans .78rem 300, muted.
    func helperStyle(color: Color = LooreColor.textMuted) -> some View {
        self
            .font(LooreFont.sans(12.5, .light))
            .foregroundStyle(color)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}

#if DEBUG
/// Debug-only backend switcher. Switching signs out (design doc §2).
private struct EnvironmentSwitcher: View {
    @Environment(AppState.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var switching = false

    var body: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(AppEnvironment.allCases) { env in
                        Button {
                            guard env != app.environment else { return }
                            switching = true
                            Task {
                                await app.switchEnvironment(to: env)
                                switching = false
                                dismiss()
                            }
                        } label: {
                            HStack {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(env.displayName).foregroundStyle(LooreColor.textPrimary)
                                    Text(env.backendOrigin.absoluteString)
                                        .font(LooreFont.meta)
                                        .foregroundStyle(LooreColor.textMuted)
                                }
                                Spacer()
                                if env == app.environment {
                                    Image(systemName: "checkmark").foregroundStyle(LooreColor.accent)
                                }
                            }
                        }
                        .disabled(switching)
                    }
                } footer: {
                    Text("Switching signs you out of the current backend.")
                }
            }
            .navigationTitle("Environment")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } }
            }
        }
        .presentationDetents([.medium])
    }
}
#endif
