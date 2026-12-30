"""Foreground desktop collection and independent delivery, until Ctrl+C."""
import fcntl
import json
import logging
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import nullcontext
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from urllib.parse import urlsplit

from shared.delivery import deliver
from .automatic import SearchCancelled, layout, visible_codes
from .desktop import Desktop
from .lid import monitor_lid
from .outbox import Outbox
from .scan import reset_detail, scan_airport
from .targets import AIRPORTS, require_eight
from .vision import stable

log = logging.getLogger(__name__)
DEFAULT_URL = "http://192.168.1.120:3084/v1/events"
UI_ERRORS = (RuntimeError, ValueError, subprocess.TimeoutExpired)


class DeliveryWarnings(logging.Filter):
    """Limit per-event retry warnings during an outage on both console and disk."""
    def __init__(self):
        super().__init__()
        self.next_warning = 0

    def filter(self, record):
        if record.module != "delivery" or record.levelno != logging.WARNING:
            return True
        now = time.monotonic()
        if now < self.next_warning:
            return False
        self.next_warning = now + 60
        return True


def sender(box, url, token, stop):
    while not stop.is_set():
        box.wake.clear()
        try:
            if deliver(box, url, token):
                continue
        except (sqlite3.OperationalError, OSError):
            logging.exception("发送队列暂时不可用")
            stop.wait(3)
        else:
            box.wake.wait(1)


def ready_page(desktop):
    """Never click through a lock screen, unrelated page or changed window."""
    last_warning = None
    while True:
        try:
            geometry = desktop.begin_scan()
            image = stable(desktop, geometry)
            try:
                layout(image)
                return False
            except ValueError:
                codes = {code for code, _ in visible_codes(image)}
                if len(codes) >= 2 and codes.intersection(AIRPORTS):
                    return True
                raise RuntimeError("请恢复微信观测详情页并回到顶部") from None
        except UI_ERRORS as exc:
            if str(exc) != last_warning:
                logging.warning("暂停操作，等待微信观测页：%s", exc)
                last_warning = str(exc)
            time.sleep(5)


def collect_round(desktop, config, box, number):
    started = time.monotonic()
    added, duplicates, confirmed = box.added, box.duplicates, box.confirmed
    gaps = {}
    for airport in AIRPORTS:
        for attempt in range(2):
            on_list = ready_page(desktop)
            try:
                if airport == AIRPORTS[0] and not on_list:
                    reset_detail(desktop)
                missing = scan_airport(desktop, config, box, airport, [], on_list=on_list)
                if missing:
                    gaps[airport] = missing
                break
            except SearchCancelled:
                raise
            except UI_ERRORS as exc:
                logging.warning("%s 第 %d 次采集异常：%s", airport, attempt+1, exc)
                if attempt:
                    gaps[airport] = ["未完成"]
                else:
                    time.sleep(2)
    log.info("第 %d 轮用时 %.1f 秒，新增 %d，重复 %d，期间 NAS 确认 %d，待确认 %d，缺口 %s",
                 number, time.monotonic()-started, box.added-added,
                 box.duplicates-duplicates, box.confirmed-confirmed, box.backlog(), gaps or "无")


def run(desktop, config, box, url, token):
    config = dict(config, trace_dir=None)  # screenshots are exclusive to manual diagnostics
    stop = threading.Event()
    worker = threading.Thread(target=sender, args=(box, url, token, stop), daemon=True)
    worker.start()
    try:
        log.info("10 秒内切到微信观测页并保持前台。Ctrl+C 停止。待确认 %d", box.backlog())
        time.sleep(10)
        cleanup = 0
        number = 0
        while True:
            if not worker.is_alive():
                raise RuntimeError("上传线程异常退出，请检查日志并重新启动")
            if time.monotonic() >= cleanup:
                box.prune()
                cleanup = time.monotonic() + 3600
            number += 1
            collect_round(desktop, config, box, number)
            time.sleep(3)
    finally:
        stop.set()
        box.wake.set()
        worker.join(timeout=6)
        log.info("已停止采集，本地待确认 %d 条，下次启动继续投递", box.backlog())


def main():
    Path("logs").mkdir(exist_ok=True)
    Path("data").mkdir(exist_ok=True)
    with open("data/live.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("已有采集实例运行")
        log.setLevel(logging.INFO)
        logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s",
                            handlers=[logging.StreamHandler(), TimedRotatingFileHandler(
                                "logs/collector.log", when="midnight", backupCount=13, encoding="utf8")])
        logging.getLogger().addFilter(DeliveryWarnings())
        config = json.loads(Path("config.json").read_text(encoding="utf8"))
        require_eight(config)
        if not config.get("auto_layout") or config.get("settle", 0) < .2:
            raise ValueError("请先运行 ./verify-airports.sh 完成八站自动验证")
        url = os.getenv("NAS_URL", DEFAULT_URL)
        target = urlsplit(url)
        if target.scheme not in ("http", "https") or not target.hostname or target.path != "/v1/events":
            raise ValueError("NAS_URL 应为完整的 /v1/events 地址")
        os.environ["no_proxy"] = target.hostname
        monitor = "--monitor-lid" in sys.argv[1:]
        if monitor:
            for sig in (signal.SIGTERM, signal.SIGHUP):
                signal.signal(sig, signal.default_int_handler)
        with monitor_lid() if monitor else nullcontext():
            run(Desktop("微信"), config, Outbox("data/collector.db"), url, os.getenv("NAS_TOKEN"))


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, SearchCancelled):
        pass
    except (RuntimeError, ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        raise SystemExit(f"停止运行 · {exc}")
