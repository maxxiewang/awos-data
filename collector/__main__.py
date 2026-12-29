import argparse
import json
import os
from pathlib import Path

from shared.delivery import run
from shared.protocol import capture
from shared.store import Store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="data/collector.db")
    commands = parser.add_subparsers(dest="action", required=True)
    enqueue = commands.add_parser("enqueue")
    enqueue.add_argument("sample", type=Path)
    commands.add_parser("send")
    args = parser.parse_args()
    store = Store(args.db)
    if args.action == "enqueue":
        event = capture(json.loads(args.sample.read_text(encoding="utf-8")))
        store.save(event)
        print(event["id"])
    else:
        url = os.getenv("NAS_URL", "")
        if not url.startswith(("http://", "https://")) or not os.getenv("NAS_TOKEN"):
            parser.error("set NAS_URL and NAS_TOKEN")
        run(store, url, os.environ["NAS_TOKEN"])


if __name__ == "__main__":
    main()
