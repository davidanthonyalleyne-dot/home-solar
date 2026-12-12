"""Awkward versions of the sample data, for the stress tests.

  python3 scripts/preview_variants.py OUT_DIR

Writes one JSON file per case. The simulator apps open them with -previewData, and the UI tests
read every word on every screen looking for nonsense ("nan", "null", a crash). All of it is the
fake sample data, moved forward so its last day is today.
"""
import copy, datetime, json, os, sys
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
TZ = ZoneInfo("America/Toronto")


def rolled(base, now):
    """The sample, extended so it ends today: missing days copy the same day a year before."""
    v = copy.deepcopy(base)
    s, today = v["solar"], now.date()
    last = datetime.date.fromisoformat(max(s["daily"]))
    d = last
    while d < today:
        d += datetime.timedelta(days=1)
        k, prev = d.isoformat(), (d - datetime.timedelta(days=364)).isoformat()
        s["daily"][k] = s["daily"].get(prev, 3.0)
        v["weather"]["daily"][k] = v["weather"]["daily"].get(prev, [2.0, -3.0, 3, 0.0, 4.0, 0.0])
        if d < today.replace(day=1):
            v["hydro"][k] = v["hydro"].get(prev, [20.0, 0.0])
    t, ym = today.isoformat(), today.isoformat()[:7]
    stamp = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    s["today"] = s["daily"][t] = round(s["daily"][t] * 0.4, 2)
    s["month"] = round(sum(x for k, x in s["daily"].items() if k[:7] == ym), 2)
    s["year"] = round(sum(x for k, x in s["daily"].items() if k[:4] == t[:4]), 2)
    s["todayDate"] = s["historyDate"] = t
    s["updated"] = s["powerAt"] = (stamp - datetime.timedelta(minutes=5)).isoformat(timespec="seconds")
    v["generated"] = now.isoformat(timespec="minutes")
    months = v["money"]["months"]
    shape = months[max(months)]
    m = datetime.date.fromisoformat(max(months) + "-01")
    while m.isoformat()[:7] < ym:
        months[m.isoformat()[:7]] = copy.deepcopy(months.get(f"{m.year - 1}-{m.month:02d}", shape))
        if months[m.isoformat()[:7]].get("gridSource") == "bill":   # there's no bill for a made-up month
            months[m.isoformat()[:7]]["gridSource"] = "estimate"
        m = (m + datetime.timedelta(days=32)).replace(day=1)
    months[ym] = copy.deepcopy(shape)
    # a year and a bit of thermostat days worked out from the weather, so the Climate views have something to draw
    th = v.get("thermostat")
    if th:
        d = today - datetime.timedelta(days=430)
        while d < today:
            k = d.isoformat()
            w = v["weather"]["daily"].get(k)
            if w and k not in th["daily"]:
                out = (w[0] + w[1]) / 2
                heat = round(min(24, max(0, (16 - out) * 0.9)), 2)
                aux = round(max(0, (-6 - out) * 0.5), 2)
                cool = round(min(14, max(0, (out - 21) * 1.5)), 2)
                th["daily"][k] = [heat, aux, cool, round(heat + cool + 1, 2), 20.5, 20.8, round(out, 1), 42]
            d += datetime.timedelta(days=1)
        th["daily"] = dict(sorted(th["daily"].items()))
        th["from"], th["to"] = min(th["daily"]), max(th["daily"])
    tm = (today + datetime.timedelta(days=1)).isoformat()
    if isinstance(v["weather"].get("tomorrow"), list) and v["weather"]["tomorrow"]:
        v["weather"]["tomorrow"][0] = tm
    v["weather"]["current"]["time"] = now.strftime("%Y-%m-%dT%H:%M")
    return fake_water(v, now)


def fake_water(v, now, days=45):
    """A made-up Rheem water heater for the sample: morning showers, evening dishes, weekend laundry."""
    import math, random
    import money, water
    rnd = random.Random(7)
    hours, today = {}, now.date()
    sol = v["solar"].setdefault("hours", {})
    for back in range(days, -1, -1):
        d = today - datetime.timedelta(days=back)
        k = d.isoformat()
        hs = [0.0] * 24
        for h, amount in [(6, 1.4), (7, 2.9), (8, 0.6), (12, 0.4), (18, 1.1), (19, 2.3), (20, 0.9), (22, 0.5)]:
            hs[h] = round(max(0, amount * rnd.uniform(0.5, 1.3)), 2)
        if d.weekday() >= 5:
            hs[11] = round(rnd.uniform(1.5, 3.2), 2); hs[13] = round(rnd.uniform(0.8, 2.4), 2)
        for h in (2, 15):
            hs[h] = round(rnd.uniform(0.1, 0.4), 2)   # keeping the tank warm
        if back == 0:
            hs = [x if i < now.hour else 0.0 for i, x in enumerate(hs)]
        hours[k] = hs
        made = v["solar"]["daily"].get(k)
        if made is not None and k not in sol:   # the day's solar spread over the daylight hours
            bell = [math.exp(-((i - 12.2) / 2.3) ** 2) if 8 <= i <= 16 else 0 for i in range(24)]
            sol[k] = [round(made * x / sum(bell), 2) for x in bell]
    state = {"hours": hours, "status": "ok", "kind": "Electric", "running": True, "account": water.mask("david@example.com"),
             "updated": (now - datetime.timedelta(minutes=50)).isoformat(timespec="minutes")}
    v["water"] = water.published(state, True, sol, v.get("hydro"), v["solar"]["daily"], now, money)
    return v


def variants(base, now):
    V = {"today": base}

    def make(name):
        V[name] = copy.deepcopy(base)
        return V[name]

    v = make("needsconnect"); v["solar"].update(needsConnect=True, connected=False, error="SolarEdge access expired")
    v = make("trouble"); v["solar"].update(authTroubleSince=(now - datetime.timedelta(days=2)).isoformat(timespec="minutes"), error="SolarEdge isn't responding right now")
    v = make("nothermo"); v.pop("thermostat", None)
    v = make("nobills"); v["bills"] = []; v["money"]["backtest"] = []
    v = make("nohydro"); v["hydro"] = {}; v["gridMonthly"] = {}
    v = make("noweather"); v.pop("weather", None)
    v = make("weathernull"); v["weather"]["current"] = None; v["weather"]["tomorrow"] = []
    v = make("nokeys"); v.pop("askKey", None); v.pop("uploadToken", None)
    v = make("nomoney"); v["money"] = None   # what the build publishes when the cost model fails
    v = make("nowater"); v.pop("water", None)
    v = make("watersignin"); v["water"].update(status="signin", running=None)
    v = make("waterdown"); v["water"].update(status="down", running=None, downSince=(now - datetime.timedelta(hours=7)).isoformat(timespec="minutes"))
    v = make("wateroff"); v["water"].update(connected=False, status="off", account=None, running=None)
    v = make("waternew"); v["water"] = {"connected": True, "status": "ok", "kind": "Electric", "account": "d•••@example.com", "running": None, "updated": None,
                                         "since": None, "daily": {}, "hours": {}, "days": {}, "months": {}}
    v = make("nosystem"); v.pop("system", None)
    v = make("solarnulls")
    for k in ("error", "authTroubleSince", "alertsChecked", "nowKw", "today", "month", "year", "lifetime", "peakKw", "installed", "todayCurve", "inverter", "equipment", "benefits"):
        v["solar"][k] = None
    v = make("moneynulls")
    for m in v["money"]["months"].values():
        for k in list(m):
            if k not in ("complete", "estimated"):
                m[k] = None
    # the first hour of a new install: SolarEdge not connected yet and nothing else
    V["empty"] = {"generated": base["generated"], "repo": base["repo"], "solar": {"connected": False, "needsConnect": True},
                  "hydro": {}, "bills": [], "money": {"months": {}, "model": {"hst": 0.13, "byYear": {}}, "backtest": []}}
    V["nothing"] = {}
    # the day after connecting: one day of solar and nothing else
    t = now.date().isoformat()
    V["dayone"] = {"generated": base["generated"], "repo": base["repo"], "hydro": {}, "bills": [],
                   "solar": {"connected": True, "needsConnect": False, "installed": t, "daily": {t: 2.5}, "today": 2.5, "month": 2.5, "year": 2.5,
                             "lifetime": 2.5, "nowKw": 0.4, "todayDate": t, "updated": base["solar"]["updated"], "todayCurve": [["10:00", 0.3], ["10:15", 0.4]]},
                   "money": {"months": {}, "model": {"hst": 0.13, "byYear": {}}, "backtest": []}}
    # the update stopped: last numbers from the end of last month, three days ago and three hours ago
    first = now.date().replace(day=1)
    v = make("lastmonth"); end = first - datetime.timedelta(days=1)
    v["solar"].update(todayDate=end.isoformat(), updated=f"{end.isoformat()}T16:30:00-05:00")
    v = make("threedays"); d3 = now - datetime.timedelta(days=3)
    v["solar"].update(todayDate=d3.date().isoformat(), updated=d3.isoformat(timespec="seconds"))
    v = make("threehours"); v["solar"]["updated"] = (now - datetime.timedelta(hours=3)).isoformat(timespec="seconds")
    # big and tiny numbers, to see what the layout does with them
    v = make("huge"); v["solar"].update(nowKw=11.87, today=88.88, month=1888.8, year=18888.8, lifetime=188888.8, peakKw=12.5)
    for m in v["money"]["months"].values():
        for k in ("grid", "saved", "without", "selfValue"):
            if isinstance(m.get(k), (int, float)):
                m[k] = round(m[k] * 11, 2)
    v = make("tiny"); v["solar"].update(nowKw=0.004, today=0.02, month=0.02, year=0.02, lifetime=0.02)
    v = make("zero"); v["solar"].update(nowKw=0, today=0, month=0, year=0); v["solar"]["daily"][t] = 0; v["solar"]["todayCurve"] = []
    # alerts from SolarEdge and a very long error message
    v = make("alerts")
    v["solar"]["alerts"] = [{"id": 1, "type": "Inverter communication lost for an extended period of time", "category": "COMMUNICATION", "impact": 7,
                             "component": "Inverter 1", "first": (now - datetime.timedelta(hours=5)).isoformat(timespec="seconds")},
                            {"id": 2, "type": None, "category": None, "impact": None, "component": None, "first": None}]
    v["solar"]["status"] = "ERROR"
    v["solar"]["error"] = "SolarEdge said: 429 Too Many Requests. " * 6
    return V


if __name__ == "__main__":
    if sys.argv[1] == "--sample":   # put the made-up water heater into the bundled sample itself, as of the sample's own day
        path = os.path.join(HERE, "..", "ios", "Preview", "sample-data.json")
        s = json.load(open(path))
        when = datetime.datetime.fromisoformat(s["solar"]["todayDate"] + "T10:55:00").replace(tzinfo=TZ)
        json.dump(fake_water(s, when), open(path, "w"))
        sys.exit(0)
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    now = datetime.datetime.now(TZ)
    base = json.load(open(os.path.join(HERE, "..", "ios", "Preview", "sample-data.json")))
    base["uploadToken"] = base["askKey"] = "sample-not-real"
    V = variants(rolled(base, now), now)
    for name, data in V.items():
        json.dump(data, open(os.path.join(out, name + ".json"), "w"))
    print(len(V), "cases:", " ".join(V))
