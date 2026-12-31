"""Read only today's temperature series from the configured Polylite service."""
import json
import math
import os
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from threading import Lock
from time import monotonic
from urllib.request import urlopen

CITIES = {"ZBAA": 4, "ZUUU": 5, "ZUCK": 6, "ZSPD": 7, "ZGSZ": 8,
          "ZHHH": 10, "ZGGG": 48, "ZSQD": 49}
SOURCES = {"nwp": 300, "metar": 60}
MODELS = ("ecmwf_ifs", "dwd_icon", "gfs_global", "qweather", "tomorrow", "tomorrow_15m")
BEIJING = timezone(timedelta(hours=8))


def points(rows, day, clock, field):
    result = {}
    for row in rows:
        value = row.get(field)
        if type(value) not in (float, int) or not math.isfinite(value):
            continue
        # Both APIs supply city-local timestamps, with either a space or T.
        stamp = datetime.fromisoformat(row[clock][:16]).replace(tzinfo=BEIJING)
        if stamp.date().isoformat() == day:
            result[int(stamp.timestamp()) * 1000] = value
    return sorted(result.items())


def read_json(url):
    with urlopen(url, timeout=10) as response:
        return json.loads(response.read(4 * 1024 * 1024))


def fetch(base, city, source, day):
    url = f"{base}/api/weather-dashboard/{source}?cityId={CITIES[city]}"
    if source == "metar":
        url += "&date=" + day
        data = read_json(url)
        if data.get("needsRefresh"):
            data = read_json(url + "&refresh=1")
        return {"metar": points(data["rows"], day, "observedAtLocal", "tempC")}, bool(data.get("refreshFailed"))
    data = read_json(url)
    if not data.get("success") or data.get("date") != day or data.get("cityId") != CITIES[city]:
        raise ValueError("Wrong forecast city or date")
    curves = {model["key"]: points(model["points"], day, "time", "temperature")
              for model in data["models"] if model["key"] in MODELS}
    return curves, bool(data.get("errors"))


class Weather:
    def __init__(self):
        self.base = os.environ.get("POLYLITE_API_BASE_URL", "").rstrip("/")
        self.locks = {(city, source): Lock() for city in CITIES for source in SOURCES}
        self.cache = {}

    def get(self, city, source):
        key = (city, source)
        if key not in self.locks:
            raise ValueError("Unknown city or source")
        if not self.base:
            return {"status": "disabled"}
        with self.locks[key]:
            day = datetime.now(BEIJING).date().isoformat()
            expires, cached = self.cache.get(key, (0, {}))
            if expires > monotonic() and cached.get("date") == day:
                return cached
            try:
                curves, partial = fetch(self.base, city, source, day)
                result = dict(date=day, curves=curves, status="partial" if partial else "ok")
                ttl = SOURCES[source]
            except (OSError, HTTPException, KeyError, ValueError, TypeError, AttributeError, OverflowError):
                result = dict(date=day, status="unavailable", curves={})
                ttl = 30
            self.cache[key] = monotonic() + ttl, result
            return result
