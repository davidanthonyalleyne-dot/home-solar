import SwiftUI

// The Rheem water heater. Rheem has no public API, so the hourly update signs in to EcoNet (the
// service behind Rheem's own app) and reads the heater's energy report: see scripts/water.py.
// This file is the iPhone side: the sign-in page in Settings, the Hot water section on Month and
// the hour-by-hour chart on a day's page. Every sum arrives worked out; nothing is recomputed here.

// MARK: - Sending the sign-in

enum WaterLink {
    /// The EcoNet sign-in, encrypted with the passphrase on this iPhone, goes to the repository's
    /// inbox like a bill does. The next update stores it (still encrypted) and uses it.
    static func send(email: String, password: String, upload: String) async throws {
        try await post(["email": email, "password": password], message: "Connect the water heater", upload: upload)
    }
    static func disconnect(upload: String) async throws {
        try await post(["disconnect": true], message: "Disconnect the water heater", upload: upload)
    }
    private static func post(_ msg: [String: Any], message: String, upload: String) async throws {
        var box = try SolarCrypto.seal(try JSONSerialization.data(withJSONObject: msg))
        box["kind"] = "econet"; box["ext"] = "json"
        try await GitHub.toInbox(box, kind: "econet", message: message, token: upload)
        await GitHub.requestBuild(token: upload)   // so it connects in a minute or two, not at the next hourly run
    }

    /// The short status for the Settings row
    static func rowStatus(_ json: [String: Any]) -> String {
        let w = json["water"] as? [String: Any] ?? [:]
        guard (w["connected"] as? Bool) == true else { return "Not connected" }
        switch w["status"] as? String ?? "" {
        case "ok": return "Connected"
        case "signin": return "Sign in again"
        case "noheater": return "No heater found"
        case "down", "nodata": return "Not answering"
        default: return "Connecting"
        }
    }
    static func hourSpan(_ h: Int) -> String {
        let name = { (x: Int) -> String in x % 24 == 0 ? "midnight" : x == 12 ? "noon" : "\(x % 12 == 0 ? 12 : x % 12) \(x % 24 < 12 ? "am" : "pm")" }
        if h == 0 || h == 11 || h == 12 || h == 23 { return "\(name(h)) to \(name(h + 1))" }
        return "\(h % 12 == 0 ? 12 : h % 12) to \(name(h + 1))"
    }
}

// MARK: - Settings, Rheem water heater

struct WaterPage: View {
    let json: [String: Any]
    @State private var email = WaterPage.arg("-waterEmail")        // empty outside the screenshot runs
    @State private var password = WaterPage.arg("-waterPass")
    @State private var busy = false
    @State private var note: String? = nil
    @State private var noteBad = false
    @State private var confirmOff = false
    @State private var showPassword = false
    @AppStorage("waterSentAt") private var sentAt = 0.0      // when this iPhone last sent a sign-in or a disconnect
    @AppStorage("waterSentKind") private var sentKind = ""

    /// For the screenshots only: what to show already typed in
    static func arg(_ name: String) -> String {
        #if DEBUG
        let a = ProcessInfo.processInfo.arguments
        if PreviewNow.on, let i = a.firstIndex(of: name), i + 1 < a.count { return a[i + 1] }
        #endif
        return ""
    }
    static func looksLikeEmail(_ s: String) -> Bool {
        let p = s.trimmingCharacters(in: .whitespaces).split(separator: "@", omittingEmptySubsequences: false)
        return p.count == 2 && !p[0].isEmpty && p[1].contains(".") && !p[1].hasPrefix(".") && !p[1].hasSuffix(".") && !s.trimmingCharacters(in: .whitespaces).contains(" ")
    }
    private func row(_ k: String, _ v: String) -> some View {
        HStack(alignment: .firstTextBaseline) { Text(k); Spacer(minLength: 12); Text(v).foregroundStyle(.secondary).multilineTextAlignment(.trailing).monospacedDigit() }
    }

    var body: some View {
        let w = json["water"] as? [String: Any] ?? [:]
        let connected = (w["connected"] as? Bool) == true
        let status = w["status"] as? String ?? "off"
        let upload = json["uploadToken"] as? String
        // what's on screen was built before this iPhone's last message, so it can't show the result yet
        let built = SK.iso(json["generated"] as? String)?.timeIntervalSince1970 ?? 0
        let waiting = sentAt > 0 && built < sentAt + 180 &&   // a build under way when it was sent may have missed it
             Date().timeIntervalSince1970 - sentAt < 45 * 60
        let daily = w["daily"] as? [String: Any] ?? [:]
        let last = daily.keys.sorted().last

        if waiting {
            Section {
                HStack(spacing: 10) { ProgressView(); Text(sentKind == "disconnect" ? "Disconnecting" : "Connecting") }
            } footer: {
                Text(sentKind == "disconnect" ? "The stored sign-in is removed at the next update, in a few minutes." : "Sent. The next update signs in to EcoNet, usually within a few minutes. Pull down on Now to check for it.")
            }
        } else if connected && status == "ok" {
            Section {
                HStack(spacing: 8) { Circle().fill(Fmt.statusColor("ok")).frame(width: 8, height: 8); Text("Connected") }
                if let k = w["kind"] as? String { row("Heater", k) }
                if let u = w["updated"] as? String { row("Last reading", AskData.when(u)) }
                if let last, let v = (daily[last] as? NSNumber)?.doubleValue { row(last == SK.day(Date()) ? "Today so far" : MonthMath.shortDay(last), "\(MonthMath.kwh(v)) kWh") }
                if let s = w["since"] as? String { row("History", "since \(MonthMath.date(s, "MMM d, yyyy"))") }
                if let a = w["account"] as? String { row("Signed in as", a) }
            } footer: {
                Text("Rheem updates these numbers about once an hour, so the last hour can be missing. Solar only reads; it never changes the temperature or the mode.")
            }
            disconnectSection(upload)
        } else {
            if connected {
                Section {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Circle().fill(Fmt.statusColor(status == "signin" || status == "noheater" ? "bad" : "warn")).frame(width: 8, height: 8)
                        Text(status == "signin" ? "EcoNet didn't accept that sign-in" : status == "noheater" ? "No water heater on that account" : "EcoNet isn't answering")
                    }
                } footer: {
                    Text(status == "signin" ? "Check the email and password match the EcoNet app, then connect again."
                         : status == "noheater" ? "The sign-in worked, but EcoNet lists no water heater for it. Check the heater shows in the EcoNet app under the same account."
                         : "Rheem's service isn't replying. Solar keeps trying each hour and keeps the readings it already has. Your panels are fine.")
                }
            }
            if status != "down" && status != "nodata" || !connected {
                // Each field keeps its name beside it: once something is typed, a placeholder is gone and
                // the two rows looked alike (and iOS blanks the password row in a screenshot).
                Section {
                    HStack(spacing: 12) {
                        Text("Email").frame(width: 84, alignment: .leading)
                        TextField("name@example.com", text: $email).textContentType(.emailAddress).keyboardType(.emailAddress).textInputAutocapitalization(.never).autocorrectionDisabled()
                    }
                    HStack(spacing: 12) {
                        Text("Password").frame(width: 84, alignment: .leading)
                        Group {
                            if showPassword { TextField("EcoNet password", text: $password).textInputAutocapitalization(.never).autocorrectionDisabled() }
                            else { SecureField("EcoNet password", text: $password) }
                        }
                        .textContentType(.password)
                        Button { showPassword.toggle() } label: { Image(systemName: showPassword ? "eye.slash" : "eye").foregroundStyle(.secondary) }
                            .buttonStyle(.plain).accessibilityLabel(showPassword ? "Hide the password" : "Show the password")
                    }
                } header: {
                    Text("EcoNet sign-in")
                } footer: {
                    Text("The same email and password you use in the EcoNet app.")
                }
                Section {
                    Button {
                        guard let upload else { return }
                        busy = true; note = nil
                        Task {
                            do {
                                try await WaterLink.send(email: email.trimmingCharacters(in: .whitespaces), password: password, upload: upload)
                                password = ""; showPassword = false; sentKind = "connect"; sentAt = Date().timeIntervalSince1970
                            } catch { note = "Couldn't send it: \(error.localizedDescription)"; noteBad = true }
                            busy = false
                        }
                    } label: {
                        HStack(spacing: 8) { if busy { ProgressView().tint(.white) }; Text(connected ? "Connect again" : "Connect").fontWeight(.semibold) }
                            .frame(maxWidth: .infinity).padding(.vertical, 6)
                    }
                    .buttonStyle(.borderedProminent).tint(Palette.water)
                    .disabled(busy || upload == nil || !WaterPage.looksLikeEmail(email) || password.isEmpty)
                    .listRowInsets(EdgeInsets()).listRowBackground(Color.clear)
                } footer: {
                    // say why the button is grey, then where the sign-in goes
                    Text(note ?? (upload == nil ? "This needs the upload token, which isn't set up."
                                  : !email.isEmpty && !WaterPage.looksLikeEmail(email) ? "The top field needs your EcoNet email address, like name@example.com."
                                  : email.isEmpty || password.isEmpty ? "Fill in both to connect. They're encrypted on this iPhone with your Solar passphrase and stored that way with your other data, so use a password you don't use anywhere else. Solar reads the heater's energy use about once an hour and never changes the temperature or the mode."
                                  : "They're encrypted on this iPhone with your Solar passphrase and stored that way with your other data. Solar reads the heater's energy use about once an hour and never changes the temperature or the mode."))
                        .foregroundStyle((noteBad && note != nil) || (!email.isEmpty && !WaterPage.looksLikeEmail(email)) ? Palette.bad : Color.secondary)
                }
            }
            if connected { disconnectSection(upload) }
        }
    }

    @ViewBuilder private func disconnectSection(_ upload: String?) -> some View {
        Section {
            Button(role: .destructive) { confirmOff = true } label: { Text("Disconnect") }
                .disabled(busy || upload == nil)
                .confirmationDialog("Disconnect the water heater?", isPresented: $confirmOff, titleVisibility: .visible) {
                    Button("Disconnect", role: .destructive) {
                        guard let upload else { return }
                        busy = true
                        Task {
                            do { try await WaterLink.disconnect(upload: upload); sentKind = "disconnect"; sentAt = Date().timeIntervalSince1970 }
                            catch { note = "Couldn't send it: \(error.localizedDescription)"; noteBad = true }
                            busy = false
                        }
                    }
                } message: { Text("The stored sign-in is removed. The readings so far stay in Solar.") }
        } footer: {
            if let note, noteBad { Text(note).foregroundStyle(Palette.bad) }
        }
    }
}

// MARK: - Month: the Hot water section

struct HotWater: View {
    let db: SolarDB, ym: String
    var body: some View {
        if let m = db.waterMonth(ym), let kwh = (m["kwh"] as? NSNumber)?.doubleValue, kwh > 0 {
            let n = { (k: String) -> Double? in (m[k] as? NSNumber)?.doubleValue }
            let count = MonthMath.daysIn(ym)
            let vals = (1...count).map { db.waterKwh(String(format: "%@-%02d", ym, $0)) }
            let most = max(1, vals.compactMap { $0 }.max() ?? 1)
            let step = MonthMath.niceStep(most), ymax = ceil(most / step) * step
            let prev = db.waterMonth(HotWater.before(ym))
            VStack(alignment: .leading, spacing: 10) {
                Text("Hot water").font(.system(.footnote, weight: .medium)).foregroundStyle(.secondary)
                HStack(alignment: .top, spacing: 0) {
                    MiniTotal(label: "Used", value: MonthMath.kwh(kwh), unit: "kWh")
                    Divider().padding(.horizontal, 10)
                    MiniTotal(label: "Cost", value: n("cost").map { MonthMath.dollars($0) } ?? "–", unit: "about")
                    Divider().padding(.horizontal, 10)
                    MiniTotal(label: "Of home use", value: n("sharePct").map { "\(MonthMath.fmt($0))%" } ?? "–", unit: n("sharePct") == nil ? "needs meter data" : "share")
                }
                .fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 16) {
                    LegendDot(color: Palette.water, text: "Water heater")
                    Spacer()
                    Text("kWh a day").font(.system(.footnote)).foregroundStyle(.secondary).lineLimit(1).minimumScaleFactor(0.7)
                }
                .padding(.top, 4)
                Canvas { ctx, size in
                    let H = size.height, top: CGFloat = 12, bot: CGFloat = 20, pw = size.width - 44, bw = pw / CGFloat(count)
                    let Y = { (v: Double) in top + (H - top - bot) * CGFloat(1 - v / ymax) }
                    var v = step
                    while v <= ymax + 1e-9 {
                        var g = Path(); g.move(to: CGPoint(x: 0, y: Y(v))); g.addLine(to: CGPoint(x: pw, y: Y(v)))
                        ctx.stroke(g, with: .color(Palette.rule), lineWidth: 1)
                        ctx.draw(Text(MonthMath.fmt(v)).font(.system(size: 11)).foregroundStyle(.secondary), at: CGPoint(x: pw + 6, y: Y(v)), anchor: .leading)
                        v += step
                    }
                    for i in 0..<count {
                        guard let k = vals[i], k > 0 else { continue }
                        ctx.fill(Path(CGRect(x: CGFloat(i) * bw + 1, y: Y(k), width: max(1.5, bw - 2), height: Y(0) - Y(k))), with: .color(Palette.water))
                    }
                    for d in [1, 8, 15, 22, 29] where d <= count {
                        ctx.draw(Text("\(d)").font(.system(size: 11)).foregroundStyle(.secondary), at: CGPoint(x: (CGFloat(d) - 0.5) * bw, y: H - 6), anchor: .center)
                    }
                }
                .frame(height: 130)
                .accessibilityLabel("Hot water energy for each day of \(MonthMath.monthName(ym))")
                InfoRows(rows: HotWater.rows(m, prev: prev, ym: ym))
                Group {
                    if let s = n("sunPct") { richText("**\(MonthMath.fmt(s))%** of it ran while your panels were making at least as much.", size: 13) }
                    if let o = n("onPct"), o >= 1 { richText("**\(MonthMath.fmt(o))%** was used at on-peak prices.", size: 13) }
                    Text("From your Rheem water heater, through EcoNet. \(iInt(n("days") ?? 0)) \(iInt(n("days") ?? 0) == 1 ? "day" : "days") counted.").font(.system(.footnote))
                }
                .foregroundStyle(.secondary)
            }
        }
    }

    static func before(_ ym: String) -> String {
        let p = ym.split(separator: "-").compactMap { Int($0) }
        guard p.count == 2 else { return "" }
        return p[1] == 1 ? String(format: "%04d-12", p[0] - 1) : String(format: "%04d-%02d", p[0], p[1] - 1)
    }
    static func rows(_ m: [String: Any], prev: [String: Any]?, ym: String) -> [(String, String, Color?)] {
        let n = { (d: [String: Any]?, k: String) -> Double? in (d?[k] as? NSNumber)?.doubleValue }
        var r: [(String, String, Color?)] = []
        if let t = n(m, "typical") { r.append(("A typical day", "\(MonthMath.kwh(t)) kWh", nil)) }
        if let b = n(m, "busiest") { r.append(("Busiest hour", WaterLink.hourSpan(iInt(b)), nil)) }
        // day for day, so a part month compares fairly with a whole one
        if let t = n(m, "typical"), let p = n(prev, "typical"), p > 0.2, (n(prev, "days") ?? 0) >= 5, (n(m, "days") ?? 0) >= 5 {
            let ch = iInt(((t / p - 1) * 100).rounded())
            r.append(("Against \(MonthMath.monthName(before(ym)))", ch == 0 ? "the same" : "\(ch > 0 ? "up" : "down") \(abs(ch))% a day", nil))
        }
        return r
    }
}

// MARK: - A day: hour by hour beside solar

struct WaterDay: View {
    let db: SolarDB, d: String
    var body: some View {
        if let hs = db.waterHours(d) {
            let sol = db.solarHours(d)
            let total = hs.reduce(0, +)
            let top = max(0.5, max(hs.max() ?? 0, sol?.max() ?? 0))
            let info = db.waterDay(d) ?? [:]
            let n = { (k: String) -> Double? in (info[k] as? NSNumber)?.doubleValue }
            let today = d == SK.day(Date())
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .firstTextBaseline) {
                    Text("Hot water").font(.system(.headline))
                    Spacer()
                    Text("\(MonthMath.kwh(total)) kWh\(today ? " so far" : "")").font(.system(.headline)).monospacedDigit()
                }
                HStack(spacing: 16) {
                    LegendDot(color: Palette.water, text: "Water heater")
                    if sol != nil { LegendDot(color: SK.sunColor.opacity(0.45), text: "Solar") }
                    Spacer()
                    Text("kWh an hour").font(.system(.footnote)).foregroundStyle(.secondary).lineLimit(1).minimumScaleFactor(0.7)
                }
                Canvas { ctx, size in
                    let H = size.height, bot: CGFloat = 18, bw = size.width / 24, base = H - bot
                    let Y = { (v: Double) in base * CGFloat(1 - min(v, top) / top) }
                    if let sol {
                        for i in 0..<24 where sol[i] > 0 {
                            ctx.fill(Path(CGRect(x: CGFloat(i) * bw, y: Y(sol[i]), width: bw, height: base - Y(sol[i]))), with: .color(SK.sunColor.opacity(0.3)))
                        }
                    }
                    for i in 0..<24 where hs[i] > 0 {
                        ctx.fill(Path(roundedRect: CGRect(x: CGFloat(i) * bw + 1.5, y: Y(hs[i]), width: max(2, bw - 3), height: base - Y(hs[i])), cornerRadius: 1.5), with: .color(Palette.water))
                    }
                    var line = Path(); line.move(to: CGPoint(x: 0, y: base)); line.addLine(to: CGPoint(x: size.width, y: base))
                    ctx.stroke(line, with: .color(Palette.rule), lineWidth: 1)
                    let marks: [(Int, String)] = [(0, "12 am"), (6, "6"), (12, "12 pm"), (18, "6")]
                    for mark in marks {
                        ctx.draw(Text(mark.1).font(.system(size: 11)).foregroundStyle(.secondary), at: CGPoint(x: CGFloat(mark.0) * bw + 2, y: H - 6), anchor: .leading)
                    }
                }
                .frame(height: 130)
                .accessibilityLabel("Hot water energy for each hour, beside solar")
                InfoRows(rows: WaterDay.rows(n("sun"), n("on"), n("cost")))
            }
        }
    }
    static func rows(_ sun: Double?, _ on: Double?, _ cost: Double?) -> [(String, String, Color?)] {
        var r: [(String, String, Color?)] = []
        if let sun { r.append(("Covered by solar", "\(MonthMath.kwh(sun)) kWh", SK.sunColor)) }
        if let on { r.append(("At on-peak prices", "\(MonthMath.kwh(on)) kWh", nil)) }
        if let cost { r.append(("Cost for the day", "about " + String(format: "$%.2f", cost), nil)) }
        if r.isEmpty { r.append(("No details for this day", "", nil)) }
        return r
    }
}
