from urllib.parse import parse_qs, urlsplit
from .weather import Weather
from .observations import observations
from .dashboard import SETTLEMENT, PAGE, prepare, snapshot, history
import gzip
import hmac
import json
import sqlite3
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from shared.protocol import MAX_BYTES
from shared.store import Conflict


ICON_DIR = Path(__file__).with_name("icons")
ASSETS = {
    "/" + name: ((ICON_DIR / name).read_bytes(), mime)
    for name, mime in {
        "favicon.ico": "image/x-icon",
        "favicon.svg": "image/svg+xml",
        "apple-touch-icon.png": "image/png",
        "icon-192.png": "image/png",
        "icon-512.png": "image/png",
        "site.webmanifest": "application/manifest+json",
    }.items()
}
for script in ("replay.js", "momentum.js", "momentum-model.mjs", "momentum-forecast.mjs"):
    ASSETS["/" + script] = (Path(__file__).with_name(script).read_bytes(), "text/javascript")
ASSETS["/momentum"] = (Path(__file__).with_name("momentum.html").read_bytes(), "text/html")


def accepts_gzip(headers):
    for value in headers.get_all("Accept-Encoding", []):
        for item in value.lower().split(","):
            coding, sep, param = item.partition(";")
            if coding.strip() != "gzip":
                continue
            if not sep:
                return True
            key, _, quality = param.partition("=")
            try:
                return key.strip() == "q" and 0 < float(quality) <= 1
            except ValueError:
                return False
    return False


def create_server(address, store, token):
    prepare(store)
    weather = Weather()
    auth = ("Bearer " + token).encode("ascii") if token else None

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def do_GET(self):
            try:
                url = urlsplit(self.path)
                mime = "text/plain"
                if url.path == "/":
                    body, mime = PAGE, "text/html"
                elif url.path in ASSETS:
                    body, mime = ASSETS[url.path]
                elif url.path == "/health":
                    store.health()
                    body = b"ok"
                elif url.path in ("/v1/dashboard", "/v1/weather", "/v1/observations", "/v1/history"):
                    if auth and not hmac.compare_digest(self.headers.get("Authorization", "").encode(), auth):
                        return self.send_error(401)
                    params = parse_qs(url.query, keep_blank_values=url.path == "/v1/observations")
                    if url.path == "/v1/history":
                        data = history(store, params.get("city", [""])[0], params.get("date", [""])[0])
                    elif url.path == "/v1/observations":
                        data = observations(store, params)
                        data["settlement"] = SETTLEMENT.get(data["city"])
                    elif url.path == "/v1/weather":
                        data = weather.get(params.get("city", [""])[0], params.get("source", [""])[0])
                    else:
                        route = params.get("route", [""])[0]
                        before = int(params.get("before", ["0"])[0])
                        data = snapshot(store, route, before, trend=params.get("trend") == ["1"])
                    body = json.dumps(data).encode()
                    mime = "application/json"
                else:
                    return self.send_error(404)
            except (ValueError, OverflowError):
                return self.send_error(400)
            except sqlite3.Error:
                return self.send_error(503)
            self.send_response(200)
            if mime in ("text/html", "application/json", "text/javascript"):
                self.send_header("Vary", "Accept-Encoding")
                if accepts_gzip(self.headers):
                    compressed = gzip.compress(body, compresslevel=1)
                    if len(compressed) < len(body):
                        body = compressed
                        self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Type", mime if mime.startswith("image/") else mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path != "/v1/events":
                return self.send_error(404)
            if auth is not None and not hmac.compare_digest(self.headers.get("Authorization", "").encode(), auth):
                return self.send_error(401)
            if self.headers.get_content_type() != "application/json":
                return self.send_error(415)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_BYTES:
                    return self.send_error(413)
                body = self.rfile.read(length)
                if len(body) != length:
                    return self.send_error(400)
                event = json.loads(body.decode())
                created = store.save(event)
            except (ValueError, RecursionError):
                return self.send_error(400)
            except Conflict:
                return self.send_error(409)
            except sqlite3.Error:
                return self.send_error(503)
            result = json.dumps({"accepted": event["id"]}).encode()
            self.send_response(201 if created else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(result)))
            self.end_headers()
            self.wfile.write(result)

    return ThreadingHTTPServer(address, Handler)
