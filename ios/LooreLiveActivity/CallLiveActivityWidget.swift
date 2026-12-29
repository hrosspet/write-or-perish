import ActivityKit
import AppIntents
import SwiftUI
import WidgetKit

/// A live call on the lock screen and in the Dynamic Island: what Loore is
/// doing in a word, and "Mute", "End", and, while another app has the sound,
/// "Continue". Never the words that are said (docs/LIVE-CALL.md, "iPhone").
struct CallLiveActivityWidget: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: CallActivityAttributes.self) { context in
            CallLockScreenView(state: context.state, isStale: context.isStale)
                .activityBackgroundTint(Palette.background)
                .activitySystemActionForegroundColor(Palette.accent)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    LooreMark(size: 30).padding(.leading, 6).padding(.top, 6)
                }
                DynamicIslandExpandedRegion(.center) {
                    Text(context.isStale ? staleTitle : callTitle(context.state))
                        .font(.system(.headline, weight: .medium))
                        .foregroundStyle(Palette.text)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    if !context.isStale {
                        CallControls(state: context.state, size: 40).padding(.trailing, 4)
                    }
                }
            } compactLeading: {
                LooreMark(size: 20)
            } compactTrailing: {
                Image(systemName: callSymbol(context.state)).foregroundStyle(Palette.accent)
            } minimal: {
                LooreMark(size: 18)
            }
            .keylineTint(Palette.accent)
        }
    }
}

/// iOS closed the app, and nothing has told the lock screen for minutes.
private let staleTitle = "The call is over"

private func callTitle(_ state: CallActivityAttributes.ContentState) -> String {
    switch state.phase {
    case .connecting: return "Starting"
    case .listening: return state.muted ? "Muted" : "Listening"
    case .thinking: return "Thinking"
    case .speaking: return "Speaking"
    case .reconnecting: return "Reconnecting"
    case .noMicrophone, .held: return "No microphone"
    case .ending: return "Ending"
    }
}

private func callSymbol(_ state: CallActivityAttributes.ContentState) -> String {
    switch state.phase {
    case .noMicrophone, .held: return "mic.slash.fill"
    case .speaking: return "waveform"
    default: return state.muted ? "mic.slash.fill" : "phone.fill"
    }
}

private struct CallLockScreenView: View {
    let state: CallActivityAttributes.ContentState
    let isStale: Bool

    var body: some View {
        HStack(spacing: 14) {
            LooreMark(size: 34)
            VStack(alignment: .leading, spacing: 2) {
                Text("Call with Loore")
                    .font(.system(.headline, weight: .medium))
                    .foregroundStyle(Palette.text)
                Text(isStale ? staleTitle : callTitle(state))
                    .font(.system(.subheadline))
                    .foregroundStyle(Palette.textSecondary)
            }
            Spacer(minLength: 8)
            if !isStale { CallControls(state: state, size: 46) }
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 16)
    }
}

private struct CallControls: View {
    let state: CallActivityAttributes.ContentState
    let size: CGFloat

    var body: some View {
        HStack(spacing: 10) {
            if state.phase == .held {
                CallRoundButton(intent: ContinueCallIntent(), symbol: "mic.fill", label: "Continue",
                                filled: true, size: size)
            } else if state.phase != .ending {
                CallRoundButton(intent: MuteCallIntent(), symbol: state.muted ? "mic.slash.fill" : "mic.fill",
                                label: state.muted ? "Unmute" : "Mute", filled: false, size: size)
            }
            if state.phase != .ending {
                CallRoundButton(intent: EndCallIntent(), symbol: "phone.down.fill", label: "End",
                                filled: true, size: size)
            }
        }
    }
}

private struct CallRoundButton<Intent: AppIntent>: View {
    let intent: Intent
    let symbol: String
    let label: String
    let filled: Bool
    let size: CGFloat

    var body: some View {
        Button(intent: intent) {
            Image(systemName: symbol)
                .font(.system(size: size * 0.38, weight: .semibold))
                .foregroundStyle(filled ? Palette.background : Palette.accent)
                .frame(width: size, height: size)
                .background(Circle().fill(filled ? Palette.accent : Color.clear))
                .overlay(Circle().strokeBorder(Palette.accent, lineWidth: filled ? 0 : 1.5))
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label)
    }
}
