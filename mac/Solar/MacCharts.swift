import SwiftUI

// The charts, drawn with Canvas the way the iPhone app draws them (NowScreen.swift, MonthScreen.swift,
// HistoryScreen.swift), using only what macOS 12 has.

/// Today's output against what the forecast says the day should give, sunrise to sunset.
struct MacTodayChart: View {
    let d: NowData
    let sun: (rise: Date, set: Date)

    var body: some View {
        let rise = SK.hours(sun.rise), set = SK.hours(sun.set), nowH = SK.hours(Date())
        let isDay = Date() > sun.rise && Date() < sun.set
        let pts = points(rise: rise, set: set, nowH: nowH)
        let expPeak = (d.expected ?? 0) * Double.pi / (2 * max(1, set - rise))
        let acMax = d.acKw ?? Double.infinity
        let ymax = max(1, min(expPeak, acMax), pts.map { $0[1] }.max() ?? 0) * 1.15
        let lastPt: [Double]? = pts.last.flatMap { nowH < set + 0.5 && $0[1] > 0 ? $0 : nil }
        let x0 = rise - 0.6, x1 = set + 0.6
        return Canvas { ctx, size in
            let top: CGFloat = 22, bot: CGFloat = 26, W = size.width, H = size.height
            let X = { (h: Double) -> CGFloat in CGFloat((h - x0) / (x1 - x0)) * W }
            let Y = { (v: Double) -> CGFloat in top + (H - top - bot) * CGFloat(1 - v / ymax) }
            let muted = Color.secondary
            let step = ymax > 5 ? 2.0 : 1.0
            var v = step
            while v < ymax {
                var g = Path(); g.move(to: CGPoint(x: 0, y: Y(v))); g.addLine(to: CGPoint(x: W, y: Y(v)))
                ctx.stroke(g, with: .color(muted.opacity(0.25)), lineWidth: 0.5)
                ctx.draw(Text("\(iInt(v)) kW").font(.system(size: 11)).foregroundColor(muted), at: CGPoint(x: 0, y: Y(v) - 4), anchor: .bottomLeading)
                v += step
            }
            var axis = Path(); axis.move(to: CGPoint(x: 0, y: Y(0))); axis.addLine(to: CGPoint(x: W, y: Y(0)))
            ctx.stroke(axis, with: .color(muted.opacity(0.5)), lineWidth: 1)
            if expPeak > 0 {
                var e = Path()
                for i in 0...48 {
                    let h = rise + (set - rise) * Double(i) / 48
                    let p = CGPoint(x: X(h), y: Y(min(acMax, expPeak * sin(Double.pi * Double(i) / 48))))
                    if i == 0 { e.move(to: p) } else { e.addLine(to: p) }
                }
                ctx.stroke(e, with: .color(muted.opacity(0.7)), style: StrokeStyle(lineWidth: 1.2, dash: [4, 4]))
            }
            if pts.contains(where: { $0[1] > 0 }) {
                var line = Path(), area = Path()
                area.move(to: CGPoint(x: X(pts[0][0]), y: Y(0)))
                for (i, p) in pts.enumerated() {
                    let c = CGPoint(x: X(p[0]), y: Y(p[1]))
                    if i == 0 { line.move(to: c) } else { line.addLine(to: c) }
                    area.addLine(to: c)
                }
                area.addLine(to: CGPoint(x: X(pts[pts.count - 1][0]), y: Y(0))); area.closeSubpath()
                ctx.fill(area, with: .color(SK.washColor))
                ctx.stroke(line, with: .color(SK.sunColor), style: StrokeStyle(lineWidth: 2.2, lineJoin: .round))
                if let l = lastPt {
                    let c = CGPoint(x: X(l[0]), y: Y(l[1]))
                    ctx.fill(Path(ellipseIn: CGRect(x: c.x - 4.5, y: c.y - 4.5, width: 9, height: 9)), with: .color(SK.sunColor))
                }
            }
            for (h, t, up) in [(rise, sun.rise, true), (set, sun.set, false)] {
                ctx.draw(Text(Fmt.clock(t)).font(.system(size: 11)).foregroundColor(muted),
                         at: CGPoint(x: X(h), y: Y(0) + 15), anchor: up ? .leading : .trailing)
            }
        }
        .overlay(alignment: .topTrailing) {
            if !isDay { Image(systemName: "moon.stars").font(.system(size: 18)).foregroundColor(.secondary).padding(.trailing, 4) }
        }
    }

    private func points(rise: Double, set: Double, nowH: Double) -> [[Double]] {
        var pts = (d.fresh ? d.curve : []).filter { $0.count == 2 }
        // SolarEdge reports the unfinished quarter hour as 0; drop it while the sun is up
        if pts.count > 1, pts[pts.count - 1][1] == 0, pts[pts.count - 2][1] > 0.3 { pts.removeLast() }
        if nowH < set {
            while pts.count > 1, pts[pts.count - 1][1] == 0, pts.contains(where: { $0[1] > 0 }) { pts.removeLast() }
        }
        return pts.filter { $0[0] >= rise - 0.75 && $0[0] <= set + 0.75 }
    }
}

/// A month day by day: what came from the grid and what came from the panels.
struct MacDayChart: View {
    let db: SolarDB, ym: String, selected: String?
    var height: CGFloat = 230
    var hint = true
    let tap: (String) -> Void

    private func segs(_ r: SolarDB.Day, hasImp: Bool) -> [(Double, Color)]? {
        if r.home != nil { return [(r.imp ?? 0, Palette.grid), (r.selfUse ?? 0, SK.sunColor)] }
        if let i = r.imp { return [(i, Palette.grid)] }
        if !hasImp, let p = r.prod { return [(p, SK.sunColor)] }
        return nil
    }

    var body: some View {
        let days = db.monthDays(ym)
        let hasHome = days.contains { $0.home != nil }, hasImp = days.contains { $0.imp != nil }, hasProd = days.contains { $0.prod != nil }
        let vals: [Double] = days.compactMap { r in segs(r, hasImp: hasImp).map { s in s.reduce(0) { $0 + $1.0 } } }
        let avg = vals.isEmpty ? 0 : vals.reduce(0, +) / Double(vals.count)
        let step = MonthMath.niceStep(vals.max() ?? 1)
        let ymax = max(step, ceil((vals.max() ?? 1) / step) * step)
        return VStack(alignment: .leading, spacing: 8) {
            if hasImp || hasProd {
                HStack(spacing: 14) {
                    if hasImp { legend(Palette.grid, "Grid") }
                    if hasHome || !hasImp { legend(SK.sunColor, "Solar") }
                    Spacer()
                    Text("kWh a day").font(.system(size: 12)).foregroundColor(.secondary)
                }
                GeometryReader { geo in
                    let W = geo.size.width, H = height, top: CGFloat = 24, bot: CGFloat = 20, right: CGFloat = 46
                    let pw = W - right, bw = pw / CGFloat(max(1, days.count))
                    Canvas { ctx, _ in
                        let Y = { (v: Double) -> CGFloat in top + (H - top - bot) * CGFloat(1 - v / ymax) }
                        var v = step
                        while v <= ymax + 1e-9 {
                            var g = Path(); g.move(to: CGPoint(x: 0, y: Y(v))); g.addLine(to: CGPoint(x: pw, y: Y(v)))
                            ctx.stroke(g, with: .color(Palette.rule), lineWidth: 1)
                            if abs(Y(v) - Y(avg)) > 12 {
                                ctx.draw(Text(MonthMath.fmt(v)).font(.system(size: 11)).foregroundColor(.secondary), at: CGPoint(x: pw + 6, y: Y(v)), anchor: .leading)
                            }
                            v += step
                        }
                        for (i, r) in days.enumerated() {
                            let x = CGFloat(i) * bw
                            if r.d == selected {
                                ctx.fill(Path(roundedRect: CGRect(x: x, y: top - 6, width: bw, height: H - bot + 8 - top), cornerRadius: 3), with: .color(Palette.well))
                            }
                            var acc = 0.0
                            for (val, c) in segs(r, hasImp: hasImp) ?? [] {
                                let rect = CGRect(x: x + 1.5, y: Y(acc + val), width: max(1.5, bw - 3), height: max(0, Y(acc) - Y(acc + val)))
                                ctx.fill(Path(rect), with: .color(c))
                                acc += val
                            }
                        }
                        var a = Path(); a.move(to: CGPoint(x: 0, y: Y(avg))); a.addLine(to: CGPoint(x: pw, y: Y(avg)))
                        ctx.stroke(a, with: .color(.primary), style: StrokeStyle(lineWidth: 1, dash: [2, 3]))
                        let avgText = "avg \(avg < 10 ? MonthMath.fmt(avg, 1) : MonthMath.fmt(avg))"
                        ctx.draw(Text(avgText).font(.system(size: 11, weight: .semibold)), at: CGPoint(x: pw + 6, y: Y(avg)), anchor: .leading)
                        for dd in [1, 8, 15, 22, 29] where dd <= days.count {
                            ctx.draw(Text("\(dd)").font(.system(size: 11)).foregroundColor(.secondary), at: CGPoint(x: (CGFloat(dd) - 0.5) * bw, y: H - 6), anchor: .center)
                        }
                    }
                    .contentShape(Rectangle())
                    .gesture(DragGesture(minimumDistance: 0).onEnded { g in
                        let i = iInt(g.location.x / bw)
                        if i >= 0, i < days.count { tap(days[i].d) }
                    })
                }
                .frame(height: height)
                if hint { Text("Click a day to see it.").font(.system(size: 12)).foregroundColor(.secondary) }
            }
        }
    }

    private func legend(_ c: Color, _ t: String) -> some View {
        HStack(spacing: 6) {
            RoundedRectangle(cornerRadius: 3).fill(c).frame(width: 10, height: 10)
            Text(t).font(.system(size: 12)).foregroundColor(.secondary)
        }
    }
}

/// A day of hot water hour by hour, in blue, with what the panels made behind it.
struct MacWaterHours: View {
    let water: [Double]
    let solar: [Double]?
    var body: some View {
        let top = max(0.5, (water + (solar ?? [])).max() ?? 1) * 1.08
        return Canvas { ctx, size in
            let W = size.width, H = size.height - 16, bw = W / 24
            for h in 0..<24 {
                let x = CGFloat(h) * bw
                if let s = solar, h < s.count, s[h] > 0 {
                    let hh = H * CGFloat(s[h] / top)
                    ctx.fill(Path(CGRect(x: x, y: H - hh, width: bw, height: hh)), with: .color(SK.washColor))
                }
                if h < water.count, water[h] > 0 {
                    let hh = H * CGFloat(water[h] / top)
                    ctx.fill(Path(roundedRect: CGRect(x: x + 2, y: H - hh, width: max(1, bw - 4), height: hh), cornerRadius: 2), with: .color(Palette.water))
                }
            }
            var axis = Path(); axis.move(to: CGPoint(x: 0, y: H)); axis.addLine(to: CGPoint(x: W, y: H))
            ctx.stroke(axis, with: .color(Palette.rule), lineWidth: 1)
            for (h, t) in [(0, "12 am"), (6, "6"), (12, "12 pm"), (18, "6")] {
                ctx.draw(Text(t).font(.system(size: 10)).foregroundColor(.secondary), at: CGPoint(x: CGFloat(h) * bw + 1, y: H + 9), anchor: .leading)
            }
        }
    }
}

/// One row per year, twelve months across, all on one scale.
struct MacYearRows: View {
    let db: SolarDB
    let cost: Bool
    let openMonth: (String) -> Void

    private func value(_ ym: String, _ pm: [String: Double]) -> Double? {
        if !cost { return pm[ym] }
        guard db.money[ym] != nil else { return nil }
        return (db.num(ym, "grid") ?? 0) + max(0, db.num(ym, "saved") ?? 0)
    }

    var body: some View {
        let pm = db.prodByMonth()
        let ytot = db.yearTotals()
        let yearSet: [String] = cost ? ytot.keys.sorted() : Set(pm.keys.map { String($0.prefix(4)) }).sorted()
        let years = Array(yearSet.reversed())
        var all: [Double] = []
        for y in years { for m in 1...12 { if let v = value(String(format: "%@-%02d", y, m), pm) { all.append(v) } } }
        let mx = max(1, all.max() ?? 1)
        let rowH: CGFloat = 70, lab: CGFloat = 64
        let cur = String(SK.day(Date()).prefix(7))
        return VStack(spacing: 0) {
            ForEach(years, id: \.self) { y in
                GeometryReader { geo in
                    let bw = (geo.size.width - lab) / 12, base = rowH - 10
                    ZStack(alignment: .topLeading) {
                        Canvas { ctx, size in
                            let sc = { (v: Double) -> CGFloat in (rowH - 16) * CGFloat(v / mx) }
                            var axis = Path(); axis.move(to: CGPoint(x: lab, y: base)); axis.addLine(to: CGPoint(x: size.width, y: base))
                            ctx.stroke(axis, with: .color(Palette.rule), lineWidth: 1)
                            for i in 0..<12 {
                                let ym = String(format: "%@-%02d", y, i + 1)
                                let x = lab + CGFloat(i) * bw + 3, w = max(2, bw - 6)
                                if cost {
                                    guard db.money[ym] != nil else { continue }
                                    let gh = db.num(ym, "grid").map { sc($0) } ?? 0
                                    let sh = db.num(ym, "saved").map { sc(max(0, $0)) } ?? 0
                                    if gh > 0 { ctx.fill(Path(CGRect(x: x, y: base - gh, width: w, height: gh)), with: .color(db.isEstimate(ym) ? Palette.gridEst : Palette.grid)) }
                                    if sh > 0 { ctx.fill(Path(CGRect(x: x, y: base - gh - sh, width: w, height: sh)), with: .color(SK.sunColor)) }
                                } else if let v = pm[ym] {
                                    let h = max(0.5, sc(v))
                                    ctx.fill(Path(CGRect(x: x, y: base - h, width: w, height: h)), with: .color(SK.sunColor.opacity(ym == cur ? 0.5 : 1)))
                                }
                            }
                        }
                        VStack(alignment: .leading, spacing: 0) {
                            Text(y).font(.system(size: 13, weight: .semibold))
                            Text(yearTotal(y, pm, ytot)).font(.system(size: 11)).foregroundColor(.secondary).monospacedDigit()
                        }
                        .offset(y: base - 32)
                    }
                    .contentShape(Rectangle())
                    .gesture(DragGesture(minimumDistance: 0).onEnded { g in
                        guard g.location.x > lab else { return }
                        let i = min(11, iInt((g.location.x - lab) / bw))
                        let ym = String(format: "%@-%02d", y, i + 1)
                        if value(ym, pm) != nil, (db.money[ym]?["preSolar"] as? Bool) != true { openMonth(ym) }
                    })
                }
                .frame(height: rowH)
            }
            GeometryReader { geo in
                let bw = (geo.size.width - lab) / 12
                ForEach(0..<12, id: \.self) { i in
                    Text(MonthMath.date(String(format: "2001-%02d-01", i + 1), "MMM")).font(.system(size: 11)).foregroundColor(.secondary)
                        .position(x: lab + CGFloat(i) * bw + bw / 2, y: 9)
                }
            }
            .frame(height: 18)
        }
    }

    private func yearTotal(_ y: String, _ pm: [String: Double], _ ytot: [String: SolarDB.YearTotal]) -> String {
        if cost { return MonthMath.dollars(ytot[y]?.grid ?? 0) }
        return MonthMath.fmt(pm.filter { $0.key.hasPrefix(y) }.values.reduce(0, +))
    }
}
