import SwiftUI

/// One errand (`/errands/<id>`, web `ErrandPage`, A.240): Loore's questions, the note,
/// the way, and how it ended. The sheet is what goes out, word for word; everything
/// beside it stays here. Only "Send it" sends.
struct ErrandView: View {
    let errandId: Int

    @Environment(AppState.self) private var app
    @Environment(\.scenePhase) private var scenePhase
    @State private var model: ErrandModel?

    var body: some View {
        Group {
            if let model {
                ErrandPage(model: model)
            } else {
                Color.clear
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .loorePageBackground()
        .navigationBarTitleDisplayMode(.inline)
        .navigationTitle("Errand")
        .toolbar { ToolbarItem(placement: .principal) { Text("") } }
        .onAppear {
            if model == nil { model = ErrandModel(id: errandId, api: app.api, desk: app.errands) }
        }
        // Each time the page comes up, and anew when Loore begins or has done.
        .task(id: model?.works) { await model?.watch() }
        .onDisappear { model?.leave() }
        .onChange(of: scenePhase) { _, phase in
            switch phase {
            case .background: model?.leave()
            case .active: Task { await model?.look() }
            default: break
            }
        }
    }
}

struct ErrandPage: View {
    let model: ErrandModel
    @Environment(AppState.self) private var app
    @State private var asksDelete = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                if let behind = model.behind { ErrandWordsBehind(behind: behind).padding(.bottom, 28) }
                if model.gone {
                    ErrandTitle("This errand is not there")
                    ErrandLead("It was deleted, or the entry it belonged to was.")
                    Button("Home") {
                        app.router.popToRoot()
                        app.open(.home)
                    }
                    .buttonStyle(ErrandLinkStyle())
                    .accessibilityIdentifier("errand.home")
                } else if let errand = model.errand {
                    state(errand)
                    ErrandProblem(text: model.press.problem).padding(.top, 8)
                } else if let problem = model.loadProblem {
                    ErrorLine(text: problem) { Task { await model.load() } }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 20)
            .padding(.top, 16)
            .padding(.bottom, 64)
            .looreReadableWidth()
        }
        .scrollDismissesKeyboard(.interactively)
        // The next state's page begins at its top.
        .id(model.errand?.state)
        .onChange(of: model.errand?.state) { before, _ in
            if before != nil { UIAccessibility.post(notification: .screenChanged, argument: nil) }
        }
        .looreDialog(isPresented: $asksDelete) { deleteDialog }
    }

    @ViewBuilder private func state(_ errand: Errand) -> some View {
        switch errand.state {
        case .writing: writing(errand)
        case .questions: ErrandQuestions(model: model, errand: errand, onDrop: remove, onSession: openSession)
        case .note:
            ErrandNote(model: model, errand: errand, onDelete: { asksDelete = true }, onSession: openSession)
        case .away: ErrandAway(model: model, errand: errand)
        case .back, .stopped, .failed:
            ErrandEnded(model: model, errand: errand, onDelete: { asksDelete = true }, onSession: openSession)
        }
    }

    @ViewBuilder private func writing(_ errand: Errand) -> some View {
        ErrandTitle("The note")
        HStack(alignment: .center, spacing: 8) {
            ErrandLead("Loore is writing it.")
            PulsingDot(size: 6).padding(.bottom, 12)
        }
        ErrandBody("It reads your session for this, as for any answer. Nothing goes out: you read the note first.")
        Button("Don't write it") {
            Task { if await model.stop() { leave(errand) } }
        }
        .buttonStyle(ErrandLinkStyle())
        .disabled(model.press.busy)
        .accessibilityIdentifier("errand.dontWrite")
        .padding(.top, 32)
    }

    // MARK: Deleting it

    private var deleteDialog: some View {
        LooreDialogCard {
            DialogBodyText(text: model.errand?.state == .back
                ? "Delete the note and what it looked at? What came back stays in your session until you delete it there."
                : "Delete the note and everything that belongs to it?")
            ErrandRow {
                Button("Delete") {
                    asksDelete = false
                    remove()
                }
                .buttonStyle(.errand)
                .accessibilityIdentifier("errand.confirmDelete")
                Button("Keep it") { asksDelete = false }
                    .buttonStyle(ErrandLinkStyle())
                    .accessibilityIdentifier("errand.keep")
            }
        }
    }

    private func remove() {
        guard let errand = model.errand else { return }
        Task { if await model.delete() { leave(errand) } }
    }

    // MARK: The session

    /// To the entry an errand's session link leads to: back to it when the errand was
    /// opened from there, else its page. While nothing came back, the voice session the
    /// errand belongs to counts as that entry; what came back can only be read in the thread.
    private func openSession(_ errand: Errand) {
        if Self.cameFrom(app.router.previousRoute, session: errand.sessionId, voice: errand.resultNodeId == nil) {
            app.router.pop()
        } else {
            NodePrefetch.shared.openThread(errand.sessionId, app: app)
        }
    }

    /// The errand is no more: its page goes too.
    private func leave(_ errand: Errand) {
        guard app.router.path(for: app.router.selectedTab).last == .errand(id: errand.id) else { return }
        if Self.cameFrom(app.router.previousRoute, session: errand.nodeId, voice: true) {
            app.router.pop()
        } else {
            let node = errand.nodeId
            NodePrefetch.shared.open(node, app: app) {
                app.router.replaceTop(with: .thread(id: node, awaitLLM: nil))
            }
        }
    }

    static func cameFrom(_ route: AppRoute?, session: Int, voice: Bool) -> Bool {
        switch route {
        case .thread(let id, _)?: return id == session
        case .voice?: return voice
        default: return false
        }
    }
}

// MARK: - Its words

/// The page's heading (web `clamp(2.4rem, …)`).
private struct ErrandTitle: View {
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text)
            .font(LooreFont.serif(38.4, .light, relativeTo: .largeTitle))
            .foregroundStyle(LooreColor.textPrimary)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityAddTraits(.isHeader)
            .accessibilityIdentifier("errand.title")
            .padding(.bottom, 14)
    }
}

/// A heading within the page.
private struct ErrandHeading: View {
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text)
            .font(LooreFont.serif(21.6, .regular, relativeTo: .title2))
            .foregroundStyle(LooreColor.textPrimary)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityAddTraits(.isHeader)
    }
}

/// The first sentence of a state, larger (`.errand-lead`).
private struct ErrandLead: View {
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text)
            .font(LooreFont.sans(17.3, .light))
            .foregroundStyle(LooreColor.textPrimary)
            .lineSpacing(6)
            .fixedSize(horizontal: false, vertical: true)
            .textSelection(.enabled)
            .padding(.bottom, 12)
    }
}

private struct ErrandBody: View {
    let text: String
    var size: CGFloat = 16
    var color = LooreColor.textSecondary

    init(_ text: String, size: CGFloat = 16, color: Color = LooreColor.textSecondary) {
        self.text = text
        self.size = size
        self.color = color
    }

    var body: some View {
        Text(text)
            .font(LooreFont.sans(size, .light))
            .foregroundStyle(color)
            .lineSpacing(5)
            .fixedSize(horizontal: false, vertical: true)
    }
}

/// Words that stood on the sheet and didn't go out, or could not be kept there, until the
/// page is left.
private struct ErrandWordsBehind: View {
    let behind: ErrandModel.Behind

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ErrandBody(behind.sentence, color: LooreColor.textPrimary)
                .accessibilityIdentifier("errand.behind")
            Text(behind.words)
                .font(LooreFont.serif(17.9, .regular, relativeTo: .body))
                .foregroundStyle(LooreColor.textSecondary)
                .lineSpacing(5)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
                .accessibilityIdentifier("errand.behindWords")
            CopyButton(title: "Copy", text: behind.words, identifier: "errand.copyBehind")
        }
        .padding(.leading, 18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .leading) {
            Rectangle().fill(LooreColor.border).frame(width: 2).accessibilityHidden(true)
        }
        .accessibilityElement(children: .contain)
    }
}

/// The one lit thing on the page.
private struct Sheet<Content: View>: View {
    @ViewBuilder var content: () -> Content

    static var paper: Color { Color(UIColor.looreDynamic(dark: 0xDDD6C8, light: 0xFFFDF8)) }

    var body: some View {
        content()
            .padding(.top, 21)
            .padding(.horizontal, 20)
            .padding(.bottom, 24)
            .frame(maxWidth: .infinity, alignment: .leading)
            // The paper's shadow, not the letters': a text view would cast its own on it.
            .background {
                RoundedRectangle(cornerRadius: 2).fill(Self.paper)
                    .shadow(color: LooreColor.shadow.opacity(0.22), radius: 14, y: 10)
            }
    }
}

/// What stays with the person: outside the sheet, and theirs to strike.
private struct WhatStaysYours: View {
    let words: String
    var struck = false

    var body: some View {
        (Text("What stays yours: ").foregroundColor(LooreColor.textSecondary)
            + Text(words).foregroundColor(struck ? LooreColor.textSecondary : LooreColor.textPrimary)
            .strikethrough(struck))
            .font(LooreFont.sans(16, .light))
            .lineSpacing(5)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityIdentifier("errand.hers")
    }
}

// MARK: - Loore's questions

private struct ErrandQuestions: View {
    @Bindable var model: ErrandModel
    let errand: Errand
    let onDrop: () -> Void
    let onSession: (Errand) -> Void
    @FocusState private var focused: Int?

    var body: some View {
        let one = errand.questions.count == 1
        ErrandTitle(one ? "One question first" : "Two questions first")
        ErrandLead((one ? "With your answer the errand looks for the right thing."
                    : "With your answers the errand looks for the right thing.")
                   + " If you leave \(one ? "it" : "one") empty, it looks up every case.")
        ForEach(Array(errand.questions.enumerated()), id: \.offset) { index, question in
            VStack(alignment: .leading, spacing: 8) {
                ErrandBody(question.q, color: LooreColor.textPrimary).accessibilityHidden(true)
                TextField("", text: answer(index), axis: .vertical)
                    .focused($focused, equals: index)
                    .errandField(focused: focused == index) { focused = index }
                    .accessibilityLabel(question.q)
                    .accessibilityIdentifier("errand.answer.\(index)")
            }
            .padding(.top, 22)
        }
        Button("Write the note") {
            focused = nil
            Task { await model.answerQuestions() }
        }
        .buttonStyle(.errand)
        .keyboardShortcut(.return, modifiers: .command)
        .disabled(model.press.busy)
        .accessibilityIdentifier("errand.answers")
        .padding(.top, 24)
        ErrandRow {
            Button("Back to the session") { onSession(errand) }
                .buttonStyle(ErrandLinkStyle())
                .accessibilityIdentifier("errand.session")
            Button("Don't write it", action: onDrop)
                .buttonStyle(ErrandLinkStyle())
                .disabled(model.press.busy)
                .accessibilityIdentifier("errand.dontWrite")
        }
        .padding(.top, 32)
    }

    /// At most as long as the server keeps it, so that nothing is cut unseen.
    private func answer(_ index: Int) -> Binding<String> {
        Binding(get: { model.answers.indices.contains(index) ? model.answers[index] : "" },
                set: { if model.answers.indices.contains(index) { model.answers[index] = ErrandText.answer($0) } })
    }
}

// MARK: - The note

private struct ErrandNote: View {
    let model: ErrandModel
    let errand: Errand
    let onDelete: () -> Void
    let onSession: (Errand) -> Void
    @State private var focused = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        ErrandTitle("The note")
        if !errand.intention.isEmpty {
            Text("For your intention “\(errand.intention)”")
                .font(LooreFont.serif(21.6, .regular, relativeTo: .title2))
                .foregroundStyle(LooreColor.accent)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 14)
        }
        ErrandLead("Whoever goes has only this sheet and knows nothing else about you. Change it as you like.")
        Sheet {
            SheetText(text: model.text, label: "The note", identifier: "errand.sheet",
                      editable: !model.press.busy, onFocus: { focused = $0 }, onChange: { model.change($0) })
        }
        .overlay {
            RoundedRectangle(cornerRadius: 4).strokeBorder(LooreColor.accent, lineWidth: 2)
                .padding(-6).opacity(focused ? 1 : 0).allowsHitTesting(false)
        }
        .offset(y: model.leaving && !reduceMotion ? -90 : 0)
        .opacity(model.leaving ? 0 : 1)
        .animation(reduceMotion ? nil : .easeIn(duration: 0.42), value: model.leaving)
        .padding(.top, 20)
        leftOut
        hers
        VStack(alignment: .leading, spacing: 14) {
            Button("Send it") {
                // Before the keyboard goes: it may still correct the last word, and
                // nobody has read that.
                let stood = model.text
                UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
                Task { await model.send(stood, reduceMotion: reduceMotion) }
            }
            .buttonStyle(.errandSend)
            .keyboardShortcut(.return, modifiers: .command)
            .disabled(!model.canSend)
            .accessibilityIdentifier("errand.send")
            ErrandBody(ErrandText.whereItGoes(errand.provider), size: 14.7)
                .accessibilityIdentifier("errand.whereItGoes")
        }
        .padding(.top, 24)
        VStack(alignment: .leading, spacing: 4) {
            ErrandRow {
                Button("Back to the session") { onSession(errand) }
                    .buttonStyle(ErrandLinkStyle())
                    .accessibilityIdentifier("errand.session")
                Button("Delete the note", action: onDelete)
                    .buttonStyle(ErrandLinkStyle())
                    .disabled(model.press.busy)
                    .accessibilityIdentifier("errand.delete")
            }
            Text(model.savedLine)
                .font(LooreFont.sans(14.1, .light))
                .foregroundStyle(LooreColor.textMuted)
                .accessibilityHidden(model.savedLine.isEmpty)
                .accessibilityIdentifier("errand.saved")
        }
        .padding(.top, 32)
        .onChange(of: model.savedLine) { _, line in
            if line == ErrandModel.unsaved { UIAccessibility.post(notification: .announcement, argument: line) }
        }
    }

    @ViewBuilder private var leftOut: some View {
        if !errand.leftOut.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                ErrandHeading("What Loore left out").padding(.bottom, 8)
                ForEach(Array(errand.leftOut.enumerated()), id: \.offset) { index, item in
                    if index > 0 { HairlineDivider() }
                    ErrandBody(item, size: 15.2).padding(.vertical, 8)
                }
                ErrandBody("No other user sees this list. If the errand should know something from it, write it into the note.",
                           size: 14.1, color: LooreColor.textMuted)
                    .padding(.top, 10)
            }
            .padding(.top, 32)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("errand.leftOut")
        }
    }

    @ViewBuilder private var hers: some View {
        let struck = errand.hers.isEmpty
        let words = struck ? model.struck : errand.hers
        if !words.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                WhatStaysYours(words: words, struck: struck)
                Button(struck ? "Put it back" : "Strike it") { Task { await model.strike() } }
                    .buttonStyle(ErrandLinkStyle())
                    .accessibilityIdentifier("errand.strike")
            }
            .padding(.top, 24)
        }
    }
}

// MARK: - On its way

private struct ErrandAway: View {
    let model: ErrandModel
    let errand: Errand

    var body: some View {
        let now = ErrandText.now(errand)
        ErrandTitle("On its way")
        ErrandLead("It takes some minutes, up to half an hour. You can close this page. What comes back will stand in your session.")
        // Above the trail, which grows: here it stays where it is under the finger. Once there
        // is nothing left to stop, its room stays, so that the trail doesn't jump.
        let stops = ErrandText.canStop(errand)
        Button("Stop") { Task { _ = await model.stop() } }
            .buttonStyle(.errand)
            .disabled(model.press.busy || !stops)
            .opacity(stops ? 1 : 0)
            .accessibilityHidden(!stops)
            .accessibilityIdentifier("errand.stop")
            .padding(.top, 22)
        ErrandTrail(steps: ErrandText.trail(errand), now: now).padding(.top, 22)
            .onChange(of: now) { _, line in UIAccessibility.post(notification: .announcement, argument: line) }
        SentNote(errand: errand)
    }
}

/// What it said it was looking for, with the words or the pages.
private struct ErrandTrail: View {
    let steps: [Errand.Step]
    var now: String?
    @Environment(AppState.self) private var app

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(ErrandText.together(steps).enumerated()), id: \.offset) { _, group in
                VStack(alignment: .leading, spacing: 0) {
                    if !group.line.isEmpty { ErrandBody(group.line, color: LooreColor.textPrimary) }
                    ForEach(Array(group.steps.enumerated()), id: \.offset) { _, step in
                        if let url = step.url.flatMap(URL.init(string:)) {
                            Button { app.open(.external(url)) } label: {
                                ErrandBody(step.host, size: 14.1, color: LooreColor.textMuted)
                                    .multilineTextAlignment(.leading)
                                    .padding(.vertical, 5)
                                    .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityAddTraits(.isLink)
                            .accessibilityIdentifier("errand.page")
                        } else {
                            ErrandBody(step.url == nil ? "searched for “\(step.words)”" : step.host,
                                       size: 14.1, color: LooreColor.textMuted)
                                .padding(.vertical, 5)
                        }
                    }
                }
                .padding(.vertical, 7)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            if let now {
                HStack(alignment: .center, spacing: 8) {
                    ErrandBody(now)
                    PulsingDot(size: 6)
                }
                .padding(.vertical, 9)
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("errand.now")
            }
        }
    }
}

private struct SentNote: View {
    let errand: Errand
    var open = false

    var body: some View {
        if !errand.sent.isEmpty {
            ErrandFold(title: "The note that went out", open: open) {
                VStack(alignment: .leading, spacing: 20) {
                    Sheet { SheetText(text: errand.sent, label: "The note that went out", identifier: "errand.sent") }
                    if !errand.hers.isEmpty { WhatStaysYours(words: errand.hers) }
                }
                .padding(.top, 8)
            }
            .padding(.top, 32)
        }
    }
}

// MARK: - How it ended

private struct ErrandEnded: View {
    let model: ErrandModel
    let errand: Errand
    let onDelete: () -> Void
    let onSession: (Errand) -> Void

    private static let words = MarkdownStyle(fontSize: 16, weight: .light, lineHeight: 1.65, paragraphMargin: 0.9)

    var body: some View {
        let ending = ErrandText.ending(errand)
        ErrandTitle(ending.title)
        ErrandLead(ending.said).accessibilityIdentifier("errand.said")
        ForEach(Array((errand.result?.remarks ?? []).enumerated()), id: \.offset) { _, remark in
            ErrandBody(remark).padding(.bottom, 10).accessibilityIdentifier("errand.remark")
        }
        if !errand.meaning.isEmpty {
            ErrandMeaning { MarkdownView(markdown: errand.meaning, style: Self.words) }
                .padding(.top, 10)
                .padding(.bottom, 16)
        }
        if errand.state == .back, let result = errand.result {
            ErrandRow {
                Button("Read all of it in your session") { onSession(errand) }
                    .buttonStyle(ErrandLinkStyle())
                    .accessibilityIdentifier("errand.session")
                CopyDraftButton(draft: result.draft)
            }
        }
        Group {
            if errand.wasSent {
                ErrandJudgement(errand: errand) { model.judged($0) }
            } else {
                Button("Try again") { Task { await model.writeAgain() } }
                    .buttonStyle(.errand)
                    .disabled(model.press.busy)
                    .accessibilityIdentifier("errand.retry")
            }
        }
        .padding(.top, 14)
        if !errand.trail.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                ErrandHeading("What it looked for")
                ErrandTrail(steps: errand.trail)
            }
            .padding(.top, 44)
        }
        SentNote(errand: errand, open: errand.state != .back)
        ErrandRow {
            if errand.state != .back {
                Button("Back to the session") { onSession(errand) }
                    .buttonStyle(ErrandLinkStyle())
                    .accessibilityIdentifier("errand.session")
            }
            Button("Delete this errand", action: onDelete)
                .buttonStyle(ErrandLinkStyle())
                .disabled(model.press.busy)
                .accessibilityIdentifier("errand.delete")
        }
        .padding(.top, 32)
    }
}
