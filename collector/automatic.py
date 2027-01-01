"""Automatic AWOS layout detection and local OCR of airport codes only."""
import logging
import re
import subprocess
import time

from .targets import AIRPORTS
from .vision import cv2, np, stable

log = logging.getLogger(__name__)


def spans(mask):
    return np.flatnonzero(np.diff(np.r_[0, mask, 0])).reshape(-1, 2).tolist()


def split_tabs(groups, count, height):
    """Separate letter clusters at whitespace gaps using the live tab count."""
    if count < 1 or len(groups) < count:
        return []
    gaps = [(groups[i][0]-groups[i-1][1], i) for i in range(1, len(groups))]
    chosen = sorted(gaps, reverse=True)[:count-1]
    if any(gap < max(2, height*.32) for gap, _ in chosen):
        return []
    cuts = [0] + sorted(i for _, i in chosen) + [len(groups)]
    ranges = []
    for start, stop in zip(cuts, cuts[1:]):
        left, right = groups[start][0], groups[stop-1][1]
        if not height*1.5 <= right-left <= height*9:
            return []
        ranges.append((left, right))
    return ranges


def text_centers(mask, ranges, top):
    """Center each whole label on its own ink, including shorter inactive labels."""
    points = []
    for left, right in ranges:
        rows = np.flatnonzero(mask[:, left:right].any(axis=1))
        points.append([(left+right)//2, top+int(rows[0]+rows[-1]+1)//2])
    return points


def layout(gray, expected=None):
    """Find the two-line banner, right-hand pin and each tab, in client pixels."""
    h, w = gray.shape
    mode = np.array([np.argmax(np.bincount(row)) for row in gray])
    flat = (np.abs(gray - mode[:, None]) <= 5).mean(axis=1)
    banner = (flat > .45) & (mode > 65) & (mode < 165)
    for top, end in spans(banner):
        if top > h*.4 or end-top < 46 or end+18 >= h:
            continue
        light = gray[top:end] > mode[top:end, None]+40
        # X11 can draw bright vertical borders across the entire banner.
        # Two such pixels make every row look like text, even between lines.
        borders = light.all(axis=0)
        light[:, borders] = False
        lines = spans(light[:, w//5:4*w//5].sum(axis=1) >= 2)
        # A two-tab layout may place the text near the outer quarters.
        upper = light[:len(light)//2, 4*w//5:]
        lower = light[len(light)//2:-3, :]
        if upper.sum() < 15 or len(lines) < 2 or lower.sum() < 20:
            continue
        ys, xs = np.nonzero(upper)
        menu = [int((xs.min()+xs.max())//2)+4*w//5, int((ys.min()+ys.max())//2)+top]
        rows = spans(lower.sum(axis=1) >= 2)
        if not rows:
            continue
        a, b = max(rows, key=lambda ab: ab[1]-ab[0])
        if b-a < 5:
            continue
        row_top = top+len(light)//2+a
        groups = spans(lower[a:b].any(axis=0))
        merged = []
        for l, r in groups:
            if merged and l-merged[-1][1] < (b-a)*.65:
                merged[-1][1] = r
            else:
                merged.append([l, r])
        ranges = [(l, r) for l, r in merged if r-l >= b-a]
        tabs = text_centers(lower[a:b], ranges, row_top)
        if expected and len(tabs) != expected:
            # Re-evaluate pale inactive labels independently of the first threshold.
            offset = len(light)//2
            region = gray[top+offset+a:top+offset+b]
            baseline = mode[top+offset+a:top+offset+b, None]
            for contrast in (40, 24, 12, 64):
                mask = region > baseline+contrast
                mask[:, borders] = False
                adjusted = split_tabs(spans(mask.any(axis=0)), expected, b-a)
                if adjusted:
                    tabs = text_centers(mask, adjusted, row_top)
                    break
        # Use the blank margin at the left of the timestamp, below all controls.
        focus = [w//16, end+min((end-top)//3, (h-end)//2)]
        if gray[focus[1], focus[0]] < 185:
            continue
        return dict(menu=menu, focus=focus, tabs=tabs)
    raise ValueError("未识别到观测页标题和跑道，请检查页面是否完整可见")


def detail(desktop, expected=None):
    geometry = desktop.bounds()
    for attempt in range(8):
        try:
            return layout(stable(desktop, geometry), expected)
        except ValueError:
            if attempt in (1, 4):
                desktop.shortcut_home()  # page may have finished loading after the first Home
            time.sleep(.35)
    raise RuntimeError("未检测到观测页，已停止点击")


def advance_strip(desktop, direction):
    """Return fresh controls only if horizontal interaction changed the text strip."""
    geometry = desktop.bounds()
    before = stable(desktop, geometry)
    header = layout(before)
    if not header["tabs"]:
        return None
    y = header["tabs"][0][1]
    band = slice(max(0, y-10), y+11)
    desktop.shift_tabs(y, direction)
    time.sleep(.55)
    after = stable(desktop, geometry)
    if cv2.mean(cv2.absdiff(before[band], after[band]))[0] > 1:
        return layout(after)
    return None


def candidates(gray):
    """Cut out only the uppercase string between the last pair of parentheses."""
    h, w = gray.shape
    ink = gray[:, :int(w*.95)] < 150
    rows = ink.sum(axis=1)
    mask = ((rows >= 3) & (rows < .8*w)).astype("uint8")[:, None]
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((4, 1), np.uint8))
    for top, end in spans(mask[:, 0]):
        height = end-top
        if top < 4 or end+4 > h or not 9 <= height <= 72:
            continue
        cols = spans(ink[top:end].any(axis=0))
        if len(cols) < 6:
            continue
        # The two narrow brackets enclose four letters. Inner letters may touch.
        right = cols[-1][0]
        for a, b in reversed(cols[:-1]):
            if b-a > height*.45 or not 1.8*height <= right-b <= 3.8*height:
                continue
            if a < height*2 or not any(c < a and a-c > height*1.8 for c, _ in cols):
                continue
            if ink[top:end, a:b].any(axis=1).sum() < height*.78:
                continue
            code = gray[top:end, b:right]
            yy, xx = np.nonzero(code < 150)
            if not len(xx) or (xx.max()-xx.min()+1) > 6*(yy.max()-yy.min()+1):
                continue
            crop = code[yy.min():yy.max()+1, xx.min():xx.max()+1]
            scaled = cv2.resize(crop, (round(40*crop.shape[1]/crop.shape[0]), 40),
                                interpolation=cv2.INTER_CUBIC)
            yield [(b+right)//2, (top+end)//2], scaled
            break


def sheet(items):
    page = np.full((len(items)*88, 320), 255, np.uint8)
    for i, (_, crop) in enumerate(items):
        page[i*88+24:i*88+64, 20:20+crop.shape[1]] = crop
    return page


def recognize(items):
    image = cv2.imencode(".png", sheet(items))[1].tobytes()
    proc = subprocess.run(["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "6",
                           "-c", "tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ", "tsv"],
                          input=image, capture_output=True, timeout=10)
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode(errors="replace")[:250])
    return parse_tsv(proc.stdout.decode(), items)


def parse_tsv(tsv, items):
    for line in tsv.splitlines():
        parts = line.split("\t")
        if len(parts) != 12 or parts[0] != "5" or not re.fullmatch("[A-Z]{4}", parts[-1]):
            continue
        idx = (int(parts[7])+int(parts[9])//2)//88
        if 0 <= idx < len(items):
            yield parts[-1], items[idx][0]


def visible_codes(gray):
    items = list(candidates(gray))
    return list(recognize(items)) if items else []


def unique_position(rows, airport):
    matches = [point for code, point in rows if code == airport]
    if len(matches) > 1:
        raise RuntimeError(f"{airport} 同屏出现多个候选，已停止点击")
    return matches[0] if matches else None


class SearchCancelled(RuntimeError):
    pass


def fast_list_top(desktop, geometry, airport):
    """Try Ctrl+Home, then scroll up in batches without clicking any list rows."""
    desktop.move([geometry[2]//2, geometry[3]//2])
    desktop.shortcut("Home")
    time.sleep(.22)
    previous = stable(desktop, geometry)
    for _ in range(8):
        if desktop.confirm_keys()[1]:
            raise SearchCancelled("已取消机场搜索")
        if unique_position(visible_codes(previous), airport) is not None:
            return
        desktop.scroll(-10)
        time.sleep(.22)
        current = stable(desktop, geometry)
        if cv2.mean(cv2.absdiff(current, previous))[0] < .35:
            return
        previous = current


def select_airport(desktop, menu, airport, settle):
    """Use live ICAO text on both reads. Never click a stored row position."""
    geometry = desktop.bounds()
    if menu is not None:
        desktop.click(menu)
        time.sleep(settle)
    log.info(f"正在查找 {airport} · 当前画面 OCR")
    last_codes = None
    seen = set()
    for direction in (1, -1):
        previous = None
        stalled = 0
        for step in range(100):
            if desktop.confirm_keys()[1]:
                raise SearchCancelled("已取消机场搜索")
            gray = stable(desktop, geometry)
            rows = visible_codes(gray)
            codes = tuple(code for code, _ in rows)
            seen.update(codes)
            if codes != last_codes:
                log.info(f"{airport} 当前可见 " + (" ".join(codes) or "未识别到代码"))
                last_codes = codes
            point = unique_position(rows, airport)
            if point is not None:
                # Scrolling can continue while Tesseract is running.
                check = stable(desktop, geometry)
                if unique_position(visible_codes(check), airport) != point:
                    continue
                x, y = point
                region = np.s_[max(0,y-18):y+18, max(0,x-60):x+60]
                current = stable(desktop, geometry)
                if cv2.mean(cv2.absdiff(check[region], current[region]))[0] > 1:
                    continue
                if desktop.confirm_keys()[1]:
                    raise SearchCancelled("已取消机场搜索")
                log.info(f"OCR 两次确认 {airport} {point}")
                desktop.click(point)
                time.sleep(settle)
                return
            if direction == 1 and step == 0:
                if airport == AIRPORTS[0]:
                    fast_list_top(desktop, geometry, airport)
                else:
                    desktop.shortcut_home()
                    time.sleep(.55)
                continue
            if previous is not None:
                delta = cv2.mean(cv2.absdiff(gray, previous))[0]
                stalled = stalled+1 if delta < .35 else 0
                if stalled >= 2:
                    break
            previous = gray
            desktop.move([geometry[2]//2, geometry[3]//2])
            desktop.scroll(direction)
            time.sleep(.22)
        if direction == 1:
            log.info(f"{airport} 向下搜索未命中，改为向上搜索")
    raise RuntimeError(f"双向搜索未确认 {airport}，共看到 {len(seen)} 个不同代码，未点击机场")


def setup(desktop, path, codes, *, diagnose=False):
    import json
    from .airports import Preview, save_config
    from .parser import parse
    from .scan import cycle, reset_detail
    original = path.read_bytes() if path.exists() else None
    previous = json.loads(original) if original else {}
    reset_detail(desktop)
    header = detail(desktop)
    desktop.click(header["focus"])
    time.sleep(.4)
    parse(desktop.copy())
    desktop.click(header["focus"])  # clear selection before opening the list
    cfg = dict(interval=previous.get("interval", 60), settle=previous.get("settle", 1.2),
               window_size=list(desktop.bounds()[2:]), airport_button=header["menu"],
               airports={code: [] for code in codes}, tabs={}, auto_layout=True)
    print("正在逐站识别并验证，请勿操作鼠标键盘", flush=True)
    preview = Preview()
    if diagnose:
        trace = path.parent / "data" / f"tabs-{codes[0]}-{time.time_ns()}"
        trace.mkdir(parents=True)
        cfg["trace_dir"] = trace
    gaps = cycle(desktop, cfg, preview)
    if diagnose:
        if gaps:
            raise RuntimeError(f"单站缺口 {gaps}，诊断目录 {trace}")
        print(f"单站验证通过，核对 {preview.count} 组，未修改配置")
        return
    if gaps and original is not None and set(previous.get("airports", {})) == set(codes):
        raise RuntimeError(f"八站已检查，核对 {preview.count} 组，未采到 {gaps}，保留原八站配置")
    save_config(path, original, cfg, preview.count, gaps=gaps)
