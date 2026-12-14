"""Builds the site into _site/.

Reads Toronto Hydro exports from data/hydro/ (.xlsx or .csv) and pulls
production from the SolarEdge Monitoring API V2, then writes everything the app
needs to _site/data.json.

SolarEdge V2 uses OAuth. The refresh token changes every time it is used, so
right after each refresh the new one is saved back to the repository's secrets
with the GitHub CLI. No credential is ever written to the site.

To keep inside the free tier (about 2,000 calls a month) the build reuses the
previously published data.json and only asks SolarEdge for what changed:
today's quarter-hour production on every daytime run, and the daily history,
lifetime total and site details once a day.
"""
import base64
import hashlib
import csv
import datetime as dt
import glob
import json
import math
import re
import os
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Toronto")
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "_site"
API = "https://monitoringapi.solaredge.com/v2"
TOKEN_URL = API + "/oauth2/token"
AUTHORIZE_URL = "https://connect.solaredge.com/authorize"
NIGHT = (22, 5)  # scheduled runs skip SolarEdge between 10 pm and 5 am
# SolarEdge's newer API charges a credit per request; the free plan has 2,000 a month. Live checks
# are spread over the daylight hours so the month never runs out (SE_CREDITS overrides the allowance).
SE_CREDITS = int(os.environ.get("SE_CREDITS") or 2000)
SE_RESERVE = 10  # a day's worth for history, alerts and inverter readings


def log(msg):
    print(msg, file=sys.stderr)


def gh_output(key, value):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            f.write(f"{key}={value}\n")


# ---------- Toronto Hydro ----------

def _parse_time(v):
    if isinstance(v, dt.datetime):
        return v
    if isinstance(v, dt.date):
        return dt.datetime(v.year, v.month, v.day)
    s = str(v or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%m/%d/%Y %H:%M", "%m/%d/%Y"):
        try:
            t = dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
        # a typo'd year (0001, 9999) would overflow when the time is moved between time zones
        return t if 2000 <= t.year <= 2100 else None
    return None


def _num(v):
    """A number, or None. "NaN" and "inf" are not numbers here: one of them in a spreadsheet would
    spread through every total and end up in data.json, which no app can read with a NaN in it."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _finite(o):
    """The same data with any NaN or infinity turned into null, as a last check before publishing."""
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _finite(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_finite(v) for v in o]
    return o


def _rows(path):
    if path.suffix.lower() == ".csv":
        with open(path, newline="", encoding="utf-8-sig") as f:
            yield from csv.reader(f)
    else:
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        for ws in wb.worksheets:
            ws.reset_dimensions()  # Toronto Hydro's export reports a wrong sheet size
            yield from ws.iter_rows(values_only=True)


def _hydro_file(path):
    """One Toronto Hydro export: ({day: (imp, exp)}, {interval start: (imp, exp)}, {interval start: minutes})."""
    EST = dt.timezone(dt.timedelta(hours=-5))
    by_day, by_interval, steps = {}, {}, {}
    f = str(path)
    imp_cols = exp_cols = None
    step = None  # minutes per reading; None means one reading per day
    n = 0
    for row in _rows(Path(f)):
        cells = list(row or [])
        if imp_cols is None:
            first = str(cells[0] if cells else "").lower()
            if first.startswith("trend interval") and len(cells) > 1:
                v = str(cells[1]).lower().split()
                if len(v) >= 2 and v[0].isdigit() and v[1].startswith("min"):
                    step = int(v[0])
                elif len(v) >= 2 and v[0].isdigit() and v[1].startswith("hour"):
                    step = int(v[0]) * 60
                if step is not None and not 1 <= step <= 1440:
                    step = None
            labels = [str(c or "").lower() for c in cells]
            if any("delivered" in c for c in labels) and any("received" in c for c in labels):
                # the export can repeat each column when the meter's channel changes
                # part way through (e.g. from October 2026), with each row filled in only one of them
                # some exports also carry kVAh and loss-adjusted copies of each channel
                # (and older meters alongside the current one); use only the plain kWh ones
                plain = lambda word: [i for i, c in enumerate(labels) if f"kwh {word}" in c and "with" not in c]
                imp_cols = plain("delivered") or [i for i, c in enumerate(labels) if "delivered" in c]
                exp_cols = plain("received") or [i for i, c in enumerate(labels) if "received" in c]
            continue
        if not cells:
            continue
        t = _parse_time(cells[0])
        imps = [v for v in (_num(cells[i]) for i in imp_cols if i < len(cells)) if v is not None]
        exps = [v for v in (_num(cells[i]) for i in exp_cols if i < len(cells)) if v is not None]
        if t is None or not imps or not exps:
            continue
        if step is None and (t.hour or t.minute):
            step = 60  # times within the day without a header saying so: treat as hourly
        if step:
            # kept in UTC: in local time the hour the clocks go back happens twice, and two
            # Toronto times on that day compare equal, so one of them would overwrite the other
            start = (t.replace(tzinfo=EST) - dt.timedelta(minutes=step)).astimezone(dt.timezone.utc)
            by_interval[start] = (sum(imps), sum(exps))
            steps[start] = step
        else:
            by_day[t.date().isoformat()] = (sum(imps), sum(exps))
        n += 1
    kind = f"{step}-minute" if step else "daily"
    log(f"hydro: {Path(f).name}: {n} {kind} readings" if imp_cols is not None else f"hydro: {Path(f).name}: no Delivered/Received columns found, skipped")
    return by_day, by_interval, steps


def read_hydro():
    """Returns {date: [imported kWh, exported kWh]} from every file in data/hydro.

    Toronto Hydro exports come as daily or as hourly/15-minute readings. Times are
    Eastern Standard Time all year (no daylight saving) and mark the end of each
    interval, so interval readings are moved to the start of their interval and to
    Toronto local time before being added up by day. Where a day has both interval
    and daily readings, the interval ones win; overlapping files never double count.
    """
    EST = dt.timezone(dt.timedelta(hours=-5))
    by_day, by_interval = {}, {}
    STEPS.clear()
    files = sorted(glob.glob(str(ROOT / "data/hydro/*.xlsx")) + glob.glob(str(ROOT / "data/hydro/*.csv"))
                   + glob.glob(str(ROOT / "data/hydro/*.enc")))
    import tempfile
    tmp = tempfile.TemporaryDirectory()
    for i, f in enumerate(files):
        if f.endswith(".enc"):
            if not _passphrase():
                continue
            # an export added from the app: decrypt it to a scratch copy to read
            plain = Path(tmp.name) / f"{i}{Path(f[:-4]).suffix}"
            plain.write_bytes(unseal(json.loads(Path(f).read_text())))
            f = str(plain)
        # one unreadable spreadsheet must not stop the hourly update: skip it and say so (the type of
        # error only; the Actions log is public and the message can quote the file)
        try:
            day_part, interval_part, steps_part = _hydro_file(Path(f))
        except Exception as e:
            log(f"::warning::hydro: {Path(f).name} couldn't be read ({type(e).__name__}), skipped")
            continue
        by_day.update(day_part); by_interval.update(interval_part); STEPS.update(steps_part)
    from_intervals = defaultdict(lambda: [0.0, 0.0, 0])
    for t, (imp, exp) in by_interval.items():
        x = from_intervals[t.astimezone(TZ).date().isoformat()]
        x[0] += imp; x[1] += exp; x[2] += STEPS.get(t, 60)
    global HYDRO_INTERVALS
    HYDRO_INTERVALS = by_interval
    daily = {d: [v[0], v[1]] for d, v in by_day.items()}
    for d, (imp, exp, count) in from_intervals.items():
        if d not in daily or count >= 20 * 60:  # 20+ hours of intervals beat a daily total (count is minutes covered)
            daily[d] = [imp, exp]
    return dict(sorted(daily.items()))


# ---------- SolarEdge V2 ----------

class AuthError(Exception):
    pass


def _http(req):
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read() or b"null")
        except ValueError:
            body = None
        return e.code, body
    except (urllib.error.URLError, OSError, ValueError) as e:
        return 0, {"error": f"network error: {e}"}


def token_request(data):
    """POST to the token endpoint. Known clients use JSON with the credentials in
    the body; fall back to a form post with Basic auth if that is refused."""
    cid, secret = os.environ["SOLAREDGE_CLIENT_ID"].strip(), os.environ["SOLAREDGE_CLIENT_SECRET"].strip()
    headers = {"Accept": "application/json", "User-Agent": "home-solar"}
    attempts = [
        urllib.request.Request(TOKEN_URL, method="POST",
                               data=json.dumps({**data, "client_id": cid, "client_secret": secret}).encode(),
                               headers={**headers, "Content-Type": "application/json"}),
        urllib.request.Request(TOKEN_URL, method="POST", data=urllib.parse.urlencode(data).encode(),
                               headers={**headers, "Content-Type": "application/x-www-form-urlencoded",
                                        "Authorization": "Basic " + base64.b64encode(f"{cid}:{secret}".encode()).decode()}),
    ]
    seen = []
    for req in attempts:
        status, body = _http(req)
        if status < 400 and isinstance(body, dict) and body.get("access_token"):
            return body
        b = body if isinstance(body, dict) else {}
        seen.append((status, f"HTTP {status}: {b.get('error_description') or b.get('detail') or b.get('error') or ''}".strip()))
    err = AuthError(f"token request refused ({'; '.join(m for _, m in seen)})")
    # a server error or no answer on every attempt is SolarEdge having trouble, not a dead sign-in
    err.temporary = all(st >= 500 or st == 0 for st, _ in seen)
    raise err


# Where the newest SolarEdge refresh token is kept between runs (encrypted, as .token-cache/solaredge_token.enc).
# The folder isn't committed: deploy.yml carries it from run to run in the Actions cache.
TOKEN_CACHE = ".token-cache/solaredge_token.json"


def save_refresh_token(token):
    """Store the new refresh token as a repository secret. It must happen right
    away: the old one stopped working the moment it was used."""
    if not os.environ.get("GH_TOKEN") or not os.environ.get("GITHUB_REPOSITORY"):
        raise RuntimeError("GH_PAT secret is missing, so the new refresh token can't be saved")
    print(f"::add-mask::{token}")
    subprocess.run(["gh", "secret", "set", "SOLAREDGE_REFRESH_TOKEN", "--repo", os.environ["GITHUB_REPOSITORY"]],
                   input=token.encode(), check=True, capture_output=True)


CALLS = 0


def api_get(token, path, params=None):
    global CALLS
    CALLS += 1
    url = f"{API}{path}" + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json",
                                               "User-Agent": "home-solar"})
    for attempt in range(2):
        status, body = _http(req)
        if status == 429 and attempt == 0:
            time.sleep(15)
            continue
        if status in (401, 403):
            raise AuthError(f"{path}: HTTP {status}")
        if status >= 400 or status == 0:
            raise RuntimeError(f"{path}: HTTP {status} {body}")
        return body
    raise RuntimeError(f"{path}: rate limited")


def _instant(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _find(data, *keys):
    """First value for any of keys, searching nested dicts."""
    if isinstance(data, dict):
        for k in keys:
            if k in data and data[k] is not None:
                return data[k]
        for v in data.values():
            r = _find(v, *keys)
            if r is not None:
                return r
    return None


def _series(body):
    """[(datetime or None, Wh)] from a {unit, values:[{timestamp, value}]} envelope."""
    values = _find(body, "values") if not isinstance(body, list) else body
    unit = str(_find(body, "unit", "units") or "WH").upper() if isinstance(body, dict) else "WH"
    factor = {"WH": 1, "KWH": 1000, "MWH": 1e6, "W": 1, "KW": 1000}.get(unit, 1)
    out = []
    for v in values or []:
        if not isinstance(v, dict):
            continue
        ts = v.get("timestamp") or v.get("date") or v.get("time")
        val = v.get("value")
        out.append((_ts(ts), None if val is None else float(val) * factor))
    return out


def _ts(s):
    if not s:
        return None
    s = str(s).replace("Z", "+00:00").replace(" ", "T")
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    return t.astimezone(TZ) if t.tzinfo else t.replace(tzinfo=TZ)


def _day_of(t):
    # DAY buckets may come back as local midnight or as UTC midnight; adding
    # 12 hours lands both on the right calendar day.
    return (t + dt.timedelta(hours=12)).date().isoformat()


def _by_hour(qh):
    """24 hourly kWh from [(local time, Wh)] quarter hours."""
    out = [0.0] * 24
    for t, v in qh:
        if t and v:
            out[t.astimezone(TZ).hour] += v / 1000
    return [round(x, 2) for x in out]


ARCHIVE_AFTER = 400    # days kept hour by hour in data.json, which every refresh downloads
ARCHIVE_MAX = 10000    # days kept in the archive after that (about 27 years)


def archive_hours(kind, hrs, today):
    """Hour-by-hour days that have left the 400-day window are moved into data/archive/<kind>/<YYYY-MM>.json
    (encrypted and saved in the repository like the meter files), not thrown away. A month is written once
    every day of it is out of the window, so each file is written a single time and the repository doesn't
    grow with rewrites; until then its days ride along in data.json. Returns the days to keep carrying.
    Nothing is dropped unless it has been read back from its archive file."""
    cut = (today - dt.timedelta(days=ARCHIVE_AFTER)).isoformat()
    old = {d: h for d, h in hrs.items() if d < cut}
    keep = {d: hrs[d] for d in sorted(hrs) if d >= cut}
    if not old:
        return keep
    if not _passphrase():   # nothing private is ever written unencrypted: without the passphrase, just trim
        return keep
    try:
        folder = ROOT / "data" / "archive" / kind
        moved = 0
        for ym in sorted({d[:7] for d in old}):
            y, m = int(ym[:4]), int(ym[5:7])
            month_end = (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)).isoformat()
            mine = {d: h for d, h in old.items() if d[:7] == ym}
            if month_end >= cut:      # part of the month is still in the window: wait for the rest
                keep.update(mine)
                continue
            path = f"data/archive/{kind}/{ym}.json"
            have = read_private(path) or {}
            want = {**mine, **have}   # a day already archived is never overwritten
            if want != have:
                folder.mkdir(parents=True, exist_ok=True)
                write_private(path, dict(sorted(want.items())))
            saved = read_private(path) or {}
            if all(d in saved for d in mine):
                moved += len(mine)
            else:                     # couldn't confirm the file: keep carrying the days and try again next run
                keep.update(mine)
        if moved:
            log(f"archive: {moved} {kind} day(s) moved out of data.json")
            floor = (today - dt.timedelta(days=ARCHIVE_MAX)).isoformat()[:7]
            for f in folder.glob("*.enc"):
                if f.stem < floor:
                    f.unlink()
        return dict(sorted(keep.items()))
    except Exception as e:  # an archive problem must never cost data or fail the build: carry everything
        log(f"::warning::archive of {kind} hours skipped ({type(e).__name__})")
        return {d: hrs[d] for d in sorted(hrs)}


def _keep_hours(hrs, today):
    return archive_hours("solar", hrs, today)


def fetch_daily(token, start, end, monthly=False):
    """Daily production (kWh) between two local dates. Falls back to month-sized
    requests if the API won't return the whole span in one call."""
    def one(a, b):
        body = api_get(token, f"/sites/{SITE}/energy", {
            "resolution": "DAY", "unit": "WH",
            "from": _instant(dt.datetime.combine(a, dt.time(), TZ)),
            "to": _instant(min(dt.datetime.combine(b + dt.timedelta(days=1), dt.time(), TZ), dt.datetime.now(TZ)))})
        return {_day_of(t): round(v / 1000, 2) for t, v in _series(body) if t and v is not None}
    try:
        if monthly and (end - start).days > 31:
            raise RuntimeError("known to be longer than one request allows")
        return one(start, end)
    except RuntimeError as e:
        if (end - start).days <= 31:
            raise
        log(f"solaredge: fetching daily history month by month ({e})")
        out, a = {}, start
        while a <= end:
            b = min(a + dt.timedelta(days=30), end)
            out.update(one(a, b))
            a = b + dt.timedelta(days=1)
            time.sleep(7)  # 10 calls a minute
        return out


def system_info():
    """The equipment list, plus serial and meter numbers from a secret so they never sit in the public repo."""
    try:
        info = json.loads((ROOT / "data/system.json").read_text())
    except (OSError, ValueError):
        return None
    info.pop("note", None)
    try:
        info["private"] = json.loads(os.environ.get("SYSTEM_PRIVATE") or "{}")
    except ValueError:
        info["private"] = {}
    try:  # the heat pump's serials live in their own secret, so the solar one needn't be retyped
        info["private"].update(json.loads(os.environ.get("HVAC_PRIVATE") or "{}"))
    except ValueError:
        pass
    return info


def authorize_url():
    cid, base = os.environ.get("SOLAREDGE_CLIENT_ID", "").strip(), os.environ.get("PAGES_URL", "").rstrip("/")
    if not cid or not base:
        return None
    return AUTHORIZE_URL + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": cid, "redirect_uri": f"{base}/callback.html",
        "scope": "SITE_DATA DEVICE_DATA", "access_duration": "24", "external_id": "home-solar"})


def previous_data():
    base = os.environ.get("PAGES_URL", "").rstrip("/")
    if not base:
        return {}
    try:
        with urllib.request.urlopen(f"{base}/data.json?ts={int(time.time())}", timeout=20) as r:
            body = json.load(r)
    except Exception as e:
        log(f"previous data.json not available ({e}), starting fresh")
        return {}
    if isinstance(body, dict) and "ct" in body:
        global PREV_SALT
        if not _passphrase():
            log("::warning::The published data is encrypted but SITE_PASSPHRASE isn't set; starting fresh")
            return {}
        try:
            PREV_SALT = base64.b64decode(body["salt"])
            return decrypt_data(body)
        except Exception:
            PREV_SALT = None
            log("::warning::Couldn't decrypt the published data (was the passphrase changed?); reloading everything")
            return {}
    return body


def sun_times(day):
    """Sunrise and sunset in Toronto time for a date (NOAA sunrise equation)."""
    import math
    rad = math.pi / 180
    jd = dt.datetime(day.year, day.month, day.day, 12, tzinfo=dt.timezone.utc).timestamp() / 86400 + 2440587.5
    n = round(jd - 2451545 + 0.0008)
    js = n - LON / 360
    M = (357.5291 + 0.98560028 * js) % 360
    C = 1.9148 * math.sin(M * rad) + 0.02 * math.sin(2 * M * rad) + 0.0003 * math.sin(3 * M * rad)
    L = (M + C + 180 + 102.9372) % 360
    jt = 2451545 + js + 0.0053 * math.sin(M * rad) - 0.0069 * math.sin(2 * L * rad)
    dec = math.asin(math.sin(L * rad) * math.sin(23.4397 * rad))
    cosw = (math.sin(-0.833 * rad) - math.sin(LAT * rad) * math.sin(dec)) / (math.cos(LAT * rad) * math.cos(dec))
    w = math.acos(max(-1, min(1, cosw))) / rad
    to_dt = lambda j: dt.datetime.fromtimestamp((j - 2440587.5) * 86400, dt.timezone.utc).astimezone(TZ)
    return to_dt(jt - w / 360), to_dt(jt + w / 360)


def _flat_numbers(obj, prefix="", out=None):
    out = {} if out is None else out
    if isinstance(obj, dict):
        for k, v in obj.items():
            _flat_numbers(v, f"{prefix}{k}." if isinstance(v, dict) else f"{prefix}{k}", out)
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out[prefix.rstrip(".")] = obj
    elif isinstance(obj, str) and prefix.lower().endswith(("unit", "units")):
        out[prefix.rstrip(".")] = obj
    return out


def _list_in(body, *keys):
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for k in keys:
            if isinstance(body.get(k), list):
                return body[k]
        for v in body.values():
            r = _list_in(v, *keys)
            if r:
                return r
    return []


def parse_alerts(body):
    out = []
    for a in _list_in(body, "alerts", "list"):
        if not isinstance(a, dict):
            continue
        comp = a.get("component")
        out.append({
            "id": a.get("alertId") or a.get("id"),
            "type": a.get("type") or a.get("name"),
            "category": a.get("category"),
            "impact": a.get("impact"),
            "component": comp.get("name") if isinstance(comp, dict) else comp,
            "first": a.get("firstTrigger"),
            "last": a.get("lastTrigger"),
            "codes": a.get("errorCodes") or [],
        })
    return out


def parse_equipment(body):
    devices = [d for d in _list_in(body, "devices", "device", "list") if isinstance(d, dict)]
    inv = [d for d in devices if str(d.get("type", "")).upper() == "INVERTER"]
    opt = [d for d in devices if str(d.get("type", "")).upper() == "OPTIMIZER"]
    return {
        "inverters": [{"name": i.get("name"), "manufacturer": i.get("manufacturer"),
                       "model": i.get("model") or i.get("partNumber"), "firmware": i.get("firmwareVersion") or i.get("cpuVersion"),
                       "communication": i.get("communicationType") or i.get("communicationMethod"),
                       "optimizers": i.get("connectedOptimizers")} for i in inv],
        "optimizers": len(opt) if devices else None,
        "optimizerModels": sorted({o.get("model") or o.get("partNumber") for o in opt} - {None}),
    }


def parse_telemetry(body):
    """{metric: {unit, latest, max, min, series:[[HH:MM, value]]}} for the first inverter."""
    invs = body.get("inverters") if isinstance(body, dict) else None
    if not isinstance(invs, dict) or not invs:
        return None
    metrics = next(iter(invs.values()))
    out = {}
    for name, series in (metrics or {}).items():
        if not isinstance(series, dict):
            continue
        pts = []
        for v in series.get("values") or []:
            if not isinstance(v, dict):
                continue
            t = _ts(v.get("timestamp"))
            pts.append([t.strftime("%H:%M") if t else None, v.get("value")])
        nums = [x for _, x in pts if isinstance(x, (int, float)) and not isinstance(x, bool)]
        latest = next((x for _, x in reversed(pts) if x is not None), None)
        out[name] = {"unit": series.get("unit"), "latest": latest,
                     "max": max(nums) if nums else None, "min": min(nums) if nums else None, "series": pts[-24:]}
    return out


def read_solaredge(prev):
    """Returns (solar block, token_lost).

    Calls are spread out to fit the free tier (about 2,000 a month):
      daylight              today's quarter hours (1), as often as the month's credits allow
                            (every 10 minutes at best; see SE_CREDITS)
      every 3 hours         open alerts (5 am to 11 pm), inverter readings (daylight)
      once a day            site details, daily history, lifetime, equipment, benefits (5)
      once after sunset     final quarter hours for the day (1)
    Nothing is called, and the token isn't touched, when nothing is due.
    """
    global SITE
    SITE = os.environ.get("SOLAREDGE_SITE_ID", "").strip()
    refresh = os.environ.get("SOLAREDGE_REFRESH_TOKEN", "").strip()
    has_app = os.environ.get("SOLAREDGE_CLIENT_ID") and os.environ.get("SOLAREDGE_CLIENT_SECRET") and SITE
    if not has_app:
        log("solaredge: client ID, client secret or site ID not set, building without production data")
        return None, False
    if not refresh:
        log("solaredge: not connected yet, run the Connect SolarEdge workflow")
        return ({**prev, "connected": False, "needsConnect": True} if prev.get("daily") else {"connected": False, "needsConnect": True}), False

    now = dt.datetime.now(TZ)
    today = now.date()
    rise, sset = sun_times(today)
    fetched = dict(prev.get("fetched") or {})
    def due(key, hours):
        t = fetched.get(key)
        return not t or (now - dt.datetime.fromisoformat(t)) >= dt.timedelta(hours=hours, minutes=-10)
    daylight = rise - dt.timedelta(minutes=30) <= now <= sset + dt.timedelta(minutes=45)
    fresh = not prev.get("daily")
    # how often today's numbers can be refreshed and still stay inside the month's credits
    cr = dict(prev.get("credits") or {})
    if cr.get("month") != today.strftime("%Y-%m"):
        # a new month starts at zero; the first month this counter runs, assume a generous 40 a day so far
        cr = {"month": today.strftime("%Y-%m"), "used": 0 if prev.get("credits") else 40 * (today.day - 1)}
    days_left = (dt.date(today.year + (today.month == 12), today.month % 12 + 1, 1) - today).days
    per_day = (SE_CREDITS - cr["used"]) / max(1, days_left) - SE_RESERVE
    span = ((sset + dt.timedelta(minutes=45)) - (rise - dt.timedelta(minutes=30))).total_seconds() / 60
    every = max(10, min(90, span / max(1, per_day)))
    live_due = not fetched.get("today") or (now - dt.datetime.fromisoformat(fetched["today"])).total_seconds() / 60 >= every - 2
    need = {
        "history": fresh or "equipment" not in prev or not prev.get("backfilled")
                   or (prev.get("historyDate") != today.isoformat() and now.hour >= NIGHT[1]),
        "today": fresh or (daylight and live_due) or prev.get("todayDate") != today.isoformat()
                 or (now > sset + dt.timedelta(minutes=45) and prev.get("finalDate") != today.isoformat()),
        "power": False,  # the quarter-hour energy already gives "generating now"; saves a credit a run
        "alerts": NIGHT[1] <= now.hour < 23 and due("alerts", 3),
        "telemetry": daylight and due("telemetry", 3),
    }
    if not any(need.values()):
        log(f"solaredge: nothing due (live checks every {every:.0f} min, {cr['used']} of {SE_CREDITS} credits used this month)")
        return prev, False

    # GitHub can take a little while to hand a just-updated secret to the next run, so the
    # newest token is also kept (encrypted) in the Actions cache and tried first. The workflow
    # restores the newest cached copy before the build and saves this run's copy after it, so
    # the token never needs a commit. If the cache ever comes back empty, the secret is used.
    saved = (read_private(TOKEN_CACHE) or {}).get("refresh_token") if _passphrase() else None
    tries = [t for t in dict.fromkeys([saved, refresh]) if t]
    tok, err = None, None
    for i, candidate in enumerate(tries):
        try:
            tok = token_request({"grant_type": "refresh_token", "refresh_token": candidate})
            if i:
                log("solaredge: the saved token was stale, the secret's one worked")
            break
        except AuthError as e:
            err = e
            if getattr(e, "temporary", False):
                break
    try:
        if tok is None:
            raise err
    except AuthError as e:
        # SolarEdge's own servers failing: keep the last data and retry next run, for up to 12 hours
        since = prev.get("authTroubleSince") or now.isoformat(timespec="minutes")
        if getattr(e, "temporary", False) and now - dt.datetime.fromisoformat(since) < dt.timedelta(hours=12):
            log(f"solaredge: {e}. SolarEdge seems to be having trouble; keeping the last data and trying again next run")
            return {**prev, "connected": bool(prev.get("daily")), "needsConnect": False, "authTroubleSince": since, "error": "SolarEdge isn't responding right now"}, False
        log(f"solaredge: {e}. Access has expired, run the Connect SolarEdge workflow again")
        return {**prev, "connected": False, "needsConnect": True, "authTroubleSince": None, "error": "SolarEdge access expired"}, False
    if tok.get("refresh_token"):
        try:
            if _passphrase():
                (ROOT / TOKEN_CACHE).parent.mkdir(exist_ok=True)
                write_private(TOKEN_CACHE, {"refresh_token": tok["refresh_token"], "at": now.isoformat(timespec="seconds")})
            save_refresh_token(tok["refresh_token"])
        except Exception as e:
            log(f"::error::Couldn't save the new SolarEdge refresh token: {e}. Run Connect SolarEdge again.")
            return {**prev, "connected": False, "needsConnect": True, "error": "SolarEdge token couldn't be saved"}, True
    access = tok["access_token"]

    solar = dict(prev) if prev.get("connected") or prev.get("daily") else {}
    solar.update({"connected": True, "needsConnect": False, "error": None, "authTroubleSince": None})
    stamp = now.isoformat(timespec="minutes")
    try:
        if need["history"]:
            d = api_get(access, f"/sites/{SITE}")
            solar["peakKw"] = _find(d, "peakPower") or solar.get("peakKw")
            inst = _find(d, "installationDate")
            solar["installed"] = str(inst)[:10] if inst else solar.get("installed")
            solar["status"] = _find(d, "activationStatus", "status") or solar.get("status")

            daily = dict(solar.get("daily") or {})
            start = dt.date.fromisoformat(max(daily)) - dt.timedelta(days=3) if daily else today - dt.timedelta(days=364)
            daily.update(fetch_daily(access, start, today))
            # once: everything back to the installation date, a month per call
            if not solar.get("backfilled") and solar.get("installed") and daily:
                first, oldest = dt.date.fromisoformat(solar["installed"]), dt.date.fromisoformat(min(daily))
                if first < oldest:
                    log(f"solaredge: loading daily history from {first} to {oldest}")
                    daily.update(fetch_daily(access, first, oldest - dt.timedelta(days=1), monthly=True))
                solar["backfilled"] = True
            solar["daily"] = dict(sorted(daily.items()))

            since = dt.date.fromisoformat(solar["installed"]) if solar.get("installed") else today - dt.timedelta(days=3650)
            body = api_get(access, f"/sites/{SITE}/energy", {
                "resolution": "YEAR", "unit": "WH",
                "from": _instant(dt.datetime.combine(since.replace(month=1, day=1), dt.time(), TZ)),
                "to": _instant(now)})
            solar["lifetimeBase"] = round(sum(v for _, v in _series(body) if v) / 1000, 1)
            solar["lifetimeBaseToday"] = solar["daily"].get(today.isoformat(), 0)
            solar["lifetimeBaseDate"] = today.isoformat()

            for key, fn in (("equipment", lambda: parse_equipment(api_get(access, f"/sites/{SITE}/devices", {"types": ["INVERTER", "OPTIMIZER"]}))),
                            ("benefits", lambda: _flat_numbers(api_get(access, f"/sites/{SITE}/environmental-benefits", {"unit": "METRIC"})))):
                try:
                    solar[key] = fn()
                except AuthError:
                    raise
                except Exception as e:  # optional extras: never fail the build over them
                    solar.setdefault(key, None)  # so a missing feature isn't retried every run
                    log(f"solaredge: {key} unavailable: {e}")
            # once a night, fill in hour-by-hour production for past days (for the thermostat day view),
            # a week per call, newest first, up to 4 calls a night until a year is there
            try:
                hrs = dict(solar.get("hours") or {})
                floor = max(today - dt.timedelta(days=366), dt.date.fromisoformat(solar["installed"]) if solar.get("installed") else today - dt.timedelta(days=366))
                for _ in range(4):
                    missing = [today - dt.timedelta(days=k) for k in range(1, 367) if (today - dt.timedelta(days=k)) >= floor and (today - dt.timedelta(days=k)).isoformat() not in hrs]
                    if not missing:
                        break
                    b = missing[0]
                    a = max(b - dt.timedelta(days=solar.get("hoursSpan", 7) - 1), floor)
                    q = lambda a: api_get(access, f"/sites/{SITE}/energy", {
                        "resolution": "QUARTER_HOUR", "unit": "WH",
                        "from": _instant(dt.datetime.combine(a, dt.time(), TZ)),
                        "to": _instant(dt.datetime.combine(b + dt.timedelta(days=1), dt.time(), TZ))})
                    try:
                        body = q(a)
                    except RuntimeError as e:
                        if a == b:
                            raise
                        log(f"solaredge: a week of quarter hours refused, going a day at a time ({e})")
                        solar["hoursSpan"], a = 1, b
                        body = q(a)
                    got = {}
                    for t, v in _series(body):
                        if t:
                            got.setdefault(t.astimezone(TZ).date(), []).append((t.astimezone(TZ), v))
                    for k in range((b - a).days + 1):
                        day = a + dt.timedelta(days=k)
                        hrs[day.isoformat()] = _by_hour(got.get(day, []))
                solar["hours"] = _keep_hours(hrs, today)
            except AuthError:
                raise
            except Exception as e:
                log(f"solaredge: hourly history unavailable: {e}")
            solar["historyDate"] = today.isoformat()

        if need["today"]:
            body = api_get(access, f"/sites/{SITE}/energy", {
                "resolution": "QUARTER_HOUR", "unit": "WH",
                "from": _instant(dt.datetime.combine(today, dt.time(), TZ)), "to": _instant(now)})
            qh = [(t, v) for t, v in _series(body) if t and t.date() == today]
            today_kwh = round(sum(v for _, v in qh if v) / 1000, 2)
            last = next(((t, v) for t, v in reversed(qh) if v is not None), None)
            solar["todayCurve"] = [[t.strftime("%H:%M"), round((v or 0) * 4 / 1000, 2)] for t, v in qh]
            hrs = dict(solar.get("hours") or {})
            hrs[today.isoformat()] = _by_hour(qh)
            solar["hours"] = _keep_hours(hrs, today)
            solar["nowKw"] = round(last[1] * 4 / 1000, 2) if last and (now - last[0]) < dt.timedelta(minutes=45) else 0
            solar["updated"] = last[0].isoformat() if last else solar.get("updated")
            solar["today"], solar["todayDate"] = today_kwh, today.isoformat()
            fetched["today"] = stamp
            if now > sset + dt.timedelta(minutes=45):
                solar["finalDate"] = today.isoformat()

        if need["power"]:
            try:
                body = api_get(access, f"/sites/{SITE}/power", {
                    "resolution": "QUARTER_HOUR",
                    "from": _instant(max(dt.datetime.combine(today, dt.time(), TZ), now - dt.timedelta(hours=11))),
                    "to": _instant(now)})
                pts = [(t, v) for t, v in _series(body) if t and v is not None]
                if pts and (now - pts[-1][0]) < dt.timedelta(minutes=45):
                    solar["nowKw"] = round(pts[-1][1] / 1000, 2)
                    solar["powerAt"] = pts[-1][0].isoformat()
                elif not pts or (now - pts[-1][0]) >= dt.timedelta(minutes=45):
                    solar["nowKw"] = 0
            except AuthError:
                raise
            except Exception as e:
                log(f"solaredge: power unavailable: {e}")

        if need["alerts"]:
            try:
                solar["alerts"] = parse_alerts(api_get(access, f"/sites/{SITE}/alerts", {"only-open": "true", "alerts-in-page": "50"}))
                solar["alertsChecked"] = stamp
                fetched["alerts"] = stamp
            except AuthError:
                raise
            except Exception as e:
                log(f"solaredge: alerts unavailable: {e}")

        if need["telemetry"]:
            try:
                tel = parse_telemetry(api_get(access, f"/sites/{SITE}/inverters/telemetry", {
                    "resolution": "HOUR", "from": _instant(dt.datetime.combine(today, dt.time(), TZ)), "to": _instant(now)}))
                if tel:
                    solar["inverter"] = {"at": stamp, "metrics": tel}
                fetched["telemetry"] = stamp
            except AuthError:
                raise
            except Exception as e:
                fetched["telemetry"] = stamp  # don't retry every hour if the plan doesn't include it
                log(f"solaredge: inverter readings unavailable: {e}")
    except AuthError as e:
        log(f"solaredge: {e}")
        return {**prev, "connected": False, "needsConnect": True, "error": "SolarEdge refused the request"}, False
    except Exception as e:
        log(f"solaredge: request failed, keeping the last data: {e}")
        return {**(prev or {}), "error": str(e)[:200]}, False

    solar["fetched"] = fetched
    cr["used"] += CALLS
    solar["credits"], solar["liveEvery"] = cr, round(every)
    daily = solar["daily"]
    if solar.get("todayDate") == today.isoformat():
        daily[today.isoformat()] = solar["today"]
    ym, y = today.strftime("%Y-%m"), str(today.year)
    solar["month"] = round(sum(v for k, v in daily.items() if k.startswith(ym)), 1)
    solar["year"] = round(sum(v for k, v in daily.items() if k.startswith(y)), 1)
    solar["lifetime"] = lifetime_of(solar, today)
    log(f"solaredge: {CALLS} API calls ({', '.join(k for k, v in need.items() if v)}); {cr['used']} of {SE_CREDITS} credits this month, live every {every:.0f} min")
    return solar, False


def lifetime_of(solar, today):
    """Lifetime kWh: SolarEdge's year totals as of the last history fetch, plus every day since.
    That fetch counted its own day only so far, so that part is swapped for the day's latest figure.
    (Adding only today's figure lost the whole of yesterday between midnight and the next fetch.)"""
    daily = solar.get("daily") or {}
    base_day = solar.get("lifetimeBaseDate") or today.isoformat()
    since = sum(v or 0 for k, v in daily.items() if base_day <= k <= today.isoformat())
    return round(solar.get("lifetimeBase", 0) - solar.get("lifetimeBaseToday", 0) + since, 1)


# ---------- weather (Open-Meteo, free, no key) ----------
# Parkdale, rounded to about 1 km. Weather data by Open-Meteo.com, CC BY 4.0.
LAT, LON = 43.64, -79.43
WEATHER_START = "2023-07-01"  # the month the panels went in
DAILY_VARS = "temperature_2m_max,temperature_2m_min,weather_code,sunshine_duration,shortwave_radiation_sum,snowfall_sum"
WEATHER_FIELDS = 6  # high, low, code, sunshine hours, sunlight MJ/m², snowfall cm


def _get_json(url, params):
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), headers={"User-Agent": "home-solar"})
    with urllib.request.urlopen(req, timeout=30) as r:
        body = json.load(r)
    if isinstance(body, dict) and body.get("error"):
        raise RuntimeError(body.get("reason"))
    return body


def _daily_rows(body):
    d = body.get("daily") or {}
    out = {}
    for i, day in enumerate(d.get("time") or []):
        hi, lo = d["temperature_2m_max"][i], d["temperature_2m_min"][i]
        if hi is None or lo is None:
            continue
        col = lambda k: (d.get(k) or [None] * (i + 1))[i]
        sun, ghi, snow = col("sunshine_duration"), col("shortwave_radiation_sum"), col("snowfall_sum")
        out[day] = [round(hi, 1), round(lo, 1), d["weather_code"][i], None if sun is None else round(sun / 3600, 1),
                    None if ghi is None else round(ghi, 2), None if snow is None else round(snow, 1)]
    return out


def read_weather(prev):
    """Daily high, low, conditions and sunshine hours since Jan 1 2026, plus the
    current conditions. The archive runs a few days behind, so the last two
    weeks come from the forecast service, which also gives today and now."""
    w = dict(prev or {})
    daily = dict(w.get("daily") or {})
    if any(len(v) < WEATHER_FIELDS for v in daily.values()):  # older format: fetch the history again
        daily, w = {}, {k: v for k, v in w.items() if k not in ("archivedThrough", "archiveDate", "backfilled")}
    today = dt.datetime.now(TZ).date()
    base = {"latitude": LAT, "longitude": LON, "timezone": "America/Toronto"}
    if daily and min(daily) > WEATHER_START and not w.get("backfilled"):
        try:
            end = dt.date.fromisoformat(min(daily)) - dt.timedelta(days=1)
            daily.update(_daily_rows(_get_json("https://archive-api.open-meteo.com/v1/archive",
                                               {**base, "start_date": WEATHER_START, "end_date": end.isoformat(), "daily": DAILY_VARS})))
            w["backfilled"] = True
            log(f"weather: loaded history from {WEATHER_START}")
        except Exception as e:
            log(f"weather: history request failed, will retry: {e}")
    if w.get("archiveDate") != today.isoformat():
        start = (dt.date.fromisoformat(w["archivedThrough"]) + dt.timedelta(days=1)) if w.get("archivedThrough") else dt.date.fromisoformat(WEATHER_START)
        end = today - dt.timedelta(days=2)
        if start <= end:
            try:
                rows = _daily_rows(_get_json("https://archive-api.open-meteo.com/v1/archive",
                                             {**base, "start_date": start.isoformat(), "end_date": end.isoformat(), "daily": DAILY_VARS}))
                daily.update(rows)
                if rows:
                    w["archivedThrough"] = max(rows)
                w["archiveDate"] = today.isoformat()
            except Exception as e:
                log(f"weather: archive request failed, keeping what we have: {e}")
    try:
        body = _get_json("https://api.open-meteo.com/v1/forecast", {**base, "past_days": 14, "forecast_days": 2,
                                                                      "daily": DAILY_VARS, "current": "temperature_2m,weather_code,is_day"})
        rows = _daily_rows(body)
        tomorrow = (today + dt.timedelta(days=1)).isoformat()
        w["tomorrow"] = [tomorrow] + rows.pop(tomorrow) if tomorrow in rows else None
        # the forecast service's figures win for the last two weeks, so the sunlight that today's
        # expected solar is learned from comes from the same models as today's forecast
        daily.update({k: v for k, v in rows.items() if k <= today.isoformat()})
        c = body.get("current") or {}
        if c.get("temperature_2m") is not None:
            w["current"] = {"time": c.get("time"), "temp": round(c["temperature_2m"], 1), "code": c.get("weather_code"), "isDay": c.get("is_day")}
    except Exception as e:
        log(f"weather: forecast request failed, keeping what we have: {e}")
    w["daily"] = {k: v for k, v in sorted(daily.items()) if k >= WEATHER_START}
    w["lat"], w["lon"] = LAT, LON
    log(f"weather: {len(w['daily'])} days")
    return w


# ---------- expected production and problems ----------

def solar_factor(solar_daily, weather_daily, around, days=30):
    """kWh produced per MJ/m² of sunlight, learned from the system's own recent
    days (median, skipping outages and snowy days)."""
    lo, hi = (around - dt.timedelta(days=days)).isoformat(), around.isoformat()
    ratios = []
    for d, p in solar_daily.items():
        w = weather_daily.get(d)
        if not (lo <= d <= hi) or not w or w[4] is None or w[4] < 2 or p is None or p < 0.5:
            continue
        if (w[5] or 0) > 0 or w[2] in (71, 73, 75, 77, 85, 86):
            continue
        ratios.append(p / w[4])
    ratios.sort()
    return ratios[len(ratios) // 2] if len(ratios) >= 7 else None


def find_problems(solar, weather):
    """Things worth a notification. Each has a stable key so it is reported once."""
    if not solar or not solar.get("connected"):
        return []
    out = []
    now = dt.datetime.now(TZ)
    today = now.date()
    for a in solar.get("alerts") or []:
        detail = "\n".join(f"- **{k}:** {v}" for k, v in (("Type", a.get("type")), ("Part", a.get("component")),
                           ("Category", a.get("category")), ("Impact (1 low to 9 high)", a.get("impact")),
                           ("First seen", a.get("first")), ("Last seen", a.get("last")),
                           ("Error codes", ", ".join(map(str, a.get("codes") or [])) or None)) if v not in (None, ""))
        out.append({"key": f"alert-{a.get('id')}", "kind": "alert",
                    "title": f"SolarEdge alert: {a.get('type') or 'unknown'}" + (f" ({a.get('component')})" if a.get("component") else ""),
                    "body": f"SolarEdge is reporting an open alert on your system.\n\n{detail}\n\nCheck the SolarEdge app for details, or contact your installer if it doesn't clear."})
    wd = (weather or {}).get("daily") or {}
    snowy = lambda d: bool(wd.get(d)) and ((wd[d][5] or 0) > 0 or wd[d][2] in (71, 73, 75, 77, 85, 86))
    rise, sset = sun_times(today)
    if solar.get("todayDate") == today.isoformat() and rise + dt.timedelta(hours=3) < now < sset - dt.timedelta(hours=1) \
            and (solar.get("today") or 0) < 0.05 and not snowy(today.isoformat()):
        out.append({"key": f"outage-{today}", "kind": "outage", "title": f"No solar production yet today ({today:%b} {today.day})",
                    "body": f"The panels haven't produced anything since sunrise at {rise:%-I:%M %p}, and it's now {now:%-I:%M %p}. "
                            "If it isn't snow covered, check the inverter (its light should be green) and the SolarEdge app."})
    mode = ((solar.get("inverter") or {}).get("metrics") or {})
    for name, m in mode.items():
        v = str(m.get("latest") or "")
        if "mode" in name.lower() and any(x in v.upper() for x in ("FAULT", "ERROR", "SHUTDOWN", "LOCKED")) and rise < now < sset:
            out.append({"key": f"mode-{today}", "kind": "mode", "title": f"Inverter reports {v.title()}",
                        "body": f"SolarEdge's inverter readings show its mode as **{v}** during daylight. Check the inverter and the SolarEdge app."})
    y = (today - dt.timedelta(days=1)).isoformat()
    k = solar_factor(solar.get("daily") or {}, wd, today - dt.timedelta(days=2))
    p, w = (solar.get("daily") or {}).get(y), wd.get(y)
    if k and p is not None and w and w[4]:
        exp = k * w[4]
        if exp >= 8 and p < 0.4 * exp and not snowy(y):
            out.append({"key": f"low-{y}", "kind": "low", "title": f"Solar well below expected on {dt.date.fromisoformat(y):%b} {dt.date.fromisoformat(y).day}",
                        "body": f"The panels made {p:.1f} kWh against about {exp:.0f} kWh expected from that day's sunlight ({p / exp:.0%}). "
                                "One day can be a fluke; if it keeps happening, look for shading, dirt, or a fault."})
    return out



# ---------- encryption ----------
# With SITE_PASSPHRASE set, the published data.json is AES-256-GCM encrypted. The key
# comes from the passphrase (PBKDF2-SHA256), so only the app, after you unlock it,
# can read the numbers. The salt stays the same between builds so devices that have
# saved the key (behind Face ID) keep working; a new IV is used every time.
KDF_ITER = 600_000


def _passphrase():
    p = os.environ.get("SITE_PASSPHRASE", "")
    return unicodedata.normalize("NFKC", p) if p.strip() else None


def _key(passphrase, salt):
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode(), salt, KDF_ITER, 32)


def encrypt_data(data, salt=None):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt = salt or os.urandom(16)
    iv = os.urandom(12)
    ct = AESGCM(_key(_passphrase(), salt)).encrypt(iv, json.dumps(_finite(data), separators=(",", ":"), allow_nan=False).encode(), None)
    b64 = lambda b: base64.b64encode(b).decode()
    return {"v": 1, "kdf": "PBKDF2-SHA256", "iter": KDF_ITER, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)}


def unseal(box):
    """Bytes of a file the app encrypted with the session key (see seal() in lock.js)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    d = lambda k: base64.b64decode(box[k])
    key = hashlib.pbkdf2_hmac("sha256", _passphrase().encode(), d("salt"), int(box.get("iter") or KDF_ITER), 32)
    return AESGCM(key).decrypt(d("iv"), d("ct"), None)



# ---------- private files kept in the repository ----------
# Bills, monthly grid figures, the upload log and Toronto Hydro meter exports hold real
# numbers, and the repository is public, so they're stored encrypted the same way as
# everything else: data/bills.enc rather than data/bills.json, data/hydro/*.xlsx.enc.
# A plain file found in the repository is encrypted (and removed) on the next build.
PRIVATE_JSON = ("data/bills.json", "data/grid_monthly.json", "data/uploads.json")


def seal(raw):
    """Encrypt bytes into a box that unseal() (and the app's lock.js) can open."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(_key(_passphrase(), salt)).encrypt(iv, raw, None)
    b64 = lambda b: base64.b64encode(b).decode()
    return {"v": 1, "kdf": "PBKDF2-SHA256", "iter": KDF_ITER, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)}


def _enc_of(path):
    return ROOT / (path[:-5] + ".enc")


def read_private(path, default=None):
    enc, plain = _enc_of(path), ROOT / path
    try:
        if enc.exists():
            return json.loads(unseal(json.loads(enc.read_text()))) if _passphrase() else default
        return json.loads(plain.read_text()) if plain.exists() else default
    except ValueError as e:
        log(f"::warning::{path} couldn't be read: {e}")
        return default


def write_private(path, obj):
    raw = json.dumps(obj, indent=1).encode()
    if _passphrase():
        _enc_of(path).write_text(json.dumps(seal(raw)))
        (ROOT / path).unlink(missing_ok=True)
    else:
        (ROOT / path).write_bytes(raw)


def encrypt_private_files():
    if not _passphrase():
        return
    for path in PRIVATE_JSON:
        if (ROOT / path).exists():
            write_private(path, json.loads((ROOT / path).read_text()))
            log(f"encrypted {path}")
    for f in list((ROOT / "data/hydro").glob("*.xlsx")) + list((ROOT / "data/hydro").glob("*.csv")):
        f.with_name(f.name + ".enc").write_text(json.dumps(seal(f.read_bytes())))
        f.unlink()
        log(f"encrypted data/hydro/{f.name}")


# ---------- ecobee thermostat history ----------
# ecobee's "Download data" CSV: one row every 5 minutes with set points, temperatures and
# how many seconds the heat pump, backup (aux) heat, cooling and fan ran. Kept encrypted in
# data/ecobee; summed here by day. Where files overlap, the later file wins.
ECOBEE_DIR = ROOT / "data/ecobee"


def ecobee_days(text, hourly=None):
    """Daily sums. With `hourly` (a dict), also fills it with each day's 24 hours, for the day view."""
    import csv
    import io
    rows = [r for r in csv.reader(io.StringIO(text)) if r and not r[0].startswith("#")]
    if not rows or rows[0][:2] != ["Date", "Time"]:
        raise ValueError("not an ecobee export")
    head = rows[0]
    col = lambda name: head.index(name) if name in head else None
    c = {k: col(n) for k, n in (("heat", "Heat Stage 1 (sec)"), ("heat2", "Heat Stage 2 (sec)"), ("aux", "Aux Heat 1 (sec)"), ("aux2", "Aux Heat 2 (sec)"),
                                ("cool", "Cool Stage 1 (sec)"), ("fan", "Fan (sec)"), ("set", "Heat Set Temp (C)"), ("in", "Current Temp (C)"),
                                ("out", "Outdoor Temp (C)"), ("hum", "Current Humidity (%RH)"), ("cset", "Cool Set Temp (C)"))}
    num = lambda r, k: _num(r[c[k]]) if c[k] is not None and c[k] < len(r) else None   # text, NaN and inf count as blank
    secs = lambda r, k: min(max(num(r, k) or 0, 0), 3600)   # run time in one row: never negative, never more than an hour
    acc = {}
    for r in rows[1:]:
        if len(r) < 3 or not re.match(r"20\d{2}-\d{2}-\d{2}$", r[0]):
            continue
        try:
            dt.date.fromisoformat(r[0])
        except ValueError:   # 2026-02-31 and the like
            continue
        a = acc.setdefault(r[0], {"heat": 0, "aux": 0, "cool": 0, "fan": 0, "set": [], "in": [], "out": [], "hum": []})
        if hourly is not None:
            try:
                hr = int(r[1].split(":")[0])
            except (ValueError, IndexError):
                hr = None
            if hr is not None and 0 <= hr < 24:
                hd = hourly.setdefault(r[0], [None] * 24)
                if hd[hr] is None:
                    hd[hr] = {"heat": 0, "aux": 0, "cool": 0, "set": [], "cset": [], "in": [], "out": [], "runs": 0, "on": False}
                h = hd[hr]
                hs = secs(r, "heat") + secs(r, "heat2")
                h["heat"] += hs
                h["aux"] += secs(r, "aux") + secs(r, "aux2")
                h["cool"] += secs(r, "cool")
                for k in ("set", "in", "out"):
                    v = num(r, k)
                    if v is not None and -100 < v <= 100:
                        h[k].append(v)
                v = num(r, "cset")
                if v is not None and -100 < v <= 100:
                    h["cset"].append(v)
                # count heat pump starts, for cycle length
                prev_on = hourly.get("_on", False)
                if hs > 0 and not prev_on:
                    h["runs"] += 1
                hourly["_on"] = hs > 0
        a["heat"] += secs(r, "heat") + secs(r, "heat2")
        a["aux"] += secs(r, "aux") + secs(r, "aux2")
        a["cool"] += secs(r, "cool")
        a["fan"] += secs(r, "fan")
        for k in ("set", "in", "out", "hum"):
            v = num(r, k)
            if v is not None and -100 < v <= 100:
                a[k].append(v)
    avg = lambda xs: round(sum(xs) / len(xs), 1) if xs else None
    # [heat pump h, backup heat h, cooling h, fan h, heat set °C, indoor °C, outdoor °C, humidity %]
    return {d: [round(a["heat"] / 3600, 2), round(a["aux"] / 3600, 2), round(a["cool"] / 3600, 2), round(a["fan"] / 3600, 2),
                avg(a["set"]), avg(a["in"]), avg(a["out"]), avg(a["hum"])] for d, a in sorted(acc.items())}


def read_thermostat():
    if not _passphrase() or not ECOBEE_DIR.exists():
        return None
    daily, hourly = {}, {}
    for f in sorted(ECOBEE_DIR.glob("*.enc"), key=lambda f: f.stat().st_mtime):
        try:
            h = {}
            daily.update(ecobee_days(unseal(json.loads(f.read_text())).decode("utf-8", "replace"), h))
            h.pop("_on", None)
            hourly.update(h)
        except Exception as e:
            log(f"::warning::{f.name} couldn't be read ({type(e).__name__})")
    if not daily:
        return None
    ks = sorted(daily)
    return {"from": ks[0], "to": ks[-1], "columns": ["heatPumpH", "backupHeatH", "coolH", "fanH", "heatSetC", "indoorC", "outdoorC", "humidityPct"],
            "daily": {k: daily[k] for k in ks}, "_hourly": hourly}


# ---------- a day with the thermostat ----------
# What each part draws, for turning runtime into energy. The Bosch 3-ton heat pump puts out
# about 22,700 BTU/h (6.7 kW) at −8°C; at a COP near 2.5 it draws about 2.6 kW running.
# The backup heat's size comes from data/system.json (7.5 kW, estimated there).
HEAT_PUMP_KW = 2.6
BACKUP_KW = 7.5


def _dg(v, dp=0):
    return f"{v:.{dp}f}°".replace("-", "−")


def _hour_name(h):
    return "midnight" if h % 24 == 0 else "noon" if h == 12 else f"{h % 12} {'am' if h < 12 else 'pm'}"


def thermostat_days(thermo, solar):
    """Hour-by-hour days for the day view, with the day's numbers and plain notes worked out here,
    so the web app and the iPhone app show the same thing. Only the last 400 days are kept."""
    hourly = (thermo or {}).pop("_hourly", None) or {}
    if not hourly:
        return
    try:
        import money
    except Exception:
        money = None
    hours_solar = (solar or {}).get("hours") or {}
    global BACKUP_KW
    try:
        BACKUP_KW = float(json.loads((ROOT / "data/system.json").read_text())["heating"]["backupHeat"]["kw"]) or BACKUP_KW
    except (OSError, ValueError, KeyError, TypeError):
        pass
    cutoff = (dt.datetime.now(TZ).date() - dt.timedelta(days=400)).isoformat()
    days = {}
    avg = lambda xs: round(sum(xs) / len(xs), 1) if xs else None
    for d in sorted(hourly):
        if d < cutoff:
            continue
        hs = hourly[d]
        if sum(1 for h in hs if h) < 20:  # a part day at the edge of a file
            continue
        z = lambda f: [f(h) if h else None for h in hs]
        hp = z(lambda h: round(h["heat"] / 60))
        aux = z(lambda h: round(h["aux"] / 60))
        cool = z(lambda h: round(h["cool"] / 60))
        setp = z(lambda h: avg(h["set"]))
        cset = z(lambda h: avg(h["cset"]))
        ins = z(lambda h: avg(h["in"]))
        out = z(lambda h: avg(h["out"]))
        date = dt.date.fromisoformat(d)
        price = money.prices(d) if money else {"off": 0.1, "mid": 0.15, "on": 0.2}
        tou = [money.tou_period(dt.datetime.combine(date, dt.time(i))) if money else "off" for i in range(24)]
        heat_kwh = [((hp[i] or 0) / 60 * HEAT_PUMP_KW) + ((aux[i] or 0) / 60 * BACKUP_KW) for i in range(24)]
        cool_kwh = [(cool[i] or 0) / 60 * HEAT_PUMP_KW for i in range(24)]
        use = [heat_kwh[i] + cool_kwh[i] for i in range(24)]
        total = sum(use)
        sol = hours_solar.get(d)
        from_sun = sum(min(use[i], sol[i] or 0) for i in range(24)) if sol else None
        cost = sum(use[i] * price[tou[i]] for i in range(24))
        on_share = round(100 * sum(use[i] for i in range(24) if tou[i] == "on") / total) if total > 0.5 else 0
        runs = sum((h or {}).get("runs", 0) for h in hs)
        hp_min = sum(x or 0 for x in hp)
        aux_min = sum(x or 0 for x in aux)
        cool_min = sum(x or 0 for x in cool)
        notes = []
        # 1. backup heat, and whether a set point jump brought it on
        if aux_min >= 5:
            first = next(i for i in range(24) if (aux[i] or 0) > 0)
            jump = None
            for i in range(max(1, first - 2), first + 1):
                if setp[i] is not None and setp[i - 1] is not None and setp[i] - setp[i - 1] >= 1:
                    jump = (i, setp[i - 1], setp[i])
            share = round(100 * sum((aux[i] or 0) / 60 * BACKUP_KW for i in range(24)) / total) if total else 0
            if jump:
                notes.append({"kind": "backup", "text": f"The {_hour_name(jump[0])} jump from {jump[1]:.0f}° to {jump[2]:.0f}° brought on **{aux_min} minutes of backup heat**, about {share}% of the day's heating energy. Starting the warm-up an hour earlier would likely let the heat pump do it alone."})
            else:
                o = out[first]
                notes.append({"kind": "backup", "text": f"Backup heat ran **{aux_min} minutes**, starting around {_hour_name(first)}{' with ' + _dg(o) + ' outside' if o is not None else ''}, about {share}% of the day's heating energy."})
        # 2. the sun doing some heating: heat off at midday while the house rose above the set point
        if sol and hp_min:
            quiet = [i for i in range(10, 17) if (hp[i] or 0) + (aux[i] or 0) <= 2 and ins[i] is not None and setp[i] is not None
                     and ins[i] >= setp[i] + 0.5 and (sol[i] or 0) >= 0.5]
            if len(quiet) >= 2:
                ti = max(quiet, key=lambda i: ins[i])
                top = ins[ti]
                notes.append({"kind": "sun", "text": f"From {_hour_name(quiet[0])} to {_hour_name(quiet[-1] + 1)} the heat stayed off while the house rose to **{top:.1f}°, {top - setp[ti]:.1f}° over the set point**. That's the sun through the windows."})
        # 3. how fast the house loses heat: the longest stretch of 3+ hours with no heating, indoors falling
        best = None
        i = 0
        while i < 24:
            j = i
            while j < 24 and (hp[j] or 0) + (aux[j] or 0) == 0 and ins[j] is not None and out[j] is not None:
                j += 1
            if j - i >= 3 and (best is None or j - i > best[1] - best[0]):
                best = (i, j)
            i = max(j, i + 1)
        if best and (cool_min == 0):
            a, b = best
            drop = ins[a] - ins[b - 1]
            if drop >= 0.4:
                rate = drop / (b - 1 - a)
                o = sum(out[k] for k in range(a, b)) / (b - a)
                if o < 12:
                    notes.append({"kind": "loss", "text": f"With the heat off from {_hour_name(a)} to {_hour_name(b)}, the house cooled about **{rate:.1f}° an hour at {_dg(o)} outside**. Solar keeps this for every such night, so winters can be compared.",
                                  "rate": round(rate, 2), "out": round(o, 1)})
        # 4. on-peak share
        if total >= 3 and on_share >= 30:
            notes.append({"kind": "peak", "text": f"**{on_share}% of the {'heating' if cool_min < hp_min + aux_min else 'cooling'}** ran at on-peak prices."})
        # 5. short cycling
        if runs >= 6 and hp_min / runs < 10:
            notes.append({"kind": "cycles", "text": f"The heat pump started {runs} times, averaging **{hp_min / runs:.0f} minutes a run**. Runs that short wear it faster; a technician can check why."})
        days[d] = {"hp": hp, "aux": aux, "cool": cool, "set": setp, "cset": cset, "in": ins, "out": out, "tou": tou,
                   "kwh": round(total, 1), "cost": round(cost, 2), "auxMin": aux_min, "hpMin": hp_min, "coolMin": cool_min,
                   "fromSun": None if from_sun is None else round(from_sun, 1), "onShare": on_share, "runs": runs, "notes": notes}
    thermo["days"] = days
    thermo["estimate"] = {"heatPumpKw": HEAT_PUMP_KW, "backupKw": BACKUP_KW}


# ---------- phone alerts (Web Push) ----------
# The app subscribes the phone and sends the subscription, encrypted, through data/inbox.
# It is kept encrypted in data/push.enc. The VAPID key that signs each alert is a
# repository secret, made on the first run that needs it.
PUSH_F = ROOT / "data/push.enc"
# Apple refuses alerts whose contact isn't a real address, or whose token lives 24 hours or more
PUSH_CONTACT = "https://davidanthonyalleyne-dot.github.io"
ALERT_STATE_F = ROOT / "data/alert_state.json"
UPLOAD_RESULTS = []  # what process_inbox did this run, for the "files" alert


def vapid():
    """(private key PEM, public key for the browser) or (None, None)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    pem = os.environ.get("VAPID_PRIVATE", "").strip()
    if not pem:
        if not os.environ.get("GH_TOKEN") or not os.environ.get("GITHUB_REPOSITORY") or not _passphrase():
            return None, None
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        try:
            subprocess.run(["gh", "secret", "set", "VAPID_PRIVATE", "--repo", os.environ["GITHUB_REPOSITORY"]],
                           input=pem.encode(), check=True, capture_output=True)
            print("push: made a new VAPID key")
        except (subprocess.CalledProcessError, OSError) as e:
            print(f"push: couldn't save a VAPID key ({e})")
            return None, None
    key = serialization.load_pem_private_key(pem.encode(), None)
    pub = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return pem, base64.urlsafe_b64encode(pub).rstrip(b"=").decode()


def push_devices():
    if not PUSH_F.exists() or not _passphrase():
        return []
    try:
        return decrypt_data(json.loads(PUSH_F.read_text())).get("devices", [])
    except Exception:
        return []


def save_push_devices(devices):
    PUSH_F.write_text(json.dumps(encrypt_data({"devices": devices})))


def device_id(d):
    """A short id for a phone: from its Web Push endpoint, or from its APNs token (the iPhone app)."""
    if d.get("apns"):
        return hashlib.sha256(("apns:" + d["apns"]).encode()).hexdigest()[:12]
    sub = d.get("subscription", d)
    return hashlib.sha256(sub.get("endpoint", "").encode()).hexdigest()[:12]


def add_push_device(msg):
    """msg from the app: {subscription, prefs} (Home Screen web app) or {apns, prefs} (iPhone app).
    prefs all off removes the phone."""
    prefs = msg.get("prefs") or {}
    if msg.get("apns"):
        new = {"apns": str(msg["apns"]).lower(), "name": str(msg.get("name") or "iPhone")[:40]}
    else:
        new = {"subscription": msg.get("subscription") or {}}
    ok = bool((new.get("apns") or new.get("subscription", {}).get("endpoint")) and any(prefs.values()))
    devices = [d for d in push_devices() if device_id(d) != device_id(new)]
    if ok:
        devices.append({**new, "prefs": prefs, "added": dt.datetime.now(TZ).isoformat(timespec="minutes"), "welcome": True})
    save_push_devices(devices)
    return ok


# ---------- iPhone app alerts (Apple Push Notification service) ----------
# The key is made by the account holder in the Apple Developer site and kept as the secrets
# APNS_KEY_P8 and APNS_KEY_ID. TestFlight and App Store builds use the production server.
APNS_TOPIC = "ca.davidalleyne.solar"
APNS_TEAM = "M8GX2N7YR2"


def apns_client():
    """An HTTP/2 client and a signed token, or None when there's no key."""
    p8, kid = os.environ.get("APNS_KEY_P8", "").strip(), os.environ.get("APNS_KEY_ID", "").strip()
    if not p8 or not kid:
        return None
    import httpx
    import jwt
    tok = jwt.encode({"iss": APNS_TEAM, "iat": int(time.time())}, p8, algorithm="ES256", headers={"kid": kid})
    return httpx.Client(http2=True, timeout=20), tok


def apns_send(client, token, title, body):
    """Sends one alert. Returns 'ok', 'gone' (the app was removed or the token is stale) or 'retry'."""
    http, tok = client
    r = http.post(f"https://api.push.apple.com/3/device/{token}",
                  json={"aps": {"alert": {"title": title, "body": body}, "sound": "default"}},
                  headers={"authorization": f"bearer {tok}", "apns-topic": APNS_TOPIC, "apns-push-type": "alert",
                           "apns-priority": "10", "apns-expiration": str(int(time.time()) + 6 * 3600)})
    if r.status_code == 200:
        return "ok"
    reason = ""
    try:
        reason = r.json().get("reason", "")
    except Exception:
        pass
    print(f"push: apns {r.status_code} {reason}")
    return "gone" if r.status_code == 410 or reason in ("BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic") else "retry"


def _deg(v):
    return f"{round(v)}°C".replace("-", "−")


def insight_alerts(money, solar, hydro, weather, today):
    """The monthly summary, and in winter, days when the house used far more than usual.
    Returns (kind, key, title, body) like the other alerts."""
    out = []
    months = (money or {}).get("months") or {}
    wx = (weather or {}).get("daily") or {}
    sd = (solar or {}).get("daily") or {}
    first = today.replace(day=1)
    last_end = first - dt.timedelta(days=1)
    ym = last_end.strftime("%Y-%m")
    days = [(last_end.replace(day=1) + dt.timedelta(days=i)).isoformat() for i in range(last_end.day)]
    have_meter = all(d in hydro for d in days)
    if have_meter or today.day >= 7:
        name = last_end.strftime("%B")
        prod = sum(sd.get(d) or 0 for d in days)
        m = months.get(ym) or {}
        parts = [f"Solar made {prod:,.0f} kWh."] if prod else []
        if have_meter and m.get("grid") is not None:
            parts.append(f"You paid about ${m['grid']:,.0f}" + (f" and solar saved ${m['saved']:,.0f}." if m.get("saved") else "."))
            if last_end.month in (11, 12, 1, 2, 3):
                imp = sum(hydro[d][0] for d in days)
                ly = [d.replace(str(last_end.year), str(last_end.year - 1), 1) for d in days]
                if all(d in hydro for d in ly):
                    before = sum(hydro[d][0] for d in ly)
                    ch = (imp - before) / before * 100 if before else 0
                    parts.append(f"The house drew {imp:,.0f} kWh from the grid, {abs(ch):.0f}% {'more' if ch > 0 else 'less'} than last {name}." if abs(ch) >= 3
                                 else f"The house drew {imp:,.0f} kWh from the grid, about the same as last {name}.")
                big = max(days, key=lambda d: hydro[d][0])
                lo = wx.get(big, [None, None])[1]
                parts.append(f"The heaviest day was {dt.date.fromisoformat(big):%b} {dt.date.fromisoformat(big).day} at {hydro[big][0]:.0f} kWh" + (f", with a low of {_deg(lo)}." if lo is not None else "."))
        elif not have_meter:
            parts.append(f"Add {name}'s meter data to see what it cost.")
        if parts:
            out.append(("summary", f"summary-{ym}", f"Your {name}", " ".join(parts)))
    # winter: a day well above the usual, from recent meter data (it arrives in batches)
    if today.month in (11, 12, 1, 2, 3, 4):
        recent = sorted(d for d in hydro if 0 < (today - dt.date.fromisoformat(d)).days <= 21
                        and dt.date.fromisoformat(d).month in (11, 12, 1, 2, 3))
        spikes = []
        for d in recent:
            prior = [hydro[x][0] for x in sorted(hydro) if 0 < (dt.date.fromisoformat(d) - dt.date.fromisoformat(x)).days <= 28]
            if len(prior) < 14:
                continue
            usual = sorted(prior)[len(prior) // 2]
            if hydro[d][0] >= 60 and usual and hydro[d][0] >= usual * 1.4:
                spikes.append((hydro[d][0] / usual, d, usual))
        for ratio, d, usual in sorted(spikes, reverse=True)[:2]:
            day = dt.date.fromisoformat(d)
            w = wx.get(d)
            why = f" It got down to {_deg(w[1])}." if w and w[1] is not None and w[1] <= -5 else (" It wasn't especially cold, so something else was running." if w else "")
            out.append(("winter", f"winter-{d}", f"Heavy use on {day:%b} {day.day}",
                        f"The house drew {hydro[d][0]:.0f} kWh from the grid, {round((ratio - 1) * 100)}% more than a usual day lately ({usual:.0f} kWh).{why}"))
    return out


def send_alerts(problems, solar, pem, extra=()):
    """Sends each new problem once to every phone that asked for that kind of alert."""
    devices = push_devices()
    apns = apns_client() if any(d.get("apns") for d in devices) else None
    devices = [d for d in devices if (d.get("apns") and apns) or (d.get("subscription") and pem)]
    if any(d.get("apns") for d in push_devices()) and not apns:
        print("push: an iPhone app asked for alerts, but APNS_KEY_P8 / APNS_KEY_ID aren't set")
    state = json.loads(ALERT_STATE_F.read_text()) if ALERT_STATE_F.exists() else {"sent": []}
    sent = set(state["sent"])
    out = []
    for p in problems:
        out.append(("production", p["key"], p["title"], p.get("detail") or "Open Solar to see what happened."))
    if solar and (solar.get("needsConnect") or solar.get("authTroubleSince")):
        since = solar.get("authTroubleSince") or solar.get("updated") or ""
        if solar.get("needsConnect") or (since and dt.datetime.now(TZ) - dt.datetime.fromisoformat(since) > dt.timedelta(hours=2)):
            out.append(("connection", f"conn-{since[:13]}", "No live data from SolarEdge",
                        "Your panels are probably fine. Open Solar to see what's wrong."))
    out += list(extra)
    ups = UPLOAD_RESULTS
    if len(ups) > 3:  # a zip full of files: one alert, not dozens
        added = sum(1 for u in ups if u.get("result") == "added")
        other = len(ups) - added
        out.append(("files", f"files-{ups[0]['when']}-{len(ups)}", f"{added} file{'s' if added != 1 else ''} added",
                    f"{added} of {len(ups)} files are in the app now." + (f" {other} weren't added; Settings, Toronto Hydro has the details." if other else "")))
        ups = []
    for u in ups:
        what = ((f"{dt.date.fromisoformat(u['to']):%B %Y} bill" if u.get("to") else "Bill") if u.get("kind") == "bill"
                else "Thermostat data" if u.get("kind") == "thermostat" else "Meter file")
        body = {"added": "is in the app now.", "duplicate": "was already in the app."}.get(u.get("result"), f"wasn't added: {u.get('note', '')}")
        out.append(("files", f"file-{u['when']}-{what}", f"{what} {'added' if u.get('result') == 'added' else 'not added' if u.get('result') == 'refused' else 'already there'}", f"{what} {body}"))
    keep, changed, failed = [], False, False
    if any(d.get("subscription") for d in devices):
        from pywebpush import webpush, WebPushException
        from py_vapid import Vapid
        signer = Vapid.from_pem(pem.encode())
    for d in devices:
        msgs = []
        welcome = d.pop("welcome", False) or not d.get("welcomed")
        if welcome:
            msgs.append(("Alerts are on", "You'll hear from Solar here when something needs a look."))
        msgs += [(t, b) for kind, key, t, b in out if key not in sent and d.get("prefs", {}).get(kind)]
        gone = False
        for i, (title, body) in enumerate(msgs):
            if d.get("apns"):
                res = apns_send(apns, d["apns"], title, body)
                if res == "ok" and i == 0 and welcome:
                    d["welcomed"] = dt.datetime.now(TZ).isoformat(timespec="minutes")
                    changed = True
                if res == "gone":
                    gone = changed = True
                if res != "ok":
                    failed = failed or res == "retry"
                    break
                continue
            try:
                webpush(d["subscription"], json.dumps({"title": title, "body": body, "url": "./"}),
                        vapid_private_key=signer, vapid_claims={"sub": PUSH_CONTACT, "exp": int(time.time()) + 12 * 3600}, ttl=6 * 3600)
                if i == 0 and welcome:
                    d["welcomed"] = dt.datetime.now(TZ).isoformat(timespec="minutes")
                    changed = True
            except WebPushException as e:
                code = getattr(e.response, "status_code", None)
                print(f"push: {code or e} {(getattr(e.response, 'text', '') or '')[:200]}")
                if code in (404, 410):  # the phone unsubscribed or the app was removed
                    gone = changed = True
                else:
                    failed = True  # try these again next time
                break
        if not gone:
            keep.append(d)
    if changed:
        # phones skipped this run (no key for their kind) stay on the list
        ids = {device_id(d) for d in keep} | {device_id(d) for d in devices}
        save_push_devices(keep + [d for d in push_devices() if device_id(d) not in ids])
    # a summary nobody has asked for yet is kept back, so switching it on later still brings this month's
    wanted = lambda kind: any(d.get("prefs", {}).get(kind) for d in devices)
    new = [key for kind, key, _, _ in out if key not in sent and (kind != "summary" or wanted("summary"))]
    if new and not failed:
        state["sent"] = (state["sent"] + new)[-300:]
        ALERT_STATE_F.write_text(json.dumps(state, indent=1))
    print(f"push: {len(devices)} phone(s), {len(new)} new alert(s)")


def process_inbox():
    """Files added from the app's Add file button arrive encrypted in data/inbox.

    A bill PDF is read into data/bills.enc (only the numbers; the PDF itself is dropped).
    A meter export moves to data/hydro, still encrypted. Each result is logged in
    data/uploads.json for the app to show. The workflow commits these changes."""
    inbox = sorted((ROOT / "data/inbox").glob("*.json"))
    if not inbox or not _passphrase():
        return
    sys.path.insert(0, str(ROOT / "scripts"))
    import parse_bill
    import tempfile
    ulog = read_private("data/uploads.json", [])
    store = read_private("data/bills.json", {"bills": []})
    now = dt.datetime.now(TZ).isoformat(timespec="minutes")
    def ingest(kind, ext, raw, stem):
        """One file's worth: returns the log entry."""
        entry = {"when": now}
        head = raw[:40].lstrip(b"\xef\xbb\xbf")
        if head.startswith(b"#,Thermostat"):
            kind = "ecobee"
        elif head.startswith(b"%PDF"):
            kind = "bill"
        if kind == "bill":
            with tempfile.NamedTemporaryFile(suffix=".pdf") as t:
                t.write(raw); t.flush()
                bill, problems = parse_bill.parse(parse_bill.text_of(t.name), store["bills"])
            entry.update(kind="bill", statement=bill.get("statement"), to=bill.get("to"), due=bill.get("due"))
            if problems:
                entry.update(result="refused", note="; ".join(problems))
            elif any(b["statement"] == bill["statement"] for b in store["bills"]):
                entry.update(result="duplicate")
            else:
                store["bills"].append(bill)
                store["bills"].sort(key=lambda b: b["statement"])
                write_private("data/bills.json", store)
                entry.update(result="added")
        elif kind == "ecobee":
            days = ecobee_days(raw.decode("utf-8", "replace"))
            if not days:
                raise ValueError("no readings")
            ks = sorted(days)
            ECOBEE_DIR.mkdir(exist_ok=True)
            (ECOBEE_DIR / f"{ks[0]}-to-{ks[-1]}.csv.enc").write_text(json.dumps(seal(raw)))
            entry.update(kind="thermostat", result="added", **{"from": ks[0], "to": ks[-1]}, days=len(ks))
        elif kind == "alerts":
            on = add_push_device(json.loads(raw))
            entry.update(kind="alerts", result="on" if on else "off")
        elif kind == "econet":
            # the Rheem water heater's sign-in, typed in the iPhone app (Settings, Rheem water heater)
            msg = json.loads(raw)
            if msg.get("disconnect"):
                for f in (ROOT / ECONET, _enc_of(ECONET)):
                    f.unlink(missing_ok=True)
                entry.update(kind="econet", result="removed")
            elif isinstance(msg.get("email"), str) and isinstance(msg.get("password"), str) and msg["email"].strip() and msg["password"]:
                write_private(ECONET, {"email": msg["email"].strip(), "password": msg["password"], "at": now})
                entry.update(kind="econet", result="saved")
            else:
                raise ValueError("no sign-in in it")
        elif kind == "meter":
            ext = ".csv" if ext == "csv" else ".xlsx"
            with tempfile.NamedTemporaryFile(suffix=ext) as t:
                t.write(raw); t.flush()
                by_day, by_interval, _ = _hydro_file(Path(t.name))
                rows = len(by_day) + len(by_interval)
            if not rows:
                # it used to be kept and then ignored by every update; say so instead
                entry.update(kind="meter", result="refused", note="no Toronto Hydro readings found in it")
                return entry
            (ROOT / "data/hydro" / (stem + ext + ".enc")).write_text(json.dumps(seal(raw)))
            entry.update(kind="meter", result="added", rows=rows)
        else:
            entry.update(result="refused", note="unknown file type")
        return entry

    def unzip(raw, stem, depth=0):
        """A .zip of bills, meter spreadsheets or ecobee files: each one goes in on its own."""
        import io
        import zipfile
        out, total = [], 0
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = [i for i in z.infolist() if not i.is_dir() and "__MACOSX" not in i.filename and not Path(i.filename).name.startswith((".", "~$"))]
            if len(names) > 300:
                raise ValueError("more than 300 files in the zip")
            for n, i in enumerate(sorted(names, key=lambda i: i.filename)):
                total += i.file_size
                if i.file_size > 50 * 1024 * 1024 or total > 300 * 1024 * 1024:
                    raise ValueError("the zip is too big once unpacked")
                data, ext = z.read(i), Path(i.filename).suffix.lower().lstrip(".")
                name = Path(i.filename).name
                try:
                    if ext == "zip" or data[:4] == b"PK\x03\x04" and ext not in ("xlsx",):
                        if depth >= 1:
                            raise ValueError("zip inside a zip inside a zip")
                        out += unzip(data, f"{stem}-{n}", depth + 1)
                        continue
                    kind = {"pdf": "bill", "xlsx": "meter", "csv": "meter"}.get(ext)
                    e = ingest(kind, ext, data, f"{stem}-{n}") if kind else {"when": now, "result": "skipped", "note": "not a bill, spreadsheet or ecobee file"}
                except Exception as err:
                    e = {"when": now, "result": "refused", "note": f"couldn't read it ({type(err).__name__})"}
                e["file"] = name
                out.append(e)
        return out

    import shutil
    can_read_pdf = bool(shutil.which("pdftotext"))
    for f in inbox:
        entries = []
        try:
            box = json.loads(f.read_text())
            kind, ext = box.get("kind"), str(box.get("ext", "")).lower()
            if not can_read_pdf and (kind == "bill" or ext == "pdf"):
                log(f"::warning::{f.name} waits for a run that can read PDFs")
                continue
            raw = unseal(box)
            if not can_read_pdf and (kind == "zip" or ext == "zip"):
                import io
                import zipfile
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    if any(n.lower().endswith((".pdf", ".zip")) for n in z.namelist()):
                        log(f"::warning::{f.name} has PDFs in it, so it waits for a run that can read them")
                        continue
            if kind == "zip" or (raw[:4] == b"PK\x03\x04" and ext == "zip"):
                entries = unzip(raw, f.stem)
                if not entries:
                    entries = [{"when": now, "result": "refused", "note": "the zip was empty"}]
            else:
                entries = [ingest(kind, ext, raw, f.stem)]
        except Exception as e:  # a wrong key, a damaged file: say so, and keep the (still encrypted) file aside to retry
            entries = [{"when": now, "result": "refused", "note": f"couldn't read it ({type(e).__name__})"}]
            # the Actions log is public: the error type and where, not its message (it can quote the file)
            import traceback
            tb = traceback.extract_tb(e.__traceback__)[-1]
            print(f"inbox: {type(e).__name__} at {Path(tb.filename).name}:{tb.lineno}")
            failed = ROOT / "data/inbox/failed"
            failed.mkdir(exist_ok=True)
            f.replace(failed / f.name)
        for entry in entries:
            # the Actions log is public: no file names or notes (a bill's problems can carry dollar amounts)
            print(f"inbox: {entry.get('kind') or 'file'}: {entry.get('result')}")
            if entry.get("kind") in ("bill", "meter", "thermostat") or entry.get("result") == "refused":
                UPLOAD_RESULTS.append(entry)
            if entry.get("kind") != "alerts" and entry.get("result") != "skipped":
                ulog.append(entry)
        f.unlink(missing_ok=True)
    write_private("data/uploads.json", ulog[-50:])


def decrypt_data(box):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    d = lambda k: base64.b64decode(box[k])
    pt = AESGCM(_key(_passphrase(), d("salt"))).decrypt(d("iv"), d("ct"), None)
    return json.loads(pt)


def _money(hydro, solar, weather):
    try:
        import money
        return money.build_money(hydro, (solar or {}).get("daily"), HYDRO_INTERVALS, (read_private("data/bills.json") or {}).get("bills"),
                                 (read_private("data/grid_monthly.json") or {}).get("months"), dt.datetime.now(TZ).date())
    except Exception as e:  # costs are extra: never fail the build over them
        log(f"::warning::cost model failed ({type(e).__name__})")
        return None


def _json_file(path, key):
    f = ROOT / path
    try:
        return json.loads(f.read_text()).get(key) if f.exists() else None
    except ValueError as e:
        log(f"::warning::{path} isn't valid JSON: {e}")
        return None


# ---------- the Rheem water heater (see water.py) ----------

ECONET = "data/econet.json"                  # the EcoNet sign-in from the app, kept as data/econet.enc
WATER_CACHE = ".token-cache/water.json"      # the readings so far, carried between runs beside the SolarEdge token


def read_water(prev, solar, hydro):
    """The water heater's readings for the apps, or None when it has never been connected.
    The readings live in two places so that neither a missed download nor an emptied cache loses
    them: the last published data, and the Actions cache. Nothing is committed for them."""
    try:
        import water
        try:
            import money
        except Exception:
            money = None
        creds = read_private(ECONET) if _passphrase() else None
        old = (prev or {}).get("water") or {}
        state = (read_private(WATER_CACHE) or {}) if _passphrase() else {}
        if not creds and not old and not state.get("hours"):
            return None
        # the newest copy of each day wins; the published copy is the one the apps last saw
        hours = dict(state.get("hours") or {})
        for d, hs in (old.get("hours") or {}).items():
            if d not in hours and isinstance(hs, list) and len(hs) == 24:
                hours[d] = hs
        state["hours"] = hours
        now = dt.datetime.now(TZ)
        if creds:
            state = water.refresh(state, creds, now, log)
        state["hours"] = archive_hours("water", state["hours"], now.date())
        if _passphrase():
            (ROOT / WATER_CACHE).parent.mkdir(exist_ok=True)
            write_private(WATER_CACHE, state)
        out = water.published(state, bool(creds), (solar or {}).get("hours"), hydro, (solar or {}).get("daily"), now, money)
        if out:
            # days older than the hour-by-hour window keep their totals
            out["daily"] = {**{d: v for d, v in (old.get("daily") or {}).items() if isinstance(v, (int, float))}, **out["daily"]}
            out["months"] = {**(old.get("months") or {}), **out["months"]}
            out["since"] = min(out["daily"]) if out["daily"] else None
        return out
    except Exception as e:  # the water heater is extra: never fail the build over it
        log(f"::warning::water heater skipped ({type(e).__name__})")
        return (prev or {}).get("water")


# ---------- build ----------

def main():
    encrypt_private_files()
    process_inbox()
    hydro = read_hydro()
    prev = previous_data()
    solar, token_lost = read_solaredge(prev.get("solar") or {})

    weather = read_weather(prev.get("weather"))
    if solar and solar.get("daily") and weather.get("daily"):
        weather["factor"] = solar_factor(solar["daily"], weather["daily"], dt.datetime.now(TZ).date())
    problems = find_problems(solar, weather)
    checked = solar and solar.get("alertsChecked")
    fresh_check = bool(checked) and dt.datetime.now(TZ) - dt.datetime.fromisoformat(checked) < dt.timedelta(minutes=30)
    (ROOT / "problems.json").write_text(json.dumps({"alertsChecked": fresh_check, "problems": problems}, indent=1))
    pem, push_pub = vapid()
    money_out = _money(hydro, solar, weather)
    thermo = read_thermostat()
    try:
        thermostat_days(thermo, solar)
    except Exception as e:  # the day view is extra: never fail the build over it
        log(f"::warning::thermostat day view failed ({type(e).__name__})")
        (thermo or {}).pop("_hourly", None)
    try:
        extra = insight_alerts(money_out, solar, hydro, weather, dt.datetime.now(TZ).date())
        # the Actions log is public: count the insights, never print them (they hold bill and savings figures)
        if extra:
            print(f"push: {len(extra)} insight(s)")
        send_alerts(problems, solar, pem, extra)
    except Exception as e:  # an alert that can't be sent must never break the build
        print(f"push: failed ({type(e).__name__})")
    data = {
        "generated": dt.datetime.now(TZ).isoformat(timespec="minutes"),
        "hydro": {d: [round(v[0], 2), round(v[1], 2)] for d, v in sorted(hydro.items())},
        "solar": solar,
        "weather": weather,
        "push": {"publicKey": push_pub, "devices": [{"id": device_id(d), "prefs": d.get("prefs", {}), "app": bool(d.get("apns"))} for d in push_devices()]} if push_pub else None,
        "bills": (read_private("data/bills.json") or {}).get("bills"),
        "uploads": (read_private("data/uploads.json") or [])[-10:],
        "thermostat": thermo,
        "water": read_water(prev, solar, hydro),
        # only ever published inside the encrypted data
        "uploadToken": (os.environ.get("UPLOAD_TOKEN") or None) if _passphrase() else None,
        "askKey": (os.environ.get("ANTHROPIC_API_KEY") or None) if _passphrase() else None,
        "system": system_info(),
        "money": money_out,
        "gridMonthly": (read_private("data/grid_monthly.json") or {}).get("months"),
        "connectUrl": authorize_url() if solar and (solar.get("needsConnect") or solar.get("authTroubleSince")) else None,
        "repo": os.environ.get("GITHUB_REPOSITORY"),
    }
    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(ROOT / "web", OUT)
    # version the scripts and styles by their content, so phones pick up new code right away
    # instead of serving a cached copy for up to ten minutes
    # the version is 1.N, where N counts the commits that changed the app's code
    import hashlib, subprocess
    try:
        n = int(subprocess.run(["git", "rev-list", "--count", "HEAD", "--", "web"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip())
        ver = f"1.{n}"
    except Exception:
        ver = hashlib.sha1(b"".join((OUT / f).read_bytes() for f in ("app.js", "lock.js", "style.css"))).hexdigest()[:10]
    index = (OUT / "index.html").read_text()
    for f in ("app.js", "lock.js", "style.css"):
        index = index.replace(f'"{f}"', f'"{f}?v={ver}"')
    (OUT / "index.html").write_text(index)
    if _passphrase():
        out = encrypt_data(data, PREV_SALT)
        log("data.json encrypted")
    else:
        out = _finite(data)
        log("::warning::SITE_PASSPHRASE isn't set, so data.json is published unencrypted")
    (OUT / "data.json").write_text(json.dumps(out, separators=(",", ":")))
    gh_output("token_lost", "true" if token_lost else "false")
    log(f"built _site/ with {len(hydro)} hydro days, solar {'connected' if solar and solar.get('connected') else 'not connected'}")


SITE = ""
PREV_SALT = None
HYDRO_INTERVALS = {}
STEPS = {}  # minutes covered by each interval reading

if __name__ == "__main__":
    main()
