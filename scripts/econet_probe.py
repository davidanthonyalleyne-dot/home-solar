"""What does the Rheem water heater report? A one-off look, run by hand from the Actions tab.

Signs in to EcoNet (the Rheem app's service) with ECONET_EMAIL and ECONET_PASSWORD and prints the
SHAPE of what comes back: which readings exist, their units, how many points. It never prints a
reading, a name, a serial number or an address, because this repo's logs are public.
"""
import asyncio, datetime, os, re, sys

from pyeconet import EcoNetApiInterface
from pyeconet.equipment import EquipmentType


def shape(v, depth=0):
    """Types and sizes only: {'data': [24 x {'name': str, 'value': number}]}"""
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k}: {shape(x, depth + 1)}" for k, x in list(v.items())[:25]) + "}" if depth < 5 else "{…}"
    if isinstance(v, list):
        return f"[{len(v)} x {shape(v[0], depth + 1)}]" if v else "[0]"
    if isinstance(v, bool):
        return "yes/no"
    if isinstance(v, (int, float)):
        return "number"
    if v is None:
        return "null"
    return "text"


def has(x):
    return "yes" if x not in (None, "", [], {}) else "no"


async def main():
    email, password = os.environ.get("ECONET_EMAIL"), os.environ.get("ECONET_PASSWORD")
    if not email or not password:
        print("ECONET_EMAIL and ECONET_PASSWORD aren't set as repository secrets yet.")
        return 1
    try:
        api = await EcoNetApiInterface.login(email, password=password)
    except Exception as e:
        print(f"Couldn't sign in ({type(e).__name__}). Check the two secrets match the EcoNet app's sign-in.")
        return 1
    print("Signed in.")
    found = await api.get_equipment_by_type([EquipmentType.WATER_HEATER, EquipmentType.THERMOSTAT])
    heaters = found.get(EquipmentType.WATER_HEATER, [])
    print(f"Water heaters: {len(heaters)}. Thermostats: {len(found.get(EquipmentType.THERMOSTAT, []))}.")
    now = datetime.datetime.now().astimezone()
    for i, h in enumerate(heaters, 1):
        print(f"\nHeater {i}")
        for label, get in [("kind", lambda: h.generic_type), ("connected", lambda: h.connected), ("running", lambda: has(h.running) + " (reported)"),
                           ("running state", lambda: has(h.running_state)), ("mode", lambda: has(h.mode)), ("modes it supports", lambda: len(h.modes or [])),
                           ("set temperature", lambda: has(h.set_point)), ("hot water available", lambda: has(h.tank_hot_water_availability)),
                           ("tank health", lambda: has(h.tank_health)), ("compressor health", lambda: has(h.compressor_health)),
                           ("alerts count", lambda: has(h.alert_count)), ("wifi signal", lambda: has(h.wifi_signal))]:
            try:
                print(f"  {label}: {get()}")
            except Exception as e:
                print(f"  {label}: not available ({type(e).__name__})")
        try:
            await h.get_energy_usage()
            today, hist = h.energy_usage or {}, h.historical_energy_usage or {}
            print(f"  energy today: unit {h.energy_type}, {len(today)} points (keys {min(today, default='-')}..{max(today, default='-')}), "
                  f"comparison points {len(hist)}, total reported: {has(h.todays_energy_usage)}, any above zero: {'yes' if any((v or 0) > 0 for v in today.values()) else 'no'}")
        except Exception as e:
            print(f"  energy today: failed ({type(e).__name__})")
        # how far back, and in what steps, can it be asked for?
        for label, days_back, span in [("yesterday", 1, 1), ("a day last week", 7, 1), ("a day a month ago", 31, 1), ("a day a year ago", 365, 1),
                                       ("last 7 days at once", 7, 7), ("last 30 days at once", 30, 30), ("last 365 days at once", 365, 365)]:
            start = (now - datetime.timedelta(days=days_back)).replace(hour=0, minute=0, second=0, microsecond=0)
            end = (start + datetime.timedelta(days=span)) - datetime.timedelta(milliseconds=1)
            payload = {"ACTION": "waterheaterUsageReportView", "device_name": f"{h.device_id}", "serial_number": f"{h.serial_number}",
                       "start_date": start.isoformat(timespec="milliseconds"), "end_date": end.isoformat(timespec="milliseconds"), "usage_type": "energyUsage"}
            try:
                r = await api.get_dynamic_action(payload)
                u = (r.get("results") or {}).get("energy_usage") or {}
                data = u.get("data") or []
                names = [str(d.get("name")) for d in data]
                label_kind = "numbers" if names and all(re.fullmatch(r"\d+", n) for n in names) else "text labels"
                msg = re.sub(r"\d+(\.\d+)?", "N", str(u.get("message", "")))
                print(f"  {label}: {len(data)} points ({label_kind}), {sum(1 for d in data if (d.get('value') or 0) > 0)} above zero, message “{msg}”")
                if label == "yesterday":
                    print(f"    reply shape: {shape(r.get('results'))}")
            except Exception as e:
                print(f"  {label}: failed ({type(e).__name__})")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
