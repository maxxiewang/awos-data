"""Foreground desktop collection and independent delivery, until Ctrl+C."""
import fcntl
import json
import logging
import os
import sqlite3
import subprocess
import threading
import time
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from urllib.parse import urlsplit

from shared.delivery import deliver
from .automatic import SearchCancelled, layout, visible_codes
from .desktop import Desktop
from .outbox import Outbox
from .scan import reset_detail, scan_airport
from .targets import AIRPORTS, require_eight
from .vision import stable

DEFAULT_URL = "http://192.168.1.120:3084/v1/events"
UI_ERRORS = (RuntimeError, ValueError, subprocess.TimeoutExpired)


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


def ready_page(desktop, config):
    """Never click through a lock screen, unrelated page or changed window."""
    while True:
        try:
            geometry = desktop.bounds()
            if list(geometry[2:]) != config["window_size"]:
                raise RuntimeError("请恢复标定时的窗口尺寸")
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
            logging.warning("暂停操作，等待原微信窗口：%s", exc)
            time.sleep(5)


def collect_round(desktop, config, box, number):
    started = time.monotonic()
    added, duplicates, confirmed = box.added, box.duplicates, box.confirmed
    gaps = {}
    for airport in AIRPORTS:
        begin = time.monotonic()
        for attempt in range(2):
            on_list = ready_page(desktop, config)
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
        logging.info("%s 耗时 %.1f 秒", airport, time.monotonic()-begin)
    logging.info("第 %d 轮用时 %.1f 秒，新增 %d，重复 %d，期间 NAS 确认 %d，待确认 %d，缺口 %s",
                 number, time.monotonic()-started, box.added-added,
                 box.duplicates-duplicates, box.confirmed-confirmed, box.backlog(), gaps or "无")


def run(desktop, config, box, url, token):
    stop = threading.Event()
    worker = threading.Thread(target=sender, args=(box, url, token, stop), daemon=True)
    worker.start()
    try:
        logging.info("10 秒内切到微信观测页并保持前台。Ctrl+C 停止。待确认 %d", box.backlog())
        time.sleep(10)
        cleanup = 0
        number = 0
        while True:
            if not worker.is_alive():
                raise RuntimeError("上传线程异常退出，请检查日志并重新启动")
            if time.monotonic() >= cleanup:
                logging.info("清理已确认满七天的本地记录 %d 条", box.prune())
                cleanup = time.monotonic() + 3600
            number += 1
            collect_round(desktop, config, box, number)
            time.sleep(3)
    finally:
        stop.set()
        box.wake.set()
        worker.join(timeout=6)
        logging.info("已停止采集，本地待确认 %d 条，下次启动继续投递", box.backlog())


def main():
    Path("logs").mkdir(exist_ok=True)
    Path("data").mkdir(exist_ok=True)
    with open("data/live.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("已有采集实例运行")
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                            handlers=[logging.StreamHandler(), TimedRotatingFileHandler(
                                "logs/collector.log", when="midnight", backupCount=13, encoding="utf8")])
        config = json.loads(Path("config.json").read_text(encoding="utf8"))
        require_eight(config)
        if not config.get("auto_layout") or not config.get("window_size") or config.get("settle", 0) < .2:
            raise ValueError("请先运行 ./verify-airports.sh 完成八站自动验证")
        url = os.getenv("NAS_URL", DEFAULT_URL)
        target = urlsplit(url)
        if target.scheme not in ("http", "https") or not target.hostname or target.path != "/v1/events":
            raise ValueError("NAS_URL 应为完整的 /v1/events 地址")
        os.environ["no_proxy"] = target.hostname
        run(Desktop("微信"), config, Outbox("data/collector.db"), url, os.getenv("NAS_TOKEN"))


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, SearchCancelled):
        pass
    except (RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
        raise SystemExit(f"停止运行 · {exc}")
