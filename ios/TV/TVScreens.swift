import SwiftUI

// The five Apple TV screens, laid out for a 1920 by 1080 screen read from across the room.
// Numbers come from the same SolarDB arithmetic as the iPhone.

private let pad: CGFloat = 90

// MARK: - Now

struct TVNow: View {
    @ObservedObject var model: NowModel
    let go: (SolarTab) -> Void

    var body: some View {
        if let d = model.data {
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 18) {
                    Text(MonthMath.date(d.day, "EEEE, MMMM d")).font(.system(size: 31, weight: .medium)).foregroundStyle(.secondary)
                    if let w = d.weather, let t = w.temp {
                        Image(systemName: SK.symbol(w.code, day: (w.isDay ?? 1) == 1)).font(.system(size: 29))
                            .symbolRenderingMode(.multicolor)
                        Text("\(iInt(t.rounded()))° \(describe(w.code).lowercased())").font(.system(size: 31)).foregroundStyle(.secondary)
                    }
                    if waterTile(d.day) != nil, let tm = d.tomorrow {
                        Text("· tomorrow \(describe(tm.code).lowercased())\(tm.hi.map { ", \(iInt($0.rounded()))°" } ?? "")").font(.system(size: 31)).foregroundStyle(.secondary)
                    }
                }
                HStack(alignment: .firstTextBaseline, spacing: 18) {
                    Text(SK.kw(d.nowKw)).font(.system(size: 190, weight: .bold)).monospacedDigit().tracking(-4)
                    Text("kW now").font(.system(size: 46, weight: .semibold)).foregroundStyle(.secondary)
                    Spacer()
                    VStack(alignment: .trailing, spacing: 4) {
                        Text("\(SK.kwh(d.todayKwh)) kWh").font(.system(size: 64, weight: .semibold)).foregroundStyle(SK.sunColor).monospacedDigit()
                        Text(d.expected.map { "today, of \(SK.kwh($0)) expected" } ?? "today").font(.system(size: 27)).foregroundStyle(.secondary)
                    }
                }
                TVDayCurve(curve: d.curve, expected: d.expected, lat: d.lat, lon: d.lon, day: d.day)
                    .frame(height: 300).padding(.top, 10)
                HStack(spacing: 40) {
                    TVTile(title: "Today", value: "\(SK.kwh(d.todayKwh)) kWh", sub: d.expected.map { "\(MonthMath.pct(d.todayKwh, $0))% of expected" } ?? "") { go(.now) }
                    TVTile(title: "\(MonthMath.monthName(String(d.day.prefix(7)))) so far", value: "\(MonthMath.kwh(d.month)) kWh", sub: "Open the month") { go(.month) }
                    TVTile(title: "This year", value: "\(MonthMath.kwh(d.year)) kWh", sub: "\(MonthMath.kwh(d.lifetime)) kWh since \(d.since)") { go(.history) }
                    if let hot = waterTile(d.day) {
                        // with a Rheem water heater connected it takes the fourth tile; tomorrow moves up beside the weather
                        TVTile(title: "Hot water today", value: hot.value, sub: hot.sub) { go(.month) }
                    } else {
                        TVTile(title: "Tomorrow", value: tomorrowValue(d), sub: d.tomorrow.map { t in
                            [t.hi.map { "H \(iInt($0.rounded()))°" }, t.lo.map { "L \(iInt($0.rounded()))°" }].compactMap { $0 }.joined(separator: "  ") } ?? "") { go(.ask) }
                    }
                }
                .padding(.top, 34)
            }
            .padding(.horizontal, pad).padding(.top, 20)
        } else if model.failed {
            // without this the Apple TV showed a spinner for ever when it couldn't get the numbers
            VStack(spacing: 18) {
                Text("Can't reach your solar data").font(.system(size: 46, weight: .semibold))
                Text("Check that this Apple TV is online. Solar tries again every 30 seconds.").font(.system(size: 29)).foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            ProgressView().scaleEffect(2)
        }
    }

    /// Today's hot water energy, once the heater is connected and has reported
    func waterTile(_ day: String) -> (value: String, sub: String)? {
        guard let db = model.db, let w = db.water, (w["connected"] as? Bool) == true, (w["daily"] as? [String: Any])?.isEmpty == false else { return nil }
        var sub: [String] = []
        if (w["status"] as? String ?? "") != "ok" { sub.append("not answering") }
        else if (w["running"] as? Bool) == true { sub.append("heating now") }
        if let s = (db.waterDay(day)?["sun"] as? NSNumber)?.doubleValue, s >= 0.05 { sub.append("\(MonthMath.kwh(s)) from solar") }
        return ("\(MonthMath.kwh(db.waterKwh(day) ?? 0)) kWh", sub.joined(separator: " · "))
    }

    func tomorrowValue(_ d: NowData) -> String {
        guard let t = d.tomorrow else { return "–" }
        return describe(t.code)
    }
}

struct TVTile: View {
    let title: String, value: String, sub: String
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 8) {
                Text(title).font(.system(size: 25, weight: .medium)).foregroundStyle(.secondary)
                Text(value).font(.system(size: 44, weight: .semibold)).monospacedDigit().lineLimit(1).minimumScaleFactor(0.6)
                Text(sub).font(.system(size: 22)).foregroundStyle(.secondary).lineLimit(1)
            }
            .frame(width: 330, height: 170, alignment: .leading)
            .padding(.horizontal, 26)
        }
        .buttonStyle(.card)
    }
}

/// Today's output against the expected dashed curve, from sunrise to sunset
struct TVDayCurve: View {
    let curve: [[Double]]
    let expected: Double?
    let lat: Double, lon: Double, day: String

    var body: some View {
        Canvas { ctx, size in
            let (rise, set) = SK.sun(day, lat: lat, lon: lon)
            var cal = Calendar(identifier: .gregorian); cal.timeZone = SolarConfig.tz
            let h0 = Double(cal.component(.hour, from: rise)) + Double(cal.component(.minute, from: rise)) / 60
            let h1 = Double(cal.component(.hour, from: set)) + Double(cal.component(.minute, from: set)) / 60
            let pts = curve.filter { $0.count > 1 }
            let peak = max(pts.map { $0[1] }.max() ?? 1, (expected ?? 0) / max(1, (h1 - h0)) * 1.6, 0.5)
            let W = size.width, H = size.height - 30
            let X = { (h: Double) in CGFloat((h - h0) / max(0.1, h1 - h0)) * W }
            let Y = { (v: Double) in H - CGFloat(v / peak) * H * 0.92 }
            // expected: a sine-shaped day holding the expected total
            if let e = expected, e > 0 {
                let len = h1 - h0, top = e * Double.pi / (2 * len)
                var p = Path()
                for i in 0...60 {
                    let h = h0 + len * Double(i) / 60, v = top * sin(Double.pi * Double(i) / 60)
                    let pt = CGPoint(x: X(h), y: Y(v))
                    if i == 0 { p.move(to: pt) } else { p.addLine(to: pt) }
                }
                ctx.stroke(p, with: .color(.white.opacity(0.35)), style: StrokeStyle(lineWidth: 2, dash: [6, 8]))
            }
            if pts.count > 1 {
                var line = Path(), area = Path()
                area.move(to: CGPoint(x: X(pts[0][0]), y: Y(0)))
                for (i, p) in pts.enumerated() {
                    let c = CGPoint(x: X(p[0]), y: Y(p[1]))
                    if i == 0 { line.move(to: c) } else { line.addLine(to: c) }
                    area.addLine(to: c)
                }
                area.addLine(to: CGPoint(x: X(pts[pts.count - 1][0]), y: Y(0))); area.closeSubpath()
                ctx.fill(area, with: .color(SK.sunColor.opacity(0.22)))
                ctx.stroke(line, with: .color(SK.sunColor), lineWidth: 5)
            }
            var base = Path(); base.move(to: CGPoint(x: 0, y: Y(0))); base.addLine(to: CGPoint(x: W, y: Y(0)))
            ctx.stroke(base, with: .color(.white.opacity(0.2)), lineWidth: 1)
            ctx.draw(Text(SK.clockAmPm(rise)).font(.system(size: 22)).foregroundStyle(.secondary), at: CGPoint(x: 0, y: size.height - 4), anchor: .bottomLeading)
            ctx.draw(Text(SK.clockAmPm(set)).font(.system(size: 22)).foregroundStyle(.secondary), at: CGPoint(x: W, y: size.height - 4), anchor: .bottomTrailing)
        }
    }
}

// MARK: - Month

struct TVMonth: View {
    @ObservedObject var model: NowModel
    @State private var focusedDay: String?

    var body: some View {
        if let db = model.db, let ym = model.selectedMonth ?? db.defaultMonth {
            let months = db.months
            let i = months.firstIndex(of: ym)
            let days = db.monthDays(ym)
            let grid = db.num(ym, "grid"), saved = db.num(ym, "saved"), without = db.num(ym, "without")
            VStack(alignment: .leading, spacing: 0) {
                // the month, with buttons for the ones either side; left and right on the chart move between days
                HStack(alignment: .center, spacing: 30) {
                    Text(MonthMath.monthYear(ym)).font(.system(size: 64, weight: .bold))
                    Spacer()
                    if let i, i > 0 {
                        Button { model.selectedMonth = months[i - 1]; focusedDay = nil } label: {
                            Label(MonthMath.date(months[i - 1] + "-01", "MMMM"), systemImage: "chevron.left").font(.system(size: 26, weight: .medium))
                        }
                        .accessibilityIdentifier("prevMonth")
                    }
                    if let i, i < months.count - 1 {
                        Button { model.selectedMonth = months[i + 1]; focusedDay = nil } label: {
                            Label(MonthMath.date(months[i + 1] + "-01", "MMMM"), systemImage: "chevron.right").font(.system(size: 26, weight: .medium))
                                .labelStyle(TrailingIcon())
                        }
                        .accessibilityIdentifier("nextMonth")
                    }
                }
                .focusSection()   // up from anywhere on the chart reaches the month buttons
                HStack(alignment: .top, spacing: 90) {
                    TVBig(label: "Paid to the grid", value: grid.map { MonthMath.dollars($0) } ?? "–")
                    TVBig(label: "Saved by solar", value: saved.map { MonthMath.dollars($0) } ?? "–", color: SK.sunColor)
                    if let w = without, w > 0 {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("Without solar").font(.system(size: 27, weight: .medium)).foregroundStyle(.secondary)
                            Text(MonthMath.dollars(w)).font(.system(size: 76, weight: .semibold)).foregroundStyle(.secondary).monospacedDigit().lineLimit(1).fixedSize()
                        }
                    }
                    Spacer(minLength: 0)
                    TVDayReadout(day: days.first { $0.d == focusedDay })
                }
                .padding(.top, 20)
                TVDayBars(days: days, focused: $focusedDay).frame(height: 400).padding(.top, 28)
            }
            .padding(.horizontal, pad).padding(.top, 20)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        } else if model.db != nil || model.failed {
            // a new setup has no months yet; this used to be a spinner that never stopped
            Text(model.failed ? "Can't reach your solar data" : "No months to show yet").font(.system(size: 40, weight: .medium)).foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            ProgressView().scaleEffect(2)
        }
    }
}

private struct TrailingIcon: LabelStyle {
    func makeBody(configuration: Configuration) -> some View { HStack(spacing: 10) { configuration.title; configuration.icon } }
}

/// The day the remote is on, large enough to read from the couch
struct TVDayReadout: View {
    let day: SolarDB.Day?
    var body: some View {
        VStack(alignment: .trailing, spacing: 6) {
            if let r = day {
                Text(MonthMath.date(r.d, "EEEE, MMMM d")).font(.system(size: 27, weight: .medium)).foregroundStyle(.secondary)
                Text(r.prod.map { "\(MonthMath.kwh($0)) kWh solar" } ?? "No solar reading").font(.system(size: 44, weight: .semibold)).foregroundStyle(SK.sunColor)
                Text([r.imp.map { "\(MonthMath.kwh($0)) from the grid" }, r.home.map { "\(MonthMath.kwh($0)) used in all" }].compactMap { $0 }.joined(separator: " · "))
                    .font(.system(size: 25)).foregroundStyle(.secondary)
            } else {
                Text("Move down to the chart to see a day").font(.system(size: 25)).foregroundStyle(.secondary)
            }
        }
        .frame(width: 560, alignment: .trailing)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("dayReadout")
    }
}

struct TVBig: View {
    let label: String, value: String
    var color: Color = .primary
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(label).font(.system(size: 27, weight: .medium)).foregroundStyle(.secondary)
            Text(value).font(.system(size: 76, weight: .semibold)).foregroundStyle(color).monospacedDigit()
                .lineLimit(1).fixedSize()   // "$2,837" used to break onto two lines
        }
    }
}

/// Grid and solar per day. Each day is a full-height column, so the remote lands on it easily,
/// and only days that have happened take focus. The one in focus is lit and read out above.
struct TVDayBars: View {
    let days: [SolarDB.Day]
    @Binding var focused: String?
    @FocusState private var focus: String?

    var body: some View {
        let today = SK.day(Date())
        let mx = max(1, days.map { ($0.imp ?? 0) + ($0.selfUse ?? $0.prod ?? 0) }.max() ?? 1)
        let start = days.last { $0.d <= today && ($0.prod != nil || $0.imp != nil) }?.d ?? days.last { $0.d <= today }?.d
        HStack(alignment: .bottom, spacing: 4) {
            ForEach(days, id: \.d) { r in
                let g = r.imp ?? 0, s = r.selfUse ?? r.prod ?? 0, on = focus == r.d, past = r.d <= today
                VStack(spacing: 8) {
                    Spacer(minLength: 0)
                    VStack(spacing: 0) {
                        Rectangle().fill(SK.sunColor).frame(height: 320 * CGFloat(s / mx))
                        Rectangle().fill(Color.white.opacity(0.75)).frame(height: 320 * CGFloat(g / mx))
                    }
                    .frame(maxWidth: .infinity)
                    .clipShape(RoundedRectangle(cornerRadius: 3))
                    .opacity(focus == nil || on ? 1 : 0.5)
                    Text(String(Int(r.d.suffix(2)) ?? 0))
                        .font(.system(size: on ? 22 : 18, weight: on ? .bold : .regular)).foregroundStyle(on ? .primary : .secondary)
                }
                .padding(.horizontal, 3).padding(.vertical, 8)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(RoundedRectangle(cornerRadius: 10).fill(Color.white.opacity(on ? 0.16 : 0)))
                .contentShape(Rectangle())
                .focusable(past)
                .focused($focus, equals: r.d)
                .accessibilityIdentifier("day-\(r.d)")
                .animation(.easeOut(duration: 0.12), value: on)
            }
        }
        .focusSection()
        .defaultFocus($focus, start)
        .onChange(of: focus) { _, v in focused = v }
    }
}

// MARK: - History

struct TVHistory: View {
    @ObservedObject var model: NowModel
    let openMonth: (String) -> Void
    @State private var view = ProcessInfo.processInfo.arguments.contains("-tvClimate") ? "climate"
        : ProcessInfo.processInfo.arguments.contains("-tvEnergy") ? "energy" : "cost"

    var body: some View {
        if let db = model.db {
            // pinned to the top, so the title, the switch and the rows stay put whichever view is showing
            VStack(alignment: .leading, spacing: 0) {
                HStack {
                    Text("History").font(.system(size: 64, weight: .bold))
                    Spacer()
                    Picker("Show", selection: $view) {
                        Text("Cost").tag("cost")
                        Text("Energy").tag("energy")
                        if db.hasClimate { Text("Climate").tag("climate") }
                    }
                    .pickerStyle(.segmented).frame(width: 640)
                }
                .frame(height: 84)
                if view == "climate" { TVClimate(db: db).padding(.top, 30) } else { TVYears(db: db, energy: view == "energy").padding(.top, 30) }
            }
            .padding(.horizontal, pad).padding(.top, 20)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        } else if model.failed {
            Text("Can't reach your solar data").font(.system(size: 40, weight: .medium)).foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            ProgressView().scaleEffect(2)
        }
    }
}

/// Each year a row of twelve months on one scale; this year's months still to come show last
/// year's figure as a dashed outline.
struct TVYears: View {
    let db: SolarDB
    let energy: Bool

    var body: some View {
        let pm = db.prodByMonth(), ytot = db.yearTotals()
        let years = Array((energy ? Set(pm.keys.map { String($0.prefix(4)) }).sorted() : ytot.keys.sorted()).reversed().prefix(4))
        let val = { (ym: String) -> Double? in
            if energy { return pm[ym] }
            guard db.money[ym] != nil else { return nil }
            return (db.num(ym, "grid") ?? 0) + max(0, db.num(ym, "saved") ?? 0)
        }
        let mx = max(1, years.flatMap { y in (1...12).compactMap { val(String(format: "%@-%02d", y, $0)) } }.max() ?? 1)
        let cur = String(SK.day(Date()).prefix(7))
        VStack(alignment: .leading, spacing: 26) {
            HStack(spacing: 26) {
                if energy { TVKey(color: SK.sunColor, text: "Generated, kWh") } else { TVKey(color: .white.opacity(0.75), text: "Paid to the grid"); TVKey(color: SK.sunColor, text: "Saved by solar") }
            }
            .frame(height: 30)
            ForEach(years, id: \.self) { y in
                HStack(alignment: .bottom, spacing: 24) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(y).font(.system(size: 30, weight: .semibold))
                        Text(energy ? "\(MonthMath.fmt(ytot[y]?.prod ?? (1...12).compactMap { pm[String(format: "%@-%02d", y, $0)] }.reduce(0, +))) kWh"
                                    : "\(MonthMath.dollars(ytot[y]?.saved ?? 0)) saved")
                            .font(.system(size: 22)).foregroundStyle(.secondary)
                    }
                    .frame(width: 190, alignment: .leading)
                    HStack(alignment: .bottom, spacing: 10) {
                        ForEach(1...12, id: \.self) { m in
                            let ym = String(format: "%@-%02d", y, m)
                            TVYearBar(db: db, ym: ym, energy: energy, mx: mx, value: val(ym), ghost: ym > cur ? val(String(format: "%04d-%02d", (Int(y) ?? 0) - 1, m)) : nil, pm: pm)
                        }
                    }
                }
                .frame(height: 140)
            }
        }
    }
}

struct TVYearBar: View {
    let db: SolarDB, ym: String, energy: Bool, mx: Double, value: Double?, ghost: Double?
    let pm: [String: Double]
    var body: some View {
        let H: CGFloat = 120
        VStack(spacing: 4) {
            ZStack(alignment: .bottom) {
                if let g = ghost, value == nil {
                    RoundedRectangle(cornerRadius: 3).strokeBorder(style: StrokeStyle(lineWidth: 2, dash: [5, 5])).foregroundStyle(.white.opacity(0.35))
                        .frame(height: H * CGFloat(g / mx))
                }
                if value != nil {
                    VStack(spacing: 0) {
                        if energy {
                            Rectangle().fill(SK.sunColor).frame(height: H * CGFloat((pm[ym] ?? 0) / mx))
                        } else {
                            Rectangle().fill(SK.sunColor).frame(height: H * CGFloat(max(0, db.num(ym, "saved") ?? 0) / mx))
                            Rectangle().fill(Color.white.opacity(0.75)).frame(height: H * CGFloat((db.num(ym, "grid") ?? 0) / mx))
                        }
                    }
                    .clipShape(RoundedRectangle(cornerRadius: 3))
                }
            }
            .frame(height: H, alignment: .bottom)
            Text(MonthMath.date(ym + "-01", "MMMMM")).font(.system(size: 18)).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity)
    }
}

struct TVKey: View {
    let color: Color, text: String
    var body: some View {
        HStack(spacing: 10) { RoundedRectangle(cornerRadius: 4).fill(color).frame(width: 22, height: 22); Text(text).font(.system(size: 24)).foregroundStyle(.secondary) }
    }
}

/// Heat pump, backup heat and cooling hours: a row of twelve months for each year, on the same
/// grid as Cost and Energy so the months sit in the same columns when you switch
struct TVClimate: View {
    let db: SolarDB
    var body: some View {
        let byM = Dictionary(grouping: db.thermostat.keys, by: { String($0.prefix(7)) })
        let hours = { (ym: String) -> (heat: Double, aux: Double, cool: Double)? in
            guard let ds = byM[ym] else { return nil }
            let v = { (i: Int) in ds.reduce(0.0) { $0 + (db.th($1, i) ?? 0) } }
            return (v(0), v(1), v(2))
        }
        // the month's average outdoor temperature, which rides on top of its bar
        let outdoor = { (y: String) -> [String: Double] in
            Dictionary(grouping: db.climateData(y).days, by: { String($0.d.prefix(7)) }).compactMapValues { ds in
                let o = ds.compactMap(\.out); return o.isEmpty ? nil : o.reduce(0, +) / Double(o.count)
            }
        }
        let H: CGFloat = 96   // shorter than Cost's 120 so the temperature fits inside the same row
        let years = Array(db.climYears.reversed().prefix(4))
        let mx = max(1, byM.keys.compactMap { hours($0) }.map { max($0.heat + $0.aux, $0.cool) }.max() ?? 1)
        VStack(alignment: .leading, spacing: 26) {
            HStack(spacing: 26) { TVKey(color: Palette.heat, text: "Heat pump"); TVKey(color: Palette.aux, text: "Backup heat"); TVKey(color: Palette.cool, text: "Cooling"); Text("hours a month · average outdoor temperature").font(.system(size: 24)).foregroundStyle(.secondary) }
                .frame(height: 30)
            ForEach(years, id: \.self) { y in
                let all = (1...12).compactMap { hours(String(format: "%@-%02d", y, $0)) }
                let temps = outdoor(y)
                HStack(alignment: .bottom, spacing: 24) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(y).font(.system(size: 30, weight: .semibold))
                        Text("\(MonthMath.fmt(all.reduce(0) { $0 + $1.heat + $1.aux + $1.cool })) hours").font(.system(size: 22)).foregroundStyle(.secondary)
                    }
                    .frame(width: 190, alignment: .leading)
                    HStack(alignment: .bottom, spacing: 10) {
                        ForEach(1...12, id: \.self) { m in
                            let ym = String(format: "%@-%02d", y, m), v = hours(ym)
                            VStack(spacing: 4) {
                                VStack(spacing: 4) {
                                    if v != nil, let t = temps[ym] {
                                        Text("\(iInt(t.rounded()))°".replacingOccurrences(of: "-", with: "−"))
                                            .font(.system(size: 18, weight: .medium)).foregroundStyle(.white.opacity(0.85)).frame(height: 20)
                                    }
                                    VStack(spacing: 0) {
                                        if let v {
                                            if v.cool > v.heat + v.aux { Rectangle().fill(Palette.cool).frame(height: H * CGFloat(v.cool / mx)) }
                                            else {
                                                Rectangle().fill(Palette.aux).frame(height: H * CGFloat(v.aux / mx))
                                                Rectangle().fill(Palette.heat).frame(height: H * CGFloat(v.heat / mx))
                                            }
                                        }
                                    }
                                    .clipShape(RoundedRectangle(cornerRadius: 3))
                                }
                                .frame(height: 120, alignment: .bottom)
                                Text(MonthMath.date(ym + "-01", "MMMMM")).font(.system(size: 18)).foregroundStyle(.secondary)
                            }
                            .frame(maxWidth: .infinity)
                        }
                    }
                }
                .frame(height: 140)
            }
        }
    }
}

// MARK: - Ask

struct TVAsk: View {
    @ObservedObject var model: NowModel
    @StateObject private var ask = AskModel()
    @State private var question = ""

    var body: some View {
        let json = model.json
        let hasKey = (json?["askKey"] as? String)?.isEmpty == false
        HStack(alignment: .top, spacing: 70) {
            VStack(alignment: .leading, spacing: 24) {
                Text("Ask Sunny").font(.system(size: 64, weight: .bold))
                if !hasKey {
                    Text("Ask needs a Claude API key in the encrypted data. Add it on GitHub as ANTHROPIC_API_KEY.").font(.system(size: 29)).foregroundStyle(.secondary)
                } else {
                    TextField("Ask about your home's energy", text: $question)
                        .onSubmit { let q = question; question = ""; Task { await ask.send(q, json: json, spoken: true) } }
                    // The remote can only scroll to things it can focus, so every paragraph is a stop;
                    // a new question or answer brings itself into view.
                    ScrollViewReader { proxy in
                        ScrollView {
                            VStack(alignment: .leading, spacing: 14) {
                                ForEach(Array(ask.msgs.suffix(6).enumerated()), id: \.offset) { i, m in
                                    if m.role == "user" {
                                        TVAskLine { Text(m.text).font(.system(size: 29, weight: .semibold)).foregroundStyle(.secondary) }
                                            .id("q\(i)").padding(.top, 8)
                                    } else {
                                        let paras = m.text.replacingOccurrences(of: "```chart[\\s\\S]*?```", with: "", options: .regularExpression)
                                            .components(separatedBy: "\n\n").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
                                        ForEach(Array(paras.enumerated()), id: \.offset) { _, para in
                                            TVAskLine { richText(para, size: 33) }
                                        }
                                    }
                                }
                                if ask.busy { ProgressView().id("busy") }
                                if let n = ask.note { Text(n).font(.system(size: 26)).foregroundStyle(.secondary) }
                                Color.clear.frame(height: 60)
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        // the newest question goes to the top, with its answer filling in below it
                        .onChange(of: ask.msgs.count) { _, _ in
                            let shown = ask.msgs.suffix(6)
                            if let q = shown.lastIndex(where: { $0.role == "user" }) {
                                withAnimation { proxy.scrollTo("q\(q - shown.startIndex)", anchor: .top) }
                            }
                        }
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if hasKey, let db = model.db {
                VStack(alignment: .leading, spacing: 18) {
                    Text("Try asking").font(.system(size: 27, weight: .medium)).foregroundStyle(.secondary)
                    ForEach(AskData.suggestions(db).prefix(4), id: \.self) { q in
                        Button { Task { await ask.send(q, json: json, spoken: true) } } label: {
                            Text(q).font(.system(size: 27)).frame(width: 520, alignment: .leading).padding(.vertical, 6)
                        }
                    }
                    if !ask.msgs.isEmpty { Button("New conversation") { ask.newChat() }.padding(.top, 10) }
                }
                .frame(width: 600)
            }
        }
        .padding(.horizontal, pad).padding(.top, 20)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }
}

/// A line of the conversation the remote can stop on, so swiping up and down scrolls through it
struct TVAskLine<Content: View>: View {
    @ViewBuilder var content: Content
    @FocusState private var on: Bool
    var body: some View {
        content
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 8).padding(.horizontal, 14)
            .background(RoundedRectangle(cornerRadius: 14).fill(.white.opacity(on ? 0.08 : 0)))
            .padding(.horizontal, -14)
            .focusable().focused($on)
    }
}

// MARK: - Settings

struct TVSettings: View {
    @ObservedObject var model: NowModel
    let onForget: () -> Void
    @State private var confirm = false
    @AppStorage("sounds") private var soundsOn = true

    var body: some View {
        HStack(alignment: .top, spacing: 70) {
            VStack(alignment: .leading, spacing: 24) {
                Text("Settings").font(.system(size: 64, weight: .bold))
                if let j = model.json, let st = SolarStatus.items(j), let c = SolarStatus.chain(j) {
                    ChainView(links: c.links, big: true).frame(maxWidth: 900).fixedSize(horizontal: false, vertical: true).padding(.top, 10)
                    Text(c.line).font(.system(size: 28)).foregroundStyle(c.level == "bad" ? Palette.bad : .secondary).frame(maxWidth: 900, alignment: .leading)
                        .fixedSize(horizontal: false, vertical: true)
                    ForEach(Array(st.items.filter { $0.level == "bad" || $0.level == "warn" }.dropFirst().prefix(3).enumerated()), id: \.offset) { _, it in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(it.title).font(.system(size: 28, weight: .semibold))
                            Text(it.note).font(.system(size: 24)).foregroundStyle(.secondary)
                        }
                    }
                }
                Text("Solar on Apple TV reads the same encrypted data as the iPhone app. Bills, meter files and alerts are handled on the iPhone.")
                    .font(.system(size: 25)).foregroundStyle(.secondary).padding(.top, 20)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            VStack(alignment: .leading, spacing: 20) {
                Button("Refresh now") { Task { await model.pullRefresh() } }
                Button(soundsOn ? "Sounds: On" : "Sounds: Off") { soundsOn.toggle(); if soundsOn { Sound.fresh.play() } }
                Button(confirm ? "Press again to forget it" : "Forget the passphrase on this Apple TV") {
                    if confirm { SharedVault.passphrase = nil; onForget() } else { confirm = true }
                }
            }
            .frame(width: 620)
            .padding(.top, 110)
        }
        .padding(.horizontal, pad).padding(.top, 20)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }
}

// MARK: - Ambient

/// After ten minutes untouched: the time, the sun on today's arc from sunrise to sunset, the live number.
/// Once the sun sets the arc becomes the night, sunset to tomorrow's sunrise, with the moon in
/// tonight's phase riding it and a few stars behind.
struct TVAmbient: View {
    let d: NowData
    @State private var checked = Date()
    var body: some View {
        let today = SK.sun(d.day, lat: d.lat, lon: d.lon)
        // -night and -day pin the sky for the screenshots
        let at = TVPreview.args.contains("-night") ? today.set.addingTimeInterval(6.2 * 3600)
            : TVPreview.args.contains("-day") ? today.rise.addingTimeInterval(today.set.timeIntervalSince(today.rise) * 0.4) : Date()
        let sky = TVSky(now: at, lat: d.lat, lon: d.lon)
        // The whole screen is the sky: the clock near the top, the arc across most of the width
        // with its foot near the bottom, and one line of small type under it.
        ZStack {
            Color.black
            if sky.night { TVStars() }
            GeometryReader { geo in
                let w = geo.size.width, h = geo.size.height
                Text(Date(), style: .time).font(.system(size: 170, weight: .thin)).foregroundStyle(.white.opacity(0.82))
                    .position(x: w / 2, y: h * 0.18)
                TVSunArc(sky: sky, note: sky.night ? "\(Moon.name(sky.now)) · \(SK.kwh(d.todayKwh)) kWh today" : "\(SK.kw(d.nowKw)) kW now · \(SK.kwh(d.todayKwh)) kWh today")
            }
        }
        .ignoresSafeArea()
        // the sun comes up while the ambient screen is showing: one slow chord
        .onReceive(Timer.publish(every: 30, on: .main, in: .common).autoconnect()) { now in
            let rise = SK.sun(SK.day(now), lat: d.lat, lon: d.lon).rise
            if checked < rise, now >= rise { Sound.sunrise.play() }
            checked = now
        }
    }
}

/// Where we are in the day or the night: the two ends of the arc and how far along it
struct TVSky {
    let now: Date, night: Bool, from: Date, to: Date
    init(now: Date, lat: Double, lon: Double) {
        self.now = now
        let (rise, set) = SK.sun(SK.day(now), lat: lat, lon: lon)
        if now < rise {
            night = true; to = rise
            from = SK.sun(SK.day(now.addingTimeInterval(-86400)), lat: lat, lon: lon).set
        } else if now >= set {
            night = true; from = set
            to = SK.sun(SK.day(now.addingTimeInterval(86400)), lat: lat, lon: lon).rise
        } else { night = false; from = rise; to = set }
    }
    var t: Double { max(0, min(1, now.timeIntervalSince(from) / max(1, to.timeIntervalSince(from)))) }
}

/// The moon's phase from the date alone: days since a known new moon, over the 29.53-day cycle
enum Moon {
    /// 0 new, 0.5 full, back to 1
    static func phase(_ t: Date) -> Double {
        let known = Date(timeIntervalSince1970: 947182440)   // new moon, 6 January 2000, 18:14 UTC
        let p = (t.timeIntervalSince(known) / 86400).truncatingRemainder(dividingBy: 29.530588853) / 29.530588853
        return p < 0 ? p + 1 : p
    }
    static func lit(_ t: Date) -> Double { (1 - cos(2 * .pi * phase(t))) / 2 }
    static func name(_ t: Date) -> String {
        let p = phase(t)
        switch p {
        case ..<0.03, 0.97...: return "New moon"
        case ..<0.22: return "Waxing crescent"
        case ..<0.28: return "First quarter"
        case ..<0.47: return "Waxing gibbous"
        case ..<0.53: return "Full moon"
        case ..<0.72: return "Waning gibbous"
        case ..<0.78: return "Last quarter"
        default: return "Waning crescent"
        }
    }
    /// The lit part as seen from the northern half of the world: on the right while it grows, on the left while it shrinks
    static func litPath(center c: CGPoint, r: CGFloat, at t: Date) -> Path {
        let side: CGFloat = phase(t) < 0.5 ? 1 : -1, k = CGFloat(1 - 2 * lit(t))
        var p = Path()
        let steps = 48
        for i in 0...steps {   // the round edge
            let a = -CGFloat.pi / 2 + CGFloat.pi * CGFloat(i) / CGFloat(steps)
            let pt = CGPoint(x: c.x + side * r * cos(a), y: c.y + r * sin(a))
            if i == 0 { p.move(to: pt) } else { p.addLine(to: pt) }
        }
        for i in 0...steps {   // back along the shadow's edge
            let a = CGFloat.pi / 2 - CGFloat.pi * CGFloat(i) / CGFloat(steps)
            p.addLine(to: CGPoint(x: c.x + side * k * r * cos(a), y: c.y + r * sin(a)))
        }
        p.closeSubpath()
        return p
    }
}

/// Stars over the whole screen, the same ones every night. Fewer than half twinkle, each slowly
/// and at its own pace; the rest hold steady.
struct TVStars: View {
    private struct Star { let x, y, d, o: CGFloat; let period, shift: Double }
    private static let stars: [Star] = {
        var s: UInt64 = 11
        func r() -> CGFloat { s = (s &* 9301 &+ 49297) % 233280; return CGFloat(s) / 233280 }
        return (0..<150).map { _ in
            let x = r(), y = r(), d = 1.6 + r() * 3.0, o = 0.18 + r() * 0.5, tw = r() < 0.45
            return Star(x: x, y: y, d: d, o: o, period: tw ? 4 + Double(r()) * 6 : 0, shift: Double(r()) * 8)
        }
    }()
    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 12)) { tl in
            Canvas { ctx, size in
                let t = tl.date.timeIntervalSinceReferenceDate
                for st in TVStars.stars {
                    // a twinkling star dips to a little under half its brightness and comes back
                    let k = st.period > 0 ? 0.725 + 0.275 * cos(2 * .pi * (t + st.shift) / st.period) : 1
                    ctx.fill(Path(ellipseIn: CGRect(x: st.x * size.width, y: st.y * size.height, width: st.d, height: st.d)), with: .color(.white.opacity(st.o * k)))
                }
            }
        }
    }
}

/// The arc across the screen: the sun by day, the moon by night, and one line of small type under it
struct TVSunArc: View {
    let sky: TVSky
    let note: String
    var body: some View {
        Canvas { ctx, size in
            let t = CGFloat(sky.t), night = sky.night
            let x0 = size.width * 0.0885, x1 = size.width - x0, base = size.height * 0.838, peak = size.height * 0.398, cy = 2 * peak - base
            var arc = Path(); arc.move(to: CGPoint(x: x0, y: base)); arc.addQuadCurve(to: CGPoint(x: x1, y: base), control: CGPoint(x: size.width / 2, y: cy))
            ctx.stroke(arc, with: .color(.white.opacity(night ? 0.2 : 0.25)), style: StrokeStyle(lineWidth: 3, dash: [6, 10]))
            var line = Path(); line.move(to: CGPoint(x: x0, y: base)); line.addLine(to: CGPoint(x: x1, y: base))
            ctx.stroke(line, with: .color(.white.opacity(night ? 0.2 : 0.25)), lineWidth: 2)
            let x = (1 - t) * (1 - t) * x0 + 2 * (1 - t) * t * (size.width / 2) + t * t * x1
            let y = (1 - t) * (1 - t) * base + 2 * (1 - t) * t * cy + t * t * base
            if night {
                // only the lit part is drawn, no disc and no ring, in a wide soft haze that fades to nothing
                let r: CGFloat = 36, warm = Color(red: 0.95, green: 0.94, blue: 0.89)
                let side: CGFloat = Moon.phase(sky.now) < 0.5 ? 1 : -1, lit = CGFloat(Moon.lit(sky.now))
                let g = CGPoint(x: x + side * r * 0.8 * (1 - lit), y: y)   // the haze sits on the lit side
                ctx.fill(Path(ellipseIn: CGRect(x: g.x - 210, y: g.y - 210, width: 420, height: 420)),
                         with: .radialGradient(Gradient(stops: [.init(color: warm.opacity(0.2), location: 0), .init(color: warm.opacity(0.09), location: 0.25), .init(color: warm.opacity(0.03), location: 0.6), .init(color: warm.opacity(0), location: 1)]), center: g, startRadius: 0, endRadius: 210))
                ctx.fill(Moon.litPath(center: CGPoint(x: x, y: y), r: r, at: sky.now), with: .color(warm))
            } else {
                ctx.fill(Path(ellipseIn: CGRect(x: x - 26, y: y - 26, width: 52, height: 52)), with: .color(SK.sunColor))
            }
            let l = night ? "Sunset " + SK.clockAmPm(sky.from) : SK.clockAmPm(sky.from), rr = night ? "Sunrise " + SK.clockAmPm(sky.to) : SK.clockAmPm(sky.to)
            let small = { (s: String) in Text(s).font(.system(size: 26)).foregroundStyle(.white.opacity(0.5)) }
            ctx.draw(small(l), at: CGPoint(x: x0, y: base + 22), anchor: .topLeading)
            ctx.draw(small(note), at: CGPoint(x: size.width / 2, y: base + 22), anchor: .top)
            ctx.draw(small(rr), at: CGPoint(x: x1, y: base + 22), anchor: .topTrailing)
        }
    }
}
