"""Read structured AWOS observations without exposing clipboard or extension fields."""
import json
import re
from contextlib import closing
from datetime import datetime, timedelta, timezone

WIND_FIELDS = ("wind_m10", "wind_2min", "gust")
SCALARS = ("temperature_c", "humidity_pct", "qnh_hpa", "cloud_base_m",
           "optical_range_m", "runway_visual_range_m", "rain_1min", "rain_24h")


def station(fields):
    result = {}
    for key in SCALARS:
        value = fields.get(key)
        # Preserve qualified measurements such as P2000, never arbitrary text.
        if type(value) in (float, int) or (
                isinstance(value, str) and re.fullmatch(r"[PM<>]\d+(?:\.\d+)?", value)):
            result[key] = value
        else:
            result[key] = None
    for key in WIND_FIELDS:
        wind = fields.get(key)
        result[key] = None
        if isinstance(wind, dict):
            speed, direction = wind.get("speed_mps"), wind.get("direction_deg")
            if type(speed) in (float, int) and type(direction) in (float, int):
                result[key] = dict(speed_mps=speed, direction_deg=direction)
    return result


def observations(store, params):
    if set(params) - {"city", "hours"} or any(len(v) != 1 for v in params.values()):
        raise ValueError("Invalid observation query")
    city = params.get("city", [""])[0].upper()
    hours = params.get("hours", ["6"])[0]
    if not re.fullmatch("[A-Z]{4}", city) or not re.fullmatch(r"[1-9]|1[0-9]|2[0-4]", hours):
        raise ValueError("Expected ICAO city and 1-24 hours")
    hours = int(hours)
    now = datetime.now(timezone.utc)
    end = now.isoformat().replace("+00:00", "Z")
    start = (now - timedelta(hours=hours)).isoformat().replace("+00:00", "Z")
    rows = []
    with closing(store.connect()) as db:
        db.execute("BEGIN")
        # Query each runway separately to use the existing airport/runway/time index.
        for runway, in db.execute("SELECT runway FROM routes WHERE airport=?", (city,)):
            seen = set()
            for stamp, received, doc in db.execute("""
                SELECT observed, received_at, doc FROM readings
                WHERE airport=? AND runway=?
                  AND julianday(observed) BETWEEN julianday(?) AND julianday(?)
                ORDER BY julianday(observed) DESC, seq DESC
            """, (city, runway, start, end)):
                instant = datetime.fromisoformat(stamp[:-1])
                if instant in seen:
                    continue
                seen.add(instant)
                event = json.loads(doc)
                rows.append(dict(runway=runway, observed_at=stamp, received_at=received,
                                 collected_at=event["collected_at"],
                                 stations={name: station(fields)
                                           for name, fields in event["stations"].items()}))
    rows.sort(key=lambda row: (datetime.fromisoformat(row["observed_at"][:-1]), row["runway"]))
    return dict(city=city, hours=hours, start=start, end=end, rows=rows)
