"""One live acquisition. Leave any failed deliveries in the regular outbox."""
import json
import logging
import os
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

from shared.delivery import NoRedirect, deliver
from shared.store import Store
from .desktop import Desktop
from .scan import cycle
from .targets import require_eight


class RoundStore(Store):
    def __init__(self, path):
        super().__init__(path)
        self.events = {}

    def save(self, event):
        super().save(event)
        self.events[event["id"]] = (event["icao"], event["runway"], event["observed_at"])

    def pending(self, timestamp):
        # Never drain unrelated entries (including old enqueue demos).
        with closing(self.connect()) as db:
            return db.execute(
                "SELECT id,payload,attempts FROM events WHERE id=? AND sent_at IS NULL",
                (self.current,)).fetchone()

    def upload(self, url, token):
        total = len(self.events)
        confirmed = 0
        for key, info in self.events.items():
            self.current = key
            deliver(self, url, token)
            ok = self.pending(time.time()) is None
            confirmed += int(ok)
            print(*info, "NAS 已确认" if ok else "待补发", flush=True)
        print(f"NAS 确认 {confirmed}/{total}")
        if not total or confirmed != total:
            raise RuntimeError("未全部确认。未确认记录保留在本地队列")


def main():
    url = os.getenv("NAS_URL", "http://192.168.1.120:3084/v1/events")
    target = urlsplit(url)
    if target.scheme not in ("http", "https") or not target.hostname or target.path != "/v1/events":
        raise ValueError("NAS_URL 应为完整的 /v1/events 地址")
    base = f"{target.scheme}://{target.netloc}"
    os.environ["no_proxy"] = target.hostname
    config = json.loads(Path("config.json").read_text(encoding="utf8"))
    require_eight(config)
    with build_opener(ProxyHandler({}), NoRedirect).open(base + "/health", timeout=5) as reply:
        if reply.read(32).strip() != b"ok":
            raise RuntimeError("NAS 健康检查失败")
    store = RoundStore("data/collector.db")
    desktop = Desktop("微信")
    print(f"NAS 正常 {base}/ · 本轮将上传真实数据", flush=True)
    print("请在 10 秒内切到已标定的微信观测网页，单击正文并保持前台", flush=True)
    time.sleep(10)
    started = time.monotonic()
    try:
        gaps = cycle(desktop, config, store)
    finally:
        if store.events:
            uploading = time.monotonic()
            store.upload(url, os.getenv("NAS_TOKEN"))
            end = time.monotonic()
            print(f"NAS 上传确认 {end-uploading:.1f} 秒，采集及上传共 {end-started:.1f} 秒")
    if gaps:
        print(f"仅上传已确认的观测，跑道缺口 {gaps}")
    print("本轮结束，请查看", base + "/")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        main()
    except (RuntimeError, ValueError, OSError) as exc:
        raise SystemExit(f"运行中止 · {exc}") from exc
