import json
import logging
import time
from pathlib import Path

from shared.protocol import capture
from .parser import parse
from .targets import AIRPORTS, require_eight
from .desktop import ClipboardTimeout


def reset_detail(desktop):
    """Reset the observation viewport independently of the airport list."""
    desktop.shortcut_home()
    time.sleep(.45)


def read_page(desktop, airport, runway=None, *, focus=None):
    target = f"{airport} {runway or ''}".strip()
    error = ""
    timeouts = 0
    if focus is not None:
        desktop.click(focus)
        time.sleep(.4)
    for attempt in range(1, 6):
        try:
            sample = parse(desktop.copy())
            if sample["icao"] == airport and (not runway or sample["runway"] == runway):
                return sample
            error = f"预期 {target}，实际 {sample['icao']} {sample['runway']}"
        except ClipboardTimeout:
            timeouts += 1
            error = f"{target} 剪贴板未更新，请确认已进入观测页且正文有焦点"
            if timeouts == 2 and attempt < 5 and focus is not None:
                desktop.click(focus)
        except ValueError as exc:
            error = f"{target} 页面解析失败：{exc}"
        if attempt < 5:
            logging.warning("%s（第 %d/5 次），稍后重试", error, attempt)
            time.sleep(.6)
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
    if set(config["airports"]).difference(AIRPORTS):
        raise ValueError("配置含八城以外的机场，已停止采集")
    if "window_size" in config and list(desktop.bounds()[2:]) != config["window_size"]:
        raise RuntimeError("窗口尺寸与标定时不一致")
    auto = config.get("auto_layout", False)
    if auto:
        from .automatic import detail, select_airport
        reset_detail(desktop)
    for airport, actions in config["airports"].items():
        if auto:
            select_airport(desktop, detail(desktop)["menu"], airport, config["settle"])
        elif "airport_templates" in config:
            from .vision import select
            if airport not in config["airport_templates"]:
                raise RuntimeError(f"{airport} 缺少 OpenCV 模板，请重新标定")
            select(desktop, config, airport)
        else:
            navigate(desktop, actions, config["settle"])
        reset_detail(desktop)
        header = detail(desktop) if auto else None
        focus = header["focus"] if auto else config.get("body_focus", {}).get(airport)
        first = read_page(desktop, airport, focus=focus)
        tabs = first["runway_tabs"]
        if auto:
            print(f"{airport} 网页列出 {len(tabs)} 组跑道 {' '.join(tabs)}，图像初识别 {len(header['tabs'])} 组", flush=True)
            if len(tabs) > 1 and len(header["tabs"]) != len(tabs):
                desktop.click(focus)  # clear the browser's text selection
                for _ in range(3):
                    time.sleep(.4)
                    header = detail(desktop, expected=len(tabs))
                    if len(header["tabs"]) == len(tabs):
                        focus = header["focus"]
                        print(f"{airport} 重新定位成功 {header['tabs']}", flush=True)
                        break
                else:
                    raise RuntimeError(
                        f"{airport} 网页 {tabs}，重试后图像只定位到 {header['tabs']}，无法安全切换")

        for label in [first["runway"]] + [t for t in tabs if t != first["runway"]]:
            if label == first["runway"]:
                sample = first
            else:
                points = (header["tabs"] if auto else
                          config.get("airport_tabs", {}).get(airport, config["tabs"].get(str(len(tabs)), [])))
                if len(points) != len(tabs):
                    raise RuntimeError(f"{airport} 需要标定 {len(tabs)} 个跑道标签")
                desktop.click(points[tabs.index(label)])
                time.sleep(config["settle"])
                reset_detail(desktop)
                sample = read_page(desktop, airport, label, focus=focus)
            if sample["runway_tabs"] != tabs:
                raise RuntimeError(f"{airport} 本轮跑道列表变化，请重新读取页面")
            if auto:
                desktop.click(focus)  # clear Ctrl+A highlight before the next visual search
            event = capture(sample)
            store.save(event)
            logging.info("入队 %s %s %s %s", airport, label, sample["observed_at"], event["id"])


def run(desktop, path, store, once):
    config = json.loads(Path(path).read_text(encoding="utf8"))
    require_eight(config)
    if config["interval"] < 1 or config["settle"] < .2:
        raise ValueError("检查 airports、interval、settle")
    while True:
        start = time.monotonic()
        cycle(desktop, config, store)
        if once:
            return
        time.sleep(max(1, config["interval"] - (time.monotonic() - start)))
