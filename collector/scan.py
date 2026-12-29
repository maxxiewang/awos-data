import json
import logging
import time
from pathlib import Path

from shared.protocol import capture
from .parser import parse
from .targets import AIRPORTS, RUNWAY_LIMITS, require_eight
from .desktop import ClipboardTimeout


def reset_detail(desktop):
    """Reset the observation viewport independently of the airport list."""
    desktop.shortcut_home()
    time.sleep(.45)


class RunwayMismatch(RuntimeError):
    """The expected airport is open but its table still shows another runway."""


def read_page(desktop, airport, runway=None, *, focus=None, expected_tabs=None):
    mismatches = 0
    target = f"{airport} {runway or ''}".strip()
    error = ""
    timeouts = 0
    if focus is not None:
        desktop.click(focus)
        time.sleep(.4)
    for attempt in range(1, 6):
        try:
            sample = parse(desktop.copy())
            if expected_tabs is not None and sample["icao"] == airport:
                if sample["runway_tabs"] != expected_tabs:
                    raise RuntimeError(f"{airport} 本轮跑道列表变化，请重新读取页面")
                if sample["runway"] != runway:
                    mismatches += 1
                    if mismatches >= 2:
                        raise RunwayMismatch(f"预期 {target}，实际 {airport} {sample['runway']}")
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


def click_tab(desktop, point, settle, trace, label):
    if trace:
        from .vision import frame, cv2
        geometry = desktop.bounds()
        x, y = point
        def strip():
            return frame(desktop, geometry)[max(0, y-28):y+29].copy()
        before = strip()
        cv2.circle(before, (x, min(y, 28)), 8, 0, 2)
    desktop.click(point, deliberate=True)
    time.sleep(settle)
    if trace:
        path = trace / f"{time.time_ns()}-{label.replace('/', '-')}.png"
        if not cv2.imwrite(str(path), cv2.vconcat([before, strip()])):
            raise RuntimeError(f"无法保存 {path}")
        print(f"点击前后 {path}", flush=True)
    reset_detail(desktop)


def switch_auto_tab(desktop, airport, tabs, label, settle, *, initial, trace=None):
    from .automatic import detail
    for attempt in range(3):
        if attempt:
            reset_detail(desktop)
        header = detail(desktop, expected=len(tabs))
        if attempt == 1 and airport == "ZGSZ" and label == "15/33" and initial != label:
            if len(header["tabs"]) != len(tabs):
                return None, header
            print(f"{airport} 先返回 {initial} 再切换 {label}", flush=True)
            click_tab(desktop, header["tabs"][tabs.index(initial)], settle, trace, initial)
            anchor = read_page(desktop, airport, focus=header["focus"])
            desktop.click(header["focus"])
            if anchor["runway_tabs"] != tabs:
                raise RuntimeError(f"{airport} 本轮跑道列表变化，请重新读取页面")
            if anchor["runway"] == label:
                return anchor, header
            print(f"{airport} 当前表头 {anchor['runway']}", flush=True)
            header = detail(desktop, expected=len(tabs))
        if len(header["tabs"]) != len(tabs):
            logging.warning("%s %s 重新定位时标签数量不符，停止点击", airport, label)
            return None, header
        point = header["tabs"][tabs.index(label)]
        print(f"{airport} 点击 {label} {point}（第 {attempt+1}/3 次）", flush=True)
        click_tab(desktop, point, settle, trace, label)
        try:
            return read_page(desktop, airport, label, focus=header["focus"],
                             expected_tabs=tabs), header
        except RunwayMismatch as exc:
            desktop.click(header["focus"])  # clear selection before re-detecting
            logging.warning("%s", exc)
    return None, header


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


def save_sample(store, sample):
    event = capture(sample)
    store.save(event)
    logging.info("入队 %s %s %s %s", sample["icao"], sample["runway"],
                 sample["observed_at"], event["id"])


def visible_runways(desktop, header, first, settle, store):
    """Probe visible controls. The actual table, never screen order, identifies each sample."""
    from .automatic import advance_strip, detail
    airport, tabs = first["icao"], first["runway_tabs"]
    seen = {first["runway"]}
    save_sample(store, first)
    # The same X coordinate may represent different runways after a swipe.
    for direction in (1, -1):
        for step in range(len(tabs)+1):
            if step or direction == -1:
                moved = advance_strip(desktop, direction)
                if moved is None:
                    break
                header = moved
            previous_count = len(seen)
            for index in range(len(header["tabs"])):
                fresh = detail(desktop)
                if len(fresh["tabs"]) != len(header["tabs"]):
                    break
                header = fresh
                desktop.click(header["tabs"][index])
                time.sleep(settle)
                reset_detail(desktop)
                sample = read_page(desktop, airport, focus=header["focus"])
                desktop.click(header["focus"])
                if sample["runway_tabs"] != tabs:
                    raise RuntimeError(f"{airport} 本轮跑道列表变化，请重新读取页面")
                actual = sample["runway"]
                if actual not in seen:
                    save_sample(store, sample)
                    seen.add(actual)
                if len(seen) == len(tabs):
                    return []
            if step >= 2 and len(seen) == previous_count:
                break
    return [name for name in tabs if name not in seen]


def limited_runways(desktop, first, points, focus, settle, store):
    airport = first["icao"]
    wanted = RUNWAY_LIMITS[airport]
    seen = set()
    print(f"{airport} 仅采集 {' '.join(wanted)}", flush=True)

    def accept(sample):
        if focus is not None:
            desktop.click(focus)
        label = sample["runway"]
        if sample["icao"] == airport and label in wanted and label not in seen:
            save_sample(store, sample)
            seen.add(label)

    accept(first)
    for label in wanted:
        if label in seen or label not in first["runway_tabs"]:
            continue
        if points is None:
            from .automatic import detail
            header = detail(desktop)
            current, focus = header["tabs"], header["focus"]
        else:
            current = points
        index = first["runway_tabs"].index(label)
        if index >= len(current):
            continue
        desktop.click(current[index])
        time.sleep(settle)
        reset_detail(desktop)
        accept(read_page(desktop, airport, focus=focus))
    return [label for label in wanted if label not in seen]


def cycle(desktop, config, store, *, timings=None):
    started = time.monotonic()
    if set(config["airports"]).difference(AIRPORTS):
        raise ValueError("配置含八城以外的机场，已停止采集")
    if "window_size" in config and list(desktop.bounds()[2:]) != config["window_size"]:
        raise RuntimeError("窗口尺寸与标定时不一致")
    auto = config.get("auto_layout", False)
    if auto:
        from .automatic import detail, select_airport
        reset_detail(desktop)
    gaps = {}
    starts = []
    for airport, actions in config["airports"].items():
        starts.append(time.monotonic())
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
        if airport in RUNWAY_LIMITS:
            if auto:
                points = None  # locate visible labels immediately before clicking
            else:
                layouts = config["tabs"]
                default = layouts.get(str(len(RUNWAY_LIMITS[airport])), layouts.get(str(len(tabs)), []))
                points = config.get("airport_tabs", {}).get(airport, default)
            missing = limited_runways(desktop, first, points, focus, config["settle"], store)
            if missing:
                gaps[airport] = missing
            continue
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
                    print(f"{airport} 正在按实际表头核对可见标签 {header['tabs']}", flush=True)
                    missing = visible_runways(desktop, header, first, config["settle"], store)
                    if missing:
                        gaps[airport] = missing
                        logging.warning("%s 未采到 %s，继续下一机场", airport, " ".join(missing))
                    continue

        for label in [first["runway"]] + [t for t in tabs if t != first["runway"]]:
            if label == first["runway"]:
                sample = first
            elif auto:
                sample, header = switch_auto_tab(
                    desktop, airport, tabs, label, config["settle"],
                    initial=first["runway"], trace=config.get("trace_dir"))
                focus = header["focus"]
                if sample is None:
                    gaps.setdefault(airport, []).append(label)
                    logging.warning("%s %s 未采到，已跳过", airport, label)
                    continue
            else:
                points = config.get("airport_tabs", {}).get(airport, config["tabs"].get(str(len(tabs)), []))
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
            save_sample(store, sample)
    finished = time.monotonic()
    starts.append(finished)
    elapsed = finished - started
    by_airport = {code: starts[i+1] - starts[i] for i, code in enumerate(config["airports"])}
    if timings is not None:
        timings.update(seconds=elapsed, airports=by_airport)
    print("各站耗时 " + "  ".join(f"{code} {sec:.1f}s" for code, sec in by_airport.items()), flush=True)
    print(f"本轮采集 {elapsed:.1f} 秒，缺失 {sum(map(len, gaps.values()))} 组", flush=True)
    if gaps:
        logging.warning("本轮跑道缺口 %s", gaps)
    return gaps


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
