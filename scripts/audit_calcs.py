"""Checks Solar's figures against the real data, in GitHub Actions where the passphrase is.

The repository is public and so are its Actions logs, so this prints only which checks passed
and how far apart two workings are, in percent. It never prints kWh, dollars or readings.

    SITE_PASSPHRASE=... PAGES_URL=https://.../home-solar/ python3 scripts/audit_calcs.py
"""
import datetime as dt
import json
import sys
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build  # noqa: E402
import money  # noqa: E402

TZ = ZoneInfo("America/Toronto")
FAILS, NOTES = [], []


def result(ok, what, warn=False):
    print(("ok   " if ok else "WARN " if warn else "FAIL ") + what)
    if not ok:
        (NOTES if warn else FAILS).append(what)


def pct(a, b):
    return 0.0 if not b else (a - b) / b * 100


def main():
    if not build._passphrase():
        print("SITE_PASSPHRASE isn't set; nothing to check")
        return 1
    bills = (build.read_private("data/bills.json") or {}).get("bills") or []
    solar_bills = [b for b in bills if not b.get("preSolar")]
    hydro = build.read_hydro()
    intervals = build.HYDRO_INTERVALS
    prev = build.previous_data()
    solar = prev.get("solar") or {}
    daily = solar.get("daily") or {}
    print(f"\n{len(bills)} bills, {len(hydro)} meter days, {len(intervals)} interval readings, {len(daily)} solar days\n")

    # 1. each bill adds up the way the printed one does (the same sums as check_bills.py)
    for b in bills:
        buy = sum(round(k * r, 2) for k, r in b["buy"].values())
        cred = sum(round(k * r, 2) for k, r in b["credit"].values())
        elec = round(buy - cred + b["delivery"] + b["regulatory"], 2)
        due = round(b["electricity"] + b.get("other", 0) + b["hst"] - b["rebate"] + b.get("previous", 0), 2)
        result(abs(elec - b["electricity"]) <= 0.05 and abs(due - b["due"]) <= 0.02, f"bill to {b['to']}: lines add up to its totals")

    # 2. the prices the app uses are the ones on the bills
    for b in solar_bills:
        start, end = dt.date.fromisoformat(b["from"]), dt.date.fromisoformat(b["to"])
        days = [(start + dt.timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
        for p in ("on", "mid", "off"):
            k, rate = b["buy"][p]
            if k <= 0:
                continue
            cands = sorted({money.prices(d)[p] for d in days})
            ok = any(abs(rate - c) < 5e-4 for c in cands) or (len(cands) > 1 and cands[0] - 5e-4 <= rate <= cands[-1] + 5e-4)
            result(ok, f"bill to {b['to']}: {p}-peak price on the bill matches money.py" + ("" if ok else f" (off by {pct(min(cands, key=lambda c: abs(c - rate)), rate):+.1f}%)"))
            ck, cr = b["credit"][p]
            if ck > 0:
                result(abs(cr - rate) < 5e-4, f"bill to {b['to']}: {p}-peak credit is at the price bought at")

    # 3. the rebate and HST, as money.py works them, against what each bill charged
    fitted, rates = money._fit_rates(solar_bills)
    for b in solar_bills:
        if b["electricity"] <= 0:
            continue
        o = money.oer(b["to"])
        o_from = money.oer(b["from"])
        rr = b["rebate"] / b["electricity"]
        ok = min(abs(rr - o), abs(rr - o_from)) < 0.003 or min(o, o_from) - 0.003 <= rr <= max(o, o_from) + 0.003
        result(ok, f"bill to {b['to']}: rebate is {rr * 100:.1f}% of the electricity line, money.py says {o * 100:.1f}%", warn=True)
        credit = sum(k * r for k, r in b["credit"].values())
        if (dt.date.fromisoformat(b["to"]) - dt.date.fromisoformat(b["from"])).days < 20:
            continue  # a short bill's prorated fixed charge isn't what the model is for (and it isn't fitted on them)
        r = rates(b["to"][:7])
        base = b["electricity"] + credit + r["perKwh"] * b["generated"]
        result(abs(pct(money.HST * base, b["hst"])) < 2, f"bill to {b['to']}: HST as modelled is {pct(money.HST * base, b['hst']):+.1f}% from the bill", warn=True)

    # 4. the meter data against the kWh printed on the bills
    for b in solar_bills:
        start, end = dt.date.fromisoformat(b["from"]), dt.date.fromisoformat(b["to"])
        days = [(start + dt.timedelta(days=i)).isoformat() for i in range((end - start).days)]  # from the reading to the reading
        if not all(d in hydro for d in days):
            continue
        imp = sum(hydro[d][0] for d in days); exp = sum(hydro[d][1] for d in days)
        result(abs(pct(imp, b["used"])) < 3, f"bill to {b['to']}: meter days add to {pct(imp, b['used']):+.1f}% of the bill's kWh bought", warn=True)
        if b["generated"] > 20:
            result(abs(pct(exp, b["generated"])) < 3, f"bill to {b['to']}: meter days add to {pct(exp, b['generated']):+.1f}% of the bill's kWh sent back", warn=True)

    # 5. the cost model, re-run on the real data, keeps its own sums
    out = money.build_money(hydro, daily, intervals, bills, (build.read_private("data/grid_monthly.json") or {}).get("months"), dt.datetime.now(TZ).date())
    bad = defaultdict(list)
    for ym, m in out["months"].items():
        if m.get("preSolar"):
            continue
        if m["grid"] is not None and m["saved"] is not None and abs(m["without"] - m["grid"] - m["saved"]) > 0.011:
            bad["without = paid + saved"].append(ym)
        if None not in (m["saved"], m["credits"], m["selfValue"]) and abs(m["saved"] - m["credits"] - m["selfValue"]) > 0.011:
            bad["saved = credits + used straight from the panels"].append(ym)
        if m["saved"] is not None and m["saved"] < 0 and (m["prod"] or 0) > 10:
            bad["solar saved something in a month it made power"].append(ym)
        b = next((x for x in solar_bills if x["to"][:7] == ym), None)
        # every bill that ended in the month counts (a month can hold the last bill before solar too)
        if b and abs(m["grid"] - sum(x["due"] - x.get("previous", 0) for x in bills if x["to"][:7] == ym)) > 0.011:
            bad["a billed month shows the bill"].append(ym)
        days = [d for d in hydro if d.startswith(ym)]
        if not b and len(days) >= 25 and m["imp"] is not None and abs(m["imp"] - round(sum(hydro[d][0] for d in days), 1)) > 0.11:
            bad["an estimated month's kWh are its days added up"].append(ym)
        pd = [v for k, v in daily.items() if k.startswith(ym) and v is not None]
        if pd and m["prod"] is not None and abs(m["prod"] - round(sum(pd), 1)) > 0.11:
            bad["a month's solar is its days added up"].append(ym)
    # months with more than one bill ending in them (a meter change, the first net metering bill)
    by_month = defaultdict(list)
    for b in bills:
        by_month[b["to"][:7]].append(b)
    for ym, bs in sorted(by_month.items()):
        if len(bs) < 2 or ym not in out["months"]:
            continue
        m = out["months"][ym]
        total = round(sum(b["due"] - b.get("previous", 0) for b in bs), 2)
        kinds = ", ".join(f"{b['from']} to {b['to']}{' (before solar)' if b.get('preSolar') else ''}" for b in bs)
        result(m["grid"] is not None and abs(m["grid"] - total) <= 0.011,
               f"{ym} has {len(bs)} bills ({kinds}); the month shows {pct(m['grid'] or 0, total):+.1f}% of all of them added up")
    for what in ("without = paid + saved", "saved = credits + used straight from the panels", "solar saved something in a month it made power",
                 "a billed month shows the bill", "an estimated month's kWh are its days added up", "a month's solar is its days added up"):
        result(not bad[what], what + (f" (not in {', '.join(bad[what])})" if bad[what] else ""))
    offs = sorted(abs(x["off"]) for x in out["backtest"])
    if offs:
        result(offs[len(offs) // 2] < 0.05, f"estimates of billed months: typical miss {offs[len(offs) // 2] * 100:.1f}%, worst {offs[-1] * 100:.1f}% ({len(offs)} months)", warn=True)
    pub = (prev.get("money") or {}).get("months") or {}
    same = [ym for ym in out["months"] if ym in pub and ym < dt.datetime.now(TZ).strftime("%Y-%m")]
    diff = [ym for ym in same if out["months"][ym].get("grid") != pub[ym].get("grid") or out["months"][ym].get("saved") != pub[ym].get("saved")]
    result(not diff, f"the published months match this code's ({len(same) - len(diff)} of {len(same)}" + (f"; differ: {', '.join(diff)})" if diff else ")"), warn=True)

    # 6. the day's numbers: solar sent back can't be more than solar made
    both = [d for d in hydro if d in daily and daily[d] is not None]
    over = [d for d in both if hydro[d][1] > daily[d] + 0.5]
    result(len(over) <= max(2, len(both) // 100), f"days sending back more than the panels made: {len(over)} of {len(both)}" + (f" (latest {over[-1]})" if over else ""), warn=True)
    neg = [d for d, (i, e) in hydro.items() if i < 0 or e < 0]
    result(not neg, f"meter days with a negative reading: {len(neg)}")

    # 7. Now's totals are the days added up
    td = solar.get("todayDate")
    if td:
        ym, y = td[:7], td[:4]
        result(abs((solar.get("month") or 0) - round(sum(v or 0 for k, v in daily.items() if k.startswith(ym)), 1)) <= 0.11, "this month's solar is its days added up")
        result(abs((solar.get("year") or 0) - round(sum(v or 0 for k, v in daily.items() if k.startswith(y)), 1)) <= 0.11, "this year's solar is its days added up")
        tot = sum(v or 0 for v in daily.values())
        result(abs(pct(solar.get("lifetime") or 0, tot)) < 2, f"lifetime solar is {pct(solar.get('lifetime') or 0, tot):+.2f}% from the days added up", warn=True)
        if "lifetimeBase" in solar:
            result(abs((solar.get("lifetime") or 0) - build.lifetime_of(solar, dt.date.fromisoformat(td))) <= 0.11, "lifetime as published matches lifetime_of()", warn=True)
    hrs = solar.get("hours") or {}
    off_days = [d for d, h in hrs.items() if d in daily and daily[d] and abs(pct(sum(h), daily[d])) > 3]
    result(len(off_days) <= len(hrs) // 50, f"hour-by-hour solar adds up to the day's total within 3% ({len(hrs) - len(off_days)} of {len(hrs)} days)", warn=True)

    # 8. the thermostat files: runtimes fit inside their 5-minute rows
    th_dir = build.ECOBEE_DIR
    over, two, rows = 0, 0, 0
    for f in sorted(th_dir.glob("*.enc")) if th_dir.exists() else []:
        import csv
        import io
        text = build.unseal(json.loads(f.read_text())).decode("utf-8", "replace")
        r = [x for x in csv.reader(io.StringIO(text)) if x and not x[0].startswith("#")]
        head = r[0]
        ix = lambda n: head.index(n) if n in head else None
        h1, h2, a1, a2 = ix("Heat Stage 1 (sec)"), ix("Heat Stage 2 (sec)"), ix("Aux Heat 1 (sec)"), ix("Aux Heat 2 (sec)")
        num = lambda row, i: float(row[i]) if i is not None and i < len(row) and row[i] not in ("",) else 0.0
        for row in r[1:]:
            if len(row) < 3:
                continue
            rows += 1
            if num(row, h2) > 0 or num(row, a2) > 0:
                two += 1
            if num(row, h1) + num(row, h2) > 300 or num(row, a1) + num(row, a2) > 300:
                over += 1
    if rows:
        result(over == 0, f"thermostat rows with more than 5 minutes of runtime: {over} of {rows}")
        result(True, f"thermostat rows using a second stage: {two} of {rows}")
    days = ((prev.get("thermostat") or {}).get("days") or {})
    bad_h = [d for d, c in days.items() if any((x or 0) > 60 for x in (c.get("hp") or []) + (c.get("aux") or []) + (c.get("cool") or []))]
    result(not bad_h, f"day view hours with more than 60 minutes running: {len(bad_h)} days" + (f" ({', '.join(bad_h)})" if bad_h else ""), warn=all(d[5:7] in ("10", "11") for d in bad_h))

    print(f"\n{len(FAILS)} failed, {len(NOTES)} to look at")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
