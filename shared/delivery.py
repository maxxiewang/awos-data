import json
import logging
import time
from http.client import HTTPException
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def deliver(store, url, token):
    row = store.pending(time.time())
    if not row:
        return False
    key, payload, attempts = row
    try:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        req = Request(url, data=payload, headers=headers)
        with build_opener(NoRedirect).open(req, timeout=5) as response:
            ack = json.loads(response.read(4096))
            if response.status not in (200, 201) or ack != {"accepted": key}:
                raise ValueError("invalid acknowledgement")
    except (OSError, HTTPException, ValueError) as exc:
        delay = min(300, 2 ** min(attempts + 1, 9))
        logging.warning("%s delivery failed (%s), retry in %ss", key, exc, delay)
        store.mark(key, time.time() + delay)
    else:
        store.mark(key)
    return True


def run(store, url, token):
    while True:
        if not deliver(store, url, token):
            time.sleep(1)
