import argparse
import json
import os

from shared.delivery import run
from shared.store import Store
from .api import create_server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["serve", "export", "sync", "backup"])
    parser.add_argument("--db", default=os.getenv("AWOS_DB", "data/nas.db"))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--after", type=int, default=0)
    args = parser.parse_args()
    if args.action == "backup":
        print(Store.backup(args.db))
        return
    store = Store(args.db)
    if args.action == "export":
        for row in store.export(args.after):
            print(json.dumps(row, ensure_ascii=False))
    elif args.action == "sync":
        url = os.getenv("HK_URL", "")
        if not url.startswith("https://") or not os.getenv("HK_TOKEN"):
            parser.error("set HK_URL (https) and HK_TOKEN")
        run(store, url, os.environ["HK_TOKEN"])
    else:
        token = os.getenv("NAS_TOKEN")
        if not token:
            print("NAS authentication disabled. Restrict access to trusted hosts.", flush=True)
        with create_server((args.host, args.port), store, token) as http:
            http.serve_forever()


if __name__ == "__main__":
    main()
