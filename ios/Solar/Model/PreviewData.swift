import Foundation

/// Debug builds only: `-previewData /path/on/the/Mac/file.json` makes the simulator show that file
/// instead of the bundled sample, and works out Now from it with the same code the real app runs.
/// The stress tests use it to feed the app awkward data (nothing connected, missing sections, nulls).
enum PreviewData {
    static var path: String? {
        #if DEBUG
        let a = ProcessInfo.processInfo.arguments
        if let i = a.firstIndex(of: "-previewData"), i + 1 < a.count { return a[i + 1] }
        #endif
        return nil
    }
    static func json() -> [String: Any]? {
        guard let p = path, let d = FileManager.default.contents(atPath: p) else { return nil }
        return try? JSONSerialization.jsonObject(with: d) as? [String: Any]
    }
    /// The bundled sample's water heater stops on the sample's own last day. For the screenshots, give
    /// today a morning's worth, copied from that last day, so "Hot water today" isn't an empty zero.
    static func waterToday(_ j: inout [String: Any]) {
        guard var w = j["water"] as? [String: Any], var daily = w["daily"] as? [String: Any], let last = daily.keys.sorted().last else { return }
        let today = SK.day(Date())
        guard last < today else { return }
        var hours = w["hours"] as? [String: Any] ?? [:], days = w["days"] as? [String: Any] ?? [:]
        daily[today] = daily[last]; hours[today] = hours[last]; days[today] = days[last]
        w["daily"] = daily; w["hours"] = hours; w["days"] = days
        j["water"] = w
    }
    /// What refresh() does with a fresh download, minus the download
    @MainActor static func load(into m: NowModel) async {
        guard path != nil else { return }
        guard let j = json() else { m.data = nil; m.failed = true; return }
        m.json = j
        if let snap = await Snapshot.build(from: j) { m.data = NowModel.make(snap, j) } else { m.data = nil; m.failed = true }
    }
}
