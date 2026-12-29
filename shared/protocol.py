"""Wire format for one capture. Retries always reuse the same event ID."""
import json
import re
from datetime import datetime, timezone
from uuid import UUID, uuid4

MAX_BYTES = 256 * 1024


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def encode(event):
    return json.dumps(event, ensure_ascii=False, sort_keys=True,
                      allow_nan=False, separators=(",", ":")).encode()


def validate(event):
    if not isinstance(event, dict) or event.get("schema") != "awos.v1":
        raise ValueError("expected awos.v1")
    for key in ("id", "icao", "runway", "observed_at", "collected_at", "raw"):
        if not isinstance(event.get(key), str) or not event[key].strip():
            raise ValueError(key)
    if str(UUID(event["id"])) != event["id"]:
        raise ValueError("id")
    if not re.fullmatch("[A-Z]{4}", event["icao"]):
        raise ValueError("icao")
    if not re.fullmatch(r"[0-9]{2}[LRC]?/[0-9]{2}[LRC]?", event["runway"]):
        raise ValueError("runway")
    for key in ("observed_at", "collected_at"):
        stamp = event[key]
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", stamp):
            raise ValueError(key)
        datetime.fromisoformat(stamp[:-1])
    stations = event.get("stations")
    if not isinstance(stations, dict):
        raise ValueError("stations")
    ends = event["runway"].split("/")
    if not set(ends) <= stations.keys():
        raise ValueError("missing runway end")
    for name, fields in stations.items():
        if name not in ends + ["MID"] or not isinstance(fields, dict) or "temperature_c" not in fields:
            raise ValueError("station")
        value = fields["temperature_c"]
        if value is not None and type(value) not in (int, float):
            raise ValueError("temperature_c")
    if len(encode(event)) > MAX_BYTES:
        raise ValueError("oversized event")
    return event


def capture(sample):
    return validate(dict(sample, schema="awos.v1", id=str(uuid4()), collected_at=now()))
