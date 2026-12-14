#if LOORE_RECORDING_SETUP_EXPERIMENT
import SwiftUI

/// EXPERIMENT build only (`LOORE_RECORDING_SETUP_EXPERIMENT`, see
/// `RecordingSetup.swift`): More → "Recording setup (test)". Peter reads one
/// sentence in each setup and picks by ear. Shows the choice, and what the
/// audio system uses: live while a recording runs, else from the last
/// recording start or the last "Check microphone".
struct RecordingSetupTestView: View {
    @Environment(AppState.self) private var app
    @Environment(\.dismiss) private var dismiss
    /// The default applies only while nothing is stored; it is never written
    /// until a row is tapped, so a choice made in an earlier build stays.
    @AppStorage(RecordingSetupSetting.defaultsKey) private var chosenRaw = RecordingSetupSetting.standard.rawValue

    var body: some View {
        let monitor = RecordingSetupMonitor.shared
        let chosen = RecordingSetupSetting.decode(chosenRaw)
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                PageHeader(title: "Recording setup (test)") {
                    PageHeaderIconButton(systemName: "xmark", label: "Close") { dismiss() }
                }
                Text("Test build only. A choice applies from the next recording start; a recording that runs keeps its setup.")
                    .font(LooreFont.body)
                    .foregroundStyle(LooreColor.textMuted)

                VStack(spacing: 0) {
                    ForEach(RecordingSetup.available) { setup in
                        choiceRow(setup, selected: setup == chosen)
                    }
                }
                .background(LooreColor.bgCard, in: RoundedRectangle(cornerRadius: LooreRadius.small))
                .overlay(RoundedRectangle(cornerRadius: LooreRadius.small).strokeBorder(LooreColor.border))

                if !RecordingSetup.highQualityBluetooth.isAvailable {
                    note("High-quality Bluetooth needs iOS 26; this phone has an older iOS.")
                }
                if monitor.isRecording && monitor.activeSetup != chosen {
                    note("The running recording uses “\(monitor.activeSetup.label)”. “\(chosen.label)” applies from the next start.")
                }

                HStack(spacing: 12) {
                    Button(monitor.checking ? "Checking…" : "Check microphone") {
                        Task { await MicrophoneCheck.run(session: app.audio.session) }
                    }
                    .buttonStyle(.looreOutline)
                    .disabled(monitor.checking || monitor.isRecording)
                    .accessibilityIdentifier("recordingSetup.check")
                    if monitor.isRecording {
                        Text("Recording now: live")
                            .font(LooreFont.meta)
                            .foregroundStyle(LooreColor.accent)
                    }
                }
                if let message = monitor.checkMessage { note(message) }

                facts(monitor)
            }
            .padding(.horizontal, LooreSpacing.gutter)
            .padding(.top, 24)
            .padding(.bottom, 40)
            .looreReadableWidth(560)
        }
        .loorePageBackground()
    }

    private func choiceRow(_ setup: RecordingSetup, selected: Bool) -> some View {
        Button {
            chosenRaw = setup.rawValue
        } label: {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                Image(systemName: selected ? "largecircle.fill.circle" : "circle")
                    .font(.system(size: 15, weight: .light))
                    .foregroundStyle(selected ? LooreColor.accent : LooreColor.textMuted)
                VStack(alignment: .leading, spacing: 3) {
                    Text(setup.label)
                        .font(LooreFont.sans(15, .light))
                        .foregroundStyle(LooreColor.textPrimary)
                    Text(setup.apiSummary)
                        .font(LooreFont.meta)
                        .foregroundStyle(LooreColor.textMuted)
                }
                Spacer(minLength: 0)
            }
            .padding(.vertical, 10)
            .padding(.horizontal, 14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
        .accessibilityIdentifier("recordingSetup.\(setup.rawValue)")
    }

    @ViewBuilder
    private func facts(_ monitor: RecordingSetupMonitor) -> some View {
        if monitor.session == nil && monitor.microphone == nil {
            note("No facts yet: start a recording, or press Check microphone.")
        } else {
            VStack(alignment: .leading, spacing: 6) {
                if let session = monitor.session {
                    heading(monitor.isRecording ? "Now (\(session.source))" : "Last: \(session.source)", at: session.at)
                    ForEach(Array(session.rows.enumerated()), id: \.offset) { _, row in
                        factRow(row.0, row.1)
                    }
                }
                if let line = monitor.headsetMicRePreferredLine {
                    Text(line)
                        .font(LooreFont.sans(14, .light))
                        .foregroundStyle(LooreColor.textPrimary)
                        .accessibilityIdentifier("recordingSetup.headsetRePreferred")
                }
                if let microphone = monitor.microphone {
                    heading("Microphone (\(microphone.source))", at: microphone.at)
                        .padding(.top, 8)
                    ForEach(Array(microphone.rows.enumerated()), id: \.offset) { _, row in
                        factRow(row.0, row.1)
                    }
                } else if monitor.isRecording {
                    note("Waiting for the microphone…")
                }
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(LooreColor.bgCard, in: RoundedRectangle(cornerRadius: LooreRadius.small))
            .overlay(RoundedRectangle(cornerRadius: LooreRadius.small).strokeBorder(LooreColor.border))
        }
    }

    private func heading(_ text: String, at date: Date) -> some View {
        HStack {
            Text(text.uppercased())
                .font(LooreFont.eyebrow)
                .tracking(0.9)
                .foregroundStyle(LooreColor.textMuted)
            Spacer()
            Text(date.formatted(date: .omitted, time: .standard))
                .font(LooreFont.meta)
                .foregroundStyle(LooreColor.textMuted)
        }
    }

    private func factRow(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(label)
                .font(LooreFont.meta)
                .foregroundStyle(LooreColor.textMuted)
            Text(value)
                .font(LooreFont.sans(14, .light))
                .foregroundStyle(LooreColor.textPrimary)
                .textSelection(.enabled)
        }
    }

    private func note(_ text: String) -> some View {
        Text(text)
            .font(LooreFont.meta)
            .foregroundStyle(LooreColor.textSecondary)
    }
}
#endif
