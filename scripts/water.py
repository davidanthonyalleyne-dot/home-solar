"""The Rheem water heater, read through EcoNet (the service behind Rheem's own app).

Rheem publishes no API for this, so it speaks to the same service the EcoNet app does, the way
Home Assistant's integration (pyeconet) does: sign in with the EcoNet email and password, find
the water heater, and ask for its energy report an hour at a time. It only ever reads; nothing
here can change the temperature or the mode.

The sign-in comes from the iPhone app (Settings, Rheem water heater), encrypted with the
passphrase, and is kept the same way in data/econet.enc. The readings are kept in
data/water.enc. The Actions log is public, so nothing here prints a reading, a name, an address
or a serial number: only counts and the kind of error.
"""
import datetime as dt
import json
import urllib.error
import urllib.request

HOST = "https://rheem.rheemconnect.com/api/v/1"
# the EcoNet app's own identifiers (they are the same for every user of the app)
SYSTEM_KEY = "e2e699cb0bb0bbb88fc8858cb5a401"
SYSTEM_SECRET = "E2E699CB0BE6C6FADDB1B0BC9A20"

KEEP_HOURS_DAYS = 400     # hour-by-hour days published to the apps
BACKFILL_DAYS = 399       # how far back to ask for: everything the apps keep hour by hour
BACKFILL_PER_RUN = 20     # past days asked for in one run, to stay polite
END_AFTER = 30            # this many empty days in a row means Rheem has nothing older
EVERY_MIN = 50            # Rheem's numbers change about once an hour
SIGNIN_RETRY_H = 6        # after a refused sign-in, don't hammer the account


class BadSignIn(Exception):
    pass


class Down(Exception):
    pass


def _post(path, payload, token=None):
    headers = {"ClearBlade-SystemKey": SYSTEM_KEY, "ClearBlade-SystemSecret": SYSTEM_SECRET, "Content-Type": "application/json; charset=UTF-8"}
    if token:
        headers["ClearBlade-UserToken"] = token
    req = urllib.request.Request(HOST + path, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403) and path == "/user/auth":
            raise BadSignIn() from None
        raise Down(f"HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
        raise Down(type(e).__name__) from None


def sign_in(email, password):
    r = _post("/user/auth", {"email": email, "password": password})
    if not (r.get("options") or {}).get("success") or not r.get("user_token"):
        raise BadSignIn()
    return r["user_token"]


def heaters(token):
    r = _post(f"/code/{SYSTEM_KEY}/getUserDataForApp", {"resource": "friedrich"}, token)
    if not r.get("success"):
        raise Down("no equipment list")
    out = []
    for loc in (r.get("results") or {}).get("locations") or []:
        for e in loc.get("equiptments") or []:   # Rheem's spelling
            if isinstance(e, dict) and e.get("device_type") == "WH" and "error" not in e:
                out.append(e)
    return out


def usage(token, heater, day, tz):
    """One local day's energy, as 24 hourly kWh (None for hours Rheem didn't give), or None if the
    reply isn't an hour-by-hour day."""
    start = dt.datetime.combine(day, dt.time(0), tz)
    end = dt.datetime.combine(day, dt.time(23, 59, 59, 999000), tz)
    r = _post(f"/code/{SYSTEM_KEY}/dynamicAction", {
        "ACTION": "waterheaterUsageReportView", "device_name": str(heater.get("device_name")), "serial_number": str(heater.get("serial_number")),
        "start_date": start.isoformat(timespec="milliseconds"), "end_date": end.isoformat(timespec="milliseconds"), "usage_type": "energyUsage"}, token)
    if not r.get("success"):
        return None
    u = ((r.get("results") or {}).get("energy_usage")) or {}
    return hours_of(u.get("data"), str(u.get("message", "")))


def hours_of(data, message=""):
    """Rheem's [{name: hour, value: energy}] as 24 kWh values. Hours are named 0 to 23 (or 1 to 24)."""
    words = message.upper().split()
    unit = 0.29307107 if "KBTU" in words else 0.001 if "WH" in words else 1.0   # a gas model reports kBtu; some report Wh
    pts = {}
    for p in data or []:
        try:
            k, v = int(str(p.get("name")).strip()), float(p.get("value") or 0) * unit
        except (TypeError, ValueError, AttributeError):
            return None
        if v != v or v < 0 or v > 50:   # not a number, or not something a household does in an hour
            v = 0.0
        pts[k] = v
    if not pts or len(pts) > 25 or min(pts) < 0 or max(pts) > 24:
        return None
    shift = 1 if max(pts) == 24 and 0 not in pts else 0
    return [round(pts[i + shift], 3) if (i + shift) in pts else None for i in range(24)]


def mask(email):
    name, _, host = (email or "").partition("@")
    return f"{name[:1]}•••@{host}" if host else "•••"


def refresh(state, creds, now, log=print):
    """Bring `state` (what's kept in data/water.enc) up to date. Never raises."""
    state.setdefault("hours", {})
    state.setdefault("tried", [])
    tz = now.tzinfo
    last = state.get("fetched")
    if last and state.get("status") == "ok" and now - dt.datetime.fromisoformat(last) < dt.timedelta(minutes=EVERY_MIN):
        return state
    if state.get("status") == "signin" and state.get("account") == mask(creds.get("email")) and last \
            and state.get("credsAt") == creds.get("at") and now - dt.datetime.fromisoformat(last) < dt.timedelta(hours=SIGNIN_RETRY_H):
        return state   # the same refused password: wait before trying it again
    state["fetched"] = now.isoformat(timespec="minutes")
    state["account"] = mask(creds.get("email"))
    state["credsAt"] = creds.get("at")
    try:
        token = sign_in(creds.get("email", ""), creds.get("password", ""))
        found = heaters(token)
        if not found:
            state["status"] = "noheater"
            log("water: signed in, no water heater on the account")
            return state
        h = found[0]
        state["kind"] = "Heat pump" if "heatpump" in str(h.get("@TYPE", "")).lower().replace(" ", "") else "Electric" if "electric" in str(h.get("@TYPE", "")).lower() else "Water heater"
        run = h.get("@RUNNING")
        state["running"] = bool(run) if isinstance(run, str) else None
        state["online"] = bool(h.get("@CONNECTED", True))
        today = now.date()
        got = 0
        for d in (today, today - dt.timedelta(days=1)):
            hrs = usage(token, h, d, tz)
            if hrs:
                state["hours"][d.isoformat()] = hrs
                got += 1
        # the days before you connected, some each run, each asked for once, newest first, until
        # Rheem has had nothing for a month of days in a row
        asked = empty = 0
        for back in range(2, BACKFILL_DAYS + 1):
            d = (today - dt.timedelta(days=back)).isoformat()
            if d in state["hours"]:
                empty = 0
                continue
            if d in state["tried"]:
                empty += 1
                continue
            if empty >= END_AFTER or asked >= BACKFILL_PER_RUN:
                break
            asked += 1
            hrs = usage(token, h, dt.date.fromisoformat(d), tz)
            state["tried"].append(d)   # only once Rheem has answered, so a day it was down for is asked again
            if hrs and any(v for v in hrs if v):
                state["hours"][d] = hrs
                empty = 0
            else:
                empty += 1
        state["tried"] = sorted(state["tried"])[-BACKFILL_DAYS - 5:]
        state["status"] = "ok" if got else "nodata"
        if got:
            state["updated"] = now.isoformat(timespec="minutes")
            state.pop("downSince", None)
        log(f"water: {got} of 2 recent days read, {asked} older day(s) asked for, {len(state['hours'])} days kept")
    except BadSignIn:
        state["status"] = "signin"
        log("water: EcoNet refused the sign-in")
    except Down as e:
        state["status"] = "down"
        state.setdefault("downSince", now.isoformat(timespec="minutes"))
        log(f"water: EcoNet isn't answering ({e})")
    except Exception as e:  # an unexpected reply must never stop the hourly update
        state["status"] = "down"
        state.setdefault("downSince", now.isoformat(timespec="minutes"))
        log(f"water: unexpected reply ({type(e).__name__})")
    return state


def published(state, connected, solar_hours, hydro, solar_daily, now, money=None):
    """What the apps get: the days, and every sum worked out here so the screens only show them."""
    if not state:
        return None
    hours = {d: [v or 0 for v in hs] for d, hs in (state.get("hours") or {}).items()}
    today = now.date().isoformat()
    daily = {d: round(sum(hs), 2) for d, hs in sorted(hours.items())}
    days = {}
    for d, hs in hours.items():
        date = dt.date.fromisoformat(d)
        price = money.prices(d) if money else {"off": 0.1, "mid": 0.15, "on": 0.2}
        tou = [money.tou_period(dt.datetime.combine(date, dt.time(i))) if money else "off" for i in range(24)]
        sol = (solar_hours or {}).get(d)
        sun = round(sum(min(hs[i], (sol[i] or 0)) for i in range(24)), 2) if sol and len(sol) == 24 else None
        days[d] = {"sun": sun, "on": round(sum(hs[i] for i in range(24) if tou[i] == "on"), 2),
                   "cost": round(sum(hs[i] * price[tou[i]] for i in range(24)), 2)}
    months = {}
    for ym in sorted({d[:7] for d in hours}):
        ds = [d for d in sorted(hours) if d[:7] == ym and (d != today)]   # today is still filling in
        if not ds:
            continue
        kwh = sum(daily[d] for d in ds)
        suns = [days[d]["sun"] for d in ds if days[d]["sun"] is not None]
        sun_kwh = sum(days[d]["sun"] for d in ds if days[d]["sun"] is not None)
        sun_base = sum(daily[d] for d in ds if days[d]["sun"] is not None)
        by_hour = [sum(hours[d][i] for d in ds) for i in range(24)]
        home = [hydro[d][0] - hydro[d][1] + solar_daily[d] for d in ds if d in (hydro or {}) and d in (solar_daily or {})]
        home_water = [daily[d] for d in ds if d in (hydro or {}) and d in (solar_daily or {})]
        months[ym] = {
            "days": len(ds), "kwh": round(kwh, 1), "cost": round(sum(days[d]["cost"] for d in ds), 2),
            "sunPct": round(100 * sun_kwh / sun_base) if suns and sun_base > 0.5 else None,
            "onPct": round(100 * sum(days[d]["on"] for d in ds) / kwh) if kwh > 0.5 else None,
            "typical": round(kwh / len(ds), 1),
            "busiest": max(range(24), key=lambda i: by_hour[i]) if kwh > 0.5 else None,
            "sharePct": round(100 * sum(home_water) / sum(home)) if len(home) >= 3 and sum(home) > 1 else None,
        }
    keep = sorted(hours)[-KEEP_HOURS_DAYS:]
    return {
        "connected": bool(connected), "status": state.get("status") if connected else "off",
        "kind": state.get("kind"), "account": state.get("account") if connected else None,
        "running": state.get("running") if connected and state.get("status") == "ok" else None,
        "updated": state.get("updated"), "downSince": state.get("downSince") if connected else None,
        "since": min(hours) if hours else None,
        "daily": daily, "hours": {d: [round(v, 2) for v in hours[d]] for d in keep},
        "days": {d: days[d] for d in keep}, "months": months,
    }
