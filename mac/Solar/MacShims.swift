import SwiftUI
import AppKit
import AVFoundation

// The Mac app compiles the same model files as the iPhone, iPad and Apple TV apps, unchanged.
// Those files name two things macOS doesn't have: UIColor (for colours that follow light and dark)
// and the Sound enum's audio session. This file supplies Mac versions under the same names.

struct MacTraits {
    enum Style { case light, dark }
    let userInterfaceStyle: Style
}

/// Just enough of UIColor for the shared palette: a fixed colour, or one that picks by appearance.
struct UIColor {
    let ns: NSColor
    init(red: CGFloat, green: CGFloat, blue: CGFloat, alpha: CGFloat) {
        ns = NSColor(srgbRed: red, green: green, blue: blue, alpha: alpha)
    }
    init(_ provider: @escaping (MacTraits) -> UIColor) {
        ns = NSColor(name: nil) { appearance in
            let dark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            return provider(MacTraits(userInterfaceStyle: dark ? .dark : .light)).ns
        }
    }
}

extension Color {
    init(_ c: UIColor) { self.init(nsColor: c.ns) }
}

/// Solar's sounds, the same files as the iPhone app. Off with Solar › Settings › Sounds.
@MainActor
enum Sound: String, CaseIterable {
    case unlock, fresh, tick, send, answer, bill, alert, allclear, record, sunrise

    static var enabled: Bool {
        get { UserDefaults.standard.object(forKey: "sounds") as? Bool ?? true }
        set { UserDefaults.standard.set(newValue, forKey: "sounds") }
    }

    private static var players: [Sound: AVAudioPlayer] = [:]

    func play() {
        guard Sound.enabled else { return }
        if Sound.players[self] == nil, let url = Bundle.main.url(forResource: rawValue, withExtension: "m4a") {
            let p = try? AVAudioPlayer(contentsOf: url)
            p?.prepareToPlay()
            Sound.players[self] = p
        }
        guard let p = Sound.players[self] else { return }
        p.volume = self == .tick ? 0.5 : 0.8
        p.currentTime = 0
        p.play()
    }
}

/// The iPhone and Apple TV apps ask GitHub for a fresh update when the numbers are late. The Mac
/// leaves that to them for now: their code for it needs a newer macOS than 12.
enum GitHub {
    static func nudgeIfLate(updated: Date?, token: String?) async {}
}

/// The translucent sidebar material
struct SidebarMaterial: NSViewRepresentable {
    func makeNSView(context: Context) -> NSVisualEffectView {
        let v = NSVisualEffectView()
        v.material = .sidebar
        v.blendingMode = .behindWindow
        v.state = .followsWindowActiveState
        return v
    }
    func updateNSView(_ v: NSVisualEffectView, context: Context) {}
}

// Small pieces every Mac screen uses

func macLabel(_ s: String) -> Text {
    Text(s).font(.system(size: 12, weight: .medium)).foregroundColor(.secondary)
}

struct MacRule: View {
    var body: some View { Rectangle().fill(Palette.rule).frame(height: 1) }
}

/// Label on the left, value on the right, in a soft card: the same rows as the iPhone's day page
struct MacRows: View {
    let rows: [(String, String, Color?)]
    var body: some View {
        VStack(spacing: 0) {
            ForEach(Array(rows.enumerated()), id: \.offset) { i, r in
                if i > 0 { MacRule() }
                HStack {
                    Text(r.0).foregroundColor(.primary)
                    Spacer()
                    Text(r.1).monospacedDigit().foregroundColor(r.2 ?? Color.secondary)
                }
                .font(.system(size: 14)).padding(.vertical, 9)
            }
        }
        .padding(.horizontal, 14)
        .background(Palette.well, in: RoundedRectangle(cornerRadius: 10))
    }
}

struct MacBigStat: View {
    let label: String
    let value: String
    var unit: String = ""
    var note: String? = nil
    var color: Color = .primary
    var size: CGFloat = 46
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            macLabel(label)
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                Text(value).font(.system(size: size, weight: .semibold)).tracking(-1.2).monospacedDigit().foregroundColor(color)
                if !unit.isEmpty { Text(unit).font(.system(size: 20, weight: .medium)).foregroundColor(.secondary) }
            }
            .lineLimit(1).minimumScaleFactor(0.7)
            if let note = note, !note.isEmpty { Text(note).font(.system(size: 12)).foregroundColor(.secondary).padding(.top, 2) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct MacSplitBar: View {
    let a: Double, b: Double
    var body: some View {
        GeometryReader { geo in
            HStack(spacing: 2) {
                Rectangle().fill(Palette.grid).frame(width: max(2, (geo.size.width - 2) * CGFloat(a / max(0.01, a + b))))
                Rectangle().fill(SK.sunColor)
            }
        }
        .frame(height: 9).clipShape(Capsule())
    }
}
