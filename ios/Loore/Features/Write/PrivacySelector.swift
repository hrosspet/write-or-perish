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
struct PrivacySelectorView: View {
    @Binding var privacy: PrivacyLevel
    @Binding var aiUsage: AIUsage
    var disabled = false
    /// Replying under a public node: privacy is fixed and shown as text.
    var lockPrivacy = false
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
        (.private, "🔒 Private · Only I can see this"),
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
        case .private: return "This note is private and only visible to you."
        case .circles: return "This note will be shared with your selected circles (feature coming soon)."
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
                if privacyNote == nil { FieldLabel(text: "Privacy Level") }
                if let privacyNote {
                    FieldDescription(text: privacyNote)
                } else if lockPrivacy {
                    FieldDescription(text: "Public — inherited from the thread.")
                } else {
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
