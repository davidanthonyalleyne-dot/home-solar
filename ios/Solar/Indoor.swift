import Foundation
import HomeKit

// The inside temperature for Sunny, read live from the thermostat in Apple Home (the ecobee is a
// HomeKit thermostat). ecobee no longer gives out developer API keys, so Apple Home is the only live
// route. Read on this iPhone only when Sunny is asked something, never stored or sent anywhere
// except inside the question to Claude when Claude is the one answering.

@MainActor
final class Indoor: NSObject, HMHomeManagerDelegate {
    static let shared = Indoor()
    static var on: Bool {
        get { UserDefaults.standard.object(forKey: "indoorHome") as? Bool ?? false }
        set { UserDefaults.standard.set(newValue, forKey: "indoorHome") }
    }

    private var mgr: HMHomeManager?
    private var loaded = false

    /// Starts Apple Home (the first time, iOS asks permission)
    func start() {
        guard mgr == nil else { return }
        mgr = HMHomeManager()
        mgr?.delegate = self
    }

    nonisolated func homeManagerDidUpdateHomes(_ manager: HMHomeManager) {
        Task { @MainActor in self.loaded = true }
    }

    var access: String {
        switch mgr?.authorizationStatus {
        case .some(let s) where s.contains(.authorized): return thermostat == nil && loaded ? "No thermostat in Apple Home" : "Allowed"
        case .some(let s) where s.contains(.determined): return "Not allowed. Turn on Home for Solar in Settings, Apps, Solar."
        default: return "Not asked yet"
        }
    }

    private var thermostat: HMService? {
        let all = (mgr?.homes ?? []).flatMap { $0.accessories }.flatMap { $0.services }
        return all.first { $0.serviceType == HMServiceTypeThermostat }
    }

    private var last: (String, Date)?
    private var pending: Task<String?, Never>?

    /// Starts reading in the background (when Ask opens), so a question doesn't wait for it
    func prefetch() {
        guard Indoor.on, pending == nil, !(last.map { Date().timeIntervalSince($0.1) < 120 } ?? false) else { return }
        pending = Task { await self.readNow() }
    }

    /// One line for Sunny, or nil when it's off or can't be read. A reading under two minutes old is
    /// reused; otherwise it waits at most about three seconds, so Sunny never hangs on the thermostat.
    func reading() async -> String? {
        guard Indoor.on else { return nil }
        if let l = last, Date().timeIntervalSince(l.1) < 120 { return l.0 }
        let task = pending ?? Task { await self.readNow() }
        pending = task
        // whichever comes first: the reading, or three seconds (the reading keeps going and is kept for next time)
        final class Once { var done = false }
        let once = Once()
        let quick: String? = await withCheckedContinuation { cont in
            Task { @MainActor in let v = await task.value; if !once.done { once.done = true; cont.resume(returning: v) } }
            Task { @MainActor in try? await Task.sleep(nanoseconds: 3_000_000_000); if !once.done { once.done = true; cont.resume(returning: nil) } }
        }
        return quick ?? last?.0 ?? "Inside: Apple Home didn't answer quickly enough just now."
    }

    private func readNow() async -> String? {
        defer { pending = nil }
        start()
        for _ in 0..<25 where !loaded { try? await Task.sleep(nanoseconds: 100_000_000) }
        guard let t = thermostat else {
            return loaded ? "Inside: no thermostat found in Apple Home." : "Inside: Apple Home didn't answer just now."
        }
        // all seven values at once: one at a time, each a trip to the thermostat, took several seconds
        let types = [HMCharacteristicTypeCurrentTemperature, HMCharacteristicTypeTargetTemperature, HMCharacteristicTypeCurrentHeatingCooling,
                     HMCharacteristicTypeTargetHeatingCooling, HMCharacteristicTypeHeatingThreshold, HMCharacteristicTypeCoolingThreshold,
                     HMCharacteristicTypeCurrentRelativeHumidity]
        let chars = types.map { ty in t.characteristics.first { $0.characteristicType == ty } }
        await withTaskGroup(of: Void.self) { g in
            for c in chars { if let c { g.addTask { try? await c.readValue() } } }
        }
        let v = chars.map { ($0?.value as? NSNumber)?.doubleValue }
        let (now, target, doing, mode, heatAt, coolAt, humidity) = (v[0], v[1], v[2], v[3], v[4], v[5], v[6])
        guard let now else { return "Inside: the thermostat didn't answer just now." }
        let c = { (v: Double) in String(format: "%.1f°C", v) }
        var s = "Inside right now (thermostat in Apple Home): \(c(now))"
        switch mode.map({ Int($0) }) {
        case 0: s += ", system off"
        case 3: if let heatAt, let coolAt { s += ", auto between \(c(heatAt)) and \(c(coolAt))" } else { s += ", auto" }
        default: if let target { s += ", set to \(c(target))" }
        }
        switch doing.map({ Int($0) }) {
        case 1: s += ", heating now"
        case 2: s += ", cooling now"
        case 0: s += ", idle"
        default: break
        }
        if let humidity { s += ", humidity \(Int(humidity.rounded()))%" }
        s += "."
        last = (s, Date())
        return s
    }
}
