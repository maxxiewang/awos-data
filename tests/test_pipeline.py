import gzip
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from collector.parser import parse
from server.api import create_server
from shared.delivery import deliver
from shared.protocol import capture, encode
from shared.store import Store


class Pipeline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.local = Store(Path(tmp.name) / "local.db")
        self.nas = Store(Path(tmp.name) / "nas.db")
        self.event = capture(json.loads(Path("examples/sample.json").read_text()))
        http = create_server(("127.0.0.1", 0), self.nas, "test")
        self.url = f"http://127.0.0.1:{http.server_port}/v1/events"
        threading.Thread(target=http.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)

    def post(self, event):
        req = Request(self.url, encode(event), {
            "Authorization": "Bearer test", "Content-Type": "application/json"})
        with urlopen(req, timeout=3) as response:
            return response.status

    def test_restart_and_lost_ack(self):
        self.local.save(self.event)
        self.assertEqual(self.post(self.event), 201)
        reopened = Store(self.local.path)
        self.assertTrue(deliver(reopened, self.url, "test"))
        self.assertFalse(deliver(reopened, self.url, "test"))
        self.assertEqual([r["event"] for r in self.nas.export(0)], [self.event])

    def test_retry_and_cloud_queue(self):
        self.local.save(self.event)
        with patch("shared.delivery.time.time", return_value=100):
            deliver(self.local, self.url, "wrong")
            self.assertFalse(deliver(self.local, self.url, "test"))
        self.assertTrue(deliver(self.local, self.url, "test"))
        self.assertEqual(self.nas.pending(0)[0], self.event["id"])

    def test_revision_and_validation(self):
        self.post(self.event)
        for changes, code in [({"raw": "changed"}, 409), ({"stations": {}}, 400),
                              ({"observed_at": "bad"}, 400)]:
            with self.assertRaises(HTTPError) as err:
                self.post(dict(self.event, **changes))
            self.assertEqual(err.exception.code, code)
        revised = capture(dict(self.event, raw="revision"))
        self.post(revised)
        self.assertEqual([r["event"] for r in self.nas.export(1)], [revised])

    def test_health_and_online_backup(self):
        with urlopen(self.url.replace("/v1/events", "/health"), timeout=3) as reply:
            self.assertEqual(reply.read(), b"ok")
        self.post(self.event)
        snapshot = Store.backup(self.nas.path)
        self.post(capture(self.event))
        self.assertEqual([row["event"] for row in Store(snapshot).export(0)], [self.event])
        self.assertEqual(len(list(self.nas.export(0))), 2)

    def test_lan_without_token(self):
        http = create_server(("127.0.0.1", 0), self.nas, None)
        threading.Thread(target=http.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        self.local.save(self.event)
        url = f"http://127.0.0.1:{http.server_port}/v1/events"
        self.assertTrue(deliver(self.local, url, None))
        self.assertIsNone(self.local.pending(float("inf")))
        self.assertEqual(next(self.nas.export(0))["event"], self.event)

    def test_observations(self):
        url = self.url.replace("/v1/events", "/v1/observations?city=ZUUU")
        headers = {"Authorization": "Bearer test"}
        now = datetime.now(timezone.utc)

        def stamp(minutes):
            return (now - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")

        sample = parse(Path("examples/zuuu.txt").read_text())
        sample.update(observed_at=stamp(2), raw="private")
        self.post(capture(sample))
        sample["stations"]["02L"].update(temperature_c=12.3, extra="private")
        sample["stations"]["02L"]["wind_m10"]["extra"] = "private"
        self.post(capture(sample))
        for minutes in (370, -5):
            self.post(capture(dict(sample, observed_at=stamp(minutes))))
        self.post(capture(dict(self.event, observed_at=stamp(3))))
        self.post(capture(dict(self.event, icao="ZUUU", observed_at=stamp(65))))

        def get(query):
            with urlopen(Request(url + query, headers=headers), timeout=3) as response:
                return json.load(response)

        data = get("")
        self.assertEqual(data["settlement"], ["02L/20R", "TDZ"])
        self.assertEqual(data["hours"], 6)
        self.assertNotIn("private", json.dumps(data))
        self.assertEqual([r["runway"] for r in data["rows"]], ["03L/21R", "02L/20R"])
        self.assertIsNone(data["rows"][0]["stations"]["03L"]["humidity_pct"])
        row = data["rows"][1]
        self.assertEqual(row["observed_at"], stamp(2))
        self.assertEqual(row["stations"]["02L"]["temperature_c"], 12.3)
        self.assertEqual(row["stations"]["02L"]["wind_m10"], {"speed_mps": 4, "direction_deg": 120})
        self.assertEqual(row["stations"]["20R"], sample["stations"]["20R"])
        self.assertEqual(row["stations"]["MID"]["runway_visual_range_m"], "P2000")
        self.assertIsNone(row["stations"]["MID"]["wind_2min"])
        self.assertEqual(get("&hours=1")["rows"], [row])
        self.assertEqual(len(get("&hours=24")["rows"]), 3)

    def test_observations_access_and_query(self):
        url = self.url.replace("/v1/events", "/v1/observations")
        with self.assertRaises(HTTPError) as err:
            urlopen(url + "?city=ZSQD", timeout=3)
        self.assertEqual(err.exception.code, 401)
        for query in ("", "city=1234", "city=ZSQD&hours=25", "city=ZSQD&hours=0",
                      "city=ZSQD&hours=", "city=ZSQD&city=ZUCK", "city=ZSQD&raw=1"):
            with self.assertRaises(HTTPError) as err:
                urlopen(Request(url + "?" + query, headers={"Authorization": "Bearer test"}), timeout=3)
            self.assertEqual(err.exception.code, 400)
        with urlopen(Request(url + "?city=ZSQD", headers={"Authorization": "Bearer test"})) as resp:
            self.assertEqual(json.load(resp)["rows"], [])

    def test_replay_day_and_context(self):
        url = self.url.replace("/v1/events", "/v1/history?city=ZSPD&date=")
        headers = {"Authorization": "Bearer test"}
        with self.assertRaises(HTTPError) as error:
            urlopen(url + "2026-01-01")
        self.assertEqual(error.exception.code, 401)
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(url + "2026-02-30", headers=headers))
        self.assertEqual(error.exception.code, 400)
        for minute, temp in [(-63, 2), (-60, 3), (0, 4), (0, 5), (1439, 6), (1440, 7)]:
            stamp = datetime(2025, 12, 31, 16) + timedelta(minutes=minute)
            self.nas.save(capture(dict(self.event, icao="ZSPD", runway="17L/35R",
                observed_at=stamp.isoformat() + "Z", stations={
                    "17L": {"temperature_c": None}, "35R": {"temperature_c": temp}})))
        with urlopen(Request(url + "2026-01-01", headers=headers)) as response:
            data = json.load(response)
        self.assertNotIn("raw", json.dumps(data))
        group, = data["groups"]
        self.assertEqual(group["settlement"], ["35R/17L", "TDZ"])
        self.assertEqual([row[1] for row in group["trend"]],
                         [[None, None, v] for v in (6, 5, 3)])

    def test_dashboard_gzip(self):
        self.post(self.event)
        url = self.url.replace("/v1/events", "/")
        for path in ("", "v1/dashboard?trend=1"):
            req = Request(url + path, headers={"Authorization": "Bearer test"})
            req.add_header("Accept-Encoding", "br, gzip;q=0, *;q=1")
            with urlopen(req, timeout=3) as response:
                self.assertIsNone(response.headers.get("Content-Encoding"))
                plain = response.read()
            req.add_header("Accept-Encoding", "br, GZip;q=0.8")
            with urlopen(req, timeout=3) as response:
                self.assertEqual(response.headers["Vary"], "Accept-Encoding")
                self.assertEqual(response.headers["Content-Encoding"], "gzip")
                body = response.read()
                self.assertEqual(int(response.headers["Content-Length"]), len(body))
                self.assertLess(len(body), len(plain))
                decoded = gzip.decompress(body)
            if path:
                self.assertEqual(json.loads(decoded)["rows"], json.loads(plain)["rows"])
            else:
                self.assertEqual(decoded, plain)

    def test_dashboard(self):
        url = self.url.replace("/v1/events", "/")
        with urlopen(url) as page:
            self.assertIn(b"AWOS", page.read())
        with self.assertRaises(HTTPError) as err:
            urlopen(url + "v1/dashboard")
        self.assertEqual(err.exception.code, 401)

        def read(query=""):
            req = Request(url + "v1/dashboard" + query, headers={"Authorization": "Bearer test"})
            with urlopen(req) as response:
                return json.load(response)

        self.assertEqual(read()["routes"], [])
        self.nas.save(self.event)
        self.nas.save(capture(dict(self.event, observed_at="2026-01-01T00:00:00Z")))
        self.nas.save(capture(dict(self.event, icao="ZBAA")))
        view = read("?route=ZUCK+03L%2F21R")
        self.assertEqual(len(view["routes"]), 2)
        self.assertEqual(view["rows"][0]["values"], [7.35, None, 7.55])
        self.assertEqual(view["rows"][0]["id"], 1)
        self.assertNotIn("raw", json.dumps(view))
        self.assertEqual(len(read("?route=ZUCK+03L%2F21R&before=1")["rows"]), 1)

    def test_weather_endpoint(self):
        url = self.url.replace("/v1/events", "/v1/weather?city=ZGSZ&source=metar")
        with self.assertRaises(HTTPError) as err:
            urlopen(url)
        self.assertEqual(err.exception.code, 401)
        with patch("server.api.Weather.get", return_value={"status": "ok"}) as read:
            with urlopen(Request(url, headers={"Authorization": "Bearer test"})) as response:
                self.assertEqual(json.load(response), {"status": "ok"})
            read.assert_called_once_with("ZGSZ", "metar")

    def test_shenzhen_dashboard_uses_16l(self):
        self.post(capture(dict(self.event, icao="ZGSZ", runway="16L/34R", stations={
            "16L": {"temperature_c": 21.95}, "34R": {"temperature_c": 22.75}})))
        url = self.url.replace("/v1/events", "/v1/dashboard?route=ZGSZ+16L%2F34R")
        with urlopen(Request(url, headers={"Authorization": "Bearer test"}), timeout=3) as resp:
            view = json.load(resp)
        self.assertEqual(view["settlement"], ["16L/34R", "TDZ"])
        self.assertEqual(view["rows"][0]["values"], [21.95, None, 22.75])

    def test_dashboard_daily_highs(self):
        from datetime import datetime, timezone
        from server.dashboard import snapshot

        for stamp, temp in [("2026-01-01T15:59:00Z", 40),
                            ("2026-01-01T16:00:00Z", 20),
                            ("2026-01-01T16:01:00Z", 19)]:
            self.nas.save(capture(dict(self.event, icao="ZBAA", runway="19/01",
                                      observed_at=stamp, stations={
                                          "19": {"temperature_c": 12},
                                          "01": {"temperature_c": temp}})))
        with patch("server.dashboard.datetime") as clock:
            clock.now.return_value = datetime(2026, 1, 2, tzinfo=timezone.utc)
            view = snapshot(self.nas, "ZBAA 19/01", 0)
        self.assertEqual(view["settlement"], ("19/01", "END"))
        self.assertEqual(view["highs"], (12, None, 20))
        self.assertEqual(view["rows"][0]["values"], (12, None, 19))

    def test_trend_is_independent_of_pagination(self):
        from datetime import datetime, timezone, timedelta
        from server.dashboard import snapshot
        now = datetime(2026, 1, 2, 6, tzinfo=timezone.utc)
        for minute in [*range(125), 0, 900]:
            stamp = (now - timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%SZ")
            self.nas.save(capture(dict(self.event, observed_at=stamp)))
        with patch("server.dashboard.datetime") as clock:
            clock.now.return_value = now
            view = snapshot(self.nas, "ZUCK 03L/21R", 0, trend=True)
        self.assertEqual(len(view["rows"]), 120)
        self.assertEqual(len(view["trend"]), 125)
        self.assertEqual(view["trend"][0], ("2026-01-02T06:00:00Z", [7.35, None, 7.55]))
        self.assertNotIn("raw", json.dumps(view))

    def test_round_only(self):
        from collector.upload_test import RoundStore
        self.local.save(self.event)
        store = RoundStore(self.local.path)
        live = capture(self.event)
        store.save(live)
        with self.assertRaises(RuntimeError):
            store.upload(self.url, "wrong")
        store.upload(self.url, "test")
        self.assertEqual([r["event"] for r in self.nas.export(0)], [live])
        self.assertEqual(self.local.pending(0)[0], self.event["id"])
