import SwiftUI

/// The sound of the reply that the Voice screen plays, above its controls. For an account
/// with the live conversation it is that conversation's own line, drawn by what is heard,
/// where the conversation had it (Peter, 30 December 2026: every reply, so that Loore's
/// voice looks the same everywhere); for the others the pulse and the bars. What stands
/// below moves in neither case.
struct ReplySound: View {
    let player: ChunkQueuePlayer
    let isLive: Bool
    /// A small page gives the sound less (`LiveScreen`).
    let isLow: Bool
    /// The Voice screen is there, and nothing lies over it.
    let isSeen: Bool
    /// The points of a piece of the speech (`AudioCenter.points(of:)`).
    let read: (URL) async -> SpeechPoints?

    var body: some View {
        if isLive {
            LiveReplySound(player: player, room: isLow ? 124 : EcgView.box.height, isSeen: isSeen, read: read)
        } else {
            EcgView(active: player.isPlaying, showScanline: false, dim: !player.isPlaying)
            WaveformBars(animated: player.isPlaying).padding(.bottom, 24)
        }
    }
}

private struct LiveReplySound: View {
    let player: ChunkQueuePlayer
    let room: CGFloat
    let isSeen: Bool
    let read: (URL) async -> SpeechPoints?

    @State private var line: ReplyLine?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase

    private var moment: ReplyLine.Moment {
        .init(urls: player.entries.map(\.url), current: player.currentIndex,
              mayRead: player.restingIndex == player.currentIndex && isSeen && scenePhase == .active,
              hasBegun: player.cumulativeTime > 0, isHeard: player.isHeard,
              isOver: !player.isPlaying && player.totalDuration > 0 && player.cumulativeTime >= player.totalDuration)
    }

    var body: some View {
        let isShown = line?.isShown ?? true
        ZStack {
            if isShown {
                // While nothing is heard it runs flat, and the dot stays Loore's.
                CallLine(wave: line?.wave, state: .speaking, room: room)
                    .frame(maxWidth: 440)
                    // It begins as the pulse, at the same place: no fading into it.
                    .transition(.asymmetric(insertion: .identity, removal: .opacity))
            } else {
                // It has a margin for the page without the line.
                EcgView(active: player.isPlaying, showScanline: false, dim: !player.isPlaying)
                    .padding(.bottom, -32)
                    .scaleEffect(room / EcgView.box.height)
                    .transition(.asymmetric(insertion: .opacity, removal: .identity))
            }
        }
        .frame(height: room)
        .overlay(alignment: .bottom) { if !isShown { WaveformBars(animated: player.isPlaying) } }
        .padding(.bottom, 8)
        .liveLine(at: room / 2)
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
