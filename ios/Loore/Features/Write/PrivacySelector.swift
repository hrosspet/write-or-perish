import SwiftUI

/// Peter, 2026-12-14: "account ai usage None means no AI requests go out". While
/// the account's Default AI usage is None nothing is sent to a model, whatever an
/// entry is marked (web `utils/aiUsage.js` `accountAiOff`).
enum AccountAI {
    /// The server's refusal (backend `llm_nodes.ACCOUNT_REFUSED_MESSAGE`, scope
    /// "account"; web `ACCOUNT_AI_OFF_TEXT`).
    static let offMessage = "Your account's AI usage is set to None, so nothing is sent to an AI. "
        + "You can change this on your Account page."

    /// Whether the signed-in account's Default AI usage is None (no account: no).
    static func off(_ accountAIUsage: AIUsage?) -> Bool {
        guard let accountAIUsage else { return false }
        return !accountAIUsage.allowsAI
    }
}

/// "PRIVACY LEVEL" and "AI USAGE" selects (web `PrivacySelector`, craft mode).
///
/// With Circles on for the user the privacy part is "Who can read this":
/// Only me / Circles / Everyone (stored as private / circles / public), and
/// Circles opens the audience picker. With Circles off it is the select as
/// before, its Circles option not selectable.
struct PrivacySelectorView: View {
    @Binding var privacy: PrivacyLevel
    @Binding var aiUsage: AIUsage
    var disabled = false
    /// Replying under a public node: privacy is fixed and shown as text.
    var lockPrivacy = false
    /// Circles. `audience`: what the author picks for an entry of their own.
    /// `threadAudience`: the people of the shared thread a reply is written
    /// into (the picker is then a note naming them). `allowCircles` false
    /// leaves the choice out (imports: Only me / Everyone). `lockPublic`: an
    /// existing reply in someone's shared thread, where Everyone is not its
    /// writer's to choose. `hidePublic`: an AI reply in a shared thread, which
    /// is read by the one who generated it or by the thread's people (the
    /// choices are then Only me and Circles).
    var audience: CircleAudienceState?
    var threadAudience: [String]?
    var allowCircles = true
    var lockPublic = false
    var hidePublic = false
    /// A reply under the user's own node that only they read, in a thread
    /// someone else shared: Only me is the one choice, shown as text.
    var onlyMe = false
    /// An AI reply being edited: one sentence saying what Loore wrote it with
    /// (`written_with`). Shown once somebody else is to read the reply. A
    /// statement, nothing to confirm.
    var writtenWith: String?
    var onEditCircles: (() -> Void)?

    @Environment(AppState.self) private var app

    private var circlesOn: Bool { app.capabilities.circlesEnabled }

    static let whoCanReadLabel = "Who can read this"

    /// The three choices with Circles on (two for imports).
    static func choices(allowCircles: Bool, allowPublic: Bool = true) -> [(PrivacyLevel, String)] {
        var list: [(PrivacyLevel, String)] = [(.private, "Only me")]
        if allowCircles { list.append((.circles, "Circles")) }
        if allowPublic { list.append((.public, "Everyone")) }
        return list
    }

    static let onlyMeNote = "No other user. The node you are replying under is Only me, "
        + "in a thread someone else shared."

    /// What an AI reply was written with: only while others are to read it.
    static func writtenWithLine(_ sentence: String?, privacy: PrivacyLevel) -> String? {
        guard let sentence, !sentence.isEmpty, privacy != .private else { return nil }
        return sentence
    }

    /// Under "Who can read this" for a reply in a shared thread, before it is sent and afterwards.
    /// No names: everybody else has left the thread, or was taken out of it.
    static func threadNote(_ names: [String], sent: Bool = false) -> String {
        let who = CirclesWording.joinNames(names)
        if who.isEmpty { return "No other user can read this now." }
        return sent ? "\(who) can read this reply. No other user can."
            : "\(who) will see it, with your name. No other user can."
    }
    /// An entry Loore fetched through the X API (`train_refused`, #689): Train
    /// is not offered, and the note under the select says why.
    var trainRefused = false
    /// The account's Default AI usage is None: Chat and Train are not offered (an
    /// entry already marked so keeps and shows its mark; nothing is sent).
    var accountAIOff = false

    /// The server's words when it refuses Train (backend `TRAIN_REFUSED_MESSAGE`,
    /// web `utils/aiUsage.js`).
    static let trainRefusedMessage =
        "Posts fetched from X can't be used for training, under X's rules for developers."

    /// The toast after "apply to my replies" left replies off Train (web
    /// `keptFromTrainRepliesNote`, #689), and those written from an errand's pages
    /// (A.240). `reason`: the server's sentence on it.
    static func keptFromTrainRepliesNote(_ count: Int, reason: String? = nil) -> String? {
        guard count > 0 else { return nil }
        let why = reason.flatMap { $0.isEmpty ? nil : $0 } ?? trainRefusedMessage
        return "\(count) \(count == 1 ? "reply stays" : "replies stay") at Chat. \(why)"
    }

    /// The AI usage options offered: all three, or None and Chat for an X API entry.
    static func offeredAIOptions(trainRefused: Bool, accountAIOff: Bool = false,
                                 current: AIUsage? = nil) -> [(AIUsage, String)] {
        aiOptions.filter { option in
            if trainRefused && option.0 == .train { return false }
            if accountAIOff && option.0 != .off && option.0 != current { return false }
            return true
        }
    }
    /// Imports are always private (#677): no choice, this line in its place.
    var privacyNote: String?

    /// Shown, not selectable, as on the web (PR 885) and Account: a new entry
    /// cannot be sent as Circles (`/textmode/start` refuses it), and a form
    /// without this control would be stuck on it. An entry
    /// already at Circles still shows it as its level.
    static let unselectablePrivacy: Set<PrivacyLevel> = [.circles]

    static let privacyOptions: [(PrivacyLevel, String)] = [
        (.private, "🔒 Private · No other user can see this"),
        (.circles, "👥 Circles · Shared with specific groups (coming soon)"),
        (.public, "🌐 Public · Anyone can see this"),
    ]
    static let aiOptions: [(AIUsage, String)] = [
        (.off, "🚫 None · No AI access"),
        (.chat, "💬 Chat · AI can use for responses"),
        (.train, "🧠 Train · AI can use for training"),
    ]

    static func privacyDescription(_ p: PrivacyLevel) -> String {
        switch p {
        case .private: return "This note is private. No other user can see it."
        case .circles: return "Circles is coming soon. Until then no other user can see this note."
        case .public: return "This note will be visible to all users."
        case .unknown: return ""
        }
    }

    static func aiDescription(_ a: AIUsage) -> String {
        switch a {
        case .off: return "AI will not access this note."
        case .chat: return "AI can read this note to generate responses, but won't use it for training."
        case .train: return "AI can use this note for training data to improve the model."
        case .unknown: return ""
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 6) {
                if let privacyNote {
                    // Imports are always private (#677): this line, no choice.
                    FieldDescription(text: privacyNote)
                } else if onlyMe {
                    FieldLabel(text: Self.whoCanReadLabel)
                    FieldDescription(text: Self.onlyMeNote)
                } else if lockPrivacy, let threadAudience {
                    // A reply in a shared thread is read by the thread's people.
                    FieldLabel(text: Self.whoCanReadLabel)
                    FieldDescription(text: Self.threadNote(threadAudience))
                } else if lockPrivacy {
                    FieldLabel(text: circlesOn ? Self.whoCanReadLabel : "Privacy Level")
                    FieldDescription(text: circlesOn ? "Everyone — inherited from the thread."
                                     : "Public — inherited from the thread.")
                } else if circlesOn {
                    whoCanRead
                } else {
                    FieldLabel(text: "Privacy Level")
                    // Circles is not selectable until it is on for the account;
                    // an entry already saved with it keeps showing it.
                    SelectField(options: Self.privacyOptions, selection: $privacy, disabled: disabled,
                                unselectable: Self.unselectablePrivacy)
                    FieldDescription(text: Self.privacyDescription(privacy))
                }
            }
            VStack(alignment: .leading, spacing: 6) {
                FieldLabel(text: "AI Usage")
                SelectField(options: Self.offeredAIOptions(trainRefused: trainRefused, accountAIOff: accountAIOff,
                                                           current: aiUsage),
                            selection: $aiUsage, disabled: disabled)
                FieldDescription(text: Self.aiDescription(aiUsage))
                if trainRefused {
                    FieldDescription(text: Self.trainRefusedMessage)
                }
                if accountAIOff {
                    FieldDescription(text: AccountAI.offMessage)
                }
            }
        }
        .padding(.vertical, 12)
    }
}

extension PrivacySelectorView {
    /// "Who can read this": the choices as buttons, then what the choice means.
    @ViewBuilder fileprivate var whoCanRead: some View {
        FieldLabel(text: Self.whoCanReadLabel)
        HStack(spacing: 8) {
            ForEach(Self.choices(allowCircles: allowCircles, allowPublic: !hidePublic), id: \.0) { choice in
                let selected = privacy == choice.0
                let off = choice.0 == .public && lockPublic
                Button {
                    privacy = choice.0
                } label: {
                    Text(choice.1)
                        .font(LooreFont.sans(15, selected ? .regular : .light))
                        .foregroundStyle(selected ? LooreColor.textPrimary : LooreColor.textSecondary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.8)
                        .frame(maxWidth: .infinity, minHeight: 48)
                        .background(selected ? LooreColor.bgCard : LooreColor.bgSurface,
                                    in: RoundedRectangle(cornerRadius: LooreRadius.control))
                        .overlay(RoundedRectangle(cornerRadius: LooreRadius.control)
                            .strokeBorder(selected ? LooreColor.accent : LooreColor.border))
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(disabled || off)
                .opacity(off ? 0.4 : 1)
                .accessibilityAddTraits(selected ? .isSelected : [])
                .accessibilityIdentifier("privacy.choice.\(choice.0.rawString)")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Self.whoCanReadLabel)
        switch privacy {
        case .circles where allowCircles:
            if let threadAudience {
                FieldDescription(text: Self.threadNote(threadAudience, sent: true))
            } else if let audience {
                CircleAudiencePicker(state: audience, disabled: disabled, onEditCircles: onEditCircles)
            }
        case .private:
            FieldDescription(text: "No other user can read this.")
        case .public:
            FieldDescription(text: "Anyone can read this, also people who are not signed in.")
        default:
            EmptyView()
        }
        if let line = Self.writtenWithLine(writtenWith, privacy: privacy) {
            Text(line)
                .font(LooreFont.sans(15, .light))
                .foregroundStyle(LooreColor.textPrimary)
                .lineSpacing(4)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 4)
                .accessibilityIdentifier("privacy.writtenWith")
        }
    }
}

/// 0.7rem uppercase label with 0.14em tracking.
struct FieldLabel: View {
    let text: String

    var body: some View {
        Text(text.uppercased())
            .font(LooreFont.sans(11.2, .regular))
            .tracking(1.6)
            .foregroundStyle(LooreColor.textMuted)
    }
}

struct FieldDescription: View {
    let text: String

    var body: some View {
        Text(text)
            .font(LooreFont.sans(12.8, .light))
            .foregroundStyle(LooreColor.textMuted)
            .fixedSize(horizontal: false, vertical: true)
    }
}

/// A web-style select: a full-width field that opens a menu.
struct SelectField<Value: Hashable>: View {
    let options: [(Value, String)]
    @Binding var selection: Value
    var disabled = false
    /// Shown while the selection is none of the options (web: a disabled first
    /// option such as "Not answered yet", which the menu does not offer).
    var placeholder = ""
    /// Options listed but greyed out (web: `<option disabled>`).
    var unselectable: Set<Value> = []

    var body: some View {
        Menu {
            ForEach(options, id: \.0) { option in
                Button {
                    selection = option.0
                } label: {
                    if option.0 == selection {
                        Label(option.1, systemImage: "checkmark")
                    } else {
                        Text(option.1)
                    }
                }
                .disabled(unselectable.contains(option.0))
            }
        } label: {
            HStack {
                Text(options.first(where: { $0.0 == selection })?.1 ?? placeholder)
                    .lineLimit(1)
                    .truncationMode(.tail)
                Spacer(minLength: 8)
                Image(systemName: "chevron.up.chevron.down")
                    .font(.system(size: 11, weight: .regular))
                    .foregroundStyle(LooreColor.textMuted)
                    .accessibilityHidden(true)
            }
            .font(LooreFont.sans(14.4, .light))
            .foregroundStyle(LooreColor.textSecondary)
            .padding(.vertical, 10)
            .padding(.horizontal, 14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(disabled ? LooreColor.bgSurface : LooreColor.bgInput, in: RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(LooreColor.border))
            .contentShape(Rectangle())
        }
        .disabled(disabled)
    }
}

/// "AGENTIC REPLY" / "AUTO-GENERATE" pill toggles of the Write New Entry form.
struct LabeledPillToggle: View {
    let label: String
    @Binding var isOn: Bool
    let onText: String
    let offText: String
    var disabled = false
    /// The toggle can't be turned on here (Auto-generate in a public or circles
    /// entry): dimmed and inert, with this as its hint.
    var lockedHint: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Button {
                isOn.toggle()
            } label: {
                HStack(spacing: 12) {
                    FieldLabel(text: label)
                    LoorePillSwitch(isOn: isOn)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(disabled || lockedHint != nil)
            .opacity(lockedHint != nil ? 0.5 : 1)
            .accessibilityLabel(label)
            .accessibilityValue(isOn ? "On" : "Off")
            .accessibilityHint(lockedHint ?? "")
            FieldDescription(text: isOn ? onText : offText)
        }
        .padding(.vertical, 12)
    }
}
