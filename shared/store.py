"""Each deployment owns its own SQLite file on local storage."""
import json
import sqlite3
from uuid import uuid4
from contextlib import closing
from pathlib import Path

from .protocol import encode, now, validate


class Conflict(Exception):
    pass


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY,
                    id TEXT UNIQUE NOT NULL,
                    received_at TEXT NOT NULL,
                    payload BLOB NOT NULL,
                    sent_at TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    retry_at REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS pending ON events(retry_at,seq)
                    WHERE sent_at IS NULL;
            """)

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def health(self):
        with closing(self.connect()) as db:
            db.execute("SELECT seq FROM events LIMIT 1").fetchone()

    @staticmethod
    def backup(path):
        source = Path(path).resolve(strict=True)
        folder = source.parent / "backups"
        folder.mkdir(exist_ok=True)
        target = folder / ("awos-" + now().replace(":", "") + "-" + uuid4().hex[:8] + ".sqlite3")
        temp = target.with_suffix(".partial")
        try:
            with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db, \
                    closing(sqlite3.connect(temp)) as copy:
                db.execute("SELECT seq FROM events LIMIT 1")
                db.backup(copy, pages=256)
                if copy.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise sqlite3.DatabaseError("backup failed quick_check")
            temp.rename(target)
        finally:
            temp.unlink(missing_ok=True)
        return target

    def save(self, event):
        payload = encode(validate(event))
        with closing(self.connect()) as db, db:
            inserted = db.execute(
                "INSERT INTO events(id,received_at,payload) VALUES(?,?,?) ON CONFLICT(id) DO NOTHING",
                (event["id"], now(), payload)).rowcount
            if not inserted:
                old = db.execute("SELECT payload FROM events WHERE id=?", (event["id"],)).fetchone()
                if old[0] != payload:
                    raise Conflict
        return bool(inserted)

    def pending(self, timestamp):
        with closing(self.connect()) as db:
            return db.execute(
                "SELECT id,payload,attempts FROM events WHERE sent_at IS NULL AND retry_at<=? "
                "ORDER BY seq LIMIT 1", (timestamp,)).fetchone()

    def mark(self, key, retry_at=None):
        with closing(self.connect()) as db, db:
            if retry_at is None:
                db.execute("UPDATE events SET sent_at=? WHERE id=?", (now(), key))
            else:
                db.execute("UPDATE events SET attempts=attempts+1,retry_at=? WHERE id=?",
                           (retry_at, key))

    def export(self, after):
        with closing(self.connect()) as db:
            for seq, received, payload in db.execute(
                    "SELECT seq,received_at,payload FROM events WHERE seq>? ORDER BY seq", (after,)):
                yield dict(seq=seq, received_at=received, event=json.loads(payload))
