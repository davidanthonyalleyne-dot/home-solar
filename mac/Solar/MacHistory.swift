import SwiftUI

// History: every month since the panels went on, one row per year on one scale. Cost or Energy.

struct MacHistory: View {
    @ObservedObject var state: MacState
    @ObservedObject var model: NowModel

    var body: some View {
        ScrollView {
            if let db = model.db {
                VStack(alignment: .leading, spacing: 0) {
                    HStack(alignment: .bottom) {
                        VStack(alignment: .leading, spacing: 2) {
                            macLabel("Since \(MonthMath.monthYear(String((db.installed ?? "2023-01").prefix(7))))")
                            Text("History").font(.system(size: 30, weight: .medium)).tracking(-0.5)
                        }
                        Spacer()
                        Picker("", selection: $state.historyKind) {
                            Text("Cost").tag(0)
                            Text("Energy").tag(1)
                        }
                        .pickerStyle(.segmented).labelsHidden().frame(width: 180).padding(.bottom, 4)
                    }
                    if state.historyKind == 0 { MacCost(db: db) { state.openMonth($0) }.padding(.top, 22) }
                    else { MacEnergy(db: db) { state.openMonth($0) }.padding(.top, 22) }
                }
                .padding(.horizontal, 32).padding(.top, 44).padding(.bottom, 28)
            }
        }
    }
}

struct MacCost: View {
    let db: SolarDB
    let openMonth: (String) -> Void

    var body: some View {
        let ms = db.money.filter { ($0.value["preSolar"] as? Bool) != true }
        let grid = ms.keys.reduce(0.0) { $0 + (db.num($1, "grid") ?? 0) }
        let saved = ms.keys.reduce(0.0) { $0 + (db.num($1, "saved") ?? 0) }
        let ys = db.yearTotals()
        let years = Array(ys.keys.sorted().reversed())
        let thisYear = String(SK.day(Date()).prefix(4))
        return HStack(alignment: .top, spacing: 40) {
            VStack(alignment: .leading, spacing: 0) {
                HStack(alignment: .top, spacing: 16) {
                    MacBigStat(label: "Paid to the grid", value: MonthMath.dollars(grid))
                    MacBigStat(label: "Saved by solar", value: MonthMath.dollars(saved), color: SK.sunColor)
                }
                MacSplitBar(a: grid, b: max(0, saved)).padding(.top, 14)
                (Text("Solar reduced power costs by ") + Text("\(MonthMath.pct(saved, grid + saved))%").fontWeight(.bold) + Text("."))
                    .font(.system(size: 15)).padding(.top, 12)
                macLabel("By year").padding(.top, 26).padding(.bottom, 6)
                HStack {
                    Spacer()
                    Text("Paid").frame(width: 80, alignment: .trailing)
                    Text("Saved").frame(width: 70, alignment: .trailing)
                    Text("Generated, kWh").frame(width: 110, alignment: .trailing)
                }
                .font(.system(size: 11, weight: .medium)).foregroundColor(.secondary).padding(.bottom, 6)
                ForEach(years, id: \.self) { y in
                    MacRule()
                    HStack(spacing: 0) {
                        Text(y).font(.system(size: 14))
                        if y == thisYear { Text(" so far").font(.system(size: 12)).foregroundColor(.secondary) }
                        Spacer()
                        Text(MonthMath.dollars(ys[y]?.grid ?? 0)).frame(width: 80, alignment: .trailing)
                        Text(MonthMath.dollars(ys[y]?.saved ?? 0)).fontWeight(.semibold).foregroundColor(SK.sunColor).frame(width: 70, alignment: .trailing)
                        Text(ys[y]?.prod.map { MonthMath.fmt($0) } ?? "–").frame(width: 110, alignment: .trailing)
                    }
                    .font(.system(size: 14)).monospacedDigit().padding(.vertical, 9)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            VStack(alignment: .leading, spacing: 0) {
                (Text("Paid to the ") + Text("grid").fontWeight(.semibold).foregroundColor(.primary)
                 + Text(" and saved by ") + Text("solar").fontWeight(.semibold).foregroundColor(SK.sunColor) + Text(", each month."))
                    .font(.system(size: 12, weight: .medium)).foregroundColor(.secondary)
                MacYearRows(db: db, cost: true, openMonth: openMonth).padding(.top, 8)
                Text("Paler bars are estimates. Click a month to open it.").font(.system(size: 12)).foregroundColor(.secondary).padding(.top, 6)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

struct MacEnergy: View {
    let db: SolarDB
    let openMonth: (String) -> Void

    var body: some View {
        let total = db.lifetime
        let km = (total / 25 * 100 / 1000).rounded() * 1000
        let co2 = (db.lifetime * 0.07 / 10).rounded() * 10
        let since = db.installed.map { String($0.prefix(4)) } ?? "install"
        return HStack(alignment: .top, spacing: 40) {
            VStack(alignment: .leading, spacing: 0) {
                MacBigStat(label: "Generated by solar", value: MonthMath.fmt(total), unit: "kWh", color: SK.sunColor)
                if total > 0 {
                    HStack(spacing: 8) {
                        Image(systemName: "car").foregroundColor(.secondary).frame(width: 20)
                        Text("Enough to drive an EV about \(MonthMath.fmt(km)) km")
                    }
                    .font(.system(size: 14)).padding(.top, 14)
                    HStack(spacing: 8) {
                        Image(systemName: "leaf").foregroundColor(.secondary).frame(width: 20)
                        Text("Avoided about \(MonthMath.fmt(co2)) kg of CO₂ since \(since)")
                    }
                    .font(.system(size: 14)).foregroundColor(.secondary).padding(.top, 8)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            VStack(alignment: .leading, spacing: 0) {
                macLabel("kWh generated each month, with yearly totals.")
                MacYearRows(db: db, cost: false, openMonth: openMonth).padding(.top, 8)
                Text("Click a month to open it.").font(.system(size: 12)).foregroundColor(.secondary).padding(.top, 6)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}
