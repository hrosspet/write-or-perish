import SwiftUI

/// The sound of the reply that the Voice screen plays, above its controls. For an account
/// with the live conversation it is that conversation's own line, drawn by what is heard
/// (Peter, 30 December 2026: every reply, so that Loore's voice looks the same everywhere);
/// for the others the pulse and the bars. What stands below moves in neither case.
struct ReplySound: View {
    let player: ChunkQueuePlayer
    let isLive: Bool
    /// On the smallest phones Loore's closing words would push Record under the tabs: there
    /// is no pulse, and the line has less room.
    let isLow: Bool
    /// The points of a piece of the speech (`AudioCenter.points(of:)`).
    let read: (URL) async -> SpeechPoints?

    var body: some View {
        if isLive {
            LiveReplySound(player: player, isLow: isLow, read: read)
        } else {
            EcgView(active: player.isPlaying, showScanline: false, dim: !player.isPlaying)
            WaveformBars(animated: player.isPlaying).padding(.bottom, 24)
        }
    }
}

private struct LiveReplySound: View {
    let player: ChunkQueuePlayer
    let isLow: Bool
    let read: (URL) async -> SpeechPoints?

    @State private var line: ReplyLine?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase

    private var room: CGFloat { isLow ? 96 : EcgView.box.height }

    private var moment: ReplyLine.Moment {
        .init(urls: player.entries.map(\.url), current: player.currentIndex,
              mayRead: player.restingIndex == player.currentIndex && scenePhase == .active,
              hasBegun: player.cumulativeTime > 0, isHeard: player.isHeard,
              isOver: !player.isPlaying && player.totalDuration > 0 && player.cumulativeTime >= player.totalDuration)
    }

    var body: some View {
        let isShown = line?.isShown ?? true
        VStack(spacing: 0) {
            ZStack(alignment: .top) {
                if isShown {
                    // While nothing is heard it runs flat, and the dot stays Loore's.
                    CallLine(wave: line?.wave, state: .speaking, room: room, hasPulse: !isLow)
                        .frame(maxWidth: 440)
                        .frame(height: room)
                        // It begins as the pulse, at the same place: no fading into it.
                        .transition(.asymmetric(insertion: .identity, removal: .opacity))
                } else if isLow {
                    WaveformBars(animated: player.isPlaying).frame(height: room)
                } else {
                    EcgView(active: player.isPlaying, showScanline: false, dim: !player.isPlaying)
                        .transition(.asymmetric(insertion: .opacity, removal: .identity))
                }
            }
            .frame(height: isLow ? room : room + 32, alignment: .top)
            if !isLow { WaveformBars(animated: player.isPlaying).opacity(isShown ? 0 : 1) }
        }
        .padding(.bottom, 24)
        .animation(reduceMotion ? nil : .easeOut(duration: 0.6), value: isShown)
        .onChange(of: moment, initial: true) { _, moment in
            let line = line ?? ReplyLine(place: { [weak player] in player?.sounding }, read: read)
            self.line = line
            line.follow(moment)
        }
        // Record was pressed, or another page lies over this one: nothing is read for nobody.
        .onDisappear { line?.leave() }
        .onAppear { line?.follow(moment) }
    }
}
