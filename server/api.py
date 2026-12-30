from urllib.parse import parse_qs, urlsplit
from .dashboard import PAGE, prepare, snapshot
import hmac
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from shared.protocol import MAX_BYTES
from shared.store import Conflict


def create_server(address, store, token):
    prepare(store)
    auth = ("Bearer " + token).encode("ascii") if token else None

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def do_GET(self):
            try:
                url = urlsplit(self.path)
                mime = "text/plain"
                if url.path == "/":
                    body, mime = PAGE, "text/html"
                elif url.path == "/health":
                    store.health()
                    body = b"ok"
                elif url.path == "/v1/dashboard":
                    if auth and not hmac.compare_digest(self.headers.get("Authorization", "").encode(), auth):
                        return self.send_error(401)
                    params = parse_qs(url.query)
                    route = params.get("route", [""])[0]
                    before = int(params.get("before", ["0"])[0])
                    body = json.dumps(snapshot(store, route, before, trend=params.get("trend") == ["1"])).encode()
                    mime = "application/json"
                else:
                    return self.send_error(404)
            except (ValueError, OverflowError):
                return self.send_error(400)
            except sqlite3.Error:
                return self.send_error(503)
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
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
