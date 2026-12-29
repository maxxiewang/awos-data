import hmac
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from shared.protocol import MAX_BYTES
from shared.store import Conflict


def create_server(address, store, token):
    if not token:
        raise ValueError("empty token")
    auth = ("Bearer " + token).encode("ascii")

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def do_GET(self):
            if self.path != "/health":
                return self.send_error(404)
            try:
                store.health()
            except sqlite3.Error:
                return self.send_error(503)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def do_POST(self):
            if self.path != "/v1/events":
                return self.send_error(404)
            if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), auth):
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
