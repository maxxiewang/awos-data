"""Read model for the LAN dashboard. Never send raw clipboard text to the browser."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

PAGE = Path(__file__).with_name("index.html").read_bytes()


# The first runway end is TDZ, the second END, in the configured direction.
SETTLEMENT = {
    "ZUUU": ("02L/20R", "TDZ"),
    "ZBAA": ("19/01", "END"),
    "ZUCK": ("20R/02L", "END"),
    "ZHHH": ("04/22", "TDZ"),
    "ZSPD": ("35R/17L", "TDZ"),
    "ZGGG": ("02L/20R", "TDZ"),
    "ZSQD": ("16/34", "END"),
    "ZGSZ": ("16L/34R", "END"),
}


def prepare(store):
    # SQLite 3.45 changed JSON BLOB handling. Explicitly decode stored UTF-8.
    with closing(store.connect()) as db:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS routes (
          airport TEXT, runway TEXT, PRIMARY KEY(airport, runway)
        );
        CREATE VIEW IF NOT EXISTS readings AS
          SELECT seq, received_at,
            json_extract(CAST(payload AS TEXT),'$.icao') AS airport,
            json_extract(CAST(payload AS TEXT),'$.runway') AS runway,
            json_extract(CAST(payload AS TEXT),'$.observed_at') AS observed,
            CAST(payload AS TEXT) AS doc
          FROM events;
        CREATE INDEX IF NOT EXISTS observations_by_time ON events(
          json_extract(CAST(payload AS TEXT),'$.icao'),
          json_extract(CAST(payload AS TEXT),'$.runway'),
          julianday(json_extract(CAST(payload AS TEXT),'$.observed_at')) DESC, seq DESC
        );
        CREATE TRIGGER IF NOT EXISTS register_route AFTER INSERT ON events BEGIN
          INSERT INTO routes SELECT airport,runway FROM readings WHERE seq=NEW.seq
          ON CONFLICT DO NOTHING;
        END;
        INSERT OR IGNORE INTO routes SELECT DISTINCT airport,runway FROM readings
          WHERE NOT EXISTS (SELECT 1 FROM routes);
        COMMIT;
        """)


def snapshot(store, selected, before, trend=False):
    with closing(store.connect()) as db:
        db.execute("BEGIN")
        routes = []
        for airport, runway in db.execute("SELECT * FROM routes ORDER BY airport,runway"):
            row = db.execute("""
                SELECT observed FROM readings WHERE airport=? AND runway=?
                ORDER BY julianday(observed) DESC,seq DESC LIMIT 1
            """, (airport, runway)).fetchone()
            if row:
                routes.append(dict(name=airport + " " + runway, time=row[0]))
        if routes and selected not in [r["name"] for r in routes]:
            selected = routes[0]["name"]
        now = datetime.now(timezone.utc)
        records = []
        samples = []
        highs = settlement = None
        if routes:
            airport, runway = selected.split()
            first, last = runway.split("/")
            query = """
                SELECT seq, observed, received_at,
                    json_extract(doc,?),json_extract(doc,'$.stations.MID.temperature_c'),
                    json_extract(doc,?) FROM readings WHERE airport=? AND runway=?
            """
            args = [f"$.stations.{x}.temperature_c" for x in (first, last)] + [airport, runway]
            settlement = SETTLEMENT.get(airport)
            if not before:
                midnight = now.astimezone(timezone(timedelta(hours=8))).replace(
                    hour=0, minute=0, second=0, microsecond=0)
                highs = db.execute("""
                    SELECT max(json_extract(doc,?)),
                           max(json_extract(doc,'$.stations.MID.temperature_c')),
                           max(json_extract(doc,?))
                    FROM readings WHERE airport=? AND runway=?
                      AND julianday(observed) >= julianday(?)
                      AND julianday(observed) <= julianday(?)
                """, [*args, midnight.isoformat(), now.isoformat()]).fetchone()
                if trend:
                    # Keep chart coverage independent of record pagination and upload retries.
                    start = min(midnight, now - timedelta(hours=2, minutes=1))
                    for _, stamp, _, *values in db.execute(query + """
                        AND julianday(observed) >= julianday(?)
                        AND julianday(observed) <= julianday(?)
                        ORDER BY julianday(observed) DESC,seq DESC
                    """, [*args, start.isoformat(), now.isoformat()]):
                        if not samples or samples[-1][0] != stamp:
                            samples.append((stamp, values))
            if before:
                query += """ AND (julianday(observed),seq) <
                    (SELECT julianday(observed),seq FROM readings WHERE seq=?)"""
                args.append(before)
            query += " ORDER BY julianday(observed) DESC,seq DESC LIMIT 121"
            for row in db.execute(query, args):
                records.append(dict(id=row[0], time=row[1], received=row[2], values=row[3:]))
        return dict(routes=routes, selected=selected, rows=records[:120],
                    more=len(records)>120, now=now.isoformat(),
                    settlement=settlement, highs=highs, trend=samples)
