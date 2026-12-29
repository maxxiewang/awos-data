import argparse
import json
import logging
import time
from .parser import parse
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
    commands.add_parser("parse").add_argument("file", type=Path)
    for name in ("probe", "point", "scan", "verify"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--title", default="微信")
        cmd.add_argument("--delay", type=float, default=10 if name == "verify" else 5)
        if name == "scan":
            cmd.add_argument("--config", default="config.json")
            cmd.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if args.action == "parse":
        print(json.dumps(parse(args.file.read_text(encoding="utf8")), ensure_ascii=False, indent=2))
        return
    if args.action in ("probe", "point", "scan", "verify"):
        from .desktop import Desktop
        from .scan import run as scan
        desktop = Desktop(args.title)
        print(f"请在 {args.delay} 秒内切换至目标网页并保持前台", flush=True)
        time.sleep(args.delay)
        if args.action == "verify":
            from .verify import verify
            verify(desktop)
        elif args.action == "point":
            print("窗口尺寸", desktop.bounds()[2:], "相对坐标", desktop.point())
        elif args.action == "probe":
            raw = desktop.copy()
            target = Path("data") / f"probe-{time.time_ns()}.txt"
            target.parent.mkdir(exist_ok=True)
            target.write_text(raw, encoding="utf8")
            print("本地样本", target)
            print(json.dumps(parse(raw), ensure_ascii=False, indent=2))
        else:
            scan(desktop, args.config, Store(args.db), args.once)
        return
    store = Store(args.db)
    if args.action == "enqueue":
        event = capture(json.loads(args.sample.read_text(encoding="utf-8")))
        store.save(event)
        print(event["id"])
    else:
        url = os.getenv("NAS_URL", "")
        if not url.startswith(("http://", "https://")):
            parser.error("set NAS_URL")
        run(store, url, os.getenv("NAS_TOKEN"))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError) as exc:
        raise SystemExit(f"停止运行 · {exc}") from exc
