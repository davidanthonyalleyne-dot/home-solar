import SwiftUI

// Month: what you paid and what solar saved, every day split into grid and solar, what changed,
// and the month in numbers. Click a day and its details take the right-hand column.

struct MacMonth: View {
    @ObservedObject var state: MacState
    @ObservedObject var model: NowModel

    var body: some View {
        ScrollView {
            if let db = model.db, let ym = model.selectedMonth ?? db.defaultMonth {
                VStack(alignment: .leading, spacing: 0) {
                    header(db, ym)
                    HStack(alignment: .top, spacing: 40) {
                        VStack(alignment: .leading, spacing: 0) {
                            MacMoney(db: db, ym: ym)
                            MacDayChart(db: db, ym: ym, selected: state.selectedDay) { d in
                                state.selectedDay = state.selectedDay == d ? nil : d
                                Sound.tick.play()
                            }
                            .padding(.top, 24)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        VStack(alignment: .leading, spacing: 0) {
                            if let d = state.selectedDay, d.hasPrefix(ym) {
                                MacDay(db: db, d: d) { state.selectedDay = nil }
                            } else {
                                MacFacts(db: db, ym: ym)
                                MacLedger(db: db, ym: ym).padding(.top, 20)
                                MacHotWater(db: db, ym: ym).padding(.top, 20)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .padding(.top, 22)
                }
                .padding(.horizontal, 32).padding(.top, 44).padding(.bottom, 28)
            } else {
                Text("No months to show yet.").foregroundColor(.secondary).padding(60)
            }
        }
    }

    private func header(_ db: SolarDB, _ ym: String) -> some View {
        let all = db.months, i = all.firstIndex(of: ym) ?? 0
        let prev: String? = i > 0 ? all[i - 1] : nil
        let next: String? = i < all.count - 1 ? all[i + 1] : nil
        let latest = db.defaultMonth
        return HStack(alignment: .bottom) {
            VStack(alignment: .leading, spacing: 2) {
                macLabel(String(ym.prefix(4)))
                Text(MonthMath.monthName(ym)).font(.system(size: 30, weight: .medium)).tracking(-0.5)
            }
            Spacer()
            HStack(spacing: 6) {
                step("chevron.left", "Previous month", prev).keyboardShortcut(.leftArrow, modifiers: [])
                step("chevron.right", "Next month", next).keyboardShortcut(.rightArrow, modifiers: [])
                if let l = latest, ym < l { step("forward.end", "Latest month", l) }
            }
            .padding(.bottom, 4)
        }
    }

    private func step(_ symbol: String, _ help: String, _ target: String?) -> some View {
        Button {
            if let t = target { model.selectedMonth = t; state.selectedDay = nil }
        } label: {
            Image(systemName: symbol).font(.system(size: 12, weight: .semibold)).frame(width: 28, height: 24)
        }
        .disabled(target == nil)
        .help(help)
    }
}

struct MacMoney: View {
    let db: SolarDB, ym: String

    var body: some View {
        let grid = db.num(ym, "grid"), saved = db.num(ym, "saved"), without = db.num(ym, "without")
        let isBill = db.m(ym)?["gridSource"] as? String == "bill"
        let sofar = db.m(ym)?["complete"] as? Bool == false
        let t = db.totals(db.monthDays(ym))
        return VStack(alignment: .leading, spacing: 0) {
            if db.m(ym) != nil, grid != nil || saved != nil {
                HStack(alignment: .top, spacing: 16) {
                    MacBigStat(label: "Paid to the grid", value: grid.map { MonthMath.dollars($0) } ?? "–")
                    MacBigStat(label: "Saved by solar\(sofar ? " so far" : "")", value: saved.map { MonthMath.dollars($0) } ?? "–", color: SK.sunColor)
                }
                if let g = grid, let s = saved, let w = without, w > 0 {
                    MacSplitBar(a: g, b: max(0, s)).padding(.top, 14)
                    (Text("Without solar, \(MonthMath.monthName(ym)) would have cost ") + Text(MonthMath.dollars(w)).fontWeight(.bold) + Text("."))
                        .font(.system(size: 15)).padding(.top, 12)
                } else if grid == nil {
                    Text(sofar ? "The grid cost shows once the month is over and the meter data is in." : "No meter data or bill for this month, so the grid cost isn't known.")
                        .font(.system(size: 12)).foregroundColor(.secondary).padding(.top, 8)
                }
                if isBill, db.bill(ym) != nil {
                    Text("From your Toronto Hydro bill.").font(.system(size: 12)).foregroundColor(.secondary).padding(.top, 8)
                } else if grid != nil {
                    Text("\(t.hDays > 0 ? "Estimated from your meter" : "Estimated from the kWh on your later bills"). No bill on file for \(MonthMath.monthName(ym)).")
                        .font(.system(size: 12)).foregroundColor(.secondary).padding(.top, 8)
                }
            } else {
                Text("No costs for \(MonthMath.monthName(ym)) yet.").font(.system(size: 13)).foregroundColor(.secondary)
            }
        }
    }
}

/// "What changed": the same three lines the iPhone's Month shows, by the same rules (Facts in MonthScreen.swift).
struct MacFacts: View {
    let db: SolarDB, ym: String

    var lines: [String] {
        let days = db.monthDays(ym), cur = db.stats(ym)
        let all = db.months, i = all.firstIndex(of: ym) ?? 0
        let prev: SolarDB.Stats? = i > 0 ? db.stats(all[i - 1]) : nil
        let pn = prev.map { MonthMath.monthName($0.ym) } ?? ""
        var out: [(Int, String)] = []
        let today = SK.day(Date())

        let prodDays = days.filter { ($0.prod ?? 0) > 0.5 }
        let typical = prodDays.isEmpty ? 0 : prodDays.reduce(0) { $0 + ($1.prod ?? 0) } / Double(prodDays.count)
        let dead = days.filter { $0.imp != nil && ($0.exp ?? 0) < 0.05 && ($0.prod ?? 0) < 0.5 && typical > 8 }
        if dead.count >= 2 {
            let range = dead.count > 2 ? "\(MonthMath.shortDay(dead[0].d)) to \(MonthMath.shortDay(dead[dead.count - 1].d))"
                : dead.map { MonthMath.shortDay($0.d) }.joined(separator: " and ")
            let missed = MonthMath.fmt(typical * Double(dead.count))
            out.append((0, "!!No solar on \(dead.count) days!!, \(range). The meter shows nothing sent back either, so the system was likely off. That's about **\(missed)** kWh missed."))
        }
        var perf: [(SolarDB.Day, Double)] = []
        for r in days {
            if r.prod != nil, let e = db.expected(r.d), e > 1, r.d < today { perf.append((r, e)) }
        }
        if perf.count >= 7 {
            let act = perf.reduce(0) { $0 + ($1.0.prod ?? 0) }
            let ex = perf.reduce(0) { $0 + $1.1 }
            let p = MonthMath.pct(act, ex)
            let weak = perf.filter { $0.1 >= 8 && ($0.0.prod ?? 0) < 0.6 * $0.1 && (db.w($0.0.d, 5) ?? 0) <= 0 }
            var overall = "Overall your solar output fell short of the available sunshine, at !!\(p)%!!."
            if p >= 95 { overall = "Output matched available sunshine" }
            else if p >= 85 { overall = "Overall your solar output was a little under the available sunshine, at **\(p)%**." }
            let names = weak.prefix(3).map { MonthMath.shortDay($0.0.d) }
            let more = weak.count - names.count
            var list = names.first ?? ""
            if more > 0 { list = "\(names.joined(separator: ", ")) and \(more) more \(more == 1 ? "day" : "days")" }
            else if names.count > 1 { list = "\(names.dropLast().joined(separator: ", ")) and \(names[names.count - 1])" }
            let line: String
            if p >= 95 { line = overall + (weak.isEmpty ? "" : ", except \(list)") + "." }
            else { line = overall + (weak.isEmpty ? "" : " \(list) underperformed.") }
            out.append((p < 85 ? 1 : 4, line))
        }
        let curUse = cur.home ?? cur.imp
        let prevUse: Double? = prev.flatMap { cur.home != nil ? $0.home : $0.imp }
        if let c0 = curUse, let p0 = prevUse, p0 > 0 {
            let c = MonthMath.change(c0, p0)
            if abs(c) >= 5 {
                out.append((2, "\(MonthMath.monthName(cur.ym)) usage \(c > 0 ? "up" : "down") by **\(abs(c))%**."))
            } else {
                out.append((6, "\(cur.home != nil ? "Home use" : "Grid use") held steady at **\(MonthMath.fmt(c0))** kWh a day."))
            }
        }
        if let cv = cur.cover {
            var tail = ""
            if let p = prev?.cover, p != cv { tail = ", \(cv > p ? "up" : "down") from \(p)%" }
            out.append((3, "Solar covered **\(cv)%** of use\(tail)."))
        }
        let ly = "\((Int(ym.prefix(4)) ?? 0) - 1)\(ym.dropFirst(4))"
        let lys = db.stats(ly)
        if let cp = cur.prod, let lp = lys.prod, lp > 0, lys.t.pDays >= 20 {
            let c = MonthMath.change(cp, lp)
            out.append((5, "Solar was **\(abs(c))%** \(c >= 0 ? "higher" : "lower") than \(MonthMath.monthYear(ly)), \(MonthMath.fmt(cp, 1)) kWh a day against \(MonthMath.fmt(lp, 1))."))
        }
        if let cp = cur.prod, let pp = prev?.prod, pp > 0, cur.home == nil {
            let c = MonthMath.change(cp, pp)
            out.append((5, "Solar was **\(abs(c))%** \(c >= 0 ? "up" : "down") on \(pn)."))
        }
        return out.sorted { $0.0 < $1.0 }.prefix(3).map { $0.1 }
    }

    var body: some View {
        let ls = lines
        return VStack(alignment: .leading, spacing: 0) {
            if !ls.isEmpty {
                macLabel("What changed").padding(.bottom, 2)
                ForEach(Array(ls.enumerated()), id: \.offset) { i, l in
                    richText(l, size: 15).frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 10)
                        .fixedSize(horizontal: false, vertical: true)
                    if i < ls.count - 1 { MacRule() }
                }
            }
        }
    }
}

/// The month in kWh: bought, produced, used at once, sent back
struct MacLedger: View {
    let db: SolarDB, ym: String

    var body: some View {
        let days = db.monthDays(ym), t = db.totals(days)
        let perDay = { (v: Double, k: Int) -> String in k > 0 ? MonthMath.fmt(v / Double(k), 1) + " a day" : "" }
        var rows: [(String, String, Color?)] = []
        if t.hDays > 0 { rows.append(("Bought from grid", "\(MonthMath.kwh(t.imp)) kWh · \(perDay(t.imp, t.hDays))", nil)) }
        else if let gm = db.gridMonthly[ym] { rows.append(("Bought from grid (bill)", "\(MonthMath.fmt(gm)) kWh", nil)) }
        if t.pDays > 0 { rows.append(("Solar produced", "\(MonthMath.kwh(t.prod)) kWh · \(perDay(t.prod, t.pDays))", SK.sunColor)) }
        if t.bothDays > 0 { rows.append(("Used immediately", "\(MonthMath.kwh(t.selfUse)) kWh", nil)) }
        if t.hDays > 0 { rows.append(("Sent back to grid", "\(MonthMath.kwh(t.exp)) kWh", nil)) }
        if t.bothDays > 0 { rows.insert(("Home used", "\(MonthMath.kwh(t.home)) kWh · \(perDay(t.home, t.bothDays))", Color.primary), at: 0) }
        return VStack(alignment: .leading, spacing: 8) {
            if !rows.isEmpty {
                macLabel("The month in kWh")
                MacRows(rows: rows)
            }
        }
    }
}

/// The Rheem water heater's month, when it's connected (sums from scripts/water.py)
struct MacHotWater: View {
    let db: SolarDB, ym: String

    var body: some View {
        let m = db.waterMonth(ym)
        let n = { (k: String) -> Double? in (m?[k] as? NSNumber)?.doubleValue }
        var rows: [(String, String, Color?)] = []
        if let k = n("kwh") { rows.append(("Used", "\(MonthMath.kwh(k)) kWh", Palette.water)) }
        if let c = n("cost") { rows.append(("Cost", "about \(MonthMath.dollars(c))", nil)) }
        if let s = n("sharePct") { rows.append(("Of home use", "\(iInt(s))%", nil)) }
        if let ty = n("typical") { rows.append(("Typical day", "\(MonthMath.kwh(ty)) kWh", nil)) }
        return VStack(alignment: .leading, spacing: 8) {
            if !rows.isEmpty {
                macLabel("Hot water")
                MacRows(rows: rows)
            }
        }
    }
}

/// One day, in the right-hand column
struct MacDay: View {
    let db: SolarDB, d: String
    let close: () -> Void

    var body: some View {
        let r = db.monthDays(String(d.prefix(7))).first { $0.d == d } ?? SolarDB.Day(d: d)
        var p: [(String, String, Color?)] = []
        if let h = r.home { p.append(("Home used", "\(MonthMath.kwh(h)) kWh", Color.primary)) }
        if let h = r.home, h > 0.5, let wk = db.waterKwh(d), wk > 0 {
            p.append(("Hot water", "\(MonthMath.kwh(wk)) kWh · \(min(100, MonthMath.pct(wk, h)))%", Palette.water))
        }
        if let i = r.imp { p.append(("Bought from grid", "\(MonthMath.kwh(i)) kWh", nil)) }
        if let pr = r.prod { p.append(("Solar produced", "\(MonthMath.kwh(pr)) kWh", SK.sunColor)) }
        if let pr = r.prod, let ex = db.expected(d), ex > 0.5 { p.append(("Expected from the sunlight", "\(MonthMath.kwh(ex)) kWh · \(MonthMath.pct(pr, ex))%", nil)) }
        if let s = r.selfUse { p.append(("Used immediately", "\(MonthMath.kwh(s)) kWh", nil)) }
        if let e = r.exp { p.append(("Sent back to grid", "\(MonthMath.kwh(e)) kWh", nil)) }
        if p.isEmpty { p.append(("No data for this day", "", nil)) }
        let sun = SK.sun(d, lat: db.lat, lon: db.lon)
        var w: [(String, String, Color?)] = []
        if let hi = db.w(d, 0), let lo = db.w(d, 1) {
            w.append((describe(db.w(d, 2).map { iInt($0) }), "H \(iInt(hi.rounded()))°  L \(iInt(lo.rounded()))°", nil))
            if let sh = db.w(d, 3) { w.append(("Sunshine", "\(MonthMath.fmt(sh, 1)) h", nil)) }
        }
        let mins = iInt(sun.set.timeIntervalSince(sun.rise) / 60)
        w.append(("Sunrise and sunset", "\(Fmt.clock(sun.rise)) · \(Fmt.clock(sun.set))", nil))
        w.append(("Daylight", "\(mins / 60) h \(mins % 60) min", nil))
        var t: [(String, String, Color?)] = []
        if db.thermostat[d] != nil {
            t.append(("Heat pump ran", "\(MonthMath.fmt(db.th(d, 0), 1)) h", nil))
            if let a = db.th(d, 1), a > 0 { t.append(("Backup heat ran", "\(MonthMath.fmt(a, 1)) h", Palette.bad)) }
            if let c = db.th(d, 2), c > 0 { t.append(("Cooling ran", "\(MonthMath.fmt(c, 1)) h", nil)) }
            if let ins = db.th(d, 5) { t.append(("Inside", "⌀ \(MonthMath.fmt(ins, 1))°", nil)) }
        }
        let water = db.waterHours(d)
        return VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text(MonthMath.dayName(d)).font(.system(size: 17, weight: .semibold))
                Spacer()
                Button("Done", action: close).keyboardShortcut(.cancelAction)
            }
            MacRows(rows: p)
            if let wh = water, wh.contains(where: { $0 > 0 }) {
                HStack {
                    macLabel("Hot water, hour by hour")
                    Spacer()
                    macLabel("kWh an hour")
                }
                MacWaterHours(water: wh, solar: db.solarHours(d)).frame(height: 110)
            }
            MacRows(rows: w)
            if !t.isEmpty { MacRows(rows: t) }
        }
    }
}
