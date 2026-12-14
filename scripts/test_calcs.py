"""Checks Solar's arithmetic against independent workings, with made-up numbers only.

    python3 scripts/test_calcs.py        # needs: pip install holidays astral; node for the web checks

Each check works the answer out a second way (a separate library, a hand calculation, or the
rule written out again from the OEB's wording) and compares. Nothing here reads real data;
scripts/audit_calcs.py does that in GitHub Actions, where the passphrase is.
"""
import datetime as dt
import json
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build  # noqa: E402
import money  # noqa: E402

TZ = ZoneInfo("America/Toronto")
FAILS = []


def check(ok, what):
    if not ok:
        FAILS.append(what)
        print("FAIL", what)


def close(a, b, tol=0.005):
    return a is not None and b is not None and abs(a - b) <= tol


# ---------- time-of-use periods, every hour from Nov 2022 to the end of 2027 ----------

def oeb_period(t, hols):
    """The OEB's TOU schedule written out again: off-peak all weekend and holiday, and weekdays
    7 pm to 7 am; summer (May 1 to Oct 31) on-peak 11 am to 5 pm, winter on-peak 7 to 11 am and 5 to 7 pm."""
    if t.weekday() >= 5 or t.date() in hols or t.hour >= 19 or t.hour < 7:
        return "off"
    summer = dt.date(t.year, 5, 1) <= t.date() <= dt.date(t.year, 10, 31)
    mid_day = 11 <= t.hour < 17
    return ("on" if mid_day else "mid") if summer else ("mid" if mid_day else "on")


def test_tou():
    import holidays as hl
    for y in range(2022, 2029):
        # the OEB list: New Year's, Family Day, Good Friday, Victoria Day, Canada Day, Civic Holiday,
        # Labour Day, Thanksgiving, Christmas and Boxing Day, moved to a weekday when they fall on a weekend
        # (the OEB's rule, oeb.ca/node/672: on a weekend, the next weekday that isn't a holiday itself)
        lib = hl.country_holidays("CA", subdiv="ON", years=y, observed=False, categories=("public", "optional"))
        actual = sorted(d for d, n in lib.items() if any(k in n for k in ("New Year", "Family", "Good Friday", "Victoria", "Canada Day",
                                                                           "Civic", "Labour", "Thanksgiving", "Christmas", "Boxing")))
        check(len(actual) == 10, f"reference holiday list for {y} has {len(actual)} days")
        want = set()
        for d0 in actual:
            d = d0
            while d.weekday() >= 5 or (d != d0 and d in actual) or d in want:
                d += dt.timedelta(days=1)
            want.add(d)
        got = {d for d in money.holidays(y) if d.weekday() < 5}
        check(got == want, f"TOU holidays {y}: app {sorted(got - want)} extra, {sorted(want - got)} missing")
    t = dt.datetime(2022, 11, 1)
    bad = 0
    while t < dt.datetime(2028, 1, 1):
        hols = money.holidays(t.year)
        if money.tou_period(t) != oeb_period(t, hols):
            bad += 1
        t += dt.timedelta(hours=1)
    check(bad == 0, f"TOU period wrong for {bad} hours")


def test_price_tables():
    for table in (money.TOU_PRICES, money.OER):
        ds = [r[0] for r in table]
        check(ds == sorted(ds), "price table out of order")
    # the OEB sets prices every Nov 1; once a Nov 1 has passed its row must be in
    today = dt.date.today()
    last_nov = dt.date(today.year if today.month >= 11 else today.year - 1, 11, 1).isoformat()
    check(money.TOU_PRICES[-1][0] >= last_nov, f"TOU prices for {last_nov} missing from money.py")
    check(money.OER[-1][0] >= last_nov, f"Ontario Electricity Rebate for {last_nov} missing from money.py")
    # published values (OEB announcements; Toronto Hydro's rates page for Nov 2026)
    for day, off, mid, on in [("2022-11-01", .074, .102, .151), ("2023-11-01", .087, .122, .182), ("2024-11-01", .076, .122, .158),
                              ("2025-11-01", .098, .157, .203), ("2026-11-01", .091, .146, .189)]:
        check(money.prices(day) == {"off": off, "mid": mid, "on": on}, f"TOU prices {day}")
        check(money.prices((dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()) != {"off": off, "mid": mid, "on": on} or day == "2022-11-01",
              f"price change applied before {day}")
    for day, o in [("2022-11-01", .117), ("2023-11-01", .193), ("2024-11-01", .131), ("2025-11-01", .235), ("2026-11-01", .157)]:
        check(money.oer(day) == o, f"OER {day}")


# ---------- one month's bill ----------

def test_month_cost():
    r = {"fixed": 40.0, "perKwh": 0.05, "reg": 0.01}
    imp, exp, buy, cr, o = 600.0, 200.0, 0.12, 0.15, 0.2
    # by hand: energy 72 - 30 = 42; delivery 40 + 0.05*400 = 60; regulatory 4
    # HST 13% of 72 + (40 + 0.05*600) + 4 = 146 -> 18.98; rebate 20% of (42 + 60 + 4) = 21.20
    total, elec, carry = money.month_cost(imp, exp, buy, cr, r, o)
    check(close(elec, 106.0) and close(total, 106.0 + 18.98 - 21.20) and carry == 0, f"month_cost {total} {elec}")
    # credits bigger than the charges: the electricity line is zero and the rest carries forward
    total, elec, carry = money.month_cost(100, 900, 0.1, 0.2, r, o)
    # energy 10 - 180; delivery 40 + 0.05*(-800) = 0; reg -8 -> -178 carried; HST 13% of 10 + 45 - 8 = 47 -> 6.11
    check(close(elec, 0) and close(carry, 178.0) and close(total, 6.11), f"month_cost carry {total} {elec} {carry}")
    # a carried credit comes off next month's line
    total, elec, carry = money.month_cost(imp, exp, buy, cr, r, o, bank=50)
    check(close(elec, 56.0) and carry == 0, "month_cost with a carried credit")


def synthetic():
    """Two years of made-up hourly meter readings and daily production."""
    intervals, hydro, solar = {}, {}, {}
    d = dt.date(2025, 1, 1)
    while d <= dt.date(2026, 10, 31):
        sun_h = 6 + 5 * math.sin((d.timetuple().tm_yday - 80) / 365 * 2 * math.pi)
        prod_day = 0.0
        imp_day = exp_day = 0.0
        for h in range(24):
            t = dt.datetime(d.year, d.month, d.day, h, tzinfo=TZ)
            pv = max(0.0, 1.2 * math.sin(math.pi * (h - (12 - sun_h)) / (2 * sun_h))) if abs(h + 0.5 - 12.5) < sun_h else 0.0
            load = 0.9 + (0.6 if 17 <= h < 21 else 0) + (0.8 if d.month in (12, 1, 2) else 0)
            imp, exp = max(0.0, load - pv), max(0.0, pv - load)
            intervals[t] = (imp, exp)
            prod_day += pv; imp_day += imp; exp_day += exp
        hydro[d.isoformat()] = [imp_day, exp_day]
        solar[d.isoformat()] = round(prod_day, 2)
        d += dt.timedelta(days=1)
    bills = []
    for ym in ("2025-03", "2025-06", "2025-09", "2026-01", "2026-04", "2026-07"):
        y, m = map(int, ym.split("-"))
        days = [k for k in hydro if k.startswith(ym)]
        used = sum(hydro[k][0] for k in days); gen = sum(hydro[k][1] for k in days)
        net = used - gen
        bills.append({"from": f"{ym}-01", "to": f"{ym}-28", "used": used, "generated": gen,
                      "buy": {"on": [used * .2, .2], "mid": [used * .2, .15], "off": [used * .6, .1]},
                      "credit": {"on": [gen * .6, .2], "mid": [gen * .3, .15], "off": [gen * .1, .1]},
                      "delivery": 45 + 0.04 * net, "regulatory": 0.007 * net, "due": 100 + 0.1 * net, "previous": 0})
    return intervals, hydro, solar, bills


def test_build_money():
    intervals, hydro, solar, bills = synthetic()
    out = money.build_money(hydro, solar, intervals, bills, {}, dt.date(2026, 11, 15))
    ms = out["months"]
    fit = out["model"]["byYear"]
    check(close(fit["2025"]["fixed"], 45, 0.01) and close(fit["2025"]["perKwh"], 0.04, 1e-4) and close(fit["2025"]["reg"], 0.007, 1e-4),
          f"delivery fit {fit}")
    for ym, m in ms.items():
        if m.get("preSolar"):
            continue
        if m["grid"] is not None and m["saved"] is not None:
            check(close(m["without"], m["grid"] + m["saved"], 0.011), f"{ym}: without = paid + saved")
        if m["saved"] is not None and m["credits"] is not None and m["selfValue"] is not None:
            check(close(m["saved"], m["credits"] + m["selfValue"], 0.011), f"{ym}: saved = credits + self")
        if m["prod"] is not None and m["exp"] is not None:
            check(close(m["selfUsed"], max(0, m["prod"] - m["exp"]), 0.11), f"{ym}: self used = made - sent back")
        if m["imp"] is not None and ym in [b["to"][:7] for b in bills]:
            b = next(b for b in bills if b["to"][:7] == ym)
            check(m["gridSource"] == "bill" and close(m["grid"], b["due"], 0.006), f"{ym}: billed month uses the bill")
        # avoided rate, worked out again
        y = ym[:4]
        r = fit.get(y) or fit[min(fit, key=lambda k: abs(int(k) - int(y)))]
        o = money.oer(f"{ym}-01")
        check(close(m["avoidedRate"], (m["buyRate"] + r["perKwh"] + r["reg"]) * (1 + money.HST - o), 2e-4), f"{ym}: avoided rate")
    # an estimated month worked out again by hand from the hourly readings
    ym = "2025-10"
    m = ms[ym]
    pr, o = money.prices(f"{ym}-01"), money.oer(f"{ym}-01")
    hrs = {t: v for t, v in intervals.items() if t.strftime("%Y-%m") == ym}
    buy = sum(i * pr[oeb_period(t.replace(tzinfo=None), money.holidays(t.year))] for t, (i, _) in hrs.items())
    cred = sum(e * pr[oeb_period(t.replace(tzinfo=None), money.holidays(t.year))] for t, (_, e) in hrs.items())
    imp = sum(i for i, _ in hrs.values()); exp = sum(e for _, e in hrs.values())
    r = fit["2025"]
    elec = buy - cred + r["fixed"] + (r["perKwh"] + r["reg"]) * (imp - exp)
    hst = 0.13 * (buy + r["fixed"] + r["perKwh"] * imp + r["reg"] * (imp - exp))
    want = elec + hst - o * elec
    check(m["gridSource"] == "estimate" and close(m["grid"], round(want, 2), 0.011), f"{ym}: estimate {m['grid']} vs hand {want:.2f}")
    # this month is estimated with November 2026's prices
    nov = ms.get("2026-11")
    check(nov is None or nov["complete"] is False, "an unfinished month is marked so")


# ---------- the meter files ----------

def test_read_hydro():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "data/hydro").mkdir(parents=True)
        # hourly readings in Eastern Standard Time, stamped at the end of each hour, across the
        # day the clocks went back (Nov 2 2025) and a daily file that also covers those days
        rows = ["Trend Interval,60 Minutes", "Date,kWh Delivered,kWh Received"]
        t = dt.datetime(2025, 11, 1, 1)
        while t <= dt.datetime(2025, 11, 4, 0):
            rows.append(f"{t:%Y-%m-%d %H:%M},1,0.5")
            t += dt.timedelta(hours=1)
        (root / "data/hydro/hourly.csv").write_text("\n".join(rows))
        (root / "data/hydro/daily.csv").write_text("Date,kWh Delivered,kWh Received\n2025-11-01,99,9\n2025-11-02,99,9\n2025-11-05,30,3\n")
        # quarter hours covering only the morning of Nov 5: the daily total must win
        q = ["Trend Interval,15 Minutes", "Date,kWh Delivered,kWh Received"]
        t = dt.datetime(2025, 11, 5, 0, 15)
        while t <= dt.datetime(2025, 11, 5, 6, 0):
            q.append(f"{t:%Y-%m-%d %H:%M},0.1,0")
            t += dt.timedelta(minutes=15)
        (root / "data/hydro/quarter.csv").write_text("\n".join(q))
        old = build.ROOT
        build.ROOT = root
        try:
            got = build.read_hydro()
        finally:
            build.ROOT = old
    # EST 00:00-01:00 on Nov 1 is 1-2 am in Toronto (daylight time), so Nov 1 local starts with the
    # reading that ends 01:00 EST... worked out hour by hour:
    want = {}
    t = dt.datetime(2025, 11, 1, 1)
    while t <= dt.datetime(2025, 11, 4, 0):
        start = (t.replace(tzinfo=dt.timezone(dt.timedelta(hours=-5))) - dt.timedelta(hours=1)).astimezone(TZ)
        want[start.date().isoformat()] = want.get(start.date().isoformat(), 0) + 1
        t += dt.timedelta(hours=1)
    for d, n in want.items():
        if n >= 20:
            check(close(got[d][0], n) and close(got[d][1], n / 2), f"hydro {d}: {got.get(d)} vs {n} hours")
    check(want["2025-11-02"] == 25, "the fall-back day has 25 local hours")
    check(close(got["2025-11-05"][0], 30), f"a part day of quarter hours beat the daily total: {got.get('2025-11-05')}")


# ---------- sunrise and sunset ----------

def test_sun():
    from astral import LocationInfo
    from astral.sun import sun
    loc = LocationInfo("Toronto", "Canada", "America/Toronto", build.LAT, build.LON)
    worst = 0
    d = dt.date(2026, 1, 1)
    while d.year == 2026:
        rise, sset = build.sun_times(d)
        s = sun(loc.observer, date=d, tzinfo=TZ)
        worst = max(worst, abs((rise - s["sunrise"]).total_seconds()), abs((sset - s["sunset"]).total_seconds()))
        d += dt.timedelta(days=1)
    check(worst < 120, f"sunrise/sunset off by up to {worst:.0f} s")
    # the web app's copy of the formula gives the same instants
    js = (HERE.parent / "web/app.js").read_text()
    fn = re.search(r"  function sunTimes\(d\) \{.*?\n  \}\n", js, re.S).group(0)
    days = [(dt.date(2026, 1, 1) + dt.timedelta(days=i)).isoformat() for i in range(0, 365, 7)]
    prog = f"const LAT = () => {build.LAT}, LON = () => {build.LON};\n{fn}\nconsole.log(JSON.stringify({json.dumps(days)}.map((d) => {{ const s = sunTimes(d); return [s.rise.getTime(), s.set.getTime()]; }})));"
    try:
        out = json.loads(subprocess.run(["node", "-e", prog], capture_output=True, text=True, check=True).stdout)
        diff = max(abs(a / 1000 - build.sun_times(dt.date.fromisoformat(d))[0].timestamp()) + abs(b / 1000 - build.sun_times(dt.date.fromisoformat(d))[1].timestamp())
                   for d, (a, b) in zip(days, out))
        check(diff < 1, f"web sunrise differs from the build's by {diff:.1f} s")
    except FileNotFoundError:
        print("skip: node not installed")
    # the iPhone app's copy uses the same constants
    sw = (HERE.parent / "ios/SolarWidgets/WidgetData.swift").read_text()
    for c in ("2451545", "0.0008", "357.5291", "0.98560028", "1.9148", "0.02", "0.0003", "102.9372", "0.0053", "0.0069", "23.4397", "-0.833", "2440587.5"):
        check(c in sw and c in fn, f"sun formula constant {c} differs between the apps")


# ---------- the thermostat day ----------

def test_thermostat_days():
    head = "Date,Time,System Setting,System Mode,Calendar Event,Program Mode,Cool Set Temp (C),Heat Set Temp (C),Current Temp (C),Current Humidity (%RH),Outdoor Temp (C),Wind Speed (km/h),Cool Stage 1 (sec),Heat Stage 1 (sec),Aux Heat 1 (sec),Fan (sec)"
    lines = [head]
    d = "2026-01-14"
    for i in range(288):
        h, mi = divmod(i * 5, 60)
        heat = 300 if 6 <= h < 9 else (150 if h >= 18 else 0)
        aux = 300 if h == 7 and mi < 30 else 0
        setp = 21 if 6 <= h < 22 else 18
        inside = 20.5 if 11 <= h < 16 else 19.8
        lines.append(f"{d},{h:02d}:{mi:02d}:00,heat,heat,,,26,{setp},{inside},35,-8,10,0,{heat},{aux},{heat}")
    text = "\n".join(lines)
    hourly = {}
    daily = build.ecobee_days(text, hourly)
    hourly.pop("_on", None)
    want_hp = (3 * 3600 + 6 * 1800) / 3600
    check(close(daily[d][0], want_hp, 0.01) and close(daily[d][1], 0.5, 0.01), f"ecobee daily hours {daily[d][:2]}")
    sol = [0.0] * 24
    for h in range(8, 17):
        sol[h] = 1.5
    thermo = {"_hourly": hourly}
    build.thermostat_days(thermo, {"hours": {d: sol}})
    c = thermo["days"][d]
    kw_hp, kw_aux = build.HEAT_PUMP_KW, build.BACKUP_KW
    use = [((60 if 6 <= h < 9 else 30 if h >= 18 else 0) / 60 * kw_hp + (30 if h == 7 else 0) / 60 * kw_aux) for h in range(24)]
    check(close(c["kwh"], round(sum(use), 1), 0.051), f"day kWh {c['kwh']} vs {sum(use):.2f}")
    pr = money.prices(d)
    tou = [oeb_period(dt.datetime(2026, 1, 14, h), money.holidays(2026)) for h in range(24)]
    check(c["tou"] == tou, "day view TOU periods")
    check(close(c["cost"], round(sum(u * pr[p] for u, p in zip(use, tou)), 2), 0.006), "day energy cost")
    check(close(c["fromSun"], round(sum(min(u, s) for u, s in zip(use, sol)), 1), 0.051), "day heating from the sun")
    check(c["onShare"] == round(100 * sum(u for u, p in zip(use, tou) if p == "on") / sum(use)), "on-peak share")
    check(c["auxMin"] == 30 and c["hpMin"] == 3 * 60 + 6 * 30, f"runtime minutes {c['auxMin']} {c['hpMin']}")
    check(c["runs"] == 2, f"heat pump starts {c['runs']}")  # one morning run, one evening run
    kinds = [n["kind"] for n in c["notes"]]
    check("backup" in kinds and "jump" not in kinds, f"notes {kinds}")
    b = next(n for n in c["notes"] if n["kind"] == "backup")
    check("6 am jump from 18° to 21°" in b["text"], b["text"])


# ---------- lifetime production ----------

def test_lifetime():
    s = {"lifetimeBase": 1000.0, "lifetimeBaseToday": 2.0, "lifetimeBaseDate": "2026-06-01",
         "daily": {"2026-05-31": 30.0, "2026-06-01": 40.0, "2026-06-02": 0.0}}
    # the base counted June 1 at 2 kWh; June 1 ended at 40 and June 2 has just started
    check(close(build.lifetime_of(s, dt.date(2026, 6, 2)), 1000 - 2 + 40, 0.01), "lifetime after midnight")
    check(close(build.lifetime_of(s, dt.date(2026, 6, 1)), 1000 - 2 + 40, 0.01), "lifetime same day")


def test_bad_files():
    """A spreadsheet with nonsense in it must not stop the update or put a NaN in the data."""
    head = "Date,kWh Delivered,kWh Received\n"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "data/hydro").mkdir(parents=True)
        (root / "data/hydro/a.csv").write_text(head + "2026-01-01,NaN,1\n2026-01-02,5,inf\n2026-01-03,1e999,1\n2026-01-04,4,2\n")
        (root / "data/hydro/b.csv").write_text(head + "0001-01-01 00:30,2,2\n9999-12-31 23:59,1,1\n2026-13-45,1,1\n")
        (root / "data/hydro/c.csv").write_text("Trend Interval,99999999999 hours\n" + head + "2026-01-05 01:00,1,1\n")
        (root / "data/hydro/d.xlsx").write_text("not a spreadsheet at all")
        old, build.ROOT = build.ROOT, root
        try:
            h = build.read_hydro()
        finally:
            build.ROOT = old
    check(h.get("2026-01-04") == [4.0, 2.0] and "2026-01-01" not in h and "2026-01-03" not in h, f"bad hydro rows are skipped, good ones kept: {sorted(h)}")
    check(all(math.isfinite(x) for v in h.values() for x in v), "no NaN or infinity from a hydro file")
    e = ("Date,Time,Heat Set Temp (C),Current Temp (C),Outdoor Temp (C),Heat Stage 1 (sec),Aux Heat 1 (sec),Fan (sec)\n"
         "2026-01-01,00:00:00,20,nan,inf,nan,-300,300\n2026-01-01,00:05:00,20,abc,-3,1e308,0,300\n9999-99-99,00:00:00,20,20,-3,300,0,300\n")
    d = build.ecobee_days(e, {})
    check(list(d) == ["2026-01-01"] and d["2026-01-01"][0] == 1.0 and d["2026-01-01"][1] == 0.0, f"bad thermostat rows are tamed: {d}")
    check("NaN" not in json.dumps(build._finite({"a": [float("nan"), 1.5, {"b": float("inf")}]})), "the last check before publishing removes NaN")


def test_archive():
    """Hourly days leaving the 400-day window go to a monthly archive file, never to nothing."""
    import os
    root, had = build.ROOT, os.environ.get("SITE_PASSPHRASE")
    today = dt.date(2026, 12, 13)
    hrs = {(today - dt.timedelta(days=i)).isoformat(): [round(i / 100, 2)] * 24 for i in range(520)}
    cut = (today - dt.timedelta(days=400)).isoformat()   # 2025-11-08
    try:
        with tempfile.TemporaryDirectory() as tmp:
            build.ROOT = Path(tmp)
            os.environ.pop("SITE_PASSPHRASE", None)
            check(min(build.archive_hours("water", hrs, today)) == cut and not (Path(tmp) / "data").exists(),
                  "without the passphrase nothing is written, the window is just trimmed")
            os.environ["SITE_PASSPHRASE"] = "for-this-test-only"
            kept = build.archive_hours("water", hrs, today)
            folder = Path(tmp) / "data" / "archive" / "water"
            files = sorted(f.stem for f in folder.glob("*.enc"))
            check(files == ["2025-07", "2025-08", "2025-09", "2025-10"], f"one file for each whole month out of the window: {files}")
            check(min(kept) == "2025-11-01" and max(kept) == today.isoformat(), f"the part month rides along until it's whole: {min(kept)}")
            back = {}
            for ym in files:
                back.update(build.read_private(f"data/archive/water/{ym}.json"))
            check(set(back) | set(kept) == set(hrs) and all(back[d] == hrs[d] for d in back), "every day is in the archive or still carried, unchanged")
            check(set(json.loads((folder / "2025-10.enc").read_text())) == {"v", "kdf", "iter", "salt", "iv", "ct"}, "the files are encrypted")
            before = {f.name: f.read_bytes() for f in folder.glob("*.enc")}
            again = build.archive_hours("water", {**kept, "2025-10-05": [9.0] * 24}, today)
            check({f.name: f.read_bytes() for f in folder.glob("*.enc")} == before and "2025-10-05" not in again,
                  "a month already archived is not rewritten, and an archived day is not overwritten")
            (folder / "1990-01.enc").write_text("{}")
            build.archive_hours("water", {**kept, "2025-09-30": [1.0] * 24, "2025-06-30": [1.0] * 24}, today)
            check(not (folder / "1990-01.enc").exists() and (folder / "2025-06.enc").exists(), "files past 10,000 days are dropped, new old days are filed")
            # if the file can't be written, the days are carried, not lost
            real = build.write_private
            build.write_private = lambda *a, **k: (_ for _ in ()).throw(OSError("disk"))
            try:
                stuck = build.archive_hours("solar", hrs, today)
            finally:
                build.write_private = real
            check(set(stuck) == set(hrs), "a failed write keeps every day")
    finally:
        build.ROOT = root
        if had is None:
            os.environ.pop("SITE_PASSPHRASE", None)
        else:
            os.environ["SITE_PASSPHRASE"] = had


def test_water():
    """The Rheem water heater: reading EcoNet's replies, the sums, and never stopping the update."""
    import water
    tz = build.TZ
    hrs = water.hours_of([{"name": str(i), "value": 0.5 if i == 7 else 0} for i in range(24)], "You've used 0.5 kWh units of energy")
    check(hrs is not None and len(hrs) == 24 and hrs[7] == 0.5 and sum(hrs) == 0.5, "hours named 0 to 23 are read")
    hrs = water.hours_of([{"name": i, "value": 1 if i == 24 else 0} for i in range(1, 25)], "")
    check(hrs is not None and hrs[23] == 1, "hours named 1 to 24 are shifted")
    check(water.hours_of([{"name": "Mon", "value": 3}]) is None and water.hours_of([]) is None and water.hours_of(None) is None, "a reply that isn't hours is refused")
    hrs = water.hours_of([{"name": "3", "value": float("nan")}, {"name": "4", "value": -2}, {"name": "5", "value": 900}, {"name": "6", "value": 2}])
    check(hrs[3] == 0 and hrs[4] == 0 and hrs[5] == 0 and hrs[6] == 2 and hrs[0] is None, "nonsense readings count as nothing")
    check(water.hours_of([{"name": "1", "value": 800}], "You've used 800 Wh units")[1] == 0.8, "Wh become kWh")
    now = dt.datetime(2026, 12, 12, 10, 0, tzinfo=tz)
    calls = []

    def fake(path, payload, token=None):
        calls.append(path)
        if path == "/user/auth":
            if payload["password"] != "right":
                raise water.BadSignIn()
            return {"user_token": "t", "options": {"success": True}}
        if path.endswith("getUserDataForApp"):
            return {"success": True, "results": {"locations": [{"equiptments": [{"device_type": "HVAC"}, {"device_type": "WH", "device_name": "1", "serial_number": "S", "@TYPE": "Electric Water Heater", "@RUNNING": "Running"}]}]}}
        day = payload["start_date"][:10]
        return {"success": True, "results": {"energy_usage": {"message": "You've used 6 kWh units of energy",
                "data": [{"name": str(i), "value": 3 if i in (7, 12) else 0} for i in range(24)] if day >= "2026-12-01" else []}}}

    real, water._post = water._post, fake
    try:
        st = water.refresh({}, {"email": "a@b.ca", "password": "right", "at": "x"}, now, lambda m: None)
        check(st["status"] == "ok" and st["hours"]["2026-12-12"][7] == 3 and "2026-12-11" in st["hours"] and st["running"] is True and st["kind"] == "Electric", "a good sign-in reads today and yesterday")
        n = len(calls)
        water.refresh(st, {"email": "a@b.ca", "password": "right", "at": "x"}, now + dt.timedelta(minutes=20), lambda m: None)
        check(len(calls) == n, "it doesn't ask Rheem again within the hour")
        # older days: 20 a run, newest first, and it stops once a month of days in a row is empty
        deep = dict(st, hours=dict(st["hours"]), tried=list(st["tried"]))
        asks = []
        for i in range(1, 8):
            n = len(calls)
            water.refresh(deep, {"email": "a@b.ca", "password": "right", "at": "x"}, now + dt.timedelta(hours=i), lambda m: None)
            asks.append(len(calls) - n - 4)   # less the sign-in, the list, today and yesterday; the first run above asked for 20 too
        check(min(deep["hours"]) == "2026-12-01" and len(deep["hours"]) == 12, f"every past day Rheem has is kept: {min(deep['hours'])}")
        check(max(asks) <= water.BACKFILL_PER_RUN and asks[-1] == 0 and sum(asks) + water.BACKFILL_PER_RUN == 10 + water.END_AFTER, f"it stops asking once a month of days comes back empty: {asks}")
        bad = water.refresh({}, {"email": "a@b.ca", "password": "wrong", "at": "y"}, now, lambda m: None)
        n = len(calls)
        water.refresh(bad, {"email": "a@b.ca", "password": "wrong", "at": "y"}, now + dt.timedelta(hours=1), lambda m: None)
        check(bad["status"] == "signin" and len(calls) == n, "a refused sign-in is reported and not hammered")
        water.refresh(bad, {"email": "a@b.ca", "password": "right", "at": "z"}, now + dt.timedelta(hours=1), lambda m: None)
        check(bad["status"] == "ok", "a new password is tried straight away")

        def broken(path, payload, token=None):
            raise water.Down("HTTP 503")
        water._post = broken
        down = water.refresh(dict(st, fetched="2026-12-12T08:00-05:00"), {"email": "a@b.ca", "password": "right", "at": "x"}, now, lambda m: None)
        check(down["status"] == "down" and down["hours"]["2026-12-12"][7] == 3, "when Rheem is down the readings so far are kept")
        water._post = lambda *a, **k: {"unexpected": [1, 2, 3]}
        check(water.refresh({}, {"email": "a@b.ca", "password": "right"}, now, lambda m: None)["status"] in ("signin", "down"), "an unexpected reply doesn't raise")
    finally:
        water._post = real
    import money
    solar_hours = {"2026-12-11": [0] * 11 + [1, 2, 1] + [0] * 10}
    out = water.published(st, True, solar_hours, {"2026-12-11": [20.0, 1.0]}, {"2026-12-11": 4.0}, now, money)
    d = out["days"]["2026-12-11"]
    check(out["daily"]["2026-12-11"] == 6 and d["sun"] == 2 and d["on"] == 3, f"a day's sums: {d}")   # 12:00 has 2 kWh of sun; 7 am on a Friday in winter is on-peak
    m = out["months"]["2026-12"]
    check(m["kwh"] == max(0, sum(v for k, v in out["daily"].items() if k != "2026-12-12")) and m["busiest"] in (7, 12) and "2026-12-12" in out["hours"], f"the month leaves out today, which is still filling in: {m}")
    check(water.published({}, False, None, None, None, now) is None and water.mask("david@example.com") == "d•••@example.com", "nothing connected publishes nothing; the email is masked")


def test_by_hour():
    qh = [(dt.datetime(2026, 7, 1, 12, 15 * k, tzinfo=TZ), 250.0) for k in range(4)] + [(dt.datetime(2026, 7, 1, 13, 0, tzinfo=TZ), 100.0)]
    h = build._by_hour(qh)
    check(h[12] == 1.0 and h[13] == 0.1 and sum(h) == 1.1, f"quarter hours to hours {h[11:15]}")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            before = len(FAILS)
            try:
                fn()
            except Exception as e:  # a crash is a failure too
                FAILS.append(f"{name} crashed: {type(e).__name__}: {e}")
                print("FAIL", name, "crashed:", e)
            print("ok  " if len(FAILS) == before else "BAD ", name)
    print(f"\n{len(FAILS)} problem(s)" if FAILS else "\nall checks passed")
    sys.exit(1 if FAILS else 0)
