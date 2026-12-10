import CoreText
import SwiftUI
import UIKit

// The share sheet's look: the app's colours and faces (Loore/DesignSystem),
// the few the sheet needs, copied here because the extension does not link
// the app's code.

enum ShareColor {
    static func dynamic(dark: UInt32, light: UInt32) -> Color {
        Color(UIColor { traits in
            let hex = traits.userInterfaceStyle == .light ? light : dark
            return UIColor(red: CGFloat((hex >> 16) & 0xFF) / 255,
                           green: CGFloat((hex >> 8) & 0xFF) / 255,
                           blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
        })
    }

    static let bgDeep = dynamic(dark: 0x0E0D0B, light: 0xF5EFE4)
    static let bgCard = dynamic(dark: 0x211F1B, light: 0xE0D8C7)
    static let textPrimary = dynamic(dark: 0xEDE8DD, light: 0x1F1C17)
    static let textSecondary = dynamic(dark: 0xA89F91, light: 0x5D564A)
    static let textMuted = dynamic(dark: 0x736B5F, light: 0x857C6C)
    static let accent = dynamic(dark: 0xC4956A, light: 0xA87547)
    static let border = dynamic(dark: 0x302C27, light: 0xCDC4B1)
}

enum ShareFonts {
    static let files = ["CormorantGaramond-VF", "Outfit-Light", "Outfit-Regular"]
    private static var registered = false

    /// The bundled faces, registered for this process (Info.plist's
    /// UIAppFonts does the same for the app).
    static func register() {
        guard !registered else { return }
        registered = true
        for name in files {
            guard let url = Bundle.main.url(forResource: name, withExtension: "ttf") else { continue }
            CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
        }
    }

    static func serif(_ size: CGFloat, relativeTo style: Font.TextStyle = .title) -> Font {
        .custom("CormorantGaramond-Light", size: size, relativeTo: style)
    }

    static func sans(_ size: CGFloat, regular: Bool = false, relativeTo style: Font.TextStyle = .body) -> Font {
        .custom(regular ? "Outfit-Regular" : "Outfit-Light", size: size, relativeTo: style)
    }
}

/// The Loore mark (Loore/DesignSystem/Components/Glyphs.swift `LooreLogo`).
struct ShareLogo: View {
    var size: CGFloat = 22

    private static let line: [CGPoint] = [(43.9, 285.3), (117.0, 285.3), (153.6, 263.3), (182.9, 299.9),
                                          (241.4, 87.8), (307.2, 424.2), (351.1, 190.2), (380.3, 285.3),
                                          (409.6, 285.3), (468.1, 285.3)].map { CGPoint(x: $0.0, y: $0.1) }
    private static let peak = Array(line[3...6])

    private func path(_ points: [CGPoint]) -> Path {
        let scale = size / 512
        var path = Path()
        path.addLines(points.map { CGPoint(x: $0.x * scale, y: $0.y * scale) })
        return path
    }

    var body: some View {
        let scale = size / 512
        ZStack {
            path(Self.line).stroke(ShareColor.accent, style: StrokeStyle(lineWidth: 27 * scale, lineCap: .round, lineJoin: .round))
            path(Self.peak).stroke(ShareColor.accent.opacity(0.55),
                                   style: StrokeStyle(lineWidth: 41 * scale, lineCap: .round, lineJoin: .round))
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

struct ShareSheetView: View {
    let model: ShareSheetModel
    var close: () -> Void
    var openLoore: () -> Void

    /// The system presents a share extension as a sheet of its own; this
    /// fills it (a smaller card inside it would sit on the system's grey).
    var body: some View {
        VStack(spacing: 0) {
            header
            Spacer(minLength: 24)
            status
            Spacer(minLength: 24)
            buttons
        }
        .padding(.horizontal, 28)
        .padding(.top, 20)
        .padding(.bottom, 28)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(ShareColor.bgDeep.ignoresSafeArea())
        .animation(.easeOut(duration: 0.25), value: model.outcome)
    }

    private var header: some View {
        HStack(spacing: 10) {
            ShareLogo(size: 24)
            Text("LOORE")
                .font(ShareFonts.serif(17.6, relativeTo: .headline))
                .tracking(6)
                .foregroundStyle(ShareColor.textMuted)
            Spacer()
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Loore")
    }

    @ViewBuilder private var status: some View {
        VStack(spacing: 14) {
            Group {
                if let outcome = model.outcome {
                    Image(systemName: outcome.isSaved ? "checkmark.circle" : "exclamationmark.circle")
                        .font(.system(size: 34, weight: .light))
                        .foregroundStyle(outcome.isSaved ? ShareColor.accent : ShareColor.textMuted)
                } else {
                    ProgressView().controlSize(.large).tint(ShareColor.accent)
                }
            }
            .frame(height: 40)
            .accessibilityHidden(true)

            Text(model.outcome?.headline ?? "Saving to Loore…")
                .font(ShareFonts.serif(28))
                .foregroundStyle(ShareColor.textPrimary)
                .multilineTextAlignment(.center)
                .accessibilityAddTraits(.isHeader)
                .accessibilityIdentifier("share.headline")

            if let site = model.site {
                Text(site)
                    .font(ShareFonts.sans(14.4))
                    .foregroundStyle(ShareColor.textMuted)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }

            if let sentence = model.outcome?.sentence {
                Text(sentence)
                    .font(ShareFonts.sans(16))
                    .foregroundStyle(ShareColor.textSecondary)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("share.sentence")
            }
        }
        .frame(maxWidth: 420)
    }

    @ViewBuilder private var buttons: some View {
        VStack(spacing: 10) {
            if model.outcome?.offersOpenLoore == true {
                Button(action: openLoore) {
                    Text("Open Loore")
                        .font(ShareFonts.sans(16, regular: true))
                        .foregroundStyle(ShareColor.bgDeep)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 14)
                        .background(ShareColor.accent, in: RoundedRectangle(cornerRadius: 8))
                }
                .accessibilityIdentifier("share.openLoore")
            }
            Button(action: close) {
                Text(model.outcome?.isSaved == true ? "Done" : "Close")
                    .font(ShareFonts.sans(16))
                    .foregroundStyle(ShareColor.accent)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 14)
                    .overlay(RoundedRectangle(cornerRadius: 8).stroke(ShareColor.border, lineWidth: 1))
            }
            .accessibilityIdentifier("share.close")
        }
        .frame(maxWidth: 420)
    }
}
