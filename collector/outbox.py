"""Local live queue. Never apply retention to the NAS database."""
import json
import logging
import threading
from contextlib import closing

from shared.protocol import encode, now, validate
from shared.store import Store
from .targets import AIRPORTS


# Mint ships SQLite with JSON support. CAST is required for JSON stored as BLOB.
KEY = ", ".join(f"json_extract(CAST(payload AS TEXT), '$.{field}')"
                for field in ("icao", "runway", "observed_at"))
# Include earlier real upload tests, but not enqueue demos (no runway_tabs).
LIVE = ("json_type(CAST(payload AS TEXT), '$.runway_tabs') = 'array' AND "
        "json_extract(CAST(payload AS TEXT), '$.icao') IN (" +
        ", ".join(f"'{code}'" for code in AIRPORTS) + ")")


class Outbox(Store):
    def __init__(self, path):
        super().__init__(path)
        self.wake = threading.Event()
        self.added = self.duplicates = self.confirmed = 0
        with closing(self.connect()) as db, db:
            db.execute(f"CREATE INDEX IF NOT EXISTS observation ON events({KEY}, seq)")
            db.execute("CREATE INDEX IF NOT EXISTS delivery_order ON events(seq) WHERE sent_at IS NULL")

    def save(self, event):
        payload = encode(validate(event))
        if event["icao"] not in AIRPORTS or not isinstance(event.get("runway_tabs"), list):
            raise ValueError("仅接受八站网页采集记录")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(f"SELECT payload FROM events WHERE ({KEY}) = (?,?,?) "
                             "ORDER BY seq DESC LIMIT 1",
                             (event["icao"], event["runway"], event["observed_at"])).fetchone()
            if row:
                previous = json.loads(row[0])
                previous.update(id=event["id"], collected_at=event["collected_at"])
                if previous == event:
                    self.duplicates += 1
                    return False
            db.execute("INSERT INTO events(id,received_at,payload) VALUES(?,?,?)",
                       (event["id"], now(), payload))
        self.added += 1
        self.wake.set()
        return True

    def pending(self, timestamp):
        with closing(self.connect()) as db:
            return db.execute("SELECT id,payload,attempts FROM events WHERE sent_at IS NULL "
                              f"AND retry_at<=? AND {LIVE} ORDER BY seq LIMIT 1",
                              (timestamp,)).fetchone()

    def mark(self, key, retry_at=None):
        super().mark(key, retry_at)
        if retry_at is None:
            self.confirmed += 1
            logging.info("NAS 已确认 %s", key)

    def backlog(self):
        with closing(self.connect()) as db:
            return db.execute(f"SELECT count(*) FROM events WHERE sent_at IS NULL AND {LIVE}").fetchone()[0]

    def prune(self):
        with closing(self.connect()) as db, db:
            return db.execute("DELETE FROM events WHERE sent_at IS NOT NULL AND "
                              "julianday(sent_at) <= julianday('now','-7 days')").rowcount
