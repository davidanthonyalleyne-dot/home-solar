import AVFoundation
import Foundation

/// Solar's sounds ("Soft keys": a warm electric piano, one note or chord each, a little reverb).
/// They follow the silent switch, mix with whatever else is playing, and stop with Settings › Sounds.
@MainActor
enum Sound: String, CaseIterable {
    case unlock, fresh, tick, send, answer, bill, alert, allclear, record, sunrise

    /// On unless switched off in Settings
    static var enabled: Bool {
        get { UserDefaults.standard.object(forKey: "sounds") as? Bool ?? true }
        set { UserDefaults.standard.set(newValue, forKey: "sounds") }
    }

    private static var players: [Sound: AVAudioPlayer] = [:]
    private static var ready = false

    func play() {
        guard Sound.enabled else { return }
        if !Sound.ready {
            Sound.ready = true
            // .ambient: quiet when the ring switch is off, and never stops music or a podcast
            try? AVAudioSession.sharedInstance().setCategory(.ambient, options: [.mixWithOthers])
        }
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
