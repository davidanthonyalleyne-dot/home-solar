import SwiftUI
import UniformTypeIdentifiers
import LocalAuthentication

// Phase five: Settings in SwiftUI, the way iOS Settings looks. Ported from web/app.js
// (settingsScreen, settingsPage, solarStatusCard, systemStatus, solarRows, inverterRows,
// systemSection, heatingPage, uploadLog, sendFile).

// MARK: - Settings

struct SettingsScreen: View {
    @ObservedObject var model: NowModel
    let onLock: () -> Void
    @State private var importing = false
    @State private var upStatus: String? = nil
    @State private var upBad = false
    @AppStorage("landscape") private var landscape = true
    @AppStorage("liveActivity") private var liveOn = true
    @AppStorage("sounds") private var soundsOn = true

    var body: some View {
        NavigationStack(path: $model.settingsPath) {
            Group {
                if let j = model.json { root(j) } else { ProgressView() }
            }
            .navigationTitle("Settings")
            .navigationDestination(for: String.self) { k in
                if let j = model.json { SettingsPage(key: k, json: j, onLock: onLock) }
            }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.pdf, .commaSeparatedText, .zip,
                                                                      UTType(filenameExtension: "xlsx") ?? .data], allowsMultipleSelection: true) { r in
            if case .success(let urls) = r { Task { await upload(urls) } }
        }
        .task { await model.refresh() }
    }

    @ViewBuilder func root(_ j: [String: Any]) -> some View {
        let s = j["solar"] as? [String: Any]
        let ok = (s?["connected"] as? Bool ?? false) && !(s?["needsConnect"] as? Bool ?? false) && (s?["authTroubleSince"] as? String) == nil
        let bills = (j["bills"] as? [[String: Any]] ?? []).filter { ($0["preSolar"] as? Bool) != true }
        let t = j["thermostat"] as? [String: Any]
        let y = j["system"] as? [String: Any] ?? [:]
        let panels = y["panels"] as? [String: Any], inv = y["inverter"] as? [String: Any]
        let st = SolarStatus.items(j)
        List {
            Section("Data sources") {
                NavigationLink(value: "solaredge") {
                    SetRow(icon: "sun.max", title: "SolarEdge") {
                        HStack(spacing: 6) {
                            if s != nil { Circle().fill(Fmt.statusColor(ok ? (st?.level ?? "ok") : "bad")).frame(width: 8, height: 8) }
                            Text(ok ? "Signed in" : (s?["authTroubleSince"] as? String) != nil ? "Not answering" : (s?["needsConnect"] as? Bool ?? false) ? "Sign in again" : "Not set up")
                        }
                    }
                }
                NavigationLink(value: "hydro") { SetRow(icon: "bolt", title: "Toronto Hydro") { Text(bills.isEmpty ? "No bills" : "\(bills.count) bills") } }
                NavigationLink(value: "thermostat") {
                    SetRow(icon: "thermometer.medium", title: "ecobee thermostat") { Text((t?["to"] as? String).map { "to \(MonthMath.shortDay($0))" } ?? "Not added") }
                }
                if j["uploadToken"] as? String != nil || j["water"] is [String: Any] {
                    NavigationLink(value: "water") { SetRow(icon: "drop", title: "Rheem water heater") { Text(WaterLink.rowStatus(j)) } }
                }
            }
            if j["uploadToken"] as? String != nil {
                Section {
                    Button { importing = true } label: { SetRow(icon: "plus", title: "Add a bill or data file") { EmptyView() } }
                        .tint(.primary)
                } footer: {
                    Text(upStatus ?? "A Toronto Hydro bill PDF, a MyTorontoHydro spreadsheet or your ecobee thermostat's history, or a zip of any of them. Encrypted before it leaves your phone.")
                        .foregroundStyle(upBad ? Palette.bad : Color.secondary)
                }
            }
            if (panels != nil && inv != nil) || y["heating"] is [String: Any] {   // no empty "Your home" heading on a new setup
            Section("Your home") {
                if let panels, let inv {
                    NavigationLink(value: "system") {
                        SetRow(icon: "square.grid.3x2", title: "Solar system") {
                            Text("\((panels["count"] as? NSNumber)?.intValue ?? 0) panels · \(MonthMath.fmt((inv["dcKw"] as? NSNumber)?.doubleValue, 1)) kW")
                        }
                    }
                }
                if y["heating"] is [String: Any] { NavigationLink(value: "heating") { SetRow(icon: "house", title: "Heating and cooling") { Text("Heat pump") } } }
            }
            }
            Section {
                Toggle(isOn: $landscape) { SetRow(icon: "rectangle.landscape.rotate", title: "Landscape layout") { EmptyView() } }
                    .tint(SK.sunColor)
                Toggle(isOn: Binding(get: { liveOn }, set: { v in liveOn = v; SolarActivity.enabled = v; Task { if v { await model.refresh(force: true) } else { await SolarActivity.endAll() } } })) {
                    SetRow(icon: "sun.horizon", title: "Live Activity") { EmptyView() }
                }
                .tint(SK.sunColor)
                Toggle(isOn: Binding(get: { soundsOn }, set: { v in soundsOn = v; if v { Sound.fresh.play() } })) {
                    SetRow(icon: "speaker.wave.2", title: "Sounds") { EmptyView() }
                }
                .tint(SK.sunColor)
            } header: { Text("Display") } footer: { Text("On an iPhone turned sideways, Now and Month split into two columns. The Live Activity shows the live number on the Lock Screen and in the Dynamic Island while the sun is up; it starts when you open Solar after sunrise and ends at sunset. Sounds are soft piano notes for moments like fresh numbers, Sunny's answers and a problem with the system; they stay quiet when your iPhone is on silent.") }
            Section("App") {
                NavigationLink(value: "alerts") { SetRow(icon: "bell", title: "Alerts") { Text(Alerts.shared.on ? "On" : "Off") } }
                NavigationLink(value: "ask") { SetRow(icon: "bubble.left", title: "Sunny") { Text(SunnyEngine.appleStatus.ok && (SunnyEngine.chosen == .apple || (j["askKey"] as? String) == nil) ? "Apple Intelligence" : (j["askKey"] as? String)?.isEmpty == false ? "Claude" : "Not set up") } }
                NavigationLink(value: "security") { SetRow(icon: "lock", title: "Security") { Text("Sign in with Apple") } }
                NavigationLink(value: "export") { SetRow(icon: "tablecells", title: "Export data") { Text("Excel") } }
            }
            Section {
            } footer: {
                VStack(spacing: 4) {
                    Text("Solar \(Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "") (\(Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "")) · Built \(SK.iso(j["generated"] as? String).map { Fmt.timeOf($0) } ?? "")")
                    Text("Weather data by Open-Meteo.com. Sunrise and sunset are calculated for Parkdale.")
                }
                .frame(maxWidth: .infinity).multilineTextAlignment(.center)
            }
        }
        .refreshable { await model.pullRefresh() }
    }

    // a bill, a meter export, ecobee history or a zip: encrypted here, committed to data/inbox
    func upload(_ urls: [URL]) async {
        guard let token = model.json?["uploadToken"] as? String else { return }
        var sent = 0
        for url in urls {
            let ok = url.startAccessingSecurityScopedResource()
            defer { if ok { url.stopAccessingSecurityScopedResource() } }
            guard let data = try? Data(contentsOf: url) else { upStatus = "Couldn't read \(url.lastPathComponent)."; upBad = true; continue }
            let ext = url.pathExtension.lowercased()
            var kind: String? = ext == "pdf" ? "bill" : ["xlsx", "csv"].contains(ext) ? "meter" : ext == "zip" ? "zip" : nil
            if ext == "csv", let head = String(data: data.prefix(64), encoding: .utf8), head.replacingOccurrences(of: "\u{FEFF}", with: "").hasPrefix("#,Thermostat") { kind = "ecobee" }
            guard let kind else { upStatus = "\(url.lastPathComponent) isn't a bill, spreadsheet or zip."; upBad = true; continue }
            guard data.count <= (kind == "zip" ? 40 : 20) * 1024 * 1024 else { upStatus = "\(url.lastPathComponent) is too big."; upBad = true; continue }
            do {
                upStatus = "Encrypting…"; upBad = false
                var box = try SolarCrypto.seal(data)
                box["kind"] = kind; box["ext"] = ext
                upStatus = "Sending…"
                let what = kind == "bill" ? "bill" : kind == "ecobee" ? "thermostat file" : kind == "zip" ? "zip of files" : "meter file"
                try await GitHub.toInbox(box, kind: kind, message: "Add a \(what) from the app", token: token)
                sent += 1
                Sound.bill.play()
                upStatus = kind == "zip" ? "Sent. Everything in the zip will be in the app in a few minutes."
                    : kind == "bill" ? "Sent. The bill will be in the app in a few minutes."
                    : kind == "ecobee" ? "Sent. The heating history will be in the app in a few minutes."
                    : "Sent. The new readings will be in the app in a few minutes."
            } catch {
                upStatus = (error as? LocalizedError)?.errorDescription ?? "That didn't work. Pull down to refresh, then try again."; upBad = true
            }
        }
        if sent > 1, !upBad { upStatus = "Sent \(sent) files. They'll be in the app in a few minutes." }
    }
}

struct SetRow<V: View>: View {
    let icon: String, title: String
    @ViewBuilder let value: () -> V
    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: icon).font(.system(.subheadline, weight: .medium)).foregroundStyle(.white)
                .frame(width: 29, height: 29).background(SK.sunColor, in: RoundedRectangle(cornerRadius: 7))
            Text(title)
            Spacer()
            value().foregroundStyle(.secondary)
        }
    }
}

// MARK: - The pages

struct SettingsPage: View {
    let key: String
    let json: [String: Any]
    let onLock: () -> Void
    @State private var armed = false
    @State private var shown: String? = nil       // the passphrase, while it's on show in Security
    @State private var revealNote: String? = nil
    @State private var engine = SunnyEngine.chosen
    @State private var indoorOn = Indoor.on
    @State private var voiceName: String? = nil  // looked up off the main thread: the voice list can take seconds to load

    static let titles = ["solaredge": "SolarEdge", "hydro": "Toronto Hydro", "thermostat": "ecobee thermostat", "system": "Solar system",
                         "heating": "Heating and cooling", "water": "Rheem water heater", "alerts": "Alerts", "ask": "Sunny", "security": "Security", "export": "Export data"]

    var body: some View {
        List { content }
            .navigationTitle(SettingsPage.titles[key] ?? "")
            .navigationBarTitleDisplayMode(.large)
    }

    private func row(_ k: String, _ v: String, _ c: Color? = nil) -> some View {
        HStack(alignment: .firstTextBaseline) { Text(k); Spacer(minLength: 12); Text(v).foregroundStyle(c ?? Color.secondary).multilineTextAlignment(.trailing).monospacedDigit() }
    }
    private var n: (Any?) -> Double? { { ($0 as? NSNumber)?.doubleValue } }

    @ViewBuilder var content: some View {
        let s = json["solar"] as? [String: Any] ?? [:]
        let y = json["system"] as? [String: Any] ?? [:]
        let pv = y["private"] as? [String: Any] ?? [:]
        switch key {
        case "solaredge": solarEdge(s)
        case "water": WaterPage(json: json)
        case "hydro":
            let h = (json["hydro"] as? [String: Any] ?? [:]).keys.sorted()
            let bills = (json["bills"] as? [[String: Any]] ?? []).filter { ($0["preSolar"] as? Bool) != true }
            Section {
                row("Meter data", h.isEmpty ? "None yet" : Fmt.span(h.first!, h.last!))
                row("Bills", bills.isEmpty ? "None yet" : "\(bills.count) · \(MonthMath.date(String((bills.first?["to"] as? String ?? "").prefix(7)) + "-01", "MMM yyyy")) to \(MonthMath.date(String((bills.last?["to"] as? String ?? "").prefix(7)) + "-01", "MMM yyyy"))")
            } footer: { Text("Meter readings come from the spreadsheets you download from MyTorontoHydro. Add them, and bill PDFs, from Settings.") }
            let ups = Array((json["uploads"] as? [[String: Any]] ?? []).suffix(4).reversed())
            if !ups.isEmpty {
                Section("Files added lately") {
                    ForEach(Array(ups.enumerated()), id: \.offset) { _, x in
                        let kind = x["kind"] as? String, to = x["to"] as? String, from = x["from"] as? String
                        let what = kind == "bill" ? (to.map { "\(MonthMath.monthYear(String($0.prefix(7)))) bill" } ?? "A bill") : kind == "meter" ? "Meter file"
                            : kind == "thermostat" ? "Thermostat\(from.map { ", " + MonthMath.date(String($0.prefix(7)) + "-01", "MMM yyyy") } ?? "")" : (x["file"] as? String ?? "A file")
                        let res = x["result"] as? String
                        row(what, res == "added" ? "added" : res == "duplicate" ? "already in the app" : "not added\((x["note"] as? String).map { ": \($0)" } ?? "")",
                            res == "refused" ? Palette.bad : nil)
                    }
                }
            }
        case "thermostat":
            let t = json["thermostat"] as? [String: Any]
            Section {
                row("History", (t?["from"] as? String).flatMap { f in (t?["to"] as? String).map { Fmt.span(f, $0) } } ?? "None yet")
                if let d = t?["daily"] as? [String: Any] { row("Days", MonthMath.fmt(Double(d.count))) }
            } footer: { Text("From ecobee.com, open Home IQ or your thermostat's Download data and save a month as CSV, then add it from Settings. The heating section in Month uses it.") }
        case "system":
            let p = y["panels"] as? [String: Any] ?? [:], inv = y["inverter"] as? [String: Any] ?? [:]
            let opt = y["optimizers"] as? [String: Any], sh = y["shutdown"] as? [String: Any], meter = y["meter"] as? [String: Any]
            let strings = (p["strings"] as? [Int]) ?? []
            Section {
                if let c = p["count"] { row("Panels", "\(c) × \(p["model"] ?? ""), \(p["watts"] ?? "") W") }
                if strings.count > 1 { row("Wiring", "\(strings.count) strings, \(strings.dropLast().map(String.init).joined(separator: ", ")) and \(strings.last!) panels") }
                if let dc = n(inv["dcKw"]) { row("Size", "\(MonthMath.fmt(dc, 2)) kW of panels, \(MonthMath.fmt(n(inv["acKw"]))) kW inverter") }
                if let o = opt { row("Optimizers", "\(o["count"] ?? "") × \(o["model"] ?? "")") }
                row("Inverter", inv["model"] as? String ?? "–")
                if let x = pv["inverterSerial"] as? String { row("Inverter serial", x) }
                if let x = sh?["model"] as? String { row("Shutdown", x) }
                if let x = pv["switchSerial"] as? String { row("Switch serial", x) }
                if let m = meter?["model"] as? String { row("Meter", m + ((pv["meter"] as? String).map { " · \($0)" } ?? "")) }
                if let x = y["installer"] as? String { row("Installed by", x) }
            } footer: {
                VStack(alignment: .leading, spacing: 8) {
                    Text("In an emergency, turn \(sh?["where"] as? String ?? "the rapid shutdown switch") to Off. That shuts the panels down to a safe voltage.")
                    if let dc = n(inv["dcKw"]), let ac = n(inv["acKw"]), dc > ac {
                        Text("The panels can make \(MonthMath.fmt(dc, 1)) kW but the inverter tops out at \(MonthMath.fmt(ac)) kW, so on the brightest days output levels off at about \(MonthMath.fmt(ac)) kW. That's by design, not a fault.")
                    }
                }
            }
        case "heating": heating(y, pv)
        case "alerts":
            AlertsPage(json: json)
        case "export":
            ExportPage(json: json)
        case "ask":
            let count = ChatStore.load().count
            let apple = SunnyEngine.appleStatus, hasKey = (json["askKey"] as? String)?.isEmpty == false
            Section {
                if hasKey {
                    Picker("Answers from", selection: Binding(get: { engine }, set: { engine = $0; SunnyEngine.chosen = $0 })) {
                        ForEach(SunnyEngine.allCases) { Text($0.title).tag($0) }
                    }
                    .tint(SK.sunColor)
                } else {
                    row("Answers from", apple.ok ? "Apple Intelligence" : "Not set up")
                }
                row("Apple Intelligence", apple.note)
                Toggle("Inside temperature from Apple Home", isOn: Binding(get: { indoorOn }, set: { indoorOn = $0; Indoor.on = $0; if $0 { Indoor.shared.start() } }))
                    .tint(SK.sunColor)
                if indoorOn { row("Thermostat", Indoor.shared.access) }
                row("Saved conversations", count > 0 ? "\(count) on this phone" : "None")
                row("Voice", "Recognized on this iPhone, read aloud by \(voiceName ?? "the system voice")")
                    .task { if voiceName == nil { voiceName = await Task.detached(priority: .utility) { Voice.bestVoice()?.name }.value } }
            } footer: {
                Text((apple.ok && (engine == .apple || !hasKey)
                     ? "Sunny answers with Apple's model on this iPhone, so your questions and the data never leave it. It keeps answers short and doesn't draw charts. \(hasKey ? "If Apple's model can't answer, Sunny asks Claude instead, sending a summary of the app's data and the forecast." : "") Conversations stay on this phone."
                     : hasKey ? "Each question to Sunny sends Claude a summary of the app's data and the forecast, and Claude can answer with charts. Conversations stay on this phone. For the best voice, download Nathan in Settings, Accessibility, Spoken Content, Voices."
                     : "\(apple.note). Sunny can also use Claude: add an ANTHROPIC_API_KEY secret in GitHub.")
                     + " Sunny always knows the weather outside right now. With Apple Home on, it also reads the thermostat's live temperature, set point and whether it's heating, at the moment you ask. Your ecobee needs to be added to the Home app first.")
            }
            if count > 0 {
                Section { Button(armed ? "Tap again to delete all" : "Delete all conversations", role: .destructive) { if armed { ChatStore.save([]); armed = false } else { armed = true } } }
            }
        case "security":
            Section {
                row("Data", "Encrypted")
                row("Unlock", "Sign in with Apple")
                row("Passphrase", SharedVault.passphrase != nil ? "In this iPhone's keychain" : "Not entered")
            } footer: { Text("Everything Solar publishes is encrypted with your passphrase. This \(Bio.device) keeps it in its keychain, shared only with Solar's widgets, so the app opens without asking again. The \(Bio.device)'s own passcode is what protects it.") }
            if SharedVault.passphrase != nil || PreviewNow.on {
                Section {
                    if let p = shown {
                        Text(p).font(.system(.body, design: .monospaced)).textSelection(.enabled)
                            .onDisappear { shown = nil }
                        Button("Hide") { shown = nil }
                    } else {
                        Button("Show passphrase") { reveal() }
                    }
                } footer: {
                    Text(revealNote ?? (shown != nil ? "Hides again after a minute, or when you leave this page."
                                        : "Asks for Face ID or your passcode first. Use it to set up Solar on another device, like a Mac."))
                }
            }
            Section { Button("Sign out", role: .destructive, action: onLock) } footer: { Text("Solar stays signed in until you sign out here.") }
            Section {
                Button(armed ? "Tap again to forget it" : "Forget the passphrase on this iPhone", role: .destructive) {
                    if armed { SharedVault.passphrase = nil; armed = false; onLock() } else { armed = true }
                }
            } footer: { Text("Also signs you out; Solar asks for both next open, and widgets wait till then.") }
        default: EmptyView()
        }
    }

    /// Shows the passphrase only after Face ID, Touch ID or the passcode, and puts it away again after a minute
    private func reveal() {
        let c = LAContext()
        guard c.canEvaluatePolicy(.deviceOwnerAuthentication, error: nil) else {
            revealNote = "Set a passcode on this \(Bio.device) first; Solar won't show the passphrase on a device anyone can open."
            return
        }
        c.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: "Show your Solar passphrase") { ok, _ in
            Task { @MainActor in
                guard ok else { return }
                revealNote = nil
                shown = SharedVault.passphrase
                try? await Task.sleep(for: .seconds(60))
                shown = nil
            }
        }
    }

    @ViewBuilder func solarEdge(_ s: [String: Any]) -> some View {
        if let st = SolarStatus.items(json) {
            let linkOk = !(s["needsConnect"] as? Bool ?? false) && (s["authTroubleSince"] as? String) == nil && (s["connected"] as? Bool) != false
            let head = st.level == "bad" ? st.items.first { $0.level == "bad" }!.title : st.level == "warn" ? st.items.first { $0.level == "warn" }!.title
                : linkOk ? "Connected" : "Not connected"
            let sub = st.level == "ok" ? "Everything is working" : st.level == "unknown" ? "Waiting for the first check" : linkOk ? "Connected, but something needs a look" : "Not getting new numbers"
            let issues = st.items.filter { $0.level == "bad" || $0.level == "warn" }
            let lead = issues.first { $0.title == head }, rest = issues.filter { $0.title != head }
            let sun = SK.sun(SK.day(Date())), now = Date()
            Section {
                if let c = SolarStatus.chain(json) {
                    ChainView(links: c.links).padding(.vertical, 6)
                    Text(c.line).font(.system(.subheadline)).foregroundStyle(c.level == "bad" ? Palette.bad : .secondary)
                }
                ForEach(Array(rest.enumerated()), id: \.offset) { _, x in
                    HStack(alignment: .top, spacing: 10) {
                        Circle().fill(Fmt.statusColor(x.level)).frame(width: 8, height: 8).padding(.top, 6)
                        VStack(alignment: .leading, spacing: 2) { Text(x.title).fontWeight(.semibold); if !x.note.isEmpty { Text(x.note).font(.system(.subheadline)).foregroundStyle(.secondary) } }
                    }
                }
                if st.connect, let u = json["connectUrl"] as? String, let url = URL(string: u) {
                    Link("Connect SolarEdge", destination: url).fontWeight(.semibold).tint(SK.sunColor)
                    Button("Copy the sign-in link instead") { UIPasteboard.general.string = u }.tint(SK.sunColor)
                }
                if linkOk, let e = n(s["liveEvery"]) {
                    row("Checks SolarEdge", now > sun.rise && now < sun.set ? "About every \(MonthMath.fmt(e)) min until sunset" : "Every \(MonthMath.fmt(e)) min from sunrise at \(Fmt.clock(sun.rise))")
                }
                if let g = SK.iso(json["generated"] as? String) { row("App last updated", Fmt.ago(g)) }
                if let c = SK.iso(s["alertsChecked"] as? String) {
                    row("System alerts", st.items.contains { $0.level == "bad" && $0.title.localizedCaseInsensitiveContains("alert") } ? "Open" : "None · \(Fmt.ago(c))")
                }
            }
        }
        let eq = s["equipment"] as? [String: Any]
        Section {
            if let pk = n(s["peakKw"]) { row("System size", "\(MonthMath.fmt(pk, 2)) kW") }
            if let i = s["installed"] as? String { row("Installed", MonthMath.date(i, "MMMM d, yyyy")) }
            ForEach(Array((eq?["inverters"] as? [[String: Any]] ?? []).enumerated()), id: \.offset) { _, i in
                row("Inverter", i["model"] as? String ?? i["name"] as? String ?? "–")
                if let f = i["firmware"] as? String { row("Firmware", f) }
                if let c = i["communication"] as? String {
                    row("Connection", ["WIFI": "Wi-Fi", "ETHERNET": "Ethernet", "LAN": "Ethernet", "CELLULAR": "Cellular"][c.uppercased()] ?? c.capitalized)
                }
            }
            if let eq {
                let wired = (eq["inverters"] as? [[String: Any]] ?? []).reduce(0) { $0 + ((($1["optimizers"] as? NSNumber)?.intValue) ?? 0) }
                let models = Array(Set((eq["optimizerModels"] as? [String] ?? []).map { String($0.split(separator: "-").first ?? "") })).sorted()
                let count = wired > 0 ? wired : (eq["optimizers"] as? NSNumber)?.intValue
                if let count { row("Optimizers", "\(count)\(models.isEmpty ? "" : " · " + models.joined(separator: ", "))") }
            }
        } footer: {
            if s["error"] != nil && !(s["error"] is NSNull) { Text("The last refresh failed, so these are the previous numbers.") }
        }
        inverterReadings(s)
    }

    @ViewBuilder func inverterReadings(_ s: [String: Any]) -> some View {
        let inv = s["inverter"] as? [String: Any]
        let m = inv?["metrics"] as? [String: [String: Any]] ?? [:]
        let live = m.keys.filter { k in !((m[k]?["max"] as? NSNumber)?.doubleValue == 0 && (m[k]?["min"] as? NSNumber)?.doubleValue == 0) }.sorted()
        if !live.isEmpty {
            let pick = { (re: String) in live.first { $0.range(of: re, options: [.regularExpression, .caseInsensitive]) != nil } }
            let order = [pick("^power$|^ac.*power|activepower"), pick("mode|status|state"), pick("temp"), pick("^voltage$|^ac.*volt"), pick("^current$|^ac.*curr"),
                         pick("freq"), pick("dc.*power"), pick("dc.*volt"), pick("^energy$")].compactMap { $0 }
            var seen = Set<String>()
            let shown = (order + live).filter { seen.insert($0).inserted }.prefix(8)
            let labels = ["power": "Output", "energy": "Energy in the last hour", "voltage": "Grid voltage", "current": "Current", "frequency": "Grid frequency", "temperature": "Temperature"]
            let units = ["C": "°C", "CELSIUS": "°C", "W": " W", "WATT": " W", "V": " V", "VOLT": " V", "HZ": " Hz", "HERTZ": " Hz", "A": " A", "AMPERE": " A", "WH": " Wh", "KWH": " kWh"]
            let modes = ["MPPT": "Producing", "SLEEPING": "Sleeping", "NIGHT": "Night", "NIGHT_MODE": "Night", "THROTTLED": "Limited", "FAULT": "Fault", "STARTING": "Starting up",
                         "OFF": "Off", "SHUTTING_DOWN": "Shutting down", "STANDBY": "Standby", "LOCKED": "Locked"]
            Section {
                ForEach(Array(shown), id: \.self) { k in
                    let x = m[k] ?? [:]
                    let u = "\(x["unit"] ?? "")".uppercased()
                    let unit = units[u] ?? ((x["unit"] as? String).map { " " + $0.lowercased() } ?? "")
                    let v: String = (x["latest"] as? NSNumber).map { MonthMath.fmt($0.doubleValue, abs($0.doubleValue) < 100 ? 1 : 0) + unit }
                        ?? modes["\(x["latest"] ?? "")".uppercased()] ?? "\(x["latest"] ?? "–")".replacingOccurrences(of: "_", with: " ").lowercased().capitalized
                    let pretty = k.replacingOccurrences(of: "([a-z])([A-Z])", with: "$1 $2", options: .regularExpression).capitalized
                    row(labels[k] ?? pretty, v)
                }
            } header: { Text("Inverter readings") } footer: {
                Text("Hourly from SolarEdge\(SK.iso(inv?["at"] as? String).map { ", last at \(Fmt.timeOf($0))" } ?? "").")
            }
        }
    }

    @ViewBuilder func heating(_ y: [String: Any], _ pv: [String: Any]) -> some View {
        if let h = y["heating"] as? [String: Any] {
            let ah = h["airHandler"] as? [String: Any] ?? [:], bk = h["backupHeat"] as? [String: Any] ?? [:], ou = h["outdoorUnit"] as? [String: Any] ?? [:]
            let short = { (x: Any?) in ("\(x ?? "")").replacingOccurrences(of: "^Bosch\\s+", with: "", options: .regularExpression) }
            Section("Heat pump") {
                row("Make", "Bosch")
                if let s = h["size"] as? String { row("Size", s) }
                if let th = h["thermostat"], !(th is NSNull) { row("Thermostat", "ecobee") }
                if let r = ah["refrigerant"] as? String { row("Refrigerant", r) }
            }
            Section {
                row("Make", "Bosch")
                row("Model", ou["model"] as? String != nil ? short(ou["model"]) : "Not added yet")
                if let p = ou["part"] as? String { row("Part number", p) }
                if let s = pv["outdoorUnitSerial"] as? String { row("Serial", s) }
                if let c = ou["compressor"] as? String { row("Compressor", c.replacingOccurrences(of: " rotary, ", with: ", ").replacingOccurrences(of: " to ", with: "–").replacingOccurrences(of: " capacity", with: "")) }
                let rated = [(ou["seer2"] as? String).map { "SEER2 \($0.replacingOccurrences(of: " to ", with: "–"))" }, (ou["hspf2"] as? String).map { "HSPF2 \($0.replacingOccurrences(of: " to ", with: "–"))" }].compactMap { $0 }
                if !rated.isEmpty { row("Rated", rated.joined(separator: " · ")) }
            } header: { Text("Outdoor unit") } footer: { if let c = ou["heatingCapacity"] as? String { Text(c) } }
            Section("Air handler") {
                row("Make", "Bosch")
                if ah["model"] as? String != nil { row("Model", short(ah["model"])) }
                if let p = ah["part"] as? String { row("Part number", p) }
                if let s = pv["airHandlerSerial"] as? String { row("Serial", s) }
                if let p = ah["power"] as? String { row("Blower", p.replacingOccurrences(of: "^.*?,\\s*", with: "", options: .regularExpression).replacingOccurrences(of: " blower", with: "")) }
            }
            Section {
                row("Make", "Bosch")
                row("Kind", "Electric")
                if let kw = n(bk["kw"]) { row("Size", "\((bk["estimated"] as? Bool) == true ? "About " : "")\(MonthMath.fmt(kw, 1)) kW") }
            } header: { Text("Backup heat") } footer: { if let note = bk["note"] as? String { Text(note) } }
        } else {
            Text("No heating details yet.").foregroundStyle(.secondary)
        }
    }
}
