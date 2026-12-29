import json
import logging
import time
from pathlib import Path

from shared.protocol import capture
from .parser import parse


def read_page(desktop, airport, runway=None):
    for _ in range(5):
        try:
            sample = parse(desktop.copy())
            if sample["icao"] == airport and (not runway or sample["runway"] == runway):
                return sample
            error = f"预期 {airport} {runway or ''}，实际 {sample['icao']} {sample['runway']}"
        except ValueError as exc:
            error = str(exc)
        time.sleep(.4)
    raise RuntimeError(error)


def scroll_list(desktop, steps):
    _, _, width, height = desktop.bounds()
    desktop.move([width // 2, height // 2])
    desktop.scroll(steps)


def navigate(desktop, actions, settle):
    for action in actions:
        if action == "home":
            desktop.shortcut_home()
        elif isinstance(action, int):
            scroll_list(desktop, action)
        else:
            desktop.click(action)
        time.sleep(.45 if isinstance(action, int) else settle)


def cycle(desktop, config, store):
    if "window_size" in config and list(desktop.bounds()[2:]) != config["window_size"]:
        raise RuntimeError("窗口尺寸与标定时不一致")
    for airport, actions in config["airports"].items():
        navigate(desktop, actions, config["settle"])
        first = read_page(desktop, airport)
        tabs = first["runway_tabs"]
        for label in [first["runway"]] + [t for t in tabs if t != first["runway"]]:
            if label == first["runway"]:
                sample = first
            else:
                points = config.get("airport_tabs", {}).get(airport, config["tabs"].get(str(len(tabs)), []))
                if len(points) != len(tabs):
                    raise RuntimeError(f"{airport} 需要标定 {len(tabs)} 个跑道标签")
                desktop.click(points[tabs.index(label)])
                time.sleep(config["settle"])
                sample = read_page(desktop, airport, label)
            event = capture(sample)
            store.save(event)
            logging.info("入队 %s %s %s %s", airport, label, sample["observed_at"], event["id"])


def run(desktop, path, store, once):
    config = json.loads(Path(path).read_text(encoding="utf8"))
    if not config.get("airports") or config["interval"] < 1 or config["settle"] < .2:
        raise ValueError("检查 airports、interval、settle")
    while True:
        start = time.monotonic()
        cycle(desktop, config, store)
        if once:
            return
        time.sleep(max(1, config["interval"] - (time.monotonic() - start)))
