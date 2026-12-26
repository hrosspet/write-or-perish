import SwiftUI

/// Home (web `HomePage`, route `/`): greeting, "What's on your mind?", and the
/// cards. A user who gleans (#436) gets two cards by purpose, Reflect and
/// Glean, each opening the Voice or Text its switch remembers, and Share (flag)
/// in its own row below; a user without Glean keeps the mode cards: Voice,
/// Text, Share (flag). The admin-only Read card is gone, as on the web (#474).
/// With more than one Glean source (NEWS_GLEAN_V1) the Glean card has a row of
/// small words under its switch that chooses what Glean reads (`HomeSourceRow`).
///
/// A person who signed up uninvited and has written nothing yet (Peter,
/// 2026-12-22; web `useFirstQuestion`): the heading is the first sentence of the
/// question Loore prepares for them, and Voice and Text, or the Reflect card,
/// open the thread that holds it (`AppState.openFirstQuestion`).
struct HomeView: View {
    @Environment(AppState.self) private var app
    @State private var greeting = LooreDateFormat.greeting()
    /// The first question's thread is being opened: a second tap waits.
    @State private var openingQuestion = false
    @State private var questionError: String?

    var body: some View {
        let gleans = app.capabilities.gleanEnabled
        ScrollView {
            VStack(spacing: 0) {
                Spacer(minLength: 24)
                // An account Loore prepared ahead of its owner, whose owner got
                // no letter: Loore started it from their tweets, once (Peter,
                // 2026-12-15). Never together with the empty-account dialog
                // (below): this one needs entries, that one none.
                PreparedAccountNotice()
                // The other person wrote in a thread of two (Circles).
                HomeThreadLine()
                if let line = Self.afterWait(app.user) {
                    Text(line)
                        .font(LooreFont.meta)
                        .foregroundStyle(LooreColor.textMuted)
                        .multilineTextAlignment(.center)
                        .lineSpacing(4)
                        .frame(maxWidth: 520)
                        .padding(.bottom, 32)
                        .accessibilityIdentifier("home.afterWait")
                }
                Text(greeting)
                    .font(LooreFont.serif(20, .light, relativeTo: .title3))
                    .foregroundStyle(LooreColor.textMuted)
                    .padding(.bottom, 8)
                    .looreFadeIn(delay: 0, offset: 12)
                Text(app.user?.homeQuestion ?? CurrentUser.everydayQuestion)
                    .font(LooreFont.hero)
                    .foregroundStyle(LooreColor.textPrimary)
                    .multilineTextAlignment(.center)
                    .padding(.bottom, gleans ? 28 : 40)
                    .looreFadeIn(delay: 0.2, offset: 12)
                    .accessibilityAddTraits(.isHeader)
                    .accessibilityIdentifier("home.question")

                if gleans {
                    purposeCards
                } else {
                    ViewThatFits(in: .horizontal) {
                        HStack(alignment: .top, spacing: 16) { cards }
                            .frame(minWidth: 640)
                        VStack(spacing: 16) { cards }
                    }
                    .frame(maxWidth: 900)
                }
                if let questionError {
                    Text(questionError)
                        .font(LooreFont.meta)
                        .foregroundStyle(LooreColor.error)
                        .multilineTextAlignment(.center)
                        .padding(.top, 24)
                        .accessibilityIdentifier("home.questionError")
                }
            }
            .padding(.horizontal, LooreSpacing.gutter)
            .padding(.vertical, 40)
            .frame(maxWidth: .infinity)
        }
        .loorePageBackground(glow: true)
        .toolbar(.hidden, for: .navigationBar)
        .onAppear { greeting = LooreDateFormat.greeting() }
        // A new account with no entries at all, once (A.202): a dialog over
        // Home, after any other modal of the app.
        .modifier(EmptyAccountNotice())
    }

    /// What the wait for the person's tweets left to say (A.202), until they
    /// have written something.
    static func afterWait(_ user: CurrentUser?) -> String? {
        user?.firstQuestionWaits == true ? PrefillText.afterWait(user) : nil
    }

    /// Voice, Text or the Reflect card: the thread that asks an uninvited person
    /// their first question while it waits, else `route`. A failure is said here.
    private func reflect(byVoice: Bool, else route: AppRoute) {
        guard app.user?.firstQuestionWaits == true else {
            app.open(route)
            return
        }
        guard !openingQuestion else { return }
        openingQuestion = true
        questionError = nil
        Task {
            defer { openingQuestion = false }
            do {
                try await app.openFirstQuestion(byVoice: byVoice)
            } catch {
                questionError = FirstQuestionText.refusal(error)
            }
        }
    }

    /// Without Glean: today's mode cards.
    @ViewBuilder private var cards: some View {
        WorkflowCard(title: "Voice", description: "Speak what's present.", delay: 0.4) {
            LooreLogo(size: 42)
        } action: {
            reflect(byVoice: true, else: .voice(parentId: nil, resumeLLMId: nil))
        }
        .accessibilityIdentifier("home.voice")
        WorkflowCard(title: "Text", description: "Type what's on your mind.", delay: 0.52) {
            HomeIcons.text
        } action: {
            reflect(byVoice: false, else: .textMode())
        }
        .accessibilityIdentifier("home.text")
        if app.capabilities.shareEnabled { shareCard(delay: 0.64) }
    }

    /// The Share card, the same with and without Glean (Peter: "Share stays as today").
    private func shareCard(delay: Double) -> some View {
        WorkflowCard(title: "Share", description: "Give something outward.", delay: delay) {
            HomeIcons.share
        } action: {
            app.open(.share)
        }
        .accessibilityIdentifier("home.share")
    }

    /// With Glean (#436): Reflect and Glean, side by side where they fit and
    /// stacked on a phone; Share in its own row below.
    private var purposeCards: some View {
        VStack(spacing: 24) {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .top, spacing: 16) { purposeCardViews }
                    .frame(minWidth: 520)
                VStack(spacing: 16) { purposeCardViews }
            }
            .frame(maxWidth: 560)
            if app.capabilities.shareEnabled {
                shareCard(delay: 0.54).frame(maxWidth: 560)
            }
        }
    }

    @ViewBuilder private var purposeCardViews: some View {
        let caps = app.capabilities
        ForEach(Array(HomePurpose.allCases.enumerated()), id: \.element) { index, purpose in
            // The Glean card names what it gleans when the user has more than one
            // source (NEWS_GLEAN_V1); choosing one only remembers it.
            let sources = purpose == .glean ? Self.cardSources(caps) : []
            PurposeCard(purpose: purpose, delay: 0.3 + Double(index) * 0.12,
                        sources: sources, source: caps.gleanSource,
                        onSourceChange: { key in app.setGleanSource(key) }) { mode in
                if purpose == .reflect {
                    reflect(byVoice: mode == .voice, else: purpose.route(mode))
                } else {
                    app.open(purpose.route(mode))
                }
            }
        }
    }

    /// The Glean card's row of sources: shown only with two or more, so the card
    /// is as it was for everyone else.
    static func cardSources(_ caps: UserCapabilities) -> [GleanSourceRow] {
        caps.choosesGleanSource ? caps.gleanSources : []
    }
}

/// The home screen's cards by purpose (#436, web `purposeCards`).
enum HomePurpose: String, CaseIterable, Hashable {
    case reflect, glean

    /// What the card opens. Stored per card on the device as the raw value.
    enum Mode: String, CaseIterable {
        case voice, text

        var title: String { self == .voice ? "Voice" : "Text" }
        var symbol: String { self == .voice ? "mic" : "text.alignleft" }
        /// Spoken after the card's title: "Reflect by voice", "Glean in text".
        var phrase: String { self == .voice ? "by voice" : "in text" }
    }

    var title: String { self == .reflect ? "Reflect" : "Glean" }

    var line: String {
        self == .reflect ? "Talk it through with Loore." : "Reflect, and Loore gleans for you."
    }

    /// Glean opens the same screens as a Glean session: the thread it starts is
    /// marked, so every turn of it offers Glean (#435).
    func route(_ mode: Mode) -> AppRoute {
        let glean = self == .glean
        switch mode {
        case .voice: return .voice(parentId: nil, resumeLLMId: nil, glean: glean)
        case .text: return .textMode(glean: glean)
        }
    }

    /// Where the card keeps its Voice / Text choice on the device. Reflect and
    /// Glean remember separately (Peter, 2026-10-13: "It should remember its own choices").
    var modeKey: String { self == .reflect ? DefaultsKey.homeReflectMode : DefaultsKey.homeGleanMode }

    /// The card's remembered mode: Voice until the user picks Text.
    func modeStorage(store: UserDefaults? = nil) -> AppStorage<Mode> {
        AppStorage(wrappedValue: .voice, modeKey, store: store)
    }

    /// What VoiceOver says the card opens.
    func openLabel(_ mode: Mode) -> String { "\(title) \(mode.phrase)" }
}

/// One purpose card (web `PurposeCard`): serif title, a short rule, the line,
/// and a Voice / Text switch. The switch only picks the mode, which the card
/// remembers on the device; the card itself opens it (Peter, 2026-10-13).
///
/// The card's tap area is a button behind the content, and the switch sits on
/// top of it as a sibling (no button inside a button), so a tap on the switch
/// never presses or opens the card. The press effect covers the whole card,
/// the switch included, with `CardPressStyle`'s look.
struct PurposeCard: View {
    let purpose: HomePurpose
    var delay: Double = 0
    /// Glean's sources (NEWS_GLEAN_V1), two or more: a row of small words under
    /// the switch; empty: no row.
    var sources: [GleanSourceRow] = []
    var source: String?
    var onSourceChange: (String) -> Void = { _ in }
    let open: (HomePurpose.Mode) -> Void
    @AppStorage private var mode: HomePurpose.Mode
    @State private var pressed = false

    /// The card's bottom padding; with the row of sources most of it goes to the
    /// row, so the card is only a little taller (web `.home-source-row`).
    static let bottomPadding: CGFloat = 30.4
    static let bottomPaddingWithSources: CGFloat = 8

    init(purpose: HomePurpose, delay: Double = 0, store: UserDefaults? = nil,
         sources: [GleanSourceRow] = [], source: String? = nil,
         onSourceChange: @escaping (String) -> Void = { _ in },
         open: @escaping (HomePurpose.Mode) -> Void) {
        self.purpose = purpose
        self.delay = delay
        self.sources = sources
        self.source = source
        self.onSourceChange = onSourceChange
        self.open = open
        _mode = purpose.modeStorage(store: store)
    }

    var body: some View {
        VStack(spacing: 10) {
            // A tap on the words reaches the card's button behind them, and
            // that button speaks for them.
            Group {
                Text(purpose.title)
                    .font(LooreFont.serif(24.8, .regular, relativeTo: .title2))
                    .foregroundStyle(LooreColor.textPrimary)
                Rectangle()
                    .fill(LooreColor.accentGlow)
                    .frame(width: 32, height: 1)
                Text(purpose.line)
                    .font(LooreFont.sans(14.1, .light))
                    .foregroundStyle(LooreColor.textSecondary)
                    .lineSpacing(3)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .allowsHitTesting(false)
            .accessibilityHidden(true)
            HomeModeSwitch(purpose: purpose, selection: $mode)
                .padding(.top, 8)
            if sources.count > 1 {
                HomeSourceRow(sources: sources, selection: source, onChange: onSourceChange)
                    .padding(.top, -4)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(EdgeInsets(top: 35.2, leading: 25.6,
                            bottom: sources.count > 1 ? Self.bottomPaddingWithSources : Self.bottomPadding,
                            trailing: 25.6))
        .background {
            Button { open(mode) } label: {
                RoundedRectangle(cornerRadius: LooreRadius.large)
                    .fill(LooreColor.bgCard)
                    .overlay(RoundedRectangle(cornerRadius: LooreRadius.large).strokeBorder(LooreColor.border))
                    .contentShape(RoundedRectangle(cornerRadius: LooreRadius.large))
            }
            .buttonStyle(PressReportingStyle(isPressed: $pressed))
            .accessibilityLabel(purpose.openLabel(mode))
            .accessibilityHint(purpose.line)
            .accessibilityIdentifier("home.\(purpose.rawValue)")
            .accessibilitySortPriority(1)
        }
        .cardPressEffect(pressed)
        .looreFadeIn(delay: delay, offset: 20)
        .accessibilityElement(children: .contain)
    }
}

/// The purpose card's Voice / Text switch: one capsule split in two halves, the
/// chosen one outlined in the accent over a faint accent fill (the web's Voice /
/// Text button on hover), the other muted. A tap selects; it never opens
/// anything. VoiceOver reads it as a two-option segmented picker.
struct HomeModeSwitch: View {
    let purpose: HomePurpose
    @Binding var selection: HomePurpose.Mode
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var size = CGSize.zero

    /// From the outer edge to the chosen half: the web's 1 px border + 3 px padding.
    private static let inset: CGFloat = 4

    var body: some View {
        HStack(spacing: 0) {
            ForEach(HomePurpose.Mode.allCases, id: \.self) { mode in
                Button { selection = mode } label: {
                    HStack(spacing: 7) {
                        Image(systemName: mode.symbol)
                            .font(.system(size: 13, weight: .light))
                        Text(mode.title)
                    }
                    .font(LooreFont.sans(14.1, .light))
                    .padding(.horizontal, 16)
                    .frame(maxWidth: .infinity, minHeight: 36)
                    // Each half reaches the outer border, so a tap anywhere on
                    // the switch picks a mode and none falls through to the card.
                    .padding(.vertical, Self.inset)
                    .padding(mode == .voice ? .leading : .trailing, Self.inset)
                    .contentShape(Rectangle())
                }
                .buttonStyle(HomeModeSegmentStyle(selected: mode == selection))
            }
        }
        // Two equal halves, as wide as the wider label.
        .fixedSize(horizontal: true, vertical: false)
        .background {
            GeometryReader { geo in
                let half = (geo.size.width - 2 * Self.inset) / 2
                Capsule()
                    .fill(LooreColor.accentSubtle)
                    .overlay(Capsule().strokeBorder(LooreColor.accent))
                    .frame(width: half, height: max(0, geo.size.height - 2 * Self.inset))
                    .offset(x: Self.inset + (selection == .text ? half : 0), y: Self.inset)
                    .animation(reduceMotion ? nil : .easeOut(duration: 0.2), value: selection)
            }
        }
        .background(LooreColor.bgInput, in: Capsule())
        .overlay(Capsule().strokeBorder(LooreColor.borderHover))
        .onGeometryChange(for: CGSize.self) { $0.size } action: { size = $0 }
        .accessibilityRepresentation {
            Picker("\(purpose.title) mode", selection: $selection) {
                ForEach(HomePurpose.Mode.allCases, id: \.self) { mode in
                    Text(mode.title).tag(mode)
                }
            }
            .pickerStyle(.segmented)
            // At the switch's own size, so each spoken half sits on its drawn half.
            .frame(width: size.width, height: size.height)
        }
        .accessibilityIdentifier("home.\(purpose.rawValue).mode")
    }
}

/// What the Glean card gleans (NEWS_GLEAN_V1; web `SourceSwitch`): the enabled
/// sources as one row of small words under the Voice | Text switch, the chosen one
/// in the accent. It is the lesser control, smaller and quieter than the switch,
/// and takes most of the card's bottom padding, so the card is only a little
/// taller. A tap only chooses the source (remembered for the user); the card
/// still opens Voice or Text, and the thread it starts gleans the chosen source.
/// One row; stacked when the words do not fit (large text).
struct HomeSourceRow: View {
    let sources: [GleanSourceRow]
    let selection: String?
    let onChange: (String) -> Void

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 2) { options }
            VStack(spacing: 0) { options }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("What Glean reads")
        .accessibilityIdentifier("home.glean.sources")
    }

    @ViewBuilder private var options: some View {
        ForEach(sources, id: \.key) { source in
            let chosen = source.key == selection
            Button { if !chosen { onChange(source.key) } } label: {
                Text(source.name)
                    .font(LooreFont.sans(11.8, .light))
                    .lineLimit(1)
                    .fixedSize()
                    .padding(.horizontal, 8)
                    .padding(.vertical, 7)
                    .contentShape(Rectangle())
            }
            .buttonStyle(HomeSourceOptionStyle(selected: chosen))
            .accessibilityHint(GleanSources.about[source.key] ?? "")
            .accessibilityAddTraits(chosen ? .isSelected : [])
            .accessibilityIdentifier("home.glean.source.\(source.key)")
        }
    }
}

/// A word of `HomeSourceRow`: the accent when chosen, muted otherwise, primary
/// while a finger is on it (the web's hover).
private struct HomeSourceOptionStyle: ButtonStyle {
    let selected: Bool

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .foregroundStyle(selected ? LooreColor.accent
                             : configuration.isPressed ? LooreColor.textPrimary : LooreColor.textMuted)
            .animation(.easeOut(duration: 0.15), value: selected)
    }
}

/// A half of `HomeModeSwitch`: accent text when chosen, muted otherwise, and
/// primary text while a finger is on the other half (the web's hover).
private struct HomeModeSegmentStyle: ButtonStyle {
    let selected: Bool

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .foregroundStyle(selected ? LooreColor.accent
                             : configuration.isPressed ? LooreColor.textPrimary : LooreColor.textMuted)
            .animation(.easeOut(duration: 0.15), value: selected)
    }
}

/// A Home mode card (web `WorkflowCard`): card surface, 48pt icon slot at 70%,
/// serif title, muted one-line description; staggered entrance.
struct WorkflowCard<Icon: View>: View {
    let title: String
    let description: String
    var delay: Double = 0
    @ViewBuilder var icon: () -> Icon
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 0) {
                icon()
                    .frame(width: 48, height: 48)
                    .opacity(0.7)
                    .padding(.bottom, 24)
                Text(title)
                    .font(LooreFont.cardTitle)
                    .foregroundStyle(LooreColor.textPrimary)
                    .padding(.bottom, 11)
                Text(description)
                    .font(LooreFont.sans(14.1, .light))
                    .foregroundStyle(LooreColor.textMuted)
                    .lineSpacing(4)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(EdgeInsets(top: 35, leading: 29, bottom: 32, trailing: 29))
            .background(LooreColor.bgCard, in: RoundedRectangle(cornerRadius: LooreRadius.large))
            .overlay(RoundedRectangle(cornerRadius: LooreRadius.large).strokeBorder(LooreColor.border))
            .contentShape(RoundedRectangle(cornerRadius: LooreRadius.large))
        }
        .buttonStyle(CardPressStyle())
        .looreFadeIn(delay: delay, offset: 20)
        .accessibilityElement(children: .combine)
        .accessibilityHint(description)
    }
}

/// A gentle press state for tappable cards (the web's hover lift, for touch).
struct CardPressStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.cardPressEffect(configuration.isPressed)
    }
}

extension View {
    /// `CardPressStyle`'s look, for a card whose press covers more than its button.
    func cardPressEffect(_ pressed: Bool) -> some View {
        scaleEffect(pressed ? 0.985 : 1)
            .brightness(pressed ? 0.02 : 0)
            .animation(.easeOut(duration: 0.15), value: pressed)
    }
}

/// Hands a button's pressed state to its card (`PurposeCard`), which draws the
/// press with `cardPressEffect`.
struct PressReportingStyle: ButtonStyle {
    @Binding var isPressed: Bool

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .onChange(of: configuration.isPressed) { _, pressed in isPressed = pressed }
    }
}

/// The Home cards' line icons, from `HomePage.js`.
enum HomeIcons {
    private static let box = CGSize(width: 42, height: 42)

    static var text: some View {
        ZStack {
            SVGShape("M8 12 C8 9.8 9.8 8 12 8 L30 8 C32.2 8 34 9.8 34 12 L34 24 C34 26.2 32.2 28 30 28 L16 28 L10 33 L10 28 L12 28 C9.8 28 8 26.2 8 24 Z", viewBox: box)
                .stroke(LooreColor.accent, lineWidth: 1.4)
            SVGShape("M14 15 L28 15 M14 20 L23 20", viewBox: box)
                .stroke(LooreColor.accent, style: StrokeStyle(lineWidth: 1.4, lineCap: .round))
        }
        .frame(width: 42, height: 42)
        .accessibilityHidden(true)
    }

    static var share: some View {
        ZStack {
            SVGShape("M16 9 L26 9 L29.5 13.5 L21 21.5 L12.5 13.5 Z", viewBox: box)
                .stroke(LooreColor.accent, style: StrokeStyle(lineWidth: 1.3, lineJoin: .round))
            SVGShape("M12.5 13.5 L29.5 13.5 M18.5 9 L18 13.5 L21 21.5 M23.5 9 L24 13.5 L21 21.5", viewBox: box)
                .stroke(LooreColor.accent.opacity(0.75), style: StrokeStyle(lineWidth: 1, lineJoin: .round))
            SVGShape("M21 3.5 V6 M11 5 L13 7 M31 5 L29 7", viewBox: box)
                .stroke(LooreColor.accent.opacity(0.7), style: StrokeStyle(lineWidth: 1.1, lineCap: .round))
            SVGShape("M2.5 39 C5.5 37.5 8.5 36.2 10.5 34.4 C11.3 33.8 11.6 33 12.9 32.5 C15.5 31.4 19 31.2 24 30.9 C29 31.2 33.5 30 37.2 28.4 C38.3 27.9 38.3 26.7 37.2 26.5 C33 25.9 28 26.6 24.5 27.9 C24.2 27 24.9 26.1 24 25.7 C22.8 25.2 19.5 25.3 16.8 26.2 C14 27.1 11.8 28.5 10.3 30 C7.2 31.2 4.5 32.6 2.5 34", viewBox: box)
                .stroke(LooreColor.accent, style: StrokeStyle(lineWidth: 1.4, lineCap: .round, lineJoin: .round))
            SVGShape("M24.5 27.9 C21.5 27.9 18.5 27.9 16.2 28.3", viewBox: box)
                .stroke(LooreColor.accent, style: StrokeStyle(lineWidth: 1.4, lineCap: .round))
        }
        .frame(width: 42, height: 42)
        .accessibilityHidden(true)
    }
}
