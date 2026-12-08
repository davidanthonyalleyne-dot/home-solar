import XCTest
import UIKit

// Feeds the app awkward data (scripts/preview_variants.py: nothing connected, sections missing,
// nulls, a stopped update, huge and tiny numbers) and walks every tab and Settings page with each.
// It writes down every word on every screen and a small picture of it, and flags words that
// should never reach a person: "nan", "null", "Optional(", a date in 1970. A crash fails the test.
//
//   SOLAR_VARIANTS  folder of the JSON files (and where the results go, in out/)
//   SOLAR_ONLY      comma-separated case names, to run a few
//   SOLAR_SIZE      a text size, e.g. UICTContentSizeCategoryAccessibilityXL
final class VariantTests: XCTestCase {
    let env = ProcessInfo.processInfo.environment
    var dir: String { env["SOLAR_VARIANTS"] ?? "/tmp/solar-variants" }
    var out: String { dir + "/out" + (env["SOLAR_TAG"].map { "-" + $0 } ?? "") }
    let tabs = ["Now", "Month", "History", "Ask", "Settings"]
    let pages = ["SolarEdge", "Toronto Hydro", "ecobee thermostat", "Solar system", "Heating and cooling", "Alerts", "Sunny", "Security", "Export data"]
    static let bad = try! NSRegularExpression(pattern: #"\bnan\b|\binf\b|\bnull\b|\bnil\b|undefined|Optional\(|NSNull|<null>|\b1970\b|\b1969\b|\b0001\b|\b9999\b|(^|[^\d.,])[-−]0(\.0+)?(?![\d.,])|[-−]\$|\$[-−]|\d{7,}|\.\d{4,}"#, options: [.caseInsensitive])
    var findings: [String] = []

    func texts(_ app: XCUIApplication) -> [String] {
        guard let snap = try? app.snapshot() else { return ["(no snapshot)"] }
        var all: [String] = []
        func walk(_ e: XCUIElementSnapshot) {
            let types: [XCUIElement.ElementType] = [.staticText, .button, .cell, .image, .other, .textField, .switch, .navigationBar]
            if types.contains(e.elementType) {
                for s in [e.label, e.value as? String ?? ""] where !s.isEmpty && !all.contains(s) { all.append(s) }
            }
            e.children.forEach(walk)
        }
        walk(snap)
        return all
    }

    func record(_ app: XCUIApplication, _ name: String, into seen: inout [String]) {
        let t = texts(app).filter { !seen.contains($0) }
        seen += t
        for s in t {
            let r = NSRange(s.startIndex..., in: s)
            if let m = Self.bad.firstMatch(in: s, range: r) {
                let f = "SOLAR_SUSPECT \(name): “\((s as NSString).substring(with: m.range))” in “\(s.prefix(160))”"
                findings.append(f); print(f)
            }
        }
        let img = XCUIScreen.main.screenshot().image
        let k = min(1.3, 1100 / max(img.size.width, img.size.height))
        let size = CGSize(width: img.size.width * k, height: img.size.height * k)
        let fmt = UIGraphicsImageRendererFormat(); fmt.scale = 1
        let small = UIGraphicsImageRenderer(size: size, format: fmt).image { _ in img.draw(in: CGRect(origin: .zero, size: size)) }
        try? small.jpegData(compressionQuality: 0.6)?.write(to: URL(fileURLWithPath: "\(out)/\(name).jpg"))
        let old = (try? String(contentsOfFile: "\(out)/\(name).txt", encoding: .utf8)) ?? ""
        try? (old + t.joined(separator: "\n") + "\n").write(toFile: "\(out)/\(name).txt", atomically: true, encoding: .utf8)
    }

    func launch(_ file: String, _ extra: [String] = []) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["-previewNow", "-previewData", file] + extra
        if let s = env["SOLAR_SIZE"] { app.launchArguments += ["-UIPreferredContentSizeCategoryName", s] }
        app.launch()
        return app
    }
    func tabButton(_ app: XCUIApplication, _ n: String) -> XCUIElement {
        let b = app.tabBars.buttons[n]
        if b.exists { return b }
        let c = app.cells.containing(.staticText, identifier: n).firstMatch   // the iPad sidebar
        if c.exists { return c }
        return app.buttons[n].firstMatch
    }

    func testEveryScreenWithAwkwardData() throws {
        continueAfterFailure = true
        try? FileManager.default.createDirectory(atPath: out, withIntermediateDirectories: true)
        var files = ((try? FileManager.default.contentsOfDirectory(atPath: dir)) ?? []).filter { $0.hasSuffix(".json") }.sorted()
        if let only = env["SOLAR_ONLY"]?.split(separator: ",").map(String.init) { files = files.filter { only.contains(String($0.dropLast(5))) } }
        try XCTSkipIf(files.isEmpty, "no data files in \(dir)")
        var crashed: [String] = []
        for f in files {
            let v = String(f.dropLast(5))
            let app = launch("\(dir)/\(f)")
            _ = app.tabBars.firstMatch.waitForExistence(timeout: 15)
            sleep(3)   // the forecast and the Now numbers arrive
            for tab in tabs {
                let b = tabButton(app, tab)
                guard b.waitForExistence(timeout: 5) else { print("SOLAR_SUSPECT \(v): no \(tab) tab"); findings.append("\(v): no \(tab) tab"); continue }
                b.tap(); sleep(1)
                var seen: [String] = []
                record(app, "\(v)-\(tab)-1", into: &seen)
                if tab != "Settings" {
                    for i in 2...3 {
                        app.swipeUp(velocity: .slow); usleep(600_000)
                        record(app, "\(v)-\(tab)-\(i)", into: &seen)
                    }
                    if tab == "History" {
                        for view in ["Energy", "Climate"] where app.buttons[view].firstMatch.exists {
                            app.swipeDown(velocity: .fast); app.swipeDown(velocity: .fast)
                            app.buttons[view].firstMatch.tap(); sleep(1)
                            record(app, "\(v)-History-\(view)-1", into: &seen)
                            app.swipeUp(velocity: .slow); usleep(600_000)
                            record(app, "\(v)-History-\(view)-2", into: &seen)
                        }
                    }
                } else {
                    for p in pages {
                        let row = app.buttons.containing(.staticText, identifier: p).firstMatch
                        let hit = row.exists ? row : app.staticTexts[p].firstMatch
                        guard hit.exists else { continue }
                        hit.tap(); sleep(1)
                        var s2: [String] = []
                        let slug = p.replacingOccurrences(of: " ", with: "")
                        record(app, "\(v)-Set-\(slug)-1", into: &s2)
                        app.swipeUp(velocity: .slow); usleep(500_000)
                        record(app, "\(v)-Set-\(slug)-2", into: &s2)
                        let back = app.navigationBars.buttons.firstMatch
                        if back.exists { back.tap(); usleep(700_000) }
                        if app.state != .runningForeground { break }
                    }
                }
                if app.state != .runningForeground { crashed.append("\(v) on \(tab)"); print("SOLAR_CRASH \(v) on \(tab)"); break }
            }
            app.terminate()
            // a day's page, opened the way a tap on the Month chart opens it: the sample's thermostat day, and yesterday
            let f8 = DateFormatter(); f8.dateFormat = "yyyy-MM-dd"; f8.timeZone = TimeZone(identifier: "America/Toronto")
            for (n, d) in [("Day", "2026-10-27"), ("Yesterday", f8.string(from: Date().addingTimeInterval(-86400)))] {
                let day = launch("\(dir)/\(f)", ["-dayview", d])
                sleep(5)
                var seen: [String] = []
                record(day, "\(v)-\(n)-1", into: &seen)
                day.swipeUp(velocity: .slow); usleep(600_000)
                record(day, "\(v)-\(n)-2", into: &seen)
                if day.state != .runningForeground { crashed.append("\(v) on \(n)"); print("SOLAR_CRASH \(v) on \(n)") }
                day.terminate()
            }
            print("SOLAR_VARIANT_DONE \(v)")
        }
        try? findings.joined(separator: "\n").write(toFile: "\(out)/suspects.txt", atomically: true, encoding: .utf8)
        XCTAssertTrue(crashed.isEmpty, "Solar stopped with: \(crashed)")
    }
}
