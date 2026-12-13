import SwiftUI
import AppKit

// Solar for the Mac. A SwiftUI app that runs on macOS 12 (Monterey) and later, on Intel and Apple
// silicon. It opens the same encrypted data.json as the other apps with the same passphrase, kept
// in the Mac's keychain, and shares their model code (ios/Solar/Model, WidgetData.swift).

enum MacTab: String, CaseIterable {
    case now, month, history
    var title: String { rawValue.prefix(1).uppercased() + rawValue.dropFirst() }
    var symbol: String { self == .now ? "sun.max" : self == .month ? "calendar" : "chart.bar" }
}

@MainActor
final class MacState: ObservableObject {
    static let shared = MacState()
    @Published var tab: MacTab = .now
    @Published var unlocked: Bool
    @Published var selectedDay: String?
    @Published var historyKind = 0
    @Published var days: [Snapshot.Day] = []
    let model: NowModel

    init() {
        if MacPreview.on {
            model = MacPreview.model()
            unlocked = true
            days = Snapshot.sample.days
        } else {
            model = NowModel()
            unlocked = SharedVault.passphrase != nil
            days = Snapshot.cached()?.days ?? []
        }
    }

    func refresh(force: Bool = false) async {
        guard unlocked else { return }
        await model.refresh(force: force)
        if !MacPreview.on, let d = Snapshot.cached()?.days { days = d }
    }

    func openMonth(_ ym: String) {
        model.selectedMonth = ym
        selectedDay = nil
        tab = .month
    }

    func signOut() {
        SharedVault.passphrase = nil
        model.data = nil
        model.json = nil
        unlocked = false
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationDidFinishLaunching(_ notification: Notification) {
        if let dir = MacPreview.shotsDir { Task { @MainActor in await MacPreview.photograph(into: dir) } }
    }
}

@main
struct SolarMacApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @ObservedObject private var state = MacState.shared

    var body: some Scene {
        WindowGroup {
            RootView(state: state)
                .frame(minWidth: 960, minHeight: 620)
        }
        .windowStyle(.hiddenTitleBar)
        .commands {
            CommandGroup(replacing: .newItem) { }
            CommandMenu("Go") {
                Button("Now") { state.tab = .now }.keyboardShortcut("1")
                Button("Month") { state.tab = .month }.keyboardShortcut("2")
                Button("History") { state.tab = .history }.keyboardShortcut("3")
                Divider()
                Button("Refresh") { Task { await state.refresh(force: true) } }.keyboardShortcut("r")
            }
        }
        Settings { MacSettings(state: state) }
    }
}

struct RootView: View {
    @ObservedObject var state: MacState
    var body: some View {
        Group {
            if state.unlocked { MainView(state: state, model: state.model) } else { UnlockView(state: state) }
        }
        .background(Color(nsColor: .textBackgroundColor))
        .ignoresSafeArea()
    }
}

struct MainView: View {
    @ObservedObject var state: MacState
    @ObservedObject var model: NowModel

    var body: some View {
        HStack(spacing: 0) {
            MacSidebar(state: state, model: model).frame(width: 208)
            Rectangle().fill(Palette.rule).frame(width: 1)
            page.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .task {
            await state.refresh(force: true)
            // keep the numbers current while the window is open; the build updates them every 10 to 15 minutes
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 300_000_000_000)
                await state.refresh(force: true)
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            Task { await state.refresh() }
        }
    }

    @ViewBuilder private var page: some View {
        if model.data == nil && model.db == nil {
            VStack(spacing: 12) {
                if model.failed {
                    Text("Solar can't reach your numbers right now.").foregroundColor(.secondary)
                    Button("Try again") { Task { await state.refresh(force: true) } }
                } else {
                    ProgressView()
                }
            }
        } else {
            switch state.tab {
            case .now: MacNow(state: state, model: model)
            case .month: MacMonth(state: state, model: model)
            case .history: MacHistory(state: state, model: model)
            }
        }
    }
}

struct MacSidebar: View {
    @ObservedObject var state: MacState
    @ObservedObject var model: NowModel

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text("Solar").font(.system(size: 11, weight: .semibold)).foregroundColor(.secondary).padding(.leading, 10).padding(.bottom, 6)
            ForEach(MacTab.allCases, id: \.self) { t in
                Button { state.tab = t } label: {
                    HStack(spacing: 8) {
                        Image(systemName: t.symbol).font(.system(size: 14, weight: .medium))
                            .foregroundColor(state.tab == t ? SK.sunColor : Color.primary).frame(width: 20)
                        Text(t.title).font(.system(size: 14, weight: state.tab == t ? .semibold : .regular))
                        Spacer()
                    }
                    .padding(.horizontal, 10).padding(.vertical, 7)
                    .background(RoundedRectangle(cornerRadius: 7).fill(state.tab == t ? Color.primary.opacity(0.09) : Color.clear))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            Spacer()
            if let d = model.data {
                MacRule().padding(.bottom, 10)
                HStack(alignment: .top, spacing: 8) {
                    Circle().fill(Fmt.statusColor(d.status.level)).frame(width: 9, height: 9).padding(.top, 4)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(d.status.label).font(.system(size: 12)).fixedSize(horizontal: false, vertical: true)
                        if let u = d.updated { Text("Updated \(Fmt.ago(u))").font(.system(size: 12)).foregroundColor(.secondary) }
                    }
                }
                .padding(.horizontal, 10)
            }
        }
        .padding(.horizontal, 10).padding(.top, 52).padding(.bottom, 16)
        .background(SidebarMaterial())
    }
}

// MARK: - Unlocking

struct UnlockView: View {
    @ObservedObject var state: MacState
    @State private var passphrase = ""
    @State private var checking = false
    @State private var wrong = false

    var body: some View {
        VStack(spacing: 14) {
            SunMark().frame(width: 72, height: 72)
            Text("Solar").font(.system(size: 30, weight: .medium))
            Text("Enter your passphrase once. It's kept in this Mac's keychain.")
                .font(.system(size: 13)).foregroundColor(.secondary)
            SecureField("Passphrase", text: $passphrase)
                .textFieldStyle(.roundedBorder).frame(width: 280)
                .onSubmit { unlock() }
            HStack(spacing: 10) {
                Button("Unlock") { unlock() }
                    .keyboardShortcut(.defaultAction)
                    .disabled(passphrase.isEmpty || checking)
                if checking { ProgressView().controlSize(.small) }
            }
            Text(wrong ? "That passphrase didn't open your data, or Solar couldn't reach it. Check it and try again." : " ")
                .font(.system(size: 12)).foregroundColor(Palette.bad)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func unlock() {
        guard !passphrase.isEmpty, !checking else { return }
        checking = true; wrong = false
        let p = passphrase
        Task {
            let ok = await SolarCrypto.adopt(passphrase: p)
            checking = false
            if ok {
                passphrase = ""
                state.unlocked = true
                Sound.unlock.play()
                await state.refresh(force: true)
            } else {
                wrong = true
            }
        }
    }
}

/// The app's mark: half a sun on a line
struct SunMark: View {
    var body: some View {
        Canvas { ctx, size in
            let w = size.width, y = size.height * 0.63
            var sun = Path()
            sun.addArc(center: CGPoint(x: w / 2, y: y), radius: w * 0.23, startAngle: .degrees(180), endAngle: .degrees(0), clockwise: false)
            sun.closeSubpath()
            ctx.fill(sun, with: .color(SK.sunColor))
            var line = Path(); line.move(to: CGPoint(x: w * 0.16, y: y)); line.addLine(to: CGPoint(x: w * 0.84, y: y))
            ctx.stroke(line, with: .color(.primary), style: StrokeStyle(lineWidth: w * 0.05, lineCap: .round))
        }
    }
}

// MARK: - Settings (Solar › Settings)

struct MacSettings: View {
    @ObservedObject var state: MacState
    @AppStorage("sounds") private var sounds = true

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Toggle("Sounds", isOn: $sounds)
            MacRule()
            Text("Your data is opened with the passphrase kept in this Mac's keychain. Signing out removes it from this Mac only.")
                .font(.system(size: 12)).foregroundColor(.secondary).fixedSize(horizontal: false, vertical: true)
            Button("Sign Out") { state.signOut() }.disabled(!state.unlocked || MacPreview.on)
            MacRule()
            Text("Solar \(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "")")
                .font(.system(size: 12)).foregroundColor(.secondary)
        }
        .padding(20).frame(width: 380)
    }
}

// MARK: - Sample numbers, for screenshots

/// Debug builds only: launched with -preview, the app shows the bundled sample data with no lock.
/// With SOLAR_SHOTS=<folder> in the environment it also saves a picture of each screen there and quits.
enum MacPreview {
    static var on: Bool {
        #if DEBUG
        return ProcessInfo.processInfo.arguments.contains("-preview")
        #else
        return false
        #endif
    }
    static var shotsDir: String? {
        // from the environment, not an argument: AppKit takes a path argument for a file to open
        guard on, let d = ProcessInfo.processInfo.environment["SOLAR_SHOTS"], !d.isEmpty else { return nil }
        return d
    }

    @MainActor static func model() -> NowModel {
        let m = NowModel(cached: false)
        let s = Snapshot.sample
        m.data = NowData(day: SK.day(Date()), nowKw: s.nowKw, todayKwh: s.todayKwh, fresh: true, offline: false, updated: Date().addingTimeInterval(-300),
                         peakKw: 7.74, acKw: 6, month: 138.2, year: 3452, lifetime: 14828, since: "2023", curve: s.curve, expected: 11,
                         lat: 43.64, lon: -79.43, weather: s.weather, tomorrow: (0, 4, -2), status: ("ok", "System normal"))
        m.preview = true
        if let u = Bundle.main.url(forResource: "sample-data", withExtension: "json"), let d = try? Data(contentsOf: u),
           var j = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] {
            // the sample was made on one day; move its last reading to five minutes ago
            if var sol = j["solar"] as? [String: Any] {
                let f = ISO8601DateFormatter(); f.timeZone = SolarConfig.tz
                sol["updated"] = f.string(from: Date().addingTimeInterval(-300)); sol["todayDate"] = SK.day(Date())
                j["solar"] = sol
            }
            PreviewData.waterToday(&j)
            m.json = j
            if let st = SolarStatus.items(j) { m.data?.status = (st.level, st.items.map(\.title).joined(separator: ", ")) }
        }
        return m
    }

    @MainActor static func photograph(into dir: String) async {
        let state = MacState.shared
        let pause = { (s: Double) async in try? await Task.sleep(nanoseconds: UInt64(s * 1_000_000_000)) }
        let say = { (t: String) in FileHandle.standardError.write(Data(("shots: " + t + "\n").utf8)) }
        // its own window, so the pictures don't depend on what the system decided to open
        let size = NSSize(width: 1180, height: 780)
        let host = NSHostingView(rootView: RootView(state: state).frame(width: size.width, height: size.height))
        let window: NSWindow? = NSWindow(contentRect: NSRect(origin: .zero, size: size), styleMask: [.titled, .fullSizeContentView], backing: .buffered, defer: false)
        window?.titlebarAppearsTransparent = true
        window?.contentView = host
        window?.orderFrontRegardless()
        say("windows \(NSApp.windows.count)")
        await pause(2.5)
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        let latest = state.model.db?.defaultMonth
        let steps: [(String, () -> Void)] = [
            ("now", { state.tab = .now }),
            ("month", { state.tab = .month }),
            ("day", { if let ym = latest { state.selectedDay = ym + "-27" } }),
            ("history-cost", { state.selectedDay = nil; state.tab = .history; state.historyKind = 0 }),
            ("history-energy", { state.historyKind = 1 }),
        ]
        for mode in ["light", "dark"] {
            NSApp.appearance = NSAppearance(named: mode == "dark" ? .darkAqua : .aqua)
            for (name, go) in steps {
                go()
                await pause(1.2)
                say("\(name)-\(mode) \(snap("\(dir)/\(name)-\(mode).png", window) ? "saved" : "not saved")")
            }
        }
        NSApp.terminate(nil)
    }

    @MainActor private static func snap(_ path: String, _ window: NSWindow?) -> Bool {
        guard let v = window?.contentView, v.bounds.width > 0, let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds) else { return false }
        v.cacheDisplay(in: v.bounds, to: rep)
        guard let png = rep.representation(using: .png, properties: [:]) else { return false }
        return (try? png.write(to: URL(fileURLWithPath: path))) != nil
    }
}
